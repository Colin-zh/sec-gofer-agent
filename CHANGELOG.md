# Changelog

本项目的所有重要变更记录于此。格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [0.1.0] - 2026-11-10

首个可用版本：可编程 Agent SDK（`sec`）。

### Added — 运行时

- 双层循环（turn / step）+ `run()` / `run_definition()` / `Agent.run()`
- 断点续跑：session 树 + `pending_turn_start()`，FAILED 会话可恢复
- 会话树形结构：`fork` / `clone` / compaction（summary 节点 + `firstKeptEntryId`）
- 中断：`cancel` → 未完成的 tool_use 补 `cancelled` 结果，session 转 `CANCELLED`
- `DispatchOutcome`：工具分派保证「tool_result 数量 == tool_use 数量」
- `Turn`：一次 `run_loop` 的运行时投影（交接/续跑只改这一个对象）

### Added — 多 Agent 编排

- `as_tool(agent)`：委托（父保留控制权，独立 session）
- `handoffs`：交接（转移控制权，共享 session），`max_handoffs` 上限 + 拒绝说明
- `HandoffRequest`（运行时意图）/ `HandoffRecord`（可序列化的审计事实）
- 四种模式的可运行示例：`examples/11_multi_agent_patterns.py`

### Added — 工具生态

- `@tool` 装饰器 + `ToolSpec` / `ToolAnnotations` 四维注解
- 7 个内置工具：`read` / `write` / `edit` / `bash` / `grep` / `ls` / `find`
- `LocalExecutor`（同进程）/ `IsolatedExecutor`（子进程，可硬停）
- **MCP**（主依赖）：`McpClient.stdio/sse/http` 三种传输，目录 revision 漂移检测，
  惰性重连，三类失败区分（`McpError` / `CatalogDriftError` / `OutcomeUnknownError`）
- 技能（渐进式披露）：`SKILL.md` + `load_skill` + `read_skill_file`

### Added — 认知能力

- `Cognition` 门面：`memory` / `knowledge` / `procedural` 可选组合
- 记忆：语义（向量）/ 情节（事件链）/ 门控 / 冲突 / 合并 / 维护
- 知识：文档 → 分块 → 向量 + 关键词双索引 → 混合检索
- 程序记忆：`UserProfile` / `ExecutionRules` / `SkillSource` / 仓库版本
- 检索：BM25（SQLite FTS5 / Postgres `ts_rank_cd`）+ 向量 + RRF 融合 + 重排

### Added — 护栏与观测

- `Guardrails`：32 个内置 validator + preset + HITL（`approve` / `deny`）
- 观测：14 个指标 + `TraceRecorder`（三级 parent span）+ `UsageLedger`（9 类 `CallKind`）
- OTel 桥接：`attach(bus)` 一体挂载（`gen_ai.*` 语义约定）

### Added — 评估（`evaluation/`）

- P0 离线指标：`ExactMatch` / `Contains` / `Regex` / `ToolCall`（不调 LLM）
- P1 LLM 指标：`GEval` / `Faithfulness` / `AnswerRelevancy`
- P2 RAG 指标：`ContextPrecision`（MAP）/ `ContextRecall`
- `run_case()` / `evaluate()` / `Report.render()` / `ReportDiff`
- 自愈：`Remedy` 协议 + `RetryWithHint` / `ReRetrieve` / `Escalate` + `max_attempts`
- 成本与不变性：`CostProfile` + Pareto 前沿、`Invariance`
- 实验边界：`HarnessBounds` / `EvalConfig` / `check_diff` 三态判定

### Added — Harness

- `load_all()` / `load_agent()` / `save()` / `diff()`：Agent 作为可版本化目录
- 内置示例：`src/sec/harness/{code-reviewer,fixer}`（含 handoff 连线）

### Added — 持久化与多租户

- `AgentDefinition` + `AgentBindings`（`ResourceRef`）+ `RuntimePolicy`
- `SessionStore`（SQLite / Postgres，惰性建表）
- 多租户：`user_id` 唯一入口，`SearchFilters.scopes`，`ScopedRepoStore`

### Added — 文档与教程

- 132 篇设计文档（`docs/notes/SecGoferAgent/`，20k+ 行，严格双链校验）
- 14 课教程（`tutorial/`）+ 12 个可运行示例（`examples/`）
- CI 门禁：ruff / pyright（src + tutorial + examples）/ pytest / 文档一致性 / 导包卫生

### 已知限制

- 单机持久化，不做多 worker 抢占（`runtime/{state,checkpoint,actions}` / `storage/run_store` 已决策不做）
- `ResourceRef.version` 显式拒绝非默认值（无版本索引，不静默忽略）
- 8 类包级分层取舍已登记在 `scripts/check_deps.py`（详见架构文档 §2.2）
- RSI 的 `propose()` / promote / 回滚属平台侧，SDK 只给边界机制

[Unreleased]: https://github.com/Colin-zh/sec-gofer-agent/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Colin-zh/sec-gofer-agent/releases/tag/v0.1.0
