"""评估执行器：`run_case()`（跑一个）+ `evaluate()`（批量跑 + 打分）。

**复用 runtime，不写第二套执行循环**——评估要测的是「生产路径的行为」。

单个 case 的流程（见 docs/notes/SecGoferAgent/evaluation/runner.md）：

```text
① agent = agent(case) if callable else agent
② bus 订阅 retrieve_completed 收集证据文本
③ 独立 session（不复用历史）
④ await agent.run(case.task, ...)
⑤ CaseRun(output / tool_calls / retrieval_context / model_calls / duration)
⑥ for metric: measure → CaseEvaluation
```
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from sec.evaluation.dataset import Case, CaseRun, Dataset
from sec.evaluation.metric import Metric, MetricResult
from sec.evaluation.remedy import Correction, Remedy
from sec.evaluation.report import CaseEvaluation, EvaluationReport
from sec.runtime.hooks import Event, EventBus

if TYPE_CHECKING:
    from sec.agent.agent import Agent
    from sec.cognition.api import Cognition
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.runtime.runner import RunResult
    from sec.storage.session_store import SessionStore


__all__ = ["AgentSelector", "evaluate", "run_case"]

type AgentSelector = "Agent | Callable[[Case], Agent]"


async def run_case(
    case: Case,
    *,
    settings: Settings,
    agent: Agent | Callable[[Case], Agent],
    store: SessionStore | None = None,
    cognition: Cognition | None = None,
    provider: ModelProvider | None = None,
    metrics: Sequence[Metric] = (),
    remedies: Sequence[Remedy] = (),
    max_attempts: int = 1,
) -> CaseRun:
    """跑**一个** case，返回动态结果。

    公开导出的理由：写 metric 之前得先知道 Agent 输出什么。

    `provider` 让评估可以在 CI 里跑（假模型 / 本地模型），不必持有 API key。

    **自愈**（`max_attempts > 1` 且给了 `metrics` + `remedies`）：跑完打分，
    若不过就让 `Remedy` 提一条纠正，用 `user_messages` 注入后**续跑同一个 session**。
    只影响这一次 run——不改 `Agent.instructions`。
    """
    from sec.storage.session_store import SessionStore as _SessionStore

    resolved = agent(case) if callable(agent) else agent
    store = store or _SessionStore("in_memory")

    bus = EventBus()
    retrieved: list[str] = []

    def _collect(event: object, _ctx: object = None) -> None:
        # `EventBus.dispatch` 传 (event, ctx)；这里只要 event
        documents = getattr(event, "documents", ())
        retrieved.extend(documents)

    bus.on(Event.RETRIEVE_COMPLETED, _collect)

    started = time.monotonic()
    error: str | None = None
    result: RunResult | None = None
    attempts = max(1, max_attempts)
    session_id: str | None = None
    # 自愈的纠正作为**新 turn** 的输入（不是 steering）：
    # steering 会在当前 turn 的内层被消费，导致模型把已经答错的内容再答一遍。
    turn_task = case.task

    for attempt in range(attempts):
        try:
            result = await resolved.run(
                turn_task,
                settings=settings,
                store=store,
                cognition=cognition,
                bus=bus,
                provider=provider,
                session_id=session_id,
            )
        except Exception as exc:  # noqa: BLE001 — 单 case 失败不中断整批
            error = f"{type(exc).__name__}: {exc}"
            break
        error = None
        assert result is not None  # 上面 try 成功才会有 result
        if attempt + 1 >= attempts or not metrics or not remedies:
            break
        partial = await _score(_to_case_run(result, case, retrieved, started, error), metrics)
        if partial.passed:
            break
        correction = _first_correction(remedies, case, result, partial, retrieved)
        if correction is None:
            break
        session_id = result.session_id
        if session_id is None:
            break
        turn_task = correction.message

    duration_ms = (time.monotonic() - started) * 1000

    if result is None:
        return CaseRun(
            case=case,
            retrieval_context=tuple(retrieved),
            duration_ms=duration_ms,
            error=error,
        )

    return _to_case_run(result, case, retrieved, started, error)


async def evaluate(
    dataset: Dataset,
    metrics: Sequence[Metric],
    *,
    settings: Settings,
    agent: Agent | Callable[[Case], Agent],
    store: SessionStore | None = None,
    cognition: Cognition | None = None,
    provider: ModelProvider | None = None,
    max_concurrency: int = 4,
    on_case: Callable[[CaseEvaluation], None] | None = None,
) -> EvaluationReport:
    """并发跑完整数据集并打分。

    **每个 case 独立 store**（默认 `in_memory`）：评估是离线批处理，
    不追求与生产存储一致，但必须互不污染。
    """
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be >= 1")

    semaphore = asyncio.Semaphore(max_concurrency)
    started = time.monotonic()

    async def _one(case: Case) -> CaseEvaluation:
        async with semaphore:
            run = await run_case(
                case,
                settings=settings,
                agent=agent,
                store=store,
                cognition=cognition,
                provider=provider,
            )
            evaluation = await _score(run, metrics)
            if on_case is not None:
                on_case(evaluation)
            return evaluation

    results = await asyncio.gather(*(_one(c) for c in dataset.cases))
    return EvaluationReport(
        dataset=dataset.name,
        results=tuple(results),
        duration_ms=(time.monotonic() - started) * 1000,
    )


async def _score(run: CaseRun, metrics: Sequence[Metric]) -> CaseEvaluation:
    """跑全部指标；**指标本身失败不中断**（返回 0 分 + reason）。"""
    outcomes = []
    for metric in metrics:
        try:
            outcomes.append(await metric.measure(run))
        except Exception as exc:  # noqa: BLE001 — 与 MetricResult 的契约一致
            outcomes.append(
                MetricResult(
                    metric=getattr(metric, "name", type(metric).__name__),
                    score=0.0,
                    reason=f"metric 执行失败: {type(exc).__name__}: {exc}",
                )
            )
    tokens = sum(
        (c.usage.input_tokens or 0) + (c.usage.output_tokens or 0) for c in run.model_calls
    )
    return CaseEvaluation(
        case_id=run.case.id,
        output=run.output,
        metrics=tuple(outcomes),
        error=run.error,
        tokens=tokens,
        duration_ms=run.duration_ms,
    )


def _collect_tool_calls(result: RunResult) -> tuple[str, ...]:
    """从消息树里提取工具名（按调用顺序，保留重复）。"""
    names: list[str] = []
    for message in result.messages:
        for tool_use in getattr(message, "tool_uses", ()) or ():
            name = getattr(tool_use, "name", None)
            if name:
                names.append(name)
    return tuple(names)


def _to_case_run(
    result: RunResult,
    case: Case,
    retrieved: list[str],
    started: float,
    error: str | None,
) -> CaseRun:
    return CaseRun(
        case=case,
        output=result.final.text if result.final is not None else "",
        tool_calls=_collect_tool_calls(result),
        retrieval_context=tuple(retrieved),
        model_calls=result.model_calls,
        duration_ms=(time.monotonic() - started) * 1000,
        error=error,
    )


def _first_correction(
    remedies: Sequence[Remedy],
    case: Case,
    result: RunResult,
    evaluation: CaseEvaluation,
    retrieved: list[str],
) -> Correction | None:
    """按顺序问每个 `Remedy`，第一个给出纠正的胜出。"""
    run = CaseRun(
        case=case,
        output=result.final.text if result.final is not None else "",
        tool_calls=_collect_tool_calls(result),
        retrieval_context=tuple(retrieved),
        model_calls=result.model_calls,
    )
    for remedy in remedies:
        correction = remedy.propose(case, run, evaluation)
        if correction is not None:
            return correction
    return None
