---
tags: [tools, design, skills]
所属模块: src/sec/tools/builtins/skill.py
status: implemented
---

# Skill 工具适配器（skill）

> 对应源码：`src/sec/tools/builtins/skill.py`
> 上游：`Agent.registry()`（`skills=` 自动装配）、[[runtime/assembly]]（`bindings.skills`）
> 技能本身：[[cognition/procedural/skills/技能总览]]

## 职责

把**技能来源**暴露成模型可调用的工具，实现渐进式披露的第 ② ③ 层。

**不拥有**技能目录、不解析权限、不做版本发现——那是 [[cognition/procedural/skills/source]] 的事。
本模块只做「工具壳 + 白名单 + 路径校验」。

## 两个工具，不是 N 个

```python
def make_skill_tool(
    source, *, allowed=None, name="load_skill", with_enum=True
) -> Tool: ...

def make_skill_resource_tool(
    source, *, allowed=None, name="read_skill_file"
) -> Tool: ...
```

| 工具 | 层 | 返回 |
| --- | --- | --- |
| `load_skill(skill_name)` | ② 正文 | `SKILL.md` 正文（**已剥 frontmatter**） |
| `read_skill_file(skill_name, path)` | ③ 资源 | 技能包内文件文本（**只读，不执行**） |

**为什么不每个技能注册成一个工具**：

| | 每个技能一个 tool | 1 个 tool + 名字参数 |
| --- | --- | --- |
| prompt 成本 | 20 技能 ≈ 1600 token 纯元数据 | 1 个工具定义 |
| 模型选择 | 在 20 个工具里挑 | 一次结构化填空 |
| 新增技能 | 要重建工具集（还得改 schema 列表） | 名字进了 enum 就行 |

**目录层（第 ① 层）不在这里**——它是 prompt 注入，由 `ProceduralSnapshot.render()` 负责，
见 [[cognition/procedural/contract]]。

## 白名单：不给工具，而是收窄 enum

```python
make_skill_tool(source, allowed=("code-review",))
```

**效果**（同时做三件事）：

1. `enum` 里只有 `code-review`
2. `discover()` 的结果被 `&` 过滤
3. 错误提示的「可加载」清单里也不出现名单外的技能（**不回显存在性**）

```python
# 未知或未授权时返回文本，不抛异常（让模型自纠）
"未知或未授权的技能 'sql-tuning'。可加载：code-review"
```

**为什么不抛异常**：工具异常会中断这一轮；返回文本模型能自己改用别的技能。

## `enum` 的取舍（`with_enum`）

```python
@tool(name="load_skill", read_only=True)
async def load_skill(skill_name: str) -> str: ...
# schema 追加：{"skill_name": {"type": "string", "enum": ["code-review", ...]}}
```

| | `with_enum=True`（默认） | `with_enum=False` |
| --- | --- | --- |
| 模型编造名字 | ❌ schema 校验层就拒 | ✅ 能编（靠返回文本兜底） |
| 同一次 run 内新增技能 | 看不到（enum 是快照） | 立刻能加载 |
| 跨 run | 自动更新（每次 `registry()` 重建） | 自动更新 |

**为什么默认开**：`jsonschema` 校验在**工具执行之前**，模型拿不到「随便编一个也行」的信号。
代价可接受——一次 run 通常几十秒，技能变更走下一次 run。

## 白名单的双重保障

`enum` 只影响「模型看得到什么」。执行时仍会再查一次：

```python
names = {skill.name for skill in source.discover()}
if allowed is not None:
    names &= set(allowed)
if skill_name not in names:
    return f"未知或未授权的技能 {skill_name!r}。可加载：{listing}"
```

**为什么重复**：`with_enum=False`、或调用方绕过 schema 直接 `tool.run()` 时，仍需拦。

## 第三层的安全边界

```python
target = checked_path(Path(root) / path, Path(root), label="skill resource")
```

| 攻击 | 拦截 |
| --- | --- |
| `../../../etc/passwd` | `checked_path` → `PathEscapeError` |
| 符号链接指向外部 | `resolve()` 后再比较（见 [[utils/paths]]） |
| 技能没有包目录（只有单个 `SKILL.md`） | 返回「没有包目录」文本 |

**只读文本，不执行**：要跑 `scripts/check.py` 得让模型显式调 `bash`——
那里有护栏审批。**渐进式披露 ≠ 权限控制。**

## 与 Protocol 的关系（为什么不 import cognition）

`tools` 是底层包，反向依赖 `cognition` 会成环。这里只声明最小契约：

```python
@runtime_checkable
class SkillMeta(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def description(self) -> str: ...

@runtime_checkable
class SkillBlock(Protocol):
    @property
    def content(self) -> str: ...

@runtime_checkable
class SkillPackage(Protocol):
    def package_root(self, name: str) -> Path | None: ...
```

`Skill` / `ProceduralBlock` / `SkillSource` 结构化满足它们，无需继承。

**用 `@property` 而不是裸字段**：`Skill` 是 `frozen=True` 的 dataclass（字段只读），
裸字段声明的是可读写属性，pyright 会判定不兼容。

## 装配路径

| 入口 | 谁生成工具 |
| --- | --- |
| `Agent(skills="./skills")` | `Agent.registry()` 自动加两个工具 |
| `AgentDefinition.bindings.skills` | `assemble()` 生成 `load_skill`（带 `allowed`） |
| 手写 | `tools=(make_skill_tool(source),)` |

三条路最终都调本模块，行为一致。

## 未实现

| 能力 | 状态 |
| --- | --- |
| 加载预算（一个 run 最多加载几个技能 / 多少 token） | ❌ 只有 `Procedural` 的 `token_budget` 管预加载，工具加载不受限 |
| 重复加载去重（同一技能调两次） | ❌ 每次重新读文件（0.6ms，暂不优化） |
| 技能正文的增量更新（已加载的追加而非重复） | ❌ |
| 二进制资源（图片 / PDF） | ❌ `read_text` 会抛 UnicodeDecodeError |

## 对应实现

> `src/sec/tools/builtins/skill.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 22 | `class SkillMeta` | 技能元数据的最小契约（`Skill` 满足）。 |
| 36 | `class SkillBlock` | 技能正文的最小契约（`ProceduralBlock` 满足）。 |
| 44 | `class SkillPackage` | 最小附带能力：技能包根目录（第三层资源读取用）。 |
| 51 | `class SkillProvider` | 技能来源的最小契约（`SkillSource` 满足）。 |
| 63 | `def make_skill_tool` | 构造「按需加载技能正文」的工具，让模型自己决定用哪个技能。 |
| 129 | `def make_skill_resource_tool` | 构造「读取技能包内资源」的工具（渐进式披露的第三层）。 |

## 相关

- [[cognition/procedural/skills/技能总览]] —— 技能模型与三层结构
- [[cognition/procedural/skills/source]] —— `SkillSource`（发现 + 指纹缓存 + 加载）
- [[cognition/procedural/skills/package]] —— frontmatter 严格子集
- [[utils/paths]] —— `checked_path` 路径限制
- [[runtime/assembly]] —— 定义绑定 → 工具装配
- [[agent/agent]] —— `skills=` 字段
