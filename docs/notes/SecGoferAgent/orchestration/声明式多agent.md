---
tags: [orchestration, design, subagent]
所属模块: src/sec/orchestration/
status: implemented
---

# 声明式多 Agent（`ref: agent:`）

> **一句话**：SDK 的**能力层**已经支持四种 multi-agent 模式；
> 缺的是把 `as_tool`（协调者—专家）从 **Python 代码**变成 **yaml 可配**。
> **做法是复用现有的 `tools` 绑定，不新造概念。**

相关：[[orchestration/编排总览]]、[[orchestration/subagent]]、[[runtime/handoff]]、[[agent/definition]]。

## 职责

| 做 | 不做 |
| --- | --- |
| 让 `harness.yaml` 能声明「这个 agent 可以把任务委托给谁」 | **不管调度**（流水线 / 并行仍属调用方代码） |
| 装配期把子 `Agent` 包成 `Tool`（复用 `as_tool`） | 不新造执行机制（`as_tool` 已完备） |
| 校验引用（目标存在、只读声明可信、深度可控） | 不做 DAG / 条件分支（那是 LangGraph） |

## 现状盘点：能力已全，缺声明

| 模式 | 原语 | 代码里能写 | **yaml 能写** |
| --- | --- | --- | --- |
| ① 协调者—专家 | `as_tool` | ✅ | ❌ **缺口** |
| ② 交接 | `handoffs` | ✅ | ✅（`code-reviewer → fixer` 已跑通） |
| ③ 流水线 | 调用方代码 | ✅ | —（不需要） |
| ④ 并行 | `asyncio.gather` | ✅ | —（不需要） |

而 `as_tool` 只能这样写代码：

```python
supervisor = Agent(
    name="supervisor",
    tools=(
        as_tool(researcher, settings=settings, read_only=True),
        as_tool(analyst, settings=settings, read_only=True),
    ),
)
```

**→ 这个需求的真实形态**：**让 `as_tool` 能从一个 yaml 引用里装配出来**。

## 核心抽象：零新概念，两个字段

**复用 `AgentBindings.tools`。** 一个指向 agent 的工具绑定，和 `builtin:read` 是同一件事：

```yaml
tools:
  - ref: agent:researcher        # namespace = "agent"
    alias: research
    description: 查资料、读文档、找证据。不知道答案时先叫它。   # ← 可选覆盖
```

**只需要两处小改动**：

### ① `ToolBinding` 加可选 `description`

```python
@dataclass(frozen=True)
class ToolBinding:
    binding_id: str
    ref: ResourceRef
    alias: str
    description: str | None = None   # ← 新增：None = 用资源自带的
```

**为什么需要**：`as_tool` 的 `description` 决定「模型什么时候调它」，而它是**调用方的决策**，不一定是被调方的属性。

| B 的 `Agent.description` | A 真正需要的工具描述 |
| --- | --- |
| 「代码审查员（SAST）」 | 「**别**叫它，除非用户要看安全报告」 |

`HandoffBinding` 早就有 `description`（`harness/diff.py` 里 `(x.alias, x.ref.resource_id, x.description)`）—— 这里只是把 `tools` 补齐到同一水平。

### ② `AgentDefinition` 加 `as_subagent`

被调用方要声明「我怎么被用」：

```python
@dataclass(frozen=True)
class SubagentProfile:
    """别的 agent 通过 `ref: agent:<id>` 引用我时生效的契约。"""

    read_only: bool = False        # 保证不改文件 → 调用方才敢并行
    max_turns: int | None = None   # 我的步数上限（子 run 独立于父）
```

`AgentDefinition.as_subagent: SubagentProfile | None = None` —— **`None`（默认）= 不允许被 `ref: agent:` 引用**。

## yaml 形态

```yaml
# data/harness/reviewer/harness.yaml  —— 被委托方：声明接口契约
schema_version: 1
id: reviewer
name: reviewer
description: 按审查意见改代码，最小化改动
instructions: instructions.md

# 允许别的 agent 把我的任务当工具调；且我保证不写文件
as_subagent:
  read_only: true
  max_turns: 8

tools:
  - ref: builtin:read
    alias: read
  - ref: builtin:grep
    alias: grep
  # **注意**：声明 read_only 就不能绑 edit/write/bash（装配期会校验）
```

```yaml
# data/harness/supervisor/harness.yaml  —— 调用方：声明我要用谁
schema_version: 1
id: supervisor
name: supervisor
description: 分派任务给专家，最后汇总
instructions: instructions.md

tools:
  - ref: builtin:read
    alias: read
  # 同一条语法：把 agent 当工具
  - ref: agent:researcher
    alias: research
    description: 查资料、读文档、找证据。不知道答案时先叫它。
  - ref: agent:analyst
    alias: analyze
  # 并行：researcher 和 analyst 都声明了 read_only → dispatch 用 asyncio.gather

handoffs:
  - target: writer
    alias: write_report
    description: 材料齐了、要正式成文时转给它
```

**`ref: agent:<X>` 的 `<X>` 是 `harness.yaml` 的 `name` 字段**，不是目录名、也不是 `id`：

```text
data/harness/researcher/harness.yaml
    name: researcher        ← `ref: agent:researcher` 用它
    id: res                 ← 不参与引用解析
```

和 `handoffs.target` 同一规则（`_scan_index` 读的就是 `name`）。
**这个坑实测踩过**：目录 `res/` + `name: researcher` + `ref: agent:res` → 找不到目标。

**但 `GET /agents` 返回的是 `id`** —— 所以前端传 `id` 时必须也能命中。
`AgentRegistry._key_for()` 因此**同时接受 `id` 和 `name`**：

```python
def _key_for(self, wanted: str) -> str | None:
    if wanted in self._agents:          # 按 name（内部键）
        return wanted
    for key, loaded in self._agents.items():
        if loaded.definition.id == wanted:   # 再按 id
            return key
    return None
```

**这个 bug 在 `id == name` 的 agent 上从未暴露**（`code-reviewer` / `fixer` 都是），
一旦 `id` 和 `name` 不同（`id: zz-sup` / `name: zz-supervisor`），前端选中的 agent
会**静默回退到通用 agent**（工具全空，用户以为「配了没生效」）。

**`tools` 和 `handoffs` 可以并存**：委托（调完回来）和交接（不回来）是两种控制权，见下表。

### `ref: agent:X` vs `handoffs` —— 同一个引用的两种控制权

| | `ref: agent:X`（`as_tool`） | `handoffs` |
| --- | --- | --- |
| 模型看到的 | **一个工具**（调完回来） | **一个转交动作**（不回来） |
| 执行 | 嵌套 `run`（父 turn 继续） | 中断当前 turn、换 agent 重入 |
| 会话历史 | **独立**（子看不到父） | **共享**（同一个 session） |
| 最终回答归属 | **父的**（父汇总） | **子的** |
| 实现 | `orchestration/subagent.py`（`as_tool`） | `runtime/handoff*.py` |

## 关键决策

### 决策 1：复用 `tools` 还是新建 `subagents` 段

**第一版设计是错的**，记录在此以免重犯：

| | **A（采用）**：`tools` + `ref: agent:` | B：独立 `AgentBindings.subagents` |
| --- | --- | --- |
| 新增概念 | **0**（复用 `tools` + 1 个可选字段） | 1 个新 binding 类型 |
| alias 唯一性 | **自动纳入**（`tool_names = tools + handoffs`） | 要改校验 |
| diff / 前端表单 | 复用 | 各加一套分支 |
| 心智模型 | 「agent 也是资源，和 `builtin:read` 同级」 | 「工具」和「子 agent」两套 |
| 概念准确性 | ✅ `as_tool` 的本质就是「把 B 变成 Tool」 | ❌ 另立门户 |

**选 A。** 关键论据在 `AgentBindings.__post_init__` 里已经写好了：

```python
tool_names = [b.alias for b in self.tools] + [b.alias for b in self.handoffs]
if len(set(tool_names)) != len(tool_names):
    raise ValueError("tool and handoff aliases share one namespace and must be unique")
```

`ref: agent:B` 天然落进 `tools` → **唯一性、diff、表单、前端类型全部零改动**。

**`handoffs` 之所以独立**，是因为它**不是工具**（模型看到的是转交动作，不是可反复调的函数）。`as_tool` 不是这个情况。

### 决策 2：`read_only` / `max_turns` 放调用方还是被调方

| | **被调方（`as_subagent`，采用）** | 调用方（`ToolBinding` 上） |
| --- | --- | --- |
| 语义 | 「**我怎么被用**」= 接口契约 | 「**我要怎么用它**」= 使用决策 |
| 复用 | A、D、E 都引用 B 时**只写一次** | 每个调用方各写一遍，容易不一致 |
| 校验 | B 自己保证（有 `write` 工具就不许声明 `read_only`） | 调用方无从校验 |

**选被调方。** 但 **`read_only: true` 必须是「声明 + 强制校验」，不能靠信任**：

> 装配期检查 B 的 `registry()` 里有没有写类工具（`edit` / `write` / `bash`）。
> 有 → `ValueError`（否则 B 声明只读却有写权限，父 loop 会并行执行两个都在写文件的子 run）。

**`max_turns` 也是被调方的属性**：B 的复杂度决定它需要几步，跟谁调它无关。

### 两个步数旋钮，互不影响

| 场景 | 用哪个 | 没写时 |
| --- | --- | --- |
| **当主 agent**（用户在 Web 上直接选它） | `runtime.yaml` 的 `max_steps` | `Settings.max_steps`（默认 40） |
| **被别的 agent 委派** | `as_subagent.max_turns` | `Settings.max_steps`（默认 40） |

```yaml
# analyst/runtime.yaml —— 当主 agent 时
max_steps: 25
read_only: true

# analyst/harness.yaml —— 被委派时
as_subagent:
  read_only: true
  max_turns: 12        # 子 run 的 max_steps
```

**为什么要分开**：同一个 agent 两种用法的合理预算差很多 ——
`analyst` 当主 agent 要查 5~8 个文件（25 步），当子 agent 只是父的一步（12 步就够，
超时更糟：父在等）。**继承默认值 40 对子 agent 几乎总是太大**（实测跑满 3 分钟）。

实现：`as_tool` 里 `replace(settings, max_steps=max_turns)` —— `max_turns=None` 时
原样传 `settings`，即继承全局默认。

**`as_subagent.read_only: true` 要求 `runtime.yaml` 里也有 `read_only: true`**——
两个开关管的东西不同，但不能自相矛盾：

| 字段 | 管什么 |
| --- | --- |
| `runtime.yaml` 的 `read_only` | **加载哪批内置工具**（`edit`/`write`/`bash` 装不装） |
| `as_subagent.read_only` | **「我保证只读」的声明**（父 loop 据此决定是否并行） |

只有声明没有实际约束 → 父 loop 会对两个都在写文件的子 run `asyncio.gather`。
所以在**加载期**就拦（用户看得懂哪份 yaml 错了），不拖到装配期。

**另一个坑**：`runtime.yaml` 如果没在 `harness.yaml` 里通过 `runtime: runtime.yaml` 引用，
会被**静默忽略**（`_read_runtime(None)` → 全默认值）。错误信息里已经点出这句。

### 决策 3：装配点与递归

`as_tool(agent, settings=...)` 需要运行期配置，而 `LoadedAgent` 是**纯数据**（无 IO）。三个候选：

| | 位置 | 问题 |
| --- | --- | --- |
| A | `harness.loader` 里直接建 `as_tool` | loader 变成有依赖的（要 `Settings` / provider），破坏「纯数据」 |
| B | `LoadedAgent.build_tools()` | 同上，且 `LoadedAgent` 会被序列化给前端 |
| **C（采用）** | **`agent_factory`（server 侧）装配时展开** | 需要递归找子 agent |

**选 C**：binding 只描述「要什么」，`as_tool` 由**持有 `Settings` 的那一层**创建。SDK 提供纯函数：

```python
# src/sec/orchestration/subagent.py
def expand_agent_refs(
    bindings: tuple[ToolBinding, ...],
    resolve: Callable[[str], LoadedAgent | None],
    *,
    settings: Settings,
    build: Callable[[LoadedAgent], Agent],   # 递归构建（装配它的 tools/skills）
    cognition: Cognition | None = None,
) -> tuple[Tool, ...]:
    """把 `ref: agent:<id>` 的绑定展开成 `as_tool` 的 Tool 列表。"""
```

**递归规则**：A 引用 B → 装配 B 的全部工具/技能/MCP → B 再引用 C 时继续。三个护栏：

| 护栏 | 做法 |
| --- | --- |
| **自我引用** | 装配期 `ValueError`（`ref: agent:A` 出现在 A 自己里） |
| **间接环** | **运行期深度兜底**（`as_tool` 嵌套的 `max_turns` 之和不设静态检测，因为 A 问 B、B 反问 A 澄清是合法场景） |
| **重复构建** | 一次装配内用 `dict[str, Agent]` 缓存，同一个 B 只建一次 |

**深度上限**用 `settings.max_steps` 之外的单值：`SUBAGENT_MAX_DEPTH = 4`（超出报错，不让一个层级失控的 harness 把 server 压死）。

## 实现步骤

| 阶段 | 内容 | 文件 |
| --- | --- | --- |
| **P0** | `ToolBinding.description` + `SubagentProfile` + `AgentDefinition.as_subagent` + yaml 解析 | `agent/bindings.py`、`agent/definition.py`、`harness/loader.py`、`harness/diff.py` |
| **P1** | `expand_agent_refs()` + `read_only` 校验 + 深度/自引用 | `orchestration/subagent.py` |
| **P2** | `agent_factory` 递归装配 + 缓存 | `apps/server/src/sec_server/agent_factory.py` |
| **P3** ✅ | 前端：智能体 tab 显示「委派 →」/「被委派」/「可被委派」徽标 | `apps/web/src/pages/tools.tsx` |
| **P4** ✅ | 委托 span（`agent:<name>` + `subagent`/`task`/`sub_session`/`steps`） | `orchestration/subagent.py`、`api/agents.py` |

**P3/P4 实现说明**

**P3** —— 三处可见性（都在「智能体」tab 的卡片里）：

```
┌─ zz-researcher  [可被委派 · 只读 · ≤6 步] ─┐
│ 被委派  zz-supervisor                      │
└────────────────────────────────────────────┘
┌─ zz-supervisor ────────────────────────────┐
│ 委派  research → zz-researcher  [并行]      │
│       只有不知道答案时才叫它查资料            │
└────────────────────────────────────────────┘
```

**「委派」和「交接」在 UI 上必须分开**——两者都是引用别的 agent，但控制权归属不同：

| 显示 | 来源 | 含义 |
| --- | --- | --- |
| **委派** `research → zz-researcher` | `tools` 里的 `ref: agent:` | 调完回来，**父**汇总 |
| **交接** `fixer → fixer` | `handoffs` | 控制权转给子，**不回来** |

混在一起会让用户以为交接也能收尾子结果。

后端 `ResourceOut` 加了 `kind`（`agent` vs `tool`）、`description`、`read_only`、`max_turns`；
`AgentSummaryOut` 加了 `as_subagent`。顺手修了 `target` 一直是空串的 bug
（之前 `getattr(b, "target", "")`，而 binding 上是 `ref`）。

**P4** —— 子 run 是**独立 trace 树**（`tracing` 在每个 `agent_start` 换新 `trace_id`），
父树里看不到它的 llm/tool。所以 `as_tool` 的 `delegate` 里补一个 span 记下**委托这一步**：

```python
async with span(f"agent:{agent.name}", kind="tool", subagent=agent.name, task=task[:200]) as sp:
    result = await agent.run(...)
    sp.attrs["sub_session"] = result.session_id or ""
    sp.attrs["steps"] = len(result.messages)
```

`sub_session` 让前端能指到子 run 的 trace（跨树跳转，见「未实现」）。

**`AgentRegistry` 的一个配套修正**：`load_all` 对**空目录**抛
`HarnessError: no agent directories` —— 对注册表来说「空目录」和「目录不存在」
是一回事，都该**回退到内置示例**。否则用户删光自己的 agent 后，前端「智能体」
页变成一个红色错误（实测踩过）。已加 `_has_agent_dirs()` 前置判断。

**P0/P1 是 SDK，P2 之后是 apps。** 按项目约定（`AGENTS.md`），P0 之前先把本文档改 `status: accepted`。

## 参考分析

| 框架 | 做法 | 我们取什么 |
| --- | --- | --- |
| **OpenAI Agents SDK** | `agent.as_tool()` 和 `handoffs=[...]` **两种并存** | ✅ 结构相同；但我们用「一条 `ref:` 语法」表达 `as_tool`，不引入第二种声明 |
| **LangGraph** | 显式状态图（节点 + 边 + 条件路由） | ❌ 不做（[[orchestration/编排总览]] 已定） |
| **CrewAI** | `Crew(agents=[...], tasks=[...], process=hierarchical)` | ⚠️ 只取 `hierarchical` 的思路（= `ref: agent:`），不做 `tasks` 编排 |
| **AutoGen** | `GroupChat` / 会话式轮询 | ❌ 不适合（边界是「agent 转 agent」不是「群聊」） |
| **MCP** | 工具是 `namespace:name` 的 URI，客户端不关心来源 | ✅ `ResourceRef` 的 `namespace` 已经是这个设计，`agent:` 是新增一个 namespace |

**判据**：需要「**被调者的能力进调用者的 prompt**」吗？需要 → SDK（`ref: agent:` / `handoffs`）；不需要 → 调用方代码（流水线 / 并行）。

## 未实现

- **可视化 DAG**：明确不做，见 [[orchestration/编排总览]]
- **Router（按意图动态选子 agent）**：用 `ref: agent:` + 一个分类 prompt 在应用层实现，SDK 不内置
- **子 agent 的独立记忆/知识视图**：`as_tool(cognition=...)` 现在只能全共享或全不共享
- **子 run 的成本分摊**：`UsageLedger` 记了总账，但没按「父/子」拆
- **`as_subagent` 的细粒度权限**（比如「只允许调我但禁用我的 bash 工具」）：现在只有 `read_only` 一个开关

## 对应实现

| 概念 | 代码 |
| --- | --- |
| `as_tool`（协调者—专家） | `src/sec/orchestration/subagent.py` |
| `ToolBinding` / `HandoffBinding` / alias 唯一性 | `src/sec/agent/bindings.py` |
| `AgentDefinition` / `SubagentProfile` | `src/sec/agent/definition.py` |
| 交接执行（中断 + 重入） | `src/sec/runtime/handoff.py`、`src/sec/runtime/runner.py` |
| yaml 加载 / 解析 `ref: agent:` | `src/sec/harness/loader.py` |
| 定义 diff（`bindings.handoffs` 已在比对里） | `src/sec/harness/diff.py` |
| 四种模式的可运行案例 | `docs/tutorials/tutorial/demos/11_multi_agent_patterns.py` |
