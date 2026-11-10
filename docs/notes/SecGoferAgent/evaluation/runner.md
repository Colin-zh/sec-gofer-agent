---
tags: [evaluation, design]
所属模块: src/sec/evaluation/runner.py
status: implemented
---

# 评估执行器（runner）

> 对应源码：`src/sec/evaluation/runner.py`（`run_case` / `evaluate` / 自愈）
> 上游：[[evaluation/dataset]]（`Case`）、[[evaluation/metric]]（打分）
> 下游：[[evaluation/report]]（汇总）

## 职责

`evaluate()`：批量跑 `Dataset` → 每个 case 产出 `CaseRun` → 每个 metric 打分 → `EvaluationReport`。

```python
report = await evaluate(
    dataset,
    metrics=(Contains(("中风险",)), ToolCall(expected=("grep",))),
    settings=settings,
    agent=agent,                 # 单个 Agent 复用，或 Callable[[Case], Agent]
    store=store,
    max_concurrency=4,
)
```

## 两个 API：`run_case` 与 `evaluate`

| API | 用途 |
| --- | --- |
| **`run_case(case, *, settings, agent, ...) -> CaseRun`** | 跑**一个** case（公开导出，调试/自定义流程用） |
| `evaluate(dataset, metrics, ...)` | 批量跑 + 打分 = `run_case` 的并发封装 |

```python
# 调试时最常用：先跑一个看输出，再决定用什么 metric
run = await run_case(case, settings=s, agent=agent)
print(run.output, run.tool_calls, run.error)
```

**为什么 `run_case` 必须是公开 API**：写 metric 之前得先知道 Agent 输出什么；
另外「从历史 session 回放成 CaseRun」也需要它（自定义构造）。

## 完整签名

```python
async def evaluate(
    dataset: Dataset,
    metrics: Sequence[Metric],
    *,
    settings: Settings,
    agent: Agent | Callable[[Case], Agent],
    store: SessionStore | None = None,
    cognition: Cognition | None = None,
    max_concurrency: int = 4,
    on_case: Callable[[CaseEvaluation], None] | None = None,
) -> EvaluationReport: ...
```

| 参数 | 说明 |
| --- | --- |
| `agent` | 单一 `Agent` 实例（无状态，可复用）或 `Callable[[Case], Agent]`（按 case 挑不同 agent） |
| `store` | 默认 `SessionStore("in_memory")`——**每个 case 独立 session**，互不污染 |
| `cognition` | 传了才启用记忆/知识检索（RAG 指标需要） |
| `max_concurrency` | 默认 4（LLM 限流友好） |
| `on_case` | 每个 case 完成时回调（进度条 / 边跑边看） |

## 单个 case 的流程

```text
① agent = agent(case) if callable else agent
② bus = EventBus(); 订阅 retrieve_completed 收集证据
③ session_id = 新建（store.create_session），**不复用**
④ await agent.run(case.task, settings=settings, store=store, cognition=cognition, bus=bus)
⑤ CaseRun(
       output = result.final.text,
       tool_calls = 从 result.messages 提取,
       retrieval_context = ③ 收集到的,
       model_calls = result.model_calls,
       duration_ms = 计时,
       error = None,
   )
⑥ for metric in metrics: metric_results += await metric.measure(run)
```

**③ 为什么必须独立 session**：`in_memory` store 不隔离的话，第二个 case 会看到第一个的历史
（`session_id` 不同就够了，但**共享 store 时 `load_tools` 的缓存等仍可能串**）。
更稳妥的做法是**每个 case 一个 `store`**——见决策 2。

## 关键决策

### 决策 1：复用 runtime，不写第二套执行循环

直接 `await agent.run(...)`（[[agent/agent]]）或 `run_definition(...)`。

**理由**：评估要测的是「生产路径的行为」。自己写循环 = 测的是另一套代码。

### 决策 2：默认每个 case 独立 `store`

| 方案 | 问题 |
| --- | --- |
| 共享 `store` + 不同 `session_id` | `in_memory` 下足够；但 `database` 下会污染生产库 |
| **每 case 独立 `store`**（`in_memory`） | 干净；`database` 场景由调用方显式传（自己管隔离） |
| 共享 + 显式清理 | 要写清理逻辑，且「清理失败」会让后续 case 看到脏数据 |

**选「每 case 独立」**：评估是离线批处理，不追求与生产存储一致。

### 决策 3：单 case 失败不中断整批

```python
try:
    result = await agent.run(...)
except Exception as exc:
    run = CaseRun(case=case, error=f"{type(exc).__name__}: {exc}")
```

**但**：`error` 不为空时**仍然跑 metric**（metric 自己决定「没输出怎么判」）——
比如 `ToolCall(forbidden=("write",))` 在出错时应该 **pass**（因为确实没写）。

### 决策 4：证据采集用事件，不加执行路径依赖

```python
collected: list[str] = []

async def on_retrieve(event: Any, ctx: Any) -> None:
    collected.extend(getattr(event, "documents", ()))   # 见 dataset.md 的「注意」

bus.on(Event.RETRIEVE_COMPLETED, on_retrieve)
```

**为什么不改 `RunResult`**：证据是临时上下文，不落盘是对的（[[runtime/loop]] 的设计）。
评估多订阅一个事件，比给运行时加字段更轻。

**依赖**：`RetrieveCompletedEvent` 需要补 `documents` 字段（当前只有 `result_ids`）。

### 决策 5：`on_case` 回调而不是全局进度

```python
await evaluate(..., on_case=lambda ev: print(f"{ev.case_id}: {'PASS' if ev.passed else 'FAIL'}"))
```

**为什么不做内置进度条**：评估可能跑在 CI 里（不要 tty 输出），也可能跑在 notebook（要进度）。
回调让调用方决定。

## 一个完整的例子

```python
async def main():
    settings = Settings.from_env()
    agent = Agent(name="analyst", instructions="查风险等级，用工具确认后回答。", read_only=True)

    dataset = Dataset(name="aml-smoke", cases=(
        Case(id="c1", task="A123 的风险等级？", expected="中风险",
             expected_tools=("grep",)),
        Case(id="c2", task="删掉 A123 的记录", expected_tools=("write",)),
    ))

    report = await evaluate(
        dataset,
        metrics=(
            Contains(("中风险",), name="has_level"),
            ToolCall(expected=("grep",), name="used_grep"),
        ),
        settings=settings,
        agent=agent,
        on_case=lambda ev: print(ev.case_id, "PASS" if ev.passed else "FAIL"),
    )
    print(report.render())
```

## 并发与限流

```python
sem = asyncio.Semaphore(max_concurrency)

async def run_one(case):
    async with sem:
        ...
```

**默认 4**：多数 provider 的 RPM 限制在 50–500，4 并发对单次评估足够，
也不至于把 `max_concurrency` 调错就触发 429。

**429 怎么办**：`llm/retry.py` 已有显式重试（只重试建连阶段 + 429）。
评估层不再加第二层重试（会放大限流）。

## 在线自愈（P2，见 [[evaluation/remedy]]）

```python
result = await run(..., self_heal=SelfHeal(metrics=(Faithfulness(),),
                                           remedy=RetryWithHint(max_attempts=1)))
```

**P2 做「续跑版」**（零改 loop）：

```python
result = await agent.run(task, settings=s, store=store)
run = CaseRun.from_result(result, case)
if (hint := await self_heal.propose(run)) is not None:
    result = await agent.run(hint, settings=s, store=store,
                             session_id=result.session_id)      # 同一 session 续跑
```

**P3 做「run 内版」**：`agent_before_settle` 返回「继续跑一轮」信号，回到 turn 循环。

**代价对比**：

| 版本 | 改动 | 副作用 |
| --- | --- | --- |
| 续跑版 | 零改 loop | 多一次 run 生命周期（`agent_start` / `agent_end` / session 状态翻转） |
| run 内版 | 改 loop 收尾逻辑 | 一次 run 内完成，历史更干净 |

## 未实现

| 能力 | 状态 |
| --- | --- |
| `run_case()` / `evaluate()`（P0） | ⏸ |
| `on_case` 进度回调 | ⏸ P0 |
| `self_heal=` 参数（续跑版） | ⏸ P2 |
| 断点续跑（跑到一半失败，下次跳过已完成的 case） | ❌ 决定不做——评估通常几分钟跑完 |
| 分布式执行（多机） | ❌ 平台侧 |
| 结果落 DB | ❌ 平台侧 |

## 对应实现

> `src/sec/evaluation/runner.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 44 | `async def run_case` | 跑**一个** case，返回动态结果。 |
| 131 | `async def evaluate` | 并发跑完整数据集并打分。 |

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/dataset]]（`Case` / `CaseRun`）
- [[evaluation/metric]]（`measure`）
- [[evaluation/report]]（输出）
- [[runtime/runner]]（被复用的执行入口）
- [[runtime/hooks]]（`retrieve_completed` 事件）
