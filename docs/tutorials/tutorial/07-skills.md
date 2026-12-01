# 第 7 课：技能（渐进式披露）

> 📁 代码：`tutorial/07-skills.py`
> ⏱ 20 分钟

## 🎯 目标

把「怎么做一件事」写成**文件**，让模型**按需**读取——而不是把所有方法都塞进 prompt。

关键概念：**渐进式披露**（progressive disclosure）——**能发现 ≠ 已加载**。

---

## 📝 代码

技能就是一个带 frontmatter 的 Markdown：

```markdown
<!-- tutorial/skills/code-review/SKILL.md -->
---
name: code-review
description: 审查代码：安全 → 正确性 → 风格
when_to_use: 提交前审查改动时
---
1. 先看安全：注入、密钥泄露、越权。
2. 再看正确性：边界条件、异常处理、并发。
3. 最后风格：命名、注释、重复。
只报告真实问题，给出 文件:行号。
```

然后用一行接进 Agent：

```python
from pathlib import Path
from sec import Agent, Settings

agent = Agent(
    name="reviewer",
    instructions="你是代码审查员。需要具体方法时先调 load_skill。",
    skills=Path(__file__).parent / "skills",   # ← 只要目录
    read_only=True,
)

result = agent.run_sync("我要审查一段 Python 代码，应该按什么顺序看？",
                        settings=settings, store=store)
```

**不用手写任何工具**——`load_skill` 和 `read_skill_file` 自动注册。

实测：

```text
① 发现的技能（第一层：只有元数据，没读正文）：
  - code-review: 审查代码：安全 → 正确性 → 风格
  - sql-tuning: 优化慢查询：看执行计划 → 加索引

② 回答：
已加载 `code-review` 技能。按以下顺序审查：
1. **安全**：注入、密钥泄露、越权。
2. **正确性**：边界条件、异常处理、并发。
3. **风格**：命名、注释、重复。

③ 模型调了什么：
  load_skill({'skill_name': 'code-review'})

④ 注册进本次 run 的工具：
  find, grep, load_skill, ls, read, read_skill_file
```

---

## 🔍 逐行讲

### 代码 1：三层结构 —— 渐进式披露的全部内容

```text
第一层  目录       name + description + when_to_use        ← 常驻 system prompt
第二层  正文       SKILL.md（方法、步骤、约束）              ← 模型调 load_skill 取
第三层  资源       scripts/、templates/、examples/           ← 模型调 read_skill_file 取
```

| 层 | token 量级 | 何时进上下文 | 谁决定 |
| --- | --- | --- | --- |
| ① 目录 | ~25 / 技能 | 每 turn | 框架（自动注入） |
| ② 正文 | 500–2000 | 模型调用时 | **模型** |
| ③ 资源 | 不定（可能很大） | 模型调用时 | **模型** |

**为什么这样分**：100 个技能全量加载 = 10 万 token，一次对话就爆窗。而目录只要 2500 token，
覆盖 100 个能力——**能发现 ≠ 已加载**。

### 代码 2：`skills=` 一行做了什么

```python
agent = Agent(name="reviewer", instructions="...", skills="./skills")
```

`Agent.registry()` 里自动加两个工具：

| 工具 | 作用 | 对应层 |
| --- | --- | --- |
| `load_skill(skill_name)` | 返回该技能的 `SKILL.md` 正文（已剥掉 frontmatter） | ② |
| `read_skill_file(skill_name, path)` | 读技能包内的文件，如 `scripts/check.py` | ③ |

同时 `agent.procedural` 由 `skills` 派生 → 每 turn 把**目录**（第一层）注入 system prompt。

**等价的手写方式**（想完全掌控时）：

```python
from sec.cognition import SkillSource
from sec.tools.builtins import make_skill_tool, make_skill_resource_tool

source = SkillSource(directories=[Path("./skills")])
agent = Agent(
    name="reviewer",
    instructions="...",
    tools=(make_skill_tool(source), make_skill_resource_tool(source)),
)
```

### 代码 3：为什么是 **1 个**工具，不是 N 个

「每个技能注册一个 tool」是常见误解。那样：

- 20 个技能 = 20 个工具定义进 prompt（每个 ~80 token，纯元数据就 1600 token）
- 模型要在 20 个工具里选，tool-call 出错率随 N 上升

我们的做法：**1 个 `load_skill` + 名字参数**，把「选择」变成一次结构化填空。

而且 `skill_name` 带 **`enum`**（本次 run 的技能快照）：

```python
{"type": "string", "enum": ["code-review", "sql-tuning"]}
```

模型**编不出**不存在的技能名。白名单也靠参数，不靠「不给工具」：

```python
make_skill_tool(source, allowed=("code-review",))   # enum 里只剩这一个
```

### 代码 4：热更新 —— 新增技能什么时候生效

这是最常被问的问题：**改了文件，要重启吗？**

`SkillSource` 有一套**指纹缓存**（`_stamp`），三种变更走三条不同的路径：

| 变更 | 靠什么发现 | 可靠性 |
| --- | --- | --- |
| **新增技能目录** | `os.scandir` 的结果多一条 → 指纹 tuple 变长 | ✅ 100%（不依赖时间戳） |
| **删除技能目录** | 同上，tuple 变短 | ✅ 100%（不依赖时间戳） |
| **改已有技能的正文** | 不需要「发现」——`load()` **每次都读文件** | ✅ 永远最新 |
| **改已有技能的元数据**（description） | `SKILL.md` 的 `(mtime_ns, size)` | 🟡 有盲区 |

实测（同一个 `SkillSource` 实例，不重启、不 refresh）：

```text
① 未知名: 未知或未授权的技能 'gamma'。可加载：alpha、beta
② 运行中新增 gamma: GAMMA-V1        ← 立刻可见
③ 运行中改 alpha 正文: ALPHA-V2       ← 立刻生效
```

**性能账**（103 个技能）：

| 操作 | 耗时 |
| --- | --- |
| 缓存命中（只算指纹） | **0.60ms** |
| 全量重扫（读文件 + 解析 frontmatter） | **17.4ms** |

`Procedural.load()` 每个 turn 调一次，所以这个差值是 29 倍。不做缓存的话，每轮对话白烧 17ms。

**盲区**：改元数据 + 字节数恰好不变 + mtime 被保留（`rsync -a` / `cp -p` / 某些同步工具）。

```python
source.refresh()      # 丢弃指纹缓存，强制下次全量重扫
```

`refresh()` 只在这三类场景需要：**NFS/SMB 网络盘**、**Docker/K8s 挂载**、**部署脚本保留 mtime**。

### 代码 5：两条路径并存

| 路径 | 谁决定用哪个技能 | 工具调用 |
| --- | --- | --- |
| `Agent(skills=...)` 默认 | **模型**（看 description 自己选） | 1 次 |
| `ProceduralContext(selected_skills=(...))` | **调用方**（正文预注入） | 0 次 |

```python
await agent.run(
    "/review 这个文件",            # 命令式触发，别让模型再判断
    settings=settings,
    procedural_context=ProceduralContext(selected_skills=("code-review",)),
)
```

预加载后 system prompt 里会出现：

```text
## Selected skill methods: code-review
Source: .../skills/code-review/SKILL.md
Version: 91a5b4181ebe5da
```

**注意 `Version`**：模型引用时能说「据 code-review v91a5b41」，排查时能确认用的是哪一版。

---

## ✋ 练习

### 练习 1：加一个自己的技能（3 分钟）

```bash
mkdir -p tutorial/skills/my-style
cat > tutorial/skills/my-style/SKILL.md <<'EOF'
---
name: my-style
description: 我的编码风格约定
---
- 变量名用英文，注释用中文。
- 函数不超过 30 行。
EOF
```

跑一遍，看 `discover()` 是否列出了它。**不用改代码**。

### 练习 2：加第三层资源（5 分钟）

```bash
mkdir -p tutorial/skills/code-review/scripts
cat > tutorial/skills/code-review/scripts/grep_todo.sh <<'EOF'
grep -rn "TODO\|FIXME" --include=*.py .
EOF
```

然后问模型：「用 read_skill_file 读一下 code-review 的 scripts/grep_todo.sh」。

**观察**：模型能拿到脚本**源码**，但不执行——执行要走 `bash`，那里有护栏审批。

### 练习 3：验证 enum 挡住编造（2 分钟）

```python
tool = agent.registry()._tools["load_skill"]
print(tool.spec.parameters["properties"]["skill_name"]["enum"])
```

然后让模型加载一个不存在的技能。

**观察**：模型不会调（enum 里没有）——它要么改用现有技能，要么直接回答。

### 练习 4：验证热更新（3 分钟）

在跑之前，先手动改 `code-review/SKILL.md` 的正文（加一行），再跑。

**观察**：新内容立刻生效。**不用重启，不用 refresh。**

---

## ⚠️ 常见坑

### 坑 1：`unknown skill: xxx`

| 原因 | 修法 |
| --- | --- |
| 目录多了一层（`skills/vendor/x/SKILL.md`） | 当前**只扫一层**（`skills/*/SKILL.md`） |
| `name` 与目录名不一致 | 改成一致（会明确报错） |
| 缺 `description` | 必填 |

### 坑 2：`invalid skill frontmatter`

**原因**：用了不支持的 YAML 语法（列表 / 嵌套 / 锚点）。

```markdown
# ❌
tags:
  - a
  - b

# ✅
tags: a, b
```

**为什么只支持子集**：YAML 的 `!!python/object` 是历史 RCE 通道，而技能文件可能来自用户上传。

### 坑 3：模型不调 `load_skill`

| 原因 | 修法 |
| --- | --- |
| `instructions` 没提「用 load_skill」 | 加一句 |
| `description` 太含糊 | 写清「做什么 + 什么时候用」 |
| 模型觉得不需要 | 用 `selected_skills` 强制 |

### 坑 4：`read_skill_file` 报「无法读取」

| 原因 | 修法 |
| --- | --- |
| 路径越界（`../../etc/passwd`） | 被 `checked_path` 拦住，这是**正确行为** |
| 技能只注册了单个 `SKILL.md` | 没有包目录，第三层不可用 |

### 坑 5：同一次 run 里新增的技能看不到

**原因**：`enum` 是**本次 run 的**技能快照（防模型编造名字）。

**解决**：下次 run 就能看到（`Agent.registry()` 每次重建）。若确实要在同一 run 内动态，
用 `make_skill_tool(source, with_enum=False)`——代价是模型可能编造名字（靠返回的
「可加载：...」兜底）。

---

## 📌 小结

1. **渐进式披露 = 三层**：目录（常驻）→ 正文（按需）→ 资源（按需）
2. **1 个工具不是 N 个**：`load_skill` + `enum`，把「选技能」变成结构化填空
3. **`Agent(skills=目录)` 一行搞定**：两个工具 + 目录注入全部自动
4. **热更新靠指纹缓存**：新增/删除目录不依赖时间戳（100% 可靠），改正文每次重读
5. **技能不等于权限**：正文/资源都只是文本，执行要过 `bash` + 护栏审批

---

## 下一课

第 8 课：**护栏**——敢给用户用的前提。
