---
tags: [architecture, moc, glossary]
---

# Sec-Gofer-Agent 架构

> 一个通用 Agent SDK，把「LLM + 工具 + 状态 + 编排」做成可复用基础设施。
> 本文是项目总架构（顶层 MOC）：分层架构 + 模块导航 + 核心机制 + 术语。内部双链只链接各模块 MOC。

## 一、分层架构

```mermaid
flowchart TB
    subgraph App["应用层"]
        UI["Web / CLI / 服务端"]
    end
    subgraph Orch["编排层"]
        WF["工作流"]
        MA["多 Agent / Subagent"]
        HITL["Human-in-the-loop"]
    end
    subgraph Core["核心层"]
        Loop["Agent Loop 主循环"]
        LLM["LLM 抽象层"]
        Ctx["上下文管理"]
    end
    subgraph Cap["能力层"]
        Tools["工具"]
        Skills["技能"]
    end
    subgraph Mem["记忆层 & 状态"]
        SM["短期记忆"]
        LM["长期记忆"]
        State["状态机"]
    end
    subgraph Infra["基础设施"]
        Obs["可观测性"]
        Sec["安全护栏"]
        Conf["配置"]
    end
    App --> Orch --> Core --> Cap
    Core --> Mem
    Infra -.贯穿.-> Orch
    Infra -.贯穿.-> Core
```

## 二、模块导航（一级子文件夹 → MOC）

| 模块 | 目录 | MOC | 职责 |
| --- | --- | --- | --- |
| 运行时 | `agent/` | [[运行总览]] | Agent 基类、主循环、事件、上下文、编排 |
| 模型层 | `llm/` | [[模型总览]] | chat 模型协议 + 厂商实现 + 向量化 |
| 消息 | `messages/` | [[消息总览]] | 内容块、消息角色、用量 |
| 会话 | `session/` | [[会话总览]] | 会话树 + 状态机 |
| 存储 | `storage/` | [[存储总览]] | 关系型 + 向量两种存储 |
| 检索 | `retrieval/` | [[检索总览]] | 重排 / 关键词 / 混合检索 |
| 工具 | `tools/` | [[工具总览]] | 工具定义、注册、MCP |
| 记忆 | `cognition/` | [[记忆总览]] | 长期记忆（L2-L4）+ 知识库 + 门控 |
| 护栏 | `guardrails/` | [[护栏总览]] | 输入输出过滤 + 审批 |
| 观测 | `observability/` | [[观测总览]] | 日志、指标、追踪、计量 |
| 编排 | `orchestration/` | [[编排总览]] | 子代理、交接、工作流 |
| 评估 | `evaluation/` | [[评估总览]] | 数据集、执行、评分、报告（骨架） |
| 配置 | `config/` | [[settings]] | 集中配置 |
| 异常 | `exceptions/` | [[errors]] | 统一异常 |
| 工具函数 | `utils/` | [[通用函数总览]] | 通用函数 |

### 2.1 完整目录树（含实现状态）

> ✅ 已实现 · 🔨 P4 进行中 · ⏸ 后置/占位

```text
src/sec/
├── __init__.py              顶层 API（Agent / run / Tool / Message …）
│
├── agent/                   Agent 及其运行时
│   ├── agent.py             🔨 Agent 配置对象 + run() 门面
│   ├── runner.py            ✅ run / approve / deny / RunResult（生命周期）
│   ├── loop.py              ✅ run_loop（模型—工具闭环）
│   ├── context.py           ✅ ContextManager / Summarizer / TokenEstimator
│   ├── hooks.py             ✅ Event / EventBus / HookContext（横切事件）
│   ├── plan.py              ✅ Plan / PlanStep（纯数据，无策略）
│   └── progress.py          ✅ AgentProgress / ProgressSink / attach_progress
│
├── orchestration/           多 Agent 编排
│   ├── subagent.py          🔨 as_tool（agent as tool，控制权不转移）
│   ├── handoff.py           🔨 控制权转移（transfer_to_<name>）
│   └── workflow.py          ⏸ 显式流程（DAG / 状态图）
│
├── cognition/               记忆（L2–L4 + 知识）
│   ├── api.py               ✅ Memory 门面
│   ├── semantic.py          ✅ L3 语义记忆
│   ├── episodic.py          ✅ L2 情景记忆
│   ├── procedural.py        ✅ L4 程序记忆
│   ├── knowledge.py         ✅ 静态知识库
│   ├── gate.py              ✅ 读/写方向门控
│   ├── conflict.py          ✅ 冲突检测
│   ├── consolidation.py     ✅ 整合（抽取 → 写入）
│   ├── evidence.py          ✅ 证据引用
│   └── store.py             ✅ 向量支援的 store 基类
│
├── guardrails/              护栏
│   ├── api.py               ✅ Guardrails 门面
│   ├── validator.py         ✅ Validator 基类 + OnFailAction
│   ├── guard.py             ✅ Guard 执行器
│   ├── policy.py            ✅ policy 组合
│   └── builtins/            ✅ 内置 validator 集合（34 个文件，清单见 [[builtins]]）
│
├── llm/                     模型
│   ├── base.py              ✅ ModelProvider 协议 + StreamEvent
│   ├── openai_provider.py   ✅ OpenAI 兼容
│   ├── anthropic_provider.py ✅ Anthropic
│   ├── embedding.py         ✅ Embedder
│   ├── calls.py             ✅ CallKind + ModelCallRecord
│   ├── retry.py             ✅ 显式重试
│   └── router.py            ⏸ main/small 路由
│
├── messages/                消息与内容
│   ├── message.py           ✅ Message / AssistantMessage / ToolResultMessage
│   ├── content.py           ✅ Content 块
│   └── usage.py             ✅ Usage + SessionTotals
│
├── observability/           可观测（事件消费者）
│   ├── attach.py            ✅ attach(bus) — metrics + tracing 一行装配
│   ├── metrics.py           ✅ counter / histogram
│   ├── tracing.py           ✅ span 树
│   ├── metering.py          ✅ 调用账本
│   └── export.py            ⏸ OTel / Langfuse 导出（P2-9）
│
├── retrieval/               检索
│   ├── api.py               ✅ Retriever（唯一入口 + preset）
│   ├── types.py             ✅ 协议与类型
│   ├── branch.py            ✅ Vector / BM25 / Time 三路
│   ├── fusion.py            ✅ RRF / 加权
│   └── reranker.py          ✅ 重排
│
├── session/                 会话领域模型
│   ├── session.py           ✅ Session（树 + 实时建树）
│   └── state.py             ✅ 状态机 + PendingApproval
│
├── storage/                 持久化后端
│   ├── engine.py            ✅ 异步 DB 引擎
│   ├── models.py            ✅ ORM
│   ├── session_store.py     ✅ 会话存储（树）
│   ├── vector_store.py      ✅ 向量
│   ├── keyword_store.py     ✅ BM25（FTS5 / tsvector）
│   ├── repo_store.py        ✅ Git 仓库（procedural 资源）
│   └── stopwords.txt        ✅ 分词停用词
│
├── tools/                   工具
│   ├── tool.py              ✅ Tool / ToolSpec / ToolContext / ToolAnnotations
│   ├── executor.py          ✅ 执行器（Local 同进程 / Isolated 子进程可硬停）
│   ├── registry.py          ✅ ToolRegistry
│   ├── builtins/            ✅ 7 个内置工具（清单见 [[builtins]]）
│   └── mcp/                 ⏸ MCP 工具来源
│       ├── client.py        ⏸ stdio / SSE / HTTP 连接
│       └── bridge.py        ⏸ MCP tool → sec.tools.Tool
│
├── evaluation/              评估（生态能力）
│   ├── dataset.py           ✅ Case / Dataset（骨架）
│   ├── runner.py            ⏸ 批量运行
│   ├── scorer.py            ⏸ 规则 / LLM-as-judge
│   └── report.py            ⏸ 报告
│
├── config/                  ✅ 配置
│   └── settings.py          ✅ Settings（from_env / 默认值）
│
├── exceptions/              ✅ 异常层次
│   └── errors.py            ✅ SecError 及子类（可重试/版本冲突/协议）
│
├── utils/                   ✅ 通用函数
│   ├── id.py                ✅ UUIDv7 / trace(v4) / span(v4[:16])
│   ├── logging.py           ✅ 结构化日志 + 脱敏（零依赖基础设施）
│   ├── redact.py            ✅ 脱敏（密钥 + PII，logging 与 guardrails 共用）
│   └── text.py              ✅ split_text（段落 + 句尾 + 聚合 + 硬切）
│
└── py.typed
```

### 2.2 分层关系

```text
用户 API（sec/__init__.py）
   │
   ├─ agent/           ← 单 Agent 运行时
   ├─ orchestration/   ← 多 Agent（复用 agent/runner）
   │
   ├─ cognition/       ← 记忆（被 loop 调用）
   ├─ guardrails/      ← 护栏（用户侧事件订阅）
   ├─ retrieval/       ← 检索（被 cognition / loop 调用）
   │
   ├─ tools/           ← 工具（被 loop 调用）
   ├─ llm/             ← 模型（被 loop 调用）
   ├─ messages/        ← 消息类型（全层共用）
   │
   ├─ session/         ← 会话领域模型
   ├─ storage/         ← 持久化（被 session/cognition 使用）
   │
   ├─ observability/   ← 观测（事件消费者，不侵入运行）
   ├─ evaluation/      ← 评估（离线，复用 runtime）
   │
   └─ config/ exceptions/ utils/   ← 基础
```

### 2.3 文档命名约定

源码与文档**一一对应**（`src/sec/x/y.py` ↔ `docs/notes/SecGoferAgent/x/y.md`）。

| 类型 | 命名规则 | 例子 |
| --- | --- | --- |
| **包 MOC** | `<包名>总览.md`，放在包目录内 | `tools/mcp/mcp总览.md`、`cognition/记忆总览.md` |
| **单文件组件** | 与 `.py` 同名，放在同级目录 | `storage/vector_store.md` ↔ `storage/vector_store.py` |
| **包门面** | `api.md`（对应 `api.py`） | `guardrails/api.md`、`retrieval/api.md` |
| **集合汇总** | `<集合名>.md`（对应同名目录） | `tools/builtins.md`（32 个 validator/7 个工具，不逐一建文档） |
| **单文件小包** | 不需要 MOC，直接单文件文档 | `config/settings.md`、`exceptions/errors.md` |

规则：
- 包 MOC 必须在**包目录内**，不要出现「`tools/mcp.md` + `tools/mcp/` 目录」这种同名并列。
- `api.md` 专指门面；没有 `api.py` 的包不新建 `api.md`。
- `builtins/` 这类「只有汇总价值」的集合用单文件汇总，不逐一建文档。

### 2.4 与早期设计的差异（已决策）

| 差异 | 决策 | 理由 |
| --- | --- | --- |
| 删除 `agent/planner.py` | 只保留 [[plan]] 数据结构 | 规划策略属应用层（见 [[编排总览]]） |
| `tools` 用 `Tool` 而非 `ToolSpec` | [[agent]] 持有可执行工具 | `ToolSpec` 无 executor |
| 删除 `AgentContext` | 复用 `session_id`/`store`/`bus` | 避免第三份运行上下文 |
| `SessionTotals` 归 `messages/usage.py` | 与 `Usage` 同域 | 纯数据结构，storage 只是生产者 |
| MCP 放 `tools/mcp/` | 不设顶层 `mcp/` | MCP 本质是工具来源 |
| 不设 `prompts/` | 提示词跟随逻辑 | 避免「改一句话跨两个文件」 |
| 不设 `runtime/` | `agent/` = Agent 及其运行时 | 对齐 OpenAI Agents SDK 包组织 |

## 三、核心机制

### 1. 导入策略（lazy `__init__`）

**问题**：`from sec.agent.hooks import Event` 会触发 `sec/__init__.py` 的全部 import，
连带加载 `runner → llm → anthropic SDK`（~1.5s）。

**解法**（PEP 562）：

```python
# sec/__init__.py（单文件：运行时懒加载 + 类型声明）
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:                       # 只给 pyright / IDE 看
    from sec.agent import Block, Event, EventBus, Plan, PlanStep, RunResult, approve, deny, run
    from sec.config import Settings
    ...

_LAZY: dict[str, str] = {"run": "sec.agent.runner", ...}
__all__ = sorted(_LAZY)

def __getattr__(name: str) -> Any:      # 首次访问才 import
    module = importlib.import_module(_LAZY[name])
    value = getattr(module, name)
    globals()[name] = value
    return value

def __dir__() -> list[str]:             # IDE 补全
    return sorted(__all__)
```

**为什么用 `if TYPE_CHECKING:` 而不是 `.pyi`**：

| | `.pyi` | `if TYPE_CHECKING:` |
| --- | --- | --- |
| 文件数 | 2（`.py` + `.pyi`） | **1** |
| 同步风险 | ⚠️ 改一处忘另一处 | ✅ 无 |
| 运行时纯净度 | ✅ 文件只有懒加载 | ⚠️ 源码含类型专用 import |

选单文件：**维护成本优先**（曾因改 `.py` 忘改 `.pyi` 导致 pyright 报 `unknown import symbol`）。

`sec/agent/__init__.py` 同理：`Event`/`EventBus`/`Plan` 立即加载，`run`/`run_loop`/`ContextManager` 延迟。

> `TYPE_CHECKING` 块里的 import 在 ruff 视角是「未使用」→ `pyproject.toml` 里对这两个文件关掉 `F401`。

**实测收益**：

| 导入 | 之前 | 现在 |
| --- | --- | --- |
| `import sec.agent.hooks` | 1651ms | **51ms** |
| `from sec import tool` | 902ms | **72ms** |
| `from sec import Settings` | 902ms | **28ms** |
| `from sec import run` | 902ms | ~1800ms（必须加载 llm） |

**全仓库 `TYPE_CHECKING` 的三个使用点**：

| 文件 | 用途 | 性质 |
| --- | --- | --- |
| `sec/__init__.py` | 懒加载的类型声明 | 风格选择（`.pyi` 也行） |
| `sec/agent/__init__.py` | 同上 | 风格选择 |
| `storage/session_store.py` | **解 `storage ↔ session` 循环** | **必要**（运行时 import 会成环，函数内延迟 import） |

**前提**：`logging.py` 从 `observability/` 移到 `utils/`，解除 `hooks ↔ observability.metrics` 的循环依赖。
否则清空 `__init__` 会 `ImportError`（现在能工作靠导入顺序，是隐患）。

### 1. 主循环（plan → act → observe → reflect）

```mermaid
flowchart LR
    A["接收任务"] --> B["推理"]
    B --> C["选择/调用工具"]
    C --> D["执行"]
    D --> E["观察结果"]
    E --> F{"完成？"}
    F -- 否 --> B
    F -- 是 --> G["产出结果"]
```

双层循环：外层 turn（用户消息→完整响应），内层 step（模型↔工具）。详见 [[运行总览]]。

### 2. 断点续跑（树 = checkpoint）

会话树实时建树（每条消息 append 落盘 = 增量存档），失败不丢；恢复 = 检测 FAILED + 重新调模型。详见 [[会话总览]] 核心机制。

### 3. 记忆分层（L1-L4）

```
L1 Working（窗口内）→ session 树 + 上下文压缩
L2 Episodic / L3 Semantic / L4 Procedural（窗口外）→ 长期记忆
```

详见 [[记忆总览]]。

## 四、术语（执行粒度 + 交互控制 + 记忆/状态 + 观测概念）

### 执行粒度（纵向层级，包含关系）

```
session（会话）→ run（运行）→ turn（轮次）→ step（步骤）→ tool call（工具调用）
```

| 粒度        | 定义                                                | 生命周期     |
| --------- | ------------------------------------------------- | -------- |
| session   | 跨多次 run 的会话树                                      | 跨 run    |
| run       | 一次 `run()` 调用；失败续跑可能跨 run 继续同一 turn               | 单次（续跑例外） |
| turn      | 一次「用户消息→完整响应」；steering 属于原 turn，follow-up 开新 turn | 外层循环     |
| step      | 一次「模型调用→工具执行」；一个 turn 可包含多个 step                  | 内层循环     |
| tool call | 一次工具执行                                            | step 内   |

### 交互控制（turn 内的中途插入 vs 新 turn）

| 术语 | 定义 | 对应 loop 位置 |
| --- | --- | --- |
| steer（steering） | turn 内中途插入的用户消息，模型据此**重新生成**（不结束当前 turn） | 内层循环里 `_drain`，`continue` 同一 turn |
| follow-up | turn 正常结束后用户的新消息，**开启新 turn** | 内层结束后 `_drain`，下一轮外层迭代 |

> steer 是「同一 turn 内的重生成事件」，follow-up 是「新 turn 的起点」——见 [[运行总览]]。

### 记忆 / 状态

| 术语 | 定义 | 层级 |
| --- | --- | --- |
| session 树 | 会话的树形结构（节点带 parent_id，实时建树 = 增量存档，失败不丢） | 状态 |
| working memory | 当前决策周期的瞬态状态（活跃窗口 + scratchpad） | 记忆 L1 |
| episodic memory | 过去经历的事件（session 树落盘历史 + 事件索引） | 记忆 L2 |
| semantic memory | 事实 / 用户偏好 / 实体关系（动态事实） | 记忆 L3 |
| procedural memory | 如何做：长期偏好指令 / 执行规则 / 任务技能 | 记忆 L4 |
| knowledge | 静态资料（FAQ/文档），semantic 的静态扩展，独立录入 | 知识库 |

> 记忆四分类对齐 CoALA 认知架构；session 树的「活跃窗口 = Working，落盘历史 = Episodic」双重身份。详见 [[记忆总览]]。

### 观测概念（横切维度，与执行层级正交）

| 术语 | 定义 | 视角 |
| --- | --- | --- |
| observability | 可观测性：logging（日志）+ tracing（追踪）+ metrics（指标） | 元层 |
| trajectory | agent 的执行轨迹（思考→行动→观察）；内容轨迹，不是计数单位或单独存储容器 | 「干了什么」内容 |
| trace | 一次操作的追踪记录（耗时、调用关系，含 trace_id） | 「花了多久」性能 |
| span | trace 内的一个操作单元（含 span_id） | 性能最小单元 |

> observability 不改变业务，只记录「发生了什么、花了多少、调用链是什么」——session_id/trace_id/entry_id 把日志缝合到业务数据。见 [[观测总览]]。

### 术语示例：早 9 点问北京天气，10 点又问上海天气

#### 场景时间线

```text
9:00  用户打开对话，问「北京几度？」
      → 模型请求 get_weather("北京")
      → 工具返回 25°C → 模型回答「25°C」
      → run #1 结束，用户离开

10:00 用户回到同一会话，问「那上海呢？」
      → 恢复 session 历史，开启新的 turn
      → 模型请求 get_weather("上海")
      → 工具返回 30°C → 模型回答「30°C」
      → run #2 结束
```

这里 10 点是**恢复已有会话后继续对话**：9 点的 turn 已经完成，10 点开始新 turn。只有上次执行失败、仍有未完成 turn 时，才属于**断点续跑同一 turn**；此时一个 turn 可以跨两次 run，不能把包含关系理解为始终严格的套娃。

#### 执行粒度：谁包含谁

```text
session（同一对话，跨 9 点和 10 点两次 run）
│
├── run #1（9:00 那次 run() 调用）
│   └── turn #1（「北京几度？」→ 完整回答）
│       ├── step #1（一次模型调用，产生工具调用请求）
│       │   └── tool call：get_weather("北京") → 25°C
│       └── step #2（一次模型调用，读取工具结果并回答「25°C」）
│
└── run #2（10:00 那次 run() 调用）
    └── turn #2（「那上海呢？」→ 完整回答）
        ├── step #1（一次模型调用，产生工具调用请求）
        │   └── tool call：get_weather("上海") → 30°C
        └── step #2（一次模型调用，读取工具结果并回答「30°C」）
```

| 概念 | 这个例子里 | 一句话记忆 |
| --- | --- | --- |
| session | 从北京天气到上海天气的同一对话历史 | 一个会话，跨多次 run |
| run | 9:00 和 10:00 各调用一次 `run()` | 一次运行入口调用 |
| turn | 北京问题一轮，上海问题一轮 | 一次用户任务到完整响应 |
| step | 产生工具请求一步，读取结果并回答一步 | 一次模型调用及其触发的工具执行 |
| tool call | 两次 `get_weather` 分别属于各自的 step #1 | 一次具体工具调用 |

最后回答的 step 可以没有工具调用；一次 step 也可以产生多个工具调用。这里的 turn #1/#2 是会话内的示意编号，当前 loop 的 turn 计数在每次 run 内重新开始，不是跨 run 的持久化轮次 ID。

#### 同一过程的两个视角：trajectory 与 trace/span

**trajectory 看「干了什么」**，例如北京这一轮的内容轨迹：

```text
用户问「北京几度？」
  → 模型输出工具调用请求
  → 调用 get_weather("北京")
  → 工具返回 25°C
  → 模型回答「25°C」
```

它像流水账，描述消息、行动和观察的顺序；不意味着保存了模型不可见的内部思考。trajectory 可以按一个 turn、一次 run 或整个任务整理，本例按 turn 展示。

**trace/span 看「怎样调用、耗时多少、是否出错」**。假设为每次 run 建一个 trace，北京这一轮可表示为：

```text
trace（trace_id=T1，对应 run #1；示意总耗时 2000ms）
└── span[turn #1]                       2000ms
    ├── span[step #1]                   1100ms
    │   ├── span[模型生成工具调用请求]    800ms
    │   └── span[tool get_weather]       300ms
    └── span[step #2 / 模型生成回答]      900ms

trace（trace_id=T2，对应 run #2）
└── span[turn #2]
    ├── span[step #1]
    │   ├── span[模型生成工具调用请求]
    │   └── span[tool get_weather]
    └── span[step #2 / 模型生成回答]
```

耗时与 span 层级均为解释用示意，省略存储、Hook 等开销；并行操作的耗时不能直接相加。trace_id 与 run 的标识通过关联建立，不要求取同一个值。当前 tracing 模块仍为占位，上图不代表已经生成这些记录。

| 视角 | trajectory | trace | span |
| --- | --- | --- | --- |
| 关注点 | 消息、动作、结果的内容顺序 | 整次操作的调用链、耗时与错误 | 调用链中的一个操作及其耗时、状态 |
| 类比 | 比赛中谁进攻、谁进球的流水账 | 整场比赛的追踪记录 | 某次进攻或某个环节的记录 |
| 本例 | 北京这一轮或上海这一轮的执行过程 | 分别追踪 run #1、run #2 | 模型请求、工具执行等具体操作 |

**记忆口诀**：session 管对话，run 管一次启动，turn 管一轮任务，step 管一次模型迭代，tool call 管具体工具；trajectory 看内容过程，trace/span 看调用链与耗时。二者是同一执行过程的不同视角，不是另一组包含层级。

```text
session  ⊃ run  ⊃ turn  ⊃ step  ⊃ tool call     ← 执行粒度（套娃，包含关系）

trajectory = 「干了什么」（内容流水账）
trace      = 「整个 run 花了多久」（性能总账）
span       = 「trace 里某一步花了多久」（性能明细）
```

## 五、主流 SDK 参考

| SDK | 核心概念 | 特点 |
| --- | --- | --- |
| LangChain / LangGraph | Chain / Graph | 组件化 + 图编排 |
| OpenAI Agents SDK | Agent / Handoff / Guardrail / Session | 轻量、强 handoff |
| Anthropic Claude Agent SDK | Agent / Tools / Subagents / MCP | MCP 原生 |
| Google ADK | Agent / Tool / Session / Memory | 多语言、生产级 |
| Microsoft AutoGen | 多 Agent 对话 / Kernel | 多智能体协作 |

## 相关

- [[运行总览]] [[模型总览]] [[消息总览]] [[会话总览]] [[存储总览]]
- [[检索总览]] [[工具总览]] [[记忆总览]] [[护栏总览]] [[观测总览]] [[编排总览]] [[评估总览]]

<!-- 注：sec_agent_harness / pi_agent_loop / rag 对应 docs/diagrams 下的 excalidraw 图表，可视需要建立文字笔记 -->
