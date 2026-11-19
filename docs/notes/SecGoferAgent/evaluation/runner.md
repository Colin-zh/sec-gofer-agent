---
tags: [evaluation, design]
所属模块: src/sec/evaluation/runner.py
status: implemented
---

# 评估执行器（runner）

> 对应源码：`src/sec/evaluation/runner.py`（`run_sample` / `evaluate` / 自愈）
> 上游：[[evaluation/dataset]]（样本）、[[evaluation/metric]]（打分）
> 下游：[[evaluation/report]]（汇总）

## 职责

`evaluate()`：批量跑 `EvaluationDataset` → 每个样本产出 `SampleRun` → 每个 metric 打分 → `EvaluationReport`。

```python
report = await evaluate(
    dataset,
    metrics=(ExactMatch(), StringPresence()),
    settings=settings,
    agent=agent,                 # 单个 Agent 复用，或 Callable[[SingleTurnSample], Agent]
    store=store,
    max_concurrency=4,
)
```

## 两个 API：`run_sample` 与 `evaluate`

| API | 用途 |
| --- | --- |
| **`run_sample(sample, *, settings, agent, ...) -> SampleRun`** | 跑**一个**样本（公开导出，调试/自定义流程用） |
| `evaluate(dataset, metrics, ...)` | 批量跑 + 打分 = `run_sample` 的并发封装 |

```python
# 调试时最常用：先跑一个看输出，再决定用什么 metric
run = await run_sample(sample, settings=s, agent=agent)
print(run.sample.response, run.sample.retrieved_contexts, run.error)
```

**为什么 `run_sample` 必须是公开 API**：写 metric 之前得先知道 Agent 输出什么。

## 单个样本的流程

```text
① agent = agent(sample) if callable else agent
② bus = EventBus(); 订阅 retrieve_completed 收集证据
③ 独立 session（默认 in_memory，不复用）
④ await agent.run(sample.user_input, settings=..., store=..., cognition=..., bus=...)
⑤ 填 SingleTurnSample(response / retrieved_contexts) + 派生 MultiTurnSample(工具轨迹)
⑥ for metric: 内省 required_columns → ascore(**columns) → CaseEvaluation
```

**自愈**（`max_attempts > 1` + `metrics` + `remedies`）：跑完打分，不过就让 `Remedy` 提纠正，
注入 `user_messages` 后**续跑同一 session**（只影响这一次 run，不改 `Agent.instructions`）。

## 关键决策（不变的部分）

- **复用 runtime，不写第二套执行循环**（测「生产路径的行为」）。
- **默认每个样本独立 store**（`in_memory`），互不污染。
- **单样本失败不中断整批**（`error` 进 `SampleRun`，仍跑 metric）。
- **证据采集用 `retrieve_completed` 事件**，不加执行路径依赖。
- **`on_case` 回调**而不是内置进度条。

## 对应实现

| 符号 | 说明 |
| --- | --- |
| `async def run_sample` | 跑**一个**样本，返回 `SampleRun`。 |
| `async def evaluate` | 并发跑完整数据集并打分。 |
| `_to_sample_run` | 从 `RunResult` 填样本 + 派生 `MultiTurnSample`（含工具轨迹，不再丢参数）。 |
| `_to_conversation` | sec 消息 → ragas 风格消息（HumanMessage / AIMessage / ToolMessage）。 |
| `_score` | 内省 `ascore` 签名取列 → `ascore(**columns)` → `CaseEvaluation`。 |

## 相关

- [[evaluation/repeats]]（重复采样：`pass@k` / `pass^k`，`run_eval(repeats=n)`）

- [[evaluation/评估总览]]（MOC）
- [[evaluation/dataset]]（样本模型）
- [[evaluation/metric]]（`ascore`）
- [[evaluation/report]]（输出）
- [[runtime/runner]]（被复用的执行入口）
- [[runtime/hooks]]（`retrieve_completed` 事件）
