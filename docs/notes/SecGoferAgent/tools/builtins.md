---
tags: [tools, design, builtins]
所属模块: src/sec/tools/builtins/
---

# 内置工具集设计

> 对应源码：`src/sec/tools/builtins/`（7 个内置工具，对齐 pi 的 read/bash/edit/write/grep/find/ls，去 powershell）。
> 七个基础内置工具的集合说明保留。`skill.py` 是**单独注入**的运行时适配器（`Agent(skills=)` 自动装配），不计入 `BUILTIN_TOOLS` 七件集合；详见 [[tools/builtins/skill]]。

## 职责（先看这个）

**builtins = 开箱即用的内置工具**，作为 SDK 的默认能力底座。全部遵循 [[tool]] 抽象（`@tool` 装饰器 + 类型注解生成 schema），annotations 与 [[api]]（guardrails 审批）打通：`read_only` 工具放行，`destructive` 工具挂起审批。

## 工具清单（含 annotations）

| 工具 | 参数 | read_only | destructive | idempotent | open_world | 审批 |
| --- | --- | --- | --- | --- | --- | --- |
| `read` | path, offset, limit | ✅ | ❌ | ✅ | ❌ | 放行 |
| `ls` | path, limit | ✅ | ❌ | ✅ | ❌ | 放行 |
| `grep` | pattern, path, include, ignore_case, literal, context, max_matches | ✅ | ❌ | ✅ | ❌ | 放行 |
| `find` | pattern, path, limit | ✅ | ❌ | ✅ | ❌ | 放行 |
| `bash` | command, timeout | ❌ | ✅ | ❌ | ✅ | **挂起审批** |
| `write` | path, content | ❌ | ✅ | ✅ | ❌ | **挂起审批** |
| `edit` | path, old_text, new_text | ❌ | ✅ | ❌ | ❌ | **挂起审批** |

## 核心抽象（重点代码 + 说明）

### 1. `register_all(registry)`：一次注册 7 个工具

```python
# builtins/__init__.py
def register_all(registry: ToolRegistry) -> ToolRegistry:
    """把 7 个内置工具注册进 registry（返回同一 registry 便于链式）。"""
    for t in (read, ls, grep, find, bash, write, edit):
        registry.register(t)
    return registry
```

### 2. 每个工具一个脚本 + `@tool` 装饰器

```python
# builtins/read.py
@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def read(path: str, offset: int = 1, limit: int = 2000) -> str:
    """读文件内容；offset 为起始行号（1-indexed），limit 为最大行数。"""
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    return "".join(lines[offset - 1 : offset - 1 + limit])
```

类型注解自动生成 schema（`str`→string、`int`→integer、默认值 → 非必填）；`@tool(read_only=...)` 声明 annotations，供 [[api]] 的 ToolCallApproval 决策。

### 3. Skill 工具是按运行装配的独立适配器

`make_skill_tool(source, allowed=...)` / `make_skill_resource_tool(...)` 由**技能来源**构造，不在 `BUILTIN_TOOLS` 或 `register_all()` 内自动生成。

两条自动装配路径：

| 入口 | 生成的工具 |
| --- | --- |
| `Agent(skills="./skills")` | `load_skill` + `read_skill_file`（enum 为本次 run 快照） |
| `AgentDefinition.bindings.skills` | `load_skill`（`allowed` = 绑定的技能名） |

模型只能从允许清单按需取正文；激活技能不扩张工具、文件或凭据权限。详见 [[tools/builtins/skill]]、[[runtime/assembly]]、[[cognition/procedural/skills/source]]。

## 关键决策（含方案对比）

### 决策 1：对齐 pi 的 7 个工具，去 powershell

- pi 内置 8 个：read / bash / powershell / edit / write / grep / find / ls。
- **选 7 个**：powershell 是 Windows 专用，sec 是跨平台（bash 覆盖），去掉。

### 决策 2：annotations 与审批打通（4 只读放行 + 3 危险挂起）

| 方案 | 思路 | 代价 |
| --- | --- | --- |
| A. 不区分注解 | 工具无 read_only | 审批无法自动判断，全靠 policy 硬编码工具名 |
| B. 打标 read_only/destructive | 4 只读 + 3 危险 | 工具作者需正确打标 |

**选 B**：`read/ls/grep/find` 只读（`read_only=True`）→ 默认 `ReadOnlyApprovalPolicy` 放行；`bash/write/edit` 写/执行（`read_only=False`）→ 挂起 `WAITING_INPUT`。审批不用硬编码工具名，靠注解泛化。

### 决策 3：edit 用单次替换（path + old_text + new_text），非 pi 的 edits 数组

- pi 的 edit 是 `path + edits[{oldText, newText}]`（一次多个替换）。
- sec 的 `@tool` 用类型注解生成 schema，`list[dict]` 会退化为 `array of object`（模型看不到字段）。
- **选单次替换**：`path + old_text + new_text`（str,str,str，schema 清晰）；多次编辑由模型连续调用多次完成。

### 决策 4：可选参数用「默认值」表达，不用 `int | None`

- `@tool` 的 `_schema_for` 不支持 `Union` 类型（`int | None` 会报错）。
- **选默认值**：`offset=1`（1-indexed，对齐 pi）、`limit=2000`、`timeout=120`、`include=""`（空=不过滤）等，语义在文档/description 说明。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **pi**（开源） | 内置工具集（read/write/edit/grep/find/ls/bash）、工具注解与审批 |

## 对应实现

> `src/sec/tools/builtins/` 下每个模块的公开符号（按定义顺序）。

**`src/sec/tools/builtins/bash.py`** —— 执行 shell 命令，返回合并的 stdout + stderr（可能截断）。
- `def bash`（L11） —— 执行 shell 命令，返回合并的 stdout + stderr（可能截断）。

**`src/sec/tools/builtins/edit.py`** —— 把文件中的 old_text 精确替换为 new_text（old_text 必须唯一出现）。
- `def edit`（L11） —— 把文件中的 old_text 精确替换为 new_text（old_text 必须唯一出现）。

**`src/sec/tools/builtins/find.py`** —— 按 glob 模式查找文件（如 '*.py'、'**/*.json'），返回最多 limit 条路径。
- `def find`（L12） —— 按 glob 模式查找文件（如 '*.py'、'**/*.json'），返回最多 limit 条路径。

**`src/sec/tools/builtins/grep.py`** —— 在 path 下递归搜索 pattern（正则或字面量）。
- `def grep`（L13） —— 在 path 下递归搜索 pattern（正则或字面量）。

**`src/sec/tools/builtins/ls.py`** —— 列目录条目（按名排序），返回最多 limit 条。
- `def ls`（L11） —— 列目录条目（按名排序），返回最多 limit 条。

**`src/sec/tools/builtins/read.py`** —— 读文件内容。offset 为起始行号（1-indexed），limit 为最大行数。
- `def read`（L11） —— 读文件内容。offset 为起始行号（1-indexed），limit 为最大行数。

**`src/sec/tools/builtins/skill.py`** —— 技能元数据的最小契约（`Skill` 满足）。
- `class SkillMeta`（L22） —— 技能元数据的最小契约（`Skill` 满足）。
- `class SkillBlock`（L36） —— 技能正文的最小契约（`ProceduralBlock` 满足）。
- `class SkillPackage`（L44） —— 最小附带能力：技能包根目录（第三层资源读取用）。
- `class SkillProvider`（L51） —— 技能来源的最小契约（`SkillSource` 满足）。
- `def make_skill_tool`（L63） —— 构造「按需加载技能正文」的工具，让模型自己决定用哪个技能。
- `def make_skill_resource_tool`（L129） —— 构造「读取技能包内资源」的工具（渐进式披露的第三层）。

**`src/sec/tools/builtins/write.py`** —— 写内容到文件，自动创建父目录。
- `def write`（L11） —— 写内容到文件，自动创建父目录。

## 相关

- [[tool]]（@tool 装饰器 + ToolAnnotations）
- [[registry]]（register_all 注册）
- [[api]]（ToolCallApproval 按 read_only 审批）
- [[工具总览]]（导航）
- [[tools/builtins/skill]]（运行时技能加载适配）
