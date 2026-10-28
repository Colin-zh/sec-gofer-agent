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
```

### 2. run：组装 + 会话恢复 + 执行 + 持久化

```python
async def run(settings, registry, system_prompt, task, *,
              max_steps=None, bus=None, provider=None,
              session_id=None, store=None, context_manager=None):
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

    # 2. 执行 loop（历史作为初始消息 + 上下文管理器）
    initial = session.history()
    messages = await run_loop(..., initial_messages=initial, context_manager=context_manager)

    # 3. 持久化新增消息 + 状态收尾
    new_entries = session.append_many(messages[len(initial):])
    if new_entries:
        session.version = await store.append(
            session.id, session.version, tuple(new_entries), session.active_leaf_id)
    session.transition(SessionStatus.DONE)
    await store.update_status(session.id, str(session.status))   # 状态落盘（异常→FAILED 同样）
```

**职责分工**：runner 派发 run 级事件（input / before_agent_start / agent_start / agent_before_settle / agent_end）+ **会话生命周期**（恢复 → RUNNING → 持久化 → DONE/FAILED）；loop 负责 turn/model/tool 级事件。

### 3. loop 接 initial_messages（恢复历史）

```python
async def run_loop(..., initial_messages=None):
    messages = list(initial_messages) if initial_messages else [Message.system(system_prompt)]
```

首次 run：`initial_messages=None` → 从 `[system]` 开始；恢复 run：传入 `session.history()`（已含 system）。

## 关键决策

### 决策 1：run 级持久化，step 级断点续跑后置

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. run 级保存 | run 结束一次性 append 批次 | 简单，loop 保持纯 | 崩溃丢中间状态 |
| B. step 级保存 | loop 每步同步 store | 崩溃可恢复中间状态 | loop 接 session，复杂 |

**选择 A（P2）**。中间状态恢复交给 [[checkpoint_store]]（后置）；P2 先实现「会话持久化闭环」（run 级）。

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

## 参考分析（开源框架）

| 框架 | 运行编排 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源） | run → turn 生命周期 + 事件 | run 级生命周期、事件边界 |
| **OpenAI Agents SDK** | `Runner.run()` + Session 持久化 | 编排 + 会话恢复 |
| **LangChain** | BaseChatMessageHistory | 历史加载/保存 |

本设计对齐 pi 的 run 级生命周期 + OpenAI Agents SDK 的会话恢复语义。

## 相关

- [[session]]（会话树，恢复/持久化）
- [[session_store]]（持久化）
- [[loop]]（主循环，接 initial_messages + context_manager）
- [[state]]（状态机，RUNNING/DONE/FAILED）
- [[context]]（压缩，从 settings 构建）
- [[hooks]]（EventBus + run 级事件）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
