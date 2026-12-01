---
tags: [architecture, moc, glossary]
---

# Sec-Gofer-Agent 架构

> 一个通用 Agent SDK，把「LLM + 工具 + 状态 + 编排」做成可复用基础设施。
> 本文是项目总架构（顶层 MOC）：分层架构 + 模块导航 + 核心机制 + 术语。内部双链只链接各模块 MOC。

**目标架构已确认，源码尚未迁移。** 本文的目标目录与各同名详设描述后续实现契约；现有目录与实现状态单独保留。代码示例标为目标接口时，不代表当前 SDK 已提供这些导入或行为。此次调整只修改文档，不创建、移动或修改 Python 脚本。

项目采用 **SDK-first**：SDK 可独立运行，平台服务调用 SDK，Web UI 调用平台 API。SDK 不依赖平台的用户、项目、HTTP 路由、资源管理数据库或任务队列。源码与同名 Obsidian 文档同步迁移，实施过程不得把目标状态标成已实现。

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
        Loop["Runtime：装配、循环、执行状态与恢复"]
        LLM["LLM 抽象层"]
        Ctx["上下文管理"]
    end
    subgraph Cap["能力层"]
        Tools["工具"]
        Skills["技能"]
    end
    subgraph Mem["记忆层 & 状态"]
        SM["Session：原始交互与分支"]
        LM["Cognition：Memory / Knowledge / Skills / Procedural"]
        State["RunState / Checkpoint / 动作记录"]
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

| 模块    | 目录                      | MOC                             | 职责                         |
| ----- | ----------------------- | ------------------------------- | -------------------------- |
| Agent | `agent/`                | [[agent/Agent总览]]               | 编程对象、纯声明、资源绑定              |
| 运行时   | `runtime/`              | [[runtime/运行总览]]                | 解析、装配、执行循环、状态、检查点与恢复       |
| 模型层   | `llm/`                  | [[模型总览]]                        | chat 模型协议 + 厂商实现 + 向量化     |
| 消息    | `messages/`             | [[消息总览]]                        | 内容块、消息角色、用量                |
| 会话    | `session/`              | [[会话总览]]                        | 会话树 + 状态机                  |
| 存储    | `storage/`              | [[存储总览]]                        | 关系型 + 向量两种存储               |
| 检索    | `retrieval/`            | [[检索总览]]                        | 重排 / 关键词 / 混合检索            |
| 工具    | `tools/`                | [[工具总览]]                        | 工具定义、注册、MCP 适配            |
| 认知    | `cognition/`            | [[cognition/记忆总览]]              | CoALA 分类与可组合 Cognition 门面  |
| 动态记忆  | `cognition/memory/`     | [[cognition/memory/记忆总览]]       | Semantic、Episodic、提取、冲突与维护 |
| 知识    | `cognition/knowledge/`  | [[cognition/knowledge/知识总览]]    | 文档、版本、录入、索引与知识检索           |
| 技能    | `cognition/procedural/skills/`     | [[cognition/procedural/skills/技能总览]]       | 方法包、依赖、目录、版本与加载            |
| 程序记忆  | `cognition/procedural/` | [[cognition/procedural/程序记忆总览]] | 已采纳规则、适用范围、技能激活与行为快照       |
| 护栏    | `guardrails/`           | [[护栏总览]]                        | 输入输出过滤 + 审批                |
| 观测    | `observability/`        | [[observability/观测总览]]          | 日志、指标、追踪、计量 + OTel 桥接     |
| 编排    | `orchestration/`        | [[编排总览]]                        | 子代理、交接、工作流                 |
| 评估    | `evaluation/`           | [[evaluation/评估总览]]             | 用例 + 指标（DeepEval 为主 / RAGAS 为辅）+ 报告 |
| Harness | `harness/`              | [[evaluation/harness]]（**唯一例外**） | 目录化的 Agent 配置：load / save / diff |
| 配置    | `config/`               | [[settings]]                    | 集中配置                       |
| 异常    | `exceptions/`           | [[errors]]                      | 统一异常                       |
| 工具函数  | `utils/`                | [[通用函数总览]]                      | 通用函数                       |

> **唯一的「有包无文档目录」例外**：`src/sec/harness/` 是独立包（不依赖 `evaluation`），
> 但它的文档放在 [[evaluation/harness]]——因为 Harness 的价值只在「可评估 / 可 diff」
> （RSI）语境下成立，单独成目录会重复 `bounds` / `report` 的内容。
> 其余 16 个包都是一包一目录。

### 2.1 已确认的目标目录

下列文件是目标源码位置，各模块详设按同一路径编写。未改变的模块沿用下一节所列文件及已有详设；`__init__.py` 的导出与依赖由所属 MOC 说明，`py.typed` 是类型标记，不另建组件详设。内置工具和校验器继续采用集合汇总，技能工具因涉及独立装配契约另有详设。

```text
src/sec/
├── __init__.py                         # 稳定公共 API 与轻量导入
├── py.typed
├── agent/
│   ├── agent.py                        # 编程式 Agent，允许持有 Tool
│   ├── definition.py                   # 纯声明，不持有函数或连接
│   └── bindings.py                     # 类型化工具/技能/知识/handoff 绑定
├── runtime/
│   ├── runner.py                       # 单次运行生命周期
│   ├── loop.py                         # turn / step 执行循环
│   ├── resolver.py                     # 声明依赖解析接口
│   ├── assembly.py                     # 每次运行装配、自动 Skill 接入
│   ├── context.py                      # 模型视图、预算与压缩
│   ├── state.py                        # RunState 与合法状态转换
│   ├── manifest.py                     # 实际采用的资源版本与配置
│   ├── checkpoint.py                   # 检查点与恢复协调
│   ├── actions.py                      # 动作状态与恢复规则
│   ├── hooks.py                        # 运行事件与干预
│   ├── progress.py                     # 进度视图，不替代持久状态
│   └── plan.py                         # Plan / PlanStep，策略不归 SDK
├── cognition/
│   ├── api.py                          # Cognition 可组合门面
│   ├── evidence.py                     # 事实证据与引用
│   ├── memory/
│   │   ├── api.py                      # 动态 Memory 门面
│   │   ├── semantic.py
│   │   ├── episodic.py
│   │   ├── gate.py
│   │   ├── conflict.py
│   │   ├── consolidation.py
│   │   └── maintenance.py              # 来源进度与原子事实提交
│   ├── knowledge/
│   │   ├── api.py
│   │   ├── models.py                   # 文档、版本、chunk、命中
│   │   ├── ingestion.py                # 内容与索引准备
│   │   └── publication.py              # 内容/索引版本原子可见性
│   ├── skills/
│   │   ├── models.py                   # 方法包与依赖
│   │   ├── source.py
│   │   ├── package.py
│   │   ├── catalog.py
│   │   └── loader.py
│   └── procedural/
│       ├── api.py
│       ├── user_profile.py             # 用户偏好（USER.md）
│       ├── execution_rules.py          # 执行规则（rules/*.md）
│       ├── repository.py               # 仓库解析 / 用户仓库 LRU
│       ├── contract.py                 # 输入 + 输出 + Source 协议
│       ├── skills/                     # 技能包（发现 + 加载 + 打包）
│       └── maintenance.py              # 明确采纳后的行为资源更新
├── tools/
│   ├── tool.py
│   ├── executor.py                     # 执行契约
│   ├── registry.py
│   ├── local.py                        # 同进程实现
│   ├── isolated.py                     # 隔离进程实现
│   ├── builtins/                       # 含 skill.py：加载工具适配
│   └── mcp/
│       ├── client.py
│       └── bridge.py
├── orchestration/
│   ├── subagent.py
│   ├── handoff.py
│   └── workflow.py
├── session/
│   ├── session.py                      # 原始消息树
│   ├── state.py                        # 会话层状态
│   └── turns.py                        # 稀疏 metadata 的完整来源边界
├── storage/
│   ├── engine.py
│   ├── session_store.py
│   ├── run_store.py
│   ├── checkpoint_store.py
│   ├── vector_store.py
│   ├── keyword_store.py
│   ├── repo_store.py
│   └── models/
│       ├── __init__.py                 # 单一 Base 与模型导出
│       ├── session.py
│       ├── run.py
│       └── cognition.py
├── retrieval/                          # 保留现有检索协议和实现
├── llm/                                # 保留模型与 embedding
├── messages/
├── guardrails/
├── observability/
├── evaluation/
├── config/
├── exceptions/
└── utils/
```

`cognition/store.py` 当前的 `VectorStoreBacked` 支援基类仍为过渡实现，不在目标中增加通用 MemoryStore；其共有检索能力迁入存储/检索适配，领域行为留在 Memory 与 Knowledge。迁移验收包含原有检索过滤与事务行为，不以删除脚本代替职责迁移。

### 2.1.1 当前源码目录（迁移基线）

> ✅ 已实现 · ⏸ 规划中（**占位**：代码未建，但目录位置已锁定）

```text
src/sec/
├── __init__.py              顶层 API（Agent / run / Tool / Message …）
│
├── agent/                   Agent 名片（纯声明）
│   ├── agent.py             ✅ Agent + run()/run_sync()（skills= 渐进式披露 / runtime= 预算）
│   ├── definition.py        ✅ AgentDefinition（可序列化）+ AgentPolicy / RuntimePolicy
│   └── bindings.py          ✅ AgentBindings / ResourceRef / 4 种 Binding
│
├── runtime/                 运行时
│   ├── runner.py            ✅ run / run_definition / approve / deny / RunResult
│   ├── loop.py              ✅ run_loop（双层循环：turn / step）
│   ├── dispatch.py          ✅ dispatch_tools → DispatchOutcome（tool_result 表完整）
│   ├── signals.py           ✅ HandoffRequest / HandoffRecord / HandoffSignal（纯数据）
│   ├── handoff_tools.py     ✅ handoff_tool / handoff_tools（transfer_to_* 生成器）
│   ├── turn.py              ✅ Turn（一次 run_loop 的运行时投影）
│   ├── context.py           ✅ ContextManager / Summarizer / TokenEstimator
│   ├── hooks.py             ✅ Event / EventBus / HookContext（横切事件）
│   ├── plan.py              ✅ Plan / PlanStep（纯数据，无策略）
│   ├── progress.py          ✅ AgentProgress / ProgressSink / attach_progress
│   ├── resolver.py          ✅ ToolResolver（引用 → Tool；版本选择显式拒绝）
│   └── assembly.py          ✅ assemble() → AssembledRun / HostResources
│
├── orchestration/           多 Agent 编排（**只剩「委托」一个原语**）
│   ├── subagent.py          ✅ as_tool（Agent 当工具，控制权不转移）
│   └── workflow.py          ⏸ 显式流程（DAG / 状态图）—— 已决策不做
│
│   ※ 交接（handoff）的实现全部在 runtime/（signals / handoff_tools / dispatch /
│     turn / runner）——交接要求 loop 能中断换 agent，属执行机制，不是编排策略。
│
├── cognition/               认知层（三组件平级 + 门面）
│   ├── api.py               ✅ Cognition 门面（跨源融合 + can_retrieve）
│   ├── evidence.py          ✅ EvidenceBundle / to_bundle / rerank_by_source
│   ├── store.py             ✅ 向量支援的 store 基类
│   ├── block.py             ✅ 共享原语（ProceduralBlock / PLATFORM_SCOPE / PUBLIC_SCOPE）
│   ├── memory/              ✅ 事实记忆（api/semantic/episodic/gate/conflict/
│   │                           consolidation/maintenance — 7 文件）
│   ├── knowledge/           ✅ 外部语料（models/ingestion/publication/api — 4 文件）
│   └── procedural/          ✅ 程序记忆
│       ├── api.py           ✅ Procedural / ProceduralStore
│       ├── contract.py      ✅ ProceduralContext / ProceduralSnapshot / ProceduralSource
│       ├── maintenance.py   ✅ ProceduralMaintainer
│       ├── repository.py    ✅ RepositoryResolver / ScopedRepoStore（共享底座）
│       ├── user_profile.py  ✅ UserProfile（USER.md）
│       ├── execution_rules.py ✅ ExecutionRules（rules/*.md）
│       └── skills/          ✅ 技能包（models/package/source — 3 文件）
│
├── guardrails/              护栏
│   ├── api.py               ✅ Guardrails 门面
│   ├── validator.py         ✅ Validator 基类 + OnFailAction
│   ├── guard.py             ✅ Guard 执行器
│   ├── policy.py            ✅ policy 组合
│   └── builtins/            ✅ 内置 validator 集合（34 个，清单见 [[builtins]]）
│
├── llm/                     模型
│   ├── base.py              ✅ ModelProvider 协议 + StreamEvent
│   ├── openai_provider.py   ✅ OpenAI 兼容
│   ├── anthropic_provider.py ✅ Anthropic
│   ├── embedding.py         ✅ Embedder
│   ├── calls.py             ✅ CallKind（10 类）+ ModelCallRecord
│   ├── retry.py             ✅ 显式重试
│   └── router.py            ⏸ main/small 路由 —— 规划中（占位）
│
├── messages/                消息与内容
│   ├── message.py           ✅ Message / AssistantMessage / ToolResultMessage
│   ├── content.py           ✅ Content 块
│   └── usage.py             ✅ Usage + SessionTotals
│
├── prompt/                  通用提示词能力（基础设施集中，定义跟随域）
│   ├── base.py             ✅ Prompt（字符串模板）+ SchemaPrompt（结构化 JSON）
│   ├── schema.py           ✅ dataclass → JSON Schema
│   ├── mixin.py            ✅ PromptMixin（get_prompts / set_prompts）
│   └── _util.py            ✅ parse_json / clip
│
├── observability/           可观测（事件消费者）
│   ├── attach.py            ✅ attach(bus) — metrics + tracing + OTel 一行装配
│   ├── metrics.py           ✅ counter / histogram
│   ├── tracing.py           ✅ span 树
│   ├── metering.py          ✅ 调用账本
│   └── otel.py              ✅ 桥接到 OpenTelemetry（gen_ai.* 语义约定，no-op 降级）
│
├── retrieval/               检索
│   ├── api.py               ✅ Retriever（唯一入口 + preset）
│   ├── types.py             ✅ 协议与类型
│   ├── branch.py            ✅ Vector / BM25 / Time 三路
│   ├── fusion.py            ✅ RRF / 加权
│   ├── reranker.py          ✅ 重排
│   └── graph.py             ⏸ 图检索 —— 规划中（占位）
│
├── session/                 会话领域模型
│   ├── session.py           ✅ Session（树 + 实时建树 + append_and_persist）
│   ├── state.py
│   └── transcript.py        # 树 → 前端可渲染视图（投影）             ✅ 状态机 + PendingApproval
│
├── storage/                 持久化后端
│   ├── engine.py            ✅ 异步 DB 引擎（sqlite / postgres / opengauss）
│   ├── models.py            ✅ ORM
│   ├── session_store.py     ✅ 会话存储（树，惰性建表）
│   ├── vector_store.py      ✅ 向量
│   ├── keyword_store.py     ✅ BM25（FTS5 / tsvector）
│   ├── repo_store.py        ✅ Git 仓库（procedural 资源）
│   └── stopwords.txt        ✅ 分词停用词
│
├── tools/                   工具
│   ├── tool.py              ✅ Tool / ToolSpec / ToolContext / ToolAnnotations
│   ├── executor.py          ✅ ToolExecutor 协议 + ToolContext
│   ├── local.py             ✅ LocalExecutor（同进程）
│   ├── isolated.py          ✅ IsolatedExecutor（子进程，可硬停）
│   ├── registry.py          ✅ ToolRegistry
│   ├── builtins/            ✅ 7 个内置工具 + skill.py（清单见 [[builtins]]）
│   └── mcp/                 ✅ MCP 工具来源（stdio / sse / streamable-http）
│       ├── client.py        ✅ McpClient（async with + revision 漂移 + 惰性重连）
│       └── bridge.py        ✅ MCP tool → sec.tools.Tool（schema + 注解映射）
│
├── evaluation/              评估（列名对齐 ragas，框架对齐 deepeval）
│   ├── sample.py           ✅ LLMTestCase / ConversationalTestCase / Turn / EvaluationDataset / SampleRun
│   ├── metrics/            ✅ 指标包（base/result/validators/decorator/collections 39 个）
│   │   └── collections/    ✅ 39 个指标：规则 11 / 向量 1 / 生成 4 / 判定 15 / 混合 8
│   ├── classifier/         ✅ 分类器包（base/result/validators + 13 个 collections）
│   ├── runner.py           ✅ evaluate()（单一入口）+ run_sample() + run_eval()
│   ├── assertions.py       ✅ assert_test()（阈值 / require_judged / flaky）
│   ├── expectations.py     ✅ Expectations + check_expectations()（指标之外的硬约束）
│   ├── spans.py            ✅ spans_of / tool_spans / render_spans（轨迹指标取数）
│   ├── serialization.py    ✅ CSV / JSONL 读写（列名归一 + 布尔反序列化）
│   ├── simulator.py        ✅ ConversationalGolden / ConversationSimulator
│   ├── arena.py            ✅ ArenaGEval / compare（swap 消位置偏置 + TIE）
│   ├── cache.py            ✅ ResultCache（指标结果缓存，默认关）
│   ├── validation.py       ✅ validate_metrics / validate_classifiers / remap_columns
│   ├── synthesis.py        ✅ 合成数据集（单跳 / Evolution 六种）
│   ├── calibration.py      ✅ 判官可信度（κ / Pearson / Landis-Koch）
│   ├── cost.py             ✅ CostProfile + Pareto / Invariance
│   ├── eval_config.py      ✅ EvalConfig / Perturbation（人定的评估固定条件）
│   ├── remedy.py           ✅ Remedy 协议 + RetryWithHint / ReRetrieve / Escalate
│   └── report.py           ✅ EvaluationReport + render() + diff() / Candidate
│
├── rsi/                     RSI outer loop（不测量，只决定改什么 / 改完留不留）
│   ├── bounds.py            ✅ HarnessBounds / DiffVerdict / check_diff（字段名取自 harness.diff）
│   ├── optimize.py          ✅ Loss（方向显式）/ GeneticOptimizer（受 bounds 约束的指令搜索）
│   ├── proposer.py          ✅ Proposer 协议 + TOOLKITS 登记（default-rsi 已实现）
│   └── guard.py             ⬜ noise_floor / check_leakage / check_consistency（预留）
│
├── harness/                 目录化的 Agent 配置（可版本化 / 可 diff）
│   ├── loader.py            ✅ load_all / load_agent / save（yaml + md → AgentDefinition）
│   ├── diff.py              ✅ 字段级差异（路径与 bounds.mutable 键一致）
│   ├── code-reviewer/       ✅ 示例：只读审查 agent（含 skills/ + handoff）
│   └── fixer/               ✅ 示例：有写权限的修复 agent
│
├── config/                  ✅ 配置
│   └── settings.py          ✅ Settings（from_env / 默认值）
│
├── exceptions/              ✅ 异常层次
│   └── errors.py            ✅ SecError 及子类（可重试/版本冲突/协议）
│
├── utils/                   ✅ 通用函数
│   ├── aio.py               ✅ run_sync（常驻 loop：同步入口不用 asyncio.run）
│   ├── id.py                ✅ UUIDv7 / trace(v4) / span(v4[:16])
│   ├── logging.py           ✅ 结构化日志 + 脱敏（零依赖基础设施）
│   ├── redact.py            ✅ 脱敏（密钥 + PII，logging 与 guardrails 共用）
│   ├── paths.py             ✅ checked_path / PathEscapeError（技能包边界）
│   └── text.py              ✅ split_text（段落 + 句尾 + 聚合 + 硬切）
│
└── py.typed
```

**规划中（占位）的 3 处**：`orchestration/workflow.py` · `llm/router.py` · `retrieval/graph.py`。
位置已锁定，代码未建；对应文档 `status: planned`。**不要因为「没实现」就从目录树里删掉**——
它们是未来扩展的锚点，删了下次要从零想位置。

#### 工程质量门禁

全部机器门禁（含「参数必须被用到」与「文档代码块可执行」两道新闸）登记在
[[工程质量门禁]]。改行为前先读那里，加新门禁要同步更新它。

#### 已知分层取舍（8 类，CI 强制登记）

`scripts/check_deps.py` 检查「模块级循环」和「包级分层倒挂」。前者必须为 0；
后者有 8 类**刻意接受**的取舍，登记在脚本的 `KNOWN_LAYER_EXCEPTIONS` 里，
新增未登记倒挂会让 CI 失败。

| 倒挂 | 根因 | 为什么不下沉 |
| --- | --- | --- |
| `cognition` → `runtime` | `TokenEstimator` 实现住在 runtime | 已用**函数内延迟 import**；改不了「需要一个默认估算器」 |
| `guardrails` → `runtime` | 只用 `Event` 常量 | `Event` 是 25 个常量 + 32 个工厂方法的同一个类，拆开会破坏 `Event.INPUT` 与 `Event.handoff(...)` 的统一 |
| `tools` → `runtime` | `isolated` executor 发 `tool_execution` 事件 | 子进程观测必须发事件，事件定义在 runtime |
| `tools` → `observability` | `isolated` executor 用 `span()` | 同上；`span()` 是零依赖的 contextvar 工具，但住在 observability |
| `llm` → `tools` | `ToolSpec` 是「模型看到的工具描述」 | `ToolSpec` 下沉到 `messages/` 要改 40+ 处，收益是「分层好看」而非功能 |
| `runtime` → `agent` | `AgentDefinition` / `ResourceRef` 是**数据契约** | 数据契约本该在更底层，但拆出 `spec/` 包会让 `agent/` 只剩一个文件 |
| `runtime` → `observability` | `runner` 用 `metering` / `tracing` | `observability/` 混了「基础工具」（metering/tracing）和「上层装配」（attach） |
| `storage` → `session` | `SessionStatus` 枚举住在 `session` | 下沉到 `storage/models/` 是可选优化，未做 |

**判断标准**：如果倒挂的是**数据/常量**（不是行为），且下沉成本大于收益，就登记为取舍；
如果是**行为依赖**（下层调用上层的执行逻辑），必须修。

**已修过的真倒挂**（不该再出现）：
- `runtime` → `orchestration`（`HandoffSignal` 那次）→ 类型搬到 `runtime/signals.py`
- `tools/executor` ↔ `tools/{local,isolated}`（末尾再导出造成的模块级环）→ 再导出移到 `tools/__init__.py`

### 2.1.2 应用层（`apps/`）

SDK 之外的另一半：把能力变成人能用的东西。**只 `import sec`，不改 SDK。**

```text
apps/
├── server/                       FastAPI 门面（规划中）
│   ├── pyproject.toml            ✅ 依赖 fastapi / uvicorn / apscheduler + sec-gofer-agent
│   └── src/sec_server/
│       ├── main.py               ⏸ app + lifespan
│       ├── config.py             ⏸ ServerSettings
│       ├── deps.py               ⏸ 依赖注入
│       ├── runs.py               ⏸ ⭐ RunManager（后台 agent 任务）
│       ├── ws.py                 ⏸ ⭐ WS 协议
│       ├── trace_store.py        ⏸ ⭐ trace 持久化（SDK 只给内存）
│       ├── scheduler.py          ⏸ ⭐ 定时任务
│       └── api/                  ⏸ sessions / agents / tools / memory / knowledge / traces / tasks
├── web/                          React 前端（规划中）
│   ├── package.json              ✅ react 19 / vite 6 / tanstack query / zustand
│   └── src/                      ⏸ api / ws / pages / components
├── desktop/                      ❌ 不在本仓库（参考 sec-main，10k 行 Qt）
└── cli/                          ❌ 不做（docs/tutorials/tutorial/ + docs/tutorials/tutorial/demos/ 已覆盖）
```

文档见 [[应用总览]]。**SDK 的三处缺口已回填**（`SessionStore.list_sessions` /
`rename` / `fork`），server 不再自建这三件事。

### 2.2 分层关系

**目标依赖与职责**：

```text
apps/web → apps/server → SDK 公共 API
                           ├─ agent：编程对象 / 纯声明
                           └─ runtime：解析 → 装配 → 执行 / 恢复
                                  ├─ cognition：认知能力组合
                                  ├─ tools / orchestration：动作与协作
                                  ├─ session：交互来源
                                  └─ 模型 / 存储接口及适配
```

声明层不导入 ORM、模型客户端或执行器。资源解析器返回带精确版本和访问约束的运行依赖；装配层将其接入一次运行。平台实现解析、身份、凭据、执行环境与调度，SDK 实现检查、执行和恢复机制。基础类型和协议由拥有其语义的模块定义，不建立万能 `common` 或无类型资源接口。

宿主管理共享客户端和连接池，runtime 管理本次创建的临时资源。共享对象不保存可变的当前用户；目录展示、检索过滤和实际执行使用同一本次授权范围。观测订阅事件，不作为执行成功或恢复进度的权威存储。

下面保留**当前源码依赖**，不是目标包布局：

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
| 删除 `agent/planner.py` | 只保留 [[runtime/plan]] 数据结构 | 规划策略属应用层（见 [[编排总览]]） |
| `tools` 用 `Tool` 而非 `ToolSpec` | [[agent]] 持有可执行工具 | `ToolSpec` 无 executor |
| 删除 `AgentContext` | 复用 `session_id`/`store`/`bus` | 避免第三份运行上下文 |
| `SessionTotals` 归 `messages/usage.py` | 与 `Usage` 同域 | 纯数据结构，storage 只是生产者 |
| MCP 放 `tools/mcp/` | 不设顶层 `mcp/` | MCP 本质是工具来源 |
| 不设 `prompts/` | 提示词跟随逻辑 | 避免「改一句话跨两个文件」 |
| Agent 与运行时组织 | 目标拆为 `agent/` + `runtime/`，替代原“不设 runtime”选择 | 声明与装配、状态及恢复具有独立生命周期 |
| Cognition 门面 | 目标 `Cognition` 组合独立 Memory / Knowledge / Procedural | 广义认知分类不再强制事实记忆基础设施 |
| Skill 组织 | 方法包属 Skills，激活及行为快照属 Procedural | 资源生命周期与认知作用分开 |
| 会话与恢复 | Session / RunState / Checkpoint / 动作记录分别建模 | 原始交互不等于完整执行检查点 |

### 2.5 文档与迁移契约

本总览是 SDK/apps 边界、目录及跨领域职责的单一来源；运行机制见 [[runtime/运行总览]]，认知分类与组合见 [[cognition/记忆总览]]，具体脚本以同名详设定义接口、错误和验证条件。旧路径文档保留当前接口和有效取舍，明确目标迁移链接；不得通过复制旧文档并改标题宣称完成新设计。

代码块分为“当前实现摘录”和“目标接口示例”。后者用类型化数据、协议或调用片段解释契约，不声称可直接从当前 SDK 导入。候选接口签名需在实现时统一验证；用户已确认的是架构方向，不意味着示例中所有字段已成为稳定 API。

公共 `from sec import ...` 入口在迁移中保持兼容；旧模块路径是否提供过渡导出和弃用周期，应在实现变更前写入所属模块详设。源码迁移时同步处理 Obsidian 双链、公共导出和测试，不删除仍有效的来源/事务约束。

### 2.6 目标架构验收边界

| 验收 | 要求 | 设计归属 |
| --- | --- | --- |
| SDK 独立安装 | 未安装平台/Web 依赖也能构造并运行代码 Agent | [[agent/Agent总览]] |
| 声明可恢复 | JSON 往返后以已部署实现引用重建，不序列化 executor/连接 | [[runtime/运行总览]] |
| 认知组件独立 | Skill-only 不创建 embedding/事实数据库；Knowledge-only 不启用个人学习 | [[cognition/记忆总览]] |
| 自动技能接入 | 目录、正文、附件同一允许范围和版本；预加载/按需加载预算一致 | [[cognition/procedural/skills/技能总览]] |
| 事实维护原子性 | 事实更新与来源成功进度同一事务，失败可重放且不误标成功 | [[cognition/memory/记忆总览]] |
| 知识发布可见性 | 新版索引完整后切换；半成品不可检索；权限撤销即时生效 | [[cognition/knowledge/知识总览]] |
| 行为资源维护 | 明确采纳、限定写目标；Git 与来源进度有可恢复发布身份 | [[cognition/procedural/程序记忆总览]] |
| 执行恢复 | 活动 Agent、历史位置、预算、技能和动作状态一致，不盲目重放副作用 | [[runtime/运行总览]] |
| 多实例接管 | 旧 Worker 被 fencing 拒绝提交；外部未知结果进入核对流程 | [[storage/存储总览]] |
| 原有行为保留 | 消息树、分支、turn、steering、审批、检索过滤和计费不因迁移改变 | [[session/会话总览]] |

这些是实现验收要求，不是本次文档更新已经完成的运行测试。平台资源 CRUD、用户登录、租户角色及部署调度不纳入 SDK 实现，但它们提供的授权约束必须贯穿 SDK 执行。

### 2.7 迁移进度（代码 ↔ 文档对齐表）

> 状态：`✅ 已迁移` / `🔨 目标文档已建、代码未迁` / `⏸ 保留现状（判断为不迁移）`

#### Agent 与 Runtime

| 当前路径 | 目标路径 | 状态 |
| --- | --- | --- |
| `agent/agent.py` | `agent/agent.py` | ✅ 保留（编程式，持有 `Tool`） |
| — | `agent/definition.py` | ✅ 新增（`AgentDefinition`，可序列化） |
| — | `agent/bindings.py` | ✅ 新增（`AgentBindings`，资源引用） |
| `agent/hooks.py` | `runtime/hooks.py` | ✅ 已迁（`agent` 再导出保持兼容） |
| `agent/loop.py` | `runtime/loop.py` | ✅ 已迁 |
| `agent/runner.py` | `runtime/runner.py` | ✅ 已迁 |
| `agent/context.py` | `runtime/context.py` | ✅ 已迁 |
| `agent/plan.py` | `runtime/plan.py` | ✅ 已迁 |
| `agent/progress.py` | `runtime/progress.py` | ✅ 已迁 |
| — | `runtime/resolver.py` | ✅ 新增（`ToolResolver`，引用解析） |
| — | `runtime/assembly.py` | ✅ 新增（装配 + 自动 Skill 接入） |
| — | `runtime/state.py` | ❌ **不做**（见下方「不迁移决策」） |
| — | `runtime/manifest.py` | ❌ **不做** |
| — | `runtime/checkpoint.py` | ❌ **不做** |
| — | `runtime/actions.py` | ❌ **不做** |

#### Cognition

| 当前路径 | 目标路径 | 状态 |
| --- | --- | --- |
| `cognition/procedural.py`（`SkillSource` 440 行） | `cognition/procedural/skills/{models,package,source}.py` | ✅ 已拆 |
| （共享原语） | `cognition/block.py`（`ProceduralBlock` / `PLATFORM_SCOPE` / 正文加载） | ✅ 新增（解 skills ↔ procedural 循环） |
| `cognition/knowledge.py` | `cognition/knowledge/{models,ingestion,publication,api}.py` | ✅ 已拆 |
| `cognition/procedural.py`（其余 1135 行） | `cognition/procedural/{api,contract,maintenance,repository,user_profile,execution_rules}.py` | ✅ 已拆（6 文件；`selection`+`snapshot` 合并成 `contract`，`sources` 拆成 `repository`/`user_profile`/`execution_rules`） |
| `cognition/{api,semantic,episodic,gate,conflict,consolidation}.py` | `cognition/memory/{api,semantic,episodic,gate,conflict,consolidation,maintenance}.py` | ✅ 已拆（7 文件） |
| （旧 `Memory` 兼作门面） | `cognition/api.py`（`Cognition` 门面） | ✅ 新增：`Memory` 删掉 `knowledge=` / `procedural=`，组合职责上移 |
| `cognition/store.py` | 迁入存储/检索适配 | ⏸ 过渡实现（`VectorStoreBacked` 基类） |
| — | `cognition/procedural/skills/{catalog,loader}.py` | ⏸ **不拆**：`SkillSource` 的发现与读取共享 catalog 缓存 + pinned revision，拆两个类会引入状态同步成本；保留在 `source.py` 内以方法分组 |

#### Tools

| 当前路径 | 目标路径 | 状态 |
| --- | --- | --- |
| `tools/executor.py`（323 行） | `tools/executor.py`（契约 111 行） | ✅ 已拆 |
| 同上 | `tools/local.py` | ✅ 已拆 |
| 同上 | `tools/isolated.py` | ✅ 已拆 |

#### Storage / Session

| 当前路径 | 目标路径 | 状态 |
| --- | --- | --- |
| `storage/models.py`（129 行） | `storage/models/{session,run,cognition}.py` | ❌ **不拆** |
| — | `storage/run_store.py` | ❌ **不做** |
| — | `storage/checkpoint_store.py` | ❌ **不做** |
| `session/session.py` | `session/session.py` | ✅ 保留 |
| — | `session/turns.py` | ❌ **不做**（纯语义描述，已并入 `session/session.md`） |

#### P4 新增模块（交接 / MCP / 评估 / Harness）

迁移表只记录「旧 → 新」；这些是**净新增**，没有旧路径。

| 新增 | 内容 |
| --- | --- |
| `runtime/dispatch.py` | `dispatch_tools` → `DispatchOutcome`（保证 tool_result 表完整） |
| `runtime/signals.py` | `HandoffRequest` / `HandoffRecord` / `HandoffSignal`（纯数据） |
| `runtime/handoff_tools.py` | `handoff_tool` / `handoff_tools`（`transfer_to_*` 生成器） |
| `runtime/turn.py` | `Turn`（一次 `run_loop` 的运行时投影） |
| `tools/mcp/client.py` | `McpClient`：stdio / sse / streamable-http + revision 漂移 + 惰性重连 |
| `tools/mcp/bridge.py` | `tool_from_mcp`：MCP tool → `sec.tools.Tool` |
| `harness/loader.py` | `load_all` / `load_agent` / `save`（目录 → `AgentDefinition`） |
| `harness/diff.py` | 字段级差异；`FIELD_PATHS` 是 `rsi.bounds` 的字段名来源 |
| `harness/{code-reviewer,fixer}/` | 内置示例（含 handoff 连线） |
| `evaluation/sample.py` | `LLMTestCase` / `ConversationalTestCase` / `Turn` / `EvaluationDataset` / `SampleRun`（ragas 列名） |
| `evaluation/metrics/` | `Metric` 基类（`ascore`）/ `MetricResult` / `Diagnosis` / 校验器 / 装饰器 / collections |
| `evaluation/cost.py` | `CostProfile` + Pareto 前沿 / `Invariance` |
| `evaluation/eval_config.py` | `EvalConfig` / `Perturbation`（评估的固定条件） |
| `rsi/bounds.py` | `HarnessBounds` / `check_diff` / `DiffVerdict`（字段名来自 `harness.diff.FIELD_PATHS`） |
| `rsi/optimize.py` | `Loss`（`MSELoss` / `BinaryMetricLoss`）/ `GeneticOptimizer` |
| `rsi/proposer.py` | `Proposer` 协议 / `ProposerSpec` / `TOOLKITS`（10 个工具包登记）/ `SingleMutationProposer` |
| `rsi/guard.py` | ⬜ `noise_floor` / `check_leakage` / `check_consistency`（接口已定，实现显式 raise） |
| `evaluation/remedy.py` | `Remedy` 协议 + `RetryWithHint` / `ReRetrieve` / `Escalate` |
| `evaluation/runner.py` | `run_sample` / `evaluate`（并发 + 证据采集 + 自愈） |
| `evaluation/report.py` | `EvaluationReport` / `render` / `ReportDiff` / `Candidate` |
| `prompt/` | `Prompt` / `SchemaPrompt` / `PromptMixin` / `parse_json` / `clip` |
| `observability/otel.py` | `attach_otel`（`gen_ai.*` 语义约定，no-op 降级） |
| `utils/paths.py` | `checked_path` / `PathEscapeError`（技能包边界） |

**删除**：`orchestration/handoff.py`（41 行纯 re-export + 过期 docstring）——
交接的实质早已在 `runtime/`；`from sec.orchestration import HandoffRequest` 由
`orchestration/__init__.py` 从 runtime 再导出，保持兼容。

#### 不迁移决策（附理由）

| 项 | 判定 | 理由 |
| --- | --- | --- |
| `runtime/state.py`（`RunState`） | ❌ 不做 | 「跑到哪」由 session 树隐含（每条消息 append 落盘）；单机重启不需要独立控制状态表 |
| `runtime/manifest.py`（`RunManifest`） | ❌ 不做 | 资源版本已由 `ProceduralContext._repository_revisions` 在 turn 内钉住 |
| `runtime/checkpoint.py` | ❌ 不做 | **消息级 append 就是检查点**；不需要第二个快照层 |
| `runtime/actions.py`（含 `outcome_unknown`） | ❌ 不做 | 为「多 worker 抢占 + 工具副作用未知」设计；单进程 SDK 不产生该状态 |
| `storage/run_store.py` | ❌ 不做 | 平台 DB schema（`runs` 表）由宿主定义；SDK 只提供可序列化的 `AgentDefinition` |
| `storage/checkpoint_store.py` | ❌ 不做 | 同上；且与 `session_store` 职责重叠 |
| `storage/models/` 拆包 | ❌ 不拆 | 129 行 / 5 个 Row，拆 3 个文件 ≈ 40 行/个，IDE 跳转成本增加、边界问题为零 |
| `session/turns.py` | ❌ 不做 | 描述的是现有 `SessionEntry.metadata` 语义，已写进 `session/session.md` |
| `cognition/procedural/skills/{catalog,loader}.py` | ❌ 不拆 | 发现与读取共享 catalog 缓存 + pinned revision（见 Cognition 表） |

**统一判据**：这些项解决的是「多副本调度 + 工具副作用精确恢复」，而 SDK 的边界是
「单机内服务重启不丢」。后者靠三件事已满足：

| 需求 | 满足方式 |
| --- | --- |
| Agent 定义不丢 | `AgentDefinition`（纯数据，宿主存 DB） |
| 对话历史不丢 | session 树增量落盘（每条消息 append） |
| 重启后能继续 | `SessionStatus.FAILED/CANCELLED` + `run(session_id=...)` |
| 定义 → 能跑 | `run_definition()`（装配 + 执行一条链路） |

若将来要支持多 worker 抢占，再按 `runtime/state` 等目标契约实现，不预先建空文件。

**规划中（未决定实现）**：

| 项 | 说明 |
| --- | --- |
| 图检索 `GraphBranch` | 与 vector/BM25/time 平级的第四路召回；接入成本低但「图从哪来」需单独设计，见 [[retrieval/graph]] |

#### 迁移对公共 API 的影响

- `from sec import ...`：**零变化** ✅
- `from sec.agent import Event, run, RunResult, ...`：**仍可用**（`agent/__init__.py` 从 `runtime` 再导出）✅
- `from sec.tools.executor import LocalExecutor`：**已移除**（会造成 `executor ↔ local` 模块级环）；改从 `sec.tools` 导入 ✅
- `from sec.cognition.procedural import SkillSource`：**仍可用**（procedural 再导出）✅
- `from sec.cognition.knowledge import Knowledge, Document`：**仍可用**（包 `__init__` 再导出）✅

新增入口（无需破坏旧路径）：

```python
from sec.agent.definition import AgentDefinition
from sec.agent.bindings import AgentBindings, SkillBinding, ToolBinding, ResourceRef
from sec.runtime.assembly import assemble, HostResources
from sec.runtime.resolver import DefaultToolResolver
from sec.runtime.runner import run_definition   # 定义 → 一次运行（装配 + 执行）
```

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

_LAZY: dict[str, str] = {"run": "sec.agent.runner", "Agent": "sec.agent"}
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

双层循环：外层 turn（用户消息→完整响应），内层 step（模型↔工具）。目标详见 [[runtime/运行总览]]，当前实现见 [[runtime/运行总览]]。

### 2. 会话恢复与执行恢复

会话树实时建树（每条消息 append 落盘 = 增量存档），失败不丢；恢复 = 检测 FAILED + 重新调模型。详见 [[会话总览]] 核心机制。

上段是当前有限续跑能力，**不等于任意执行位置可恢复**。目标以 RunState 管控制阶段，以 RunManifest 管已解析版本，以 Checkpoint 管可恢复位置，以动作记录区分 prepared / executing / succeeded / failed / outcome_unknown。

恢复必须重新获得执行所有权、校验资源与权限、重建运行对象，再按动作恢复规则继续。租约配合 fencing token 阻止旧 Worker 提交；数据库 CAS 不能独自阻止外部副作用。外部动作结果未知时先核对或人工确认，不默认重试非幂等操作，不承诺任意工具恰好执行一次。检查点不可持久化函数、连接或不可见模型推理。

详见 [[runtime/运行总览]]、[[storage/存储总览]] 与 [[session/会话总览]]。

### 3. 记忆分层（L1-L4）

```
L1 Working（窗口内）→ session 树 + 上下文压缩
L2 Episodic / L3 Semantic / L4 Procedural（窗口外）→ 长期记忆
```

详见 [[cognition/记忆总览]]。

## 四、术语（执行粒度 + 交互控制 + 记忆/状态 + 观测概念）

### 执行粒度（纵向层级，包含关系）

```
session（会话）→ run（运行）→ turn（轮次）→ step（步骤）→ tool call（工具调用）
```

| 粒度        | 定义                                                | 生命周期   |
| --------- | ------------------------------------------------- | ------ |
| session   | 跨多次 run 的会话树                                      | 跨 run  |
| run       | 当前指一次入口调用；目标指一次持久任务，恢复创建新 attempt 而非新 run         | 任务生命周期 |
| turn      | 一次「用户消息→完整响应」；steering 属于原 turn，follow-up 开新 turn | 外层循环   |
| step      | 一次「模型调用→工具执行」；一个 turn 可包含多个 step                  | 内层循环   |
| tool call | 一次工具执行                                            | step 内 |

### 交互控制（turn 内的中途插入 vs 新 turn）

| 术语 | 定义 | 对应 loop 位置 |
| --- | --- | --- |
| steer（steering） | turn 内中途插入的用户消息，模型据此**重新生成**（不结束当前 turn） | 内层循环里 `_drain`，`continue` 同一 turn |
| follow-up | turn 正常结束后用户的新消息，**开启新 turn** | 内层结束后 `_drain`，下一轮外层迭代 |

> steer 是「同一 turn 内的重生成事件」，follow-up 是「新 turn 的起点」——见 [[runtime/运行总览]]。

### 记忆 / 状态

| 术语 | 定义 | 层级 |
| --- | --- | --- |
| session 树 | 会话的树形结构（节点带 parent_id，实时建树 = 增量存档，失败不丢） | 状态 |
| working memory | 当前有效模型视图、目标和显式工作数据；执行控制由 RunState 管理，不读取隐藏推理 | 记忆 L1 |
| episodic memory | 过去经历的事件（session 树落盘历史 + 事件索引） | 记忆 L2 |
| semantic memory | 事实 / 用户偏好 / 实体关系（动态事实） | 记忆 L3 |
| procedural memory | 如何做：长期偏好指令 / 执行规则 / 任务技能 | 记忆 L4 |
| knowledge | 静态资料（FAQ/文档），semantic 的静态扩展，独立录入 | 知识库 |
| RunState | 单次任务的控制阶段、活动 Agent、动作与预算 | 执行状态 |
| Checkpoint | 精确关联资源版本、历史位置、激活技能和动作记录的恢复快照 | 恢复 |
| Cognition | 组合 Memory、Knowledge 和 Procedural 的可选能力，不强制初始化全部组件 | 认知门面 |

> CoALA 分类描述认知作用，不决定物理包和表。Session 活跃视图参与 Working，历史可作为 Episodic 来源；落盘的检查点不自动属于 Episodic。详见 [[cognition/记忆总览]]。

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

这里 10 点是**恢复已有会话后继续对话**：9 点的 turn 已经完成，10 点开始新 turn。当前失败续跑可能通过另一次入口调用继续未完成 turn；目标中恢复同一持久 run 是新的执行尝试，不等于创建新的任务 run。新的任务才创建新 run，具体身份及恢复契约见 [[runtime/运行总览]]。包含关系不能理解为始终严格的套娃。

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

耗时与 span 层级均为解释用示意，省略存储、Hook 等开销；并行操作的耗时不能直接相加。trace_id 与 run 的标识通过关联建立，不要求取同一个值。上图是解释用的追踪形状，不是对当前 tracing 输出的保证。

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

- [[agent/Agent总览]] [[runtime/运行总览]] [[模型总览]] [[消息总览]] [[会话总览]] [[存储总览]]
- [[检索总览]] [[工具总览]] [[cognition/记忆总览]] [[护栏总览]] [[观测总览]] [[编排总览]] [[评估总览]]

<!-- 注：sec_agent_harness / pi_agent_loop / rag 对应 docs/diagrams 下的 excalidraw 图表，可视需要建立文字笔记 -->
