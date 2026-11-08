# 第 7 课：技能

> 📁 代码：`tutorial/07-skills.py`
> ⏱ 15 分钟

## 🎯 目标

把「怎么做事」写成**文件**（`SKILL.md`），让模型按需加载——而不是把方法都塞进 prompt。

---

## 📝 代码

先建两个技能文件：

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

然后：

```python
from sec.cognition import SkillSource
from sec.tools.builtins import make_skill_tool

source = SkillSource(directories=[Path("./tutorial/skills")])

agent = Agent(
    name="reviewer",
    instructions="你是代码审查员。需要具体方法时先调 load_skill。",
    tools=(make_skill_tool(source),),     # ← 自动生成 load_skill 工具
    read_only=True,
)

result = agent.run_sync("我要审查 Python 代码，先用 load_skill 加载 code-review。", settings=...)
```

实测：

```
① 发现的技能：
  - code-review: 审查代码：安全 → 正确性 → 风格
  - sql-tuning: 优化慢查询：看执行计划 → 加索引

② 回答：
已加载 code-review 技能。审查 Python 代码建议按以下顺序看：
1. 先看安全：注入、密钥/敏感信息泄露、越权
2. 再看正确性：边界条件、异常处理、并发/竞态
3. 最后风格：命名、注释、重复代码

③ 模型调了什么：
  load_skill({'skill_name': 'code-review'})
```

---

## 🔍 逐行讲

### 代码 1：`SKILL.md` 的格式（严格子集）

```markdown
---
name: code-review                 # 必填，= 目录名
description: 审查代码：安全 → 正确性 → 风格    # 必填，模型靠它决定用不用
when_to_use: 提交前审查改动时      # 可选，更强的路由提示
---
正文（这里写具体方法）
```

**支持的**：`key: value`、块标量（`|` 保留换行 / `>` 折叠）。

**不支持的**（会报错）：嵌套映射、列表、锚点、标签。**这是故意的**——
YAML 的 `!!python/object` 是历史 RCE 通道，而技能文件可能来自用户上传。

### 代码 2：两级加载（这是技能的核心设计）

| 层 | 内容 | token | 何时进上下文 |
| --- | --- | --- | --- |
| **发现** | name + description + when_to_use（**全部**技能） | 小（~25/技能） | 每 turn |
| **正文** | `SKILL.md` 全文（**只有被调用的**） | 大（~500–2000） | 工具调用时 |

实测（5 个技能）：

```
只给元数据： 798 字符
全部预加载：3133 字符
→ 每轮差 2335 字符；10 轮对话差 23350 字符
```

**元数据只占 25%，但覆盖 100% 的技能。**

### 代码 3：两条加载路径

| 路径 | 谁决定 | 何时 |
| --- | --- | --- |
| `make_skill_tool(source)` → 模型调 `load_skill` | **模型** | 对话中 |
| `ProceduralContext(selected_skills=(...))` | **调用方** | 每 turn 预注入 |

**可以同时用**：

```python
ProceduralContext(selected_skills=("code-review",))   # 正文预注入
tools=(make_skill_tool(source),)                       # 仍能加载其它技能
```

**什么时候用预加载**：

| 场景 | 理由 |
| --- | --- |
| 命令式触发（`/review`） | 用户明确要了，别让模型再判断 |
| 短技能必用（输出格式） | 不加载就答错 |
| 权限限定 | 只授权这几个 |

### 代码 4：预加载的实测输出

```python
snapshot = await procedural.load(ProceduralContext(selected_skills=("code-review",)))
print(snapshot.render())
```

```
## Selected skill methods: code-review
Source: /Users/.../tutorial/skills/code-review/SKILL.md
Version: 91a5b4181ebe5da

1. 先看安全：注入、密钥泄露、越权。
...
```

**注意 `Source` + `Version`**：模型引用时能说「据 skills/code-review/SKILL.md」，
排查时能确认「用的是哪个版本」。

### 代码 5：技能是**文件**，不是代码

| | 技能 = 对象（如 `Tool`） | 技能 = 文件（我们） |
| --- | --- | --- |
| 谁能维护 | 只有写代码的人 | 运营 / 领域专家 |
| 生效方式 | 改代码 → 重启 | **改文件 → 下次 `load` 生效** |
| 多实例共享 | 每个进程一份 | Git 仓库 / 对象存储 |
| 审计 | git log 混在代码里 | 技能自己的 commit 历史 |

**这就是为什么需要 mtime 指纹缓存**：`Procedural.load()` 每 turn 调用一次，
每次全量扫盘是 16ms；加缓存后 1.2ms（100 个技能），且保留热更新。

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

跑一遍，看 `discover()` 是否列出了它。

**观察**：不用改代码，加文件就生效（热更新）。

### 练习 2：验证白名单（3 分钟）

```python
tool = make_skill_tool(source, allowed=("code-review",))
```
然后问：「用 load_skill 加载 sql-tuning」。

**观察**：返回 `未知或未授权的技能 'sql-tuning'。可加载：code-review`。

**这就是权限控制的机制**：名单外的技能连名字都不出现。

### 练习 3：改内容，看立即生效（2 分钟）

改 `SKILL.md` 的正文（加一行），再跑一次。

**观察**：新内容立刻生效——mtime 变了，缓存自动失效。

---

## ⚠️ 常见坑

### 坑 1：`unknown skill: xxx`

| 原因 | 修法 |
| --- | --- |
| 目录多了一层（`skills/vendor/x/SKILL.md`） | 当前**只扫一层** |
| `name` 与目录名不一致 | 改成一致 |
| 缺 `description` | 必填 |

### 坑 2：`invalid skill frontmatter`

**原因**：用了不支持的 YAML 语法（列表/嵌套）。

**解决**：

```markdown
# ❌
tags:
  - a
  - b

# ✅
tags: a, b
```

### 坑 3：模型不调 `load_skill`

| 原因 | 修法 |
| --- | --- |
| `instructions` 没提 「用 load_skill」 | 加一句 |
| 技能 `description` 太含糊 | 写清「做什么 + 什么时候用」 |
| 模型觉得不需要 | 用 `selected_skills` 强制 |

---

## 📌 小结

1. **技能 = `SKILL.md` 文件**（不是代码）→ 领域专家能维护、热更新生效
2. **两级加载**：元数据常驻（25 token/技能），正文按需（500–2000 token）
3. **两条路径并存**：模型自主（`load_skill`）+ 调用方强制（`selected_skills`）

---

## 下一课

第 8 课：**护栏**——敢给用户用的前提。
