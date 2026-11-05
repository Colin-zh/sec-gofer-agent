---
tags: [agent, design, runner]
所属模块: src/sec/agent/runner.py
---

# 运行编排器设计

> 对应源码：`src/sec/agent/runner.py`

## 职责（先看这个）

**runner = 一次完整运行的「总管」**：组装依赖 → 恢复/创建 [[session]] → 执行 [[loop]] → 持久化会话 → 收尾返回。

```python
result = await run(
    provider=provider,          # 模型
    registry=registry,          # 工具
    system_prompt="你是助手",
    task="北京几度？",
    session_id="s1",            # 可选：有则恢复会话，无则新建
    context_manager=cm,         # 可选：显式传入；否则从 settings 构建（若开启压缩）
    memory=memory,              # 可选：传入则每 turn 前检索记忆证据注入（不落盘）
    procedural=procedural,      # 可选：独立加载文件规则、选中技能到 system 上下文
    procedural_context=context, # 用户/工作区/相关路径/选中技能名称
    bus=bus,                    # 事件总线（可选）
)
result.final        # 最终 assistant 消息
result.session_id   # 会话 id（下次续跑传入）
```

## 核心抽象（重点代码 + 说明）

### 1. RunResult：运行结果

```python
@dataclass(frozen=True, slots=True)
class RunResult:
    messages: list[AnyMessage]              # 完整消息历史
    final: AssistantMessage | None = None   # 最终 assistant 消息
    session_id: str | None = None           # 会话 id（续跑用）
    model_calls: tuple[ModelCallRecord, ...] = ()  # 全部 LLM 调用（含主对话）
    session_totals: SessionTotals | None = None  # 会话累计用量（跨 run 持久化）
    # aux_usage: 辅助调用（排除 chat），属性派生
```

### 2. run：组装 + 会话恢复 + 执行 + 状态收尾

```python
async def run(settings, registry, system_prompt, task,
              max_steps=None, bus=None, provider=None,
              session_id=None, store=None, context_manager=None, memory=None,
              procedural=None, procedural_context=None):
    store = store or create_store(settings)
    # 0. 构建上下文管理器（显式传入优先，否则从 settings 构建——若开启压缩）
    if context_manager is None and settings.context_compression:
        context_manager = _build_context_manager(settings, provider)
    # 1. 恢复/创建会话（run 开始）
    if session_id:
        snapshot = await store.load(session_id)
        session = Session.from_snapshot(snapshot) if snapshot else Session(id=session_id)
    else:
        session = Session(id=uuid4().hex)
        await store.create_session(session.id)
    session.transition(SessionStatus.RUNNING)

    # 2. 执行 loop（loop 内每条消息实时 append 到树 + 落盘）
    messages = await run_loop(
        ..., session=session, store=store, context_manager=context_manager,
        memory=memory, procedural=procedural, procedural_context=procedural_context,
    )

    # 3. 状态收尾（消息已在 loop 内实时落盘，runner 不再批量持久化）
    session.transition(SessionStatus.DONE)
    await store.update_status(session.id, str(session.status))   # 异常→FAILED 同样
```

**职责分工**：runner 派发 run 级事件 + 会话生命周期（恢复 → RUNNING → DONE/FAILED）；loop 负责 turn/model/tool 级事件 + **消息实时落盘**（每条 append 到树 + store）。

**文件行为资源**：run 接收独立的 procedural / procedural_context，透传给 loop。未配置保持原行为；只提供 context 而未提供 Procedural 时拒绝运行。适用文件加载或预算失败会标记会话 FAILED 并向调用方抛出 ProceduralError，不默默丢弃规则。续跑会重新加载文件，详见 [[procedural]]。

**行为资源维护**：`procedural_maintainer` 与正整数 `procedural_maintenance_threshold` 显式开启自动维护，要求同时提供 procedural 与用户绑定的 procedural_context。监听现有 turn_end，按独立的 Procedural 待处理完整 turn 计数；与 Semantic 的阈值、进度、失败状态分离。`RunResult.procedural_maintenance` 返回报告 tuple。自动维护失败保留已完成回答/DONE，明确返回失败报告，同 run 不反复尝试，监听器在 finally 注销；显式维护仍由 [[procedural]] 提供。`user_id` 是唯一身份入口：会话归属 / 记忆 scope / procedural 用户全部由它派生；若 `ProceduralContext.user_id` 显式传入且与 `run(user_id=)` 不一致，执行前报错（不静默覆盖，也不消耗模型调用）。

### 3. loop 接 session + store（实时建树）

```python
async def run_loop(..., session, store, context_manager=None,
                   procedural=None, procedural_context=None):
    # 每条消息 append 到 session 树（内存）+ store（落盘）
    # 给模型时 session.history() 重建（含 firstKeptEntryId 跳过）
```

首次 run：创建 Session，loop 追加用户 task；恢复 run：从快照恢复 Session，loop 通过 session.history() 获取活跃历史。system 与行为资源由 ContextManager 组装，不存入树；FAILED 续跑跳过第一次重复用户消息。

### 4. 导入与模块依赖

runner 的 Provider、Procedural 类型和其他依赖全部在模块头部导入，不使用 TYPE_CHECKING 或函数内 import。Provider 实例仍按 settings.provider 选择，不因头部导入而自动创建。运行时 get_type_hints(run) 可解析公开参数类型，与 [[loop]] 保持一致。

## 关键决策

### 决策 1：实时建树（每条消息增量 append 落盘），而非 run 级/step 级快照

| 方案 | 思路 | 落盘成本 | 失败丢消息 | loop 职责 |
| --- | --- | --- | --- | --- |
| A. run 级保存 | run 结束一次性 append | O(N) | ❌ 丢（中间态裸奔） | 纯 |
| B. step 级全量快照 | 每步序列化整个列表 | ❌ O(N²) | ✅ 不丢 | 纯 + 埋多个快照点 |
| C. 实时建树（pi） | 每条消息增量 INSERT 落盘 | ✅ O(N) | ✅ 不丢 | 碰树 |

**选择 C**。每条消息一条 INSERT（增量，O(N)），失败不丢；比 B 的全量快照（O(N²)）高效一个量级，且不需管理快照链。代价：loop 碰树（放弃「loop 保持纯」）。

### 决策 2：session_id 参数（有则恢复，无则新建）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 每次新建 | 无状态 | 简单 | 无法续跑 |
| B. session_id 恢复 | 传 id 则 load，无则新建 | 支持续跑 | 调用方管 id |

**选择 B**。`session_id` 可选，`result.session_id` 返回（调用方保存后下次传入续跑）。

### 决策 3：重试在 provider 层，runner 不承接

重试由 provider 层（SDK `max_retries`）承接，runner 只在最终失败时把状态置 FAILED 并尽量持久化。

### 决策 4：context_manager 从 settings 构建（显式传入优先）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 只显式传入 | run 收 context_manager 参数 | 灵活可测 | 每次都要手动构建 |
| B. 只从 settings 构建 | run 内部自动构建 | 开箱即用 | 不可替换（测试难） |
| C. 显式优先 + settings 兑底 | 传了用传的，否则从 settings 构建 | 灵活 + 开箱即用 | 多一层判断 |

**选择 C**。`context_manager=None` 且 `settings.context_compression=True` 时自动构建；显式传入用于测试/自定义。

构建逻辑：`compression_threshold`（比例 0.8）× `context_window_tokens` 换算绝对 token，summarizer 用 `LlmSummarizer(provider)`（调 LLM 摘要）。

### 决策 5：压缩在 loop 内直接操作树（summary 节点 append + firstKeptEntryId）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. loop 内操作树 | 压缩时 append summary 节点 + 填 first_kept_id + 落盘 | 实时、不丢 | loop 依赖 Session |
| B. runner 持久化阶段填充 | run 结束识别 SummaryMessage + 填 first_kept_id | loop 纯 | 需消息列表保留旧消息（延迟建树） |

**选择 A**（实时建树）。压缩时 summary 节点立即 append 到树（parent=当前 leaf）+ firstKeptEntryId=cut + 落盘；旧消息已在树上（实时建树），无需延迟建树保留。

### 决策 6：断点续跑 = FAILED 检测 + resume_turn（树 = checkpoint，见 [[session]] 核心机制）

| 方案 | 恢复动作 | 依赖 | 复杂度 |
| --- | --- | --- | --- |
| A. 独立 checkpoint | 每步快照执行状态 | checkpoint_store | O(N²) 快照压力 |
| B. 树 = checkpoint + resume_turn | 重新调模型（turn 级） | 实时建树 + FAILED | 简单 |

**选择 B**。实时建树已落盘所有消息（每条 = 增量存档），active_leaf 标记进度，status=FAILED 标记崩溃；恢复 = 检测 FAILED → `resume_turn=True`（跳过重复 user 消息）→ 重新调模型。**无需独立 checkpoint**（树之外无状态）。

```
崩溃 → session.status = FAILED（异常处理置位）
恢复 run(session_id)：
  检测 FAILED → resume_turn=True
  → loop 跳过「append user(task)」（user 已在树上）
  → 直接调模型（history 复用树，含崩溃前的 assistant/tool）
```

## 参考分析（开源框架）

| 框架 | 运行编排 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源） | run → turn 生命周期 + 事件 | run 级生命周期、事件边界 |
| **OpenAI Agents SDK** | `Runner.run()` + Session 持久化 | 编排 + 会话恢复 |
| **LangChain** | BaseChatMessageHistory | 历史加载/保存 |

本设计对齐 pi 的 run 级生命周期 + OpenAI Agents SDK 的会话恢复语义。

## 中断（`run(cancel=...)`）

```python
async def run(..., cancel: threading.Event | None = None) -> RunResult:
```

- `cancel.set()` → loop 在边界检查 → 补 tool_result → 结束
- `except asyncio.CancelledError` 单独处理（`BaseException`，`except Exception` 捕不到）→ `SessionStatus.CANCELLED`
- `RunResult.cancelled: bool` 让调用方区分「正常结束」与「被中断」
- 续跑条件包含 `CANCELLED`（`run(session_id=...)` 可恢复）

## 相关

- [[session]]（会话树，恢复/持久化）
- [[session_store]]（持久化）
- [[loop]]（主循环，接 initial_messages + context_manager）
- [[state]]（状态机，RUNNING/DONE/FAILED）
- [[context]]（压缩，从 settings 构建）
- [[hooks]]（EventBus + run 级事件）
- [[运行总览]]
