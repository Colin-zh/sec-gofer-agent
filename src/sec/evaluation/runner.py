"""评估执行器：`run_sample()`（跑一个）+ `evaluate()`（批量跑 + 打分）。

**复用 runtime，不写第二套执行循环**——评估要测的是「生产路径的行为」。

设计文档：docs/notes/SecGoferAgent/evaluation/指标清单.md

```text
① agent = agent(sample) if callable else agent
② bus 订阅 retrieve_completed 收集证据文本
③ 独立 session（不复用历史）
④ await agent.run(sample.user_input, ...)
⑤ 填 SingleTurnSample(response / retrieved_contexts) + 派生 MultiTurnSample(工具轨迹)
⑥ for metric: 内省 required_columns → ascore(**columns) → CaseEvaluation
```
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from sec.evaluation.eval_config import EvalConfig
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.remedy import Correction, Remedy
from sec.evaluation.report import CaseEvaluation, EvaluationReport
from sec.evaluation.sample import (
    AIMessage,
    EvaluationDataset,
    HumanMessage,
    MultiTurnSample,
    SampleRun,
    SingleTurnSample,
    ToolCall,
    ToolMessage,
)
from sec.evaluation.validation import validate_metrics
from sec.runtime.hooks import Event, EventBus

if TYPE_CHECKING:
    from sec.agent.agent import Agent
    from sec.cognition.api import Cognition
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.messages.message import AnyMessage
    from sec.runtime.runner import RunResult
    from sec.storage.session_store import SessionStore

__all__ = ["AgentSelector", "evaluate", "run_sample"]

type AgentSelector = "Agent | Callable[[SingleTurnSample], Agent]"


async def run_sample(
    sample: SingleTurnSample,
    *,
    settings: Settings,
    agent: Agent | Callable[[SingleTurnSample], Agent],
    store: SessionStore | None = None,
    cognition: Cognition | None = None,
    provider: ModelProvider | None = None,
    metrics: Sequence[Metric] = (),
    remedies: Sequence[Remedy] = (),
    max_attempts: int = 1,
    timeout_per_metric: float | None = None,
    eval_config: EvalConfig | None = None,
) -> SampleRun:
    """跑**一个**样本，返回填好的 `SampleRun`。

    `provider` 让评估可以在 CI 里跑（假模型 / 本地模型），不必持有 API key。
    `timeout_per_metric` 给每个指标一个上限（秒）；超时记 `status="error"`，
    **不会拖死整批**。默认 `None`（不限）——慢但正常的 judge 不该被误杀。

    **自愈**（`max_attempts > 1` 且给了 `metrics` + `remedies`）：跑完打分，
    若不过就让 `Remedy` 提一条纠正，用 `user_messages` 注入后**续跑同一个 session**。
    只影响这一次 run——不改 `Agent.instructions`。
    """
    from sec.storage.session_store import SessionStore as _SessionStore

    resolved = agent(sample) if callable(agent) else agent
    store = store or _SessionStore("in_memory")

    # 配置错就在入口炸（漏列 / 列名拼错 / 样本类型错配），
    # 不要让它变成一条 status="error" 的指标结果。
    validate_metrics((sample,), metrics)
    thresholds = dict(eval_config.thresholds) if eval_config is not None else {}

    bus = EventBus()
    retrieved: list[str] = []

    def _collect(event: object, _ctx: object = None) -> None:
        documents = getattr(event, "documents", ())
        retrieved.extend(documents)

    bus.on(Event.RETRIEVE_COMPLETED, _collect)

    started = time.monotonic()
    error: str | None = None
    result: RunResult | None = None
    attempts = max(1, max_attempts)
    session_id: str | None = None
    turn_task = sample.user_input or ""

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
        except Exception as exc:  # noqa: BLE001 — 单样本失败不中断整批
            error = f"{type(exc).__name__}: {exc}"
            break
        error = None
        assert result is not None  # 上面 try 成功才会有 result
        if attempt + 1 >= attempts or not metrics or not remedies:
            break
        run = _to_sample_run(result, sample, retrieved)
        partial = await _score(
            _columns_of_run(run),
            metrics,
            error=run.error,
            output=run.sample.response or "",
            timeout_per_metric=timeout_per_metric,
            thresholds=thresholds,
        )
        if partial.passed:
            break
        correction = _first_correction(remedies, run, partial)
        if correction is None:
            break
        session_id = result.session_id
        if session_id is None:
            break
        turn_task = correction.message

    duration_ms = (time.monotonic() - started) * 1000

    if result is None:
        return SampleRun(
            sample=replace(sample, response="", retrieved_contexts=tuple(retrieved)),
            conversation=None,
            duration_ms=duration_ms,
            error=error,
        )

    run = _to_sample_run(result, sample, retrieved)
    return replace(run, duration_ms=duration_ms)


async def evaluate(
    dataset: EvaluationDataset,
    metrics: Sequence[Metric],
    *,
    settings: Settings,
    agent: Agent | Callable[[SingleTurnSample], Agent],
    store: SessionStore | None = None,
    cognition: Cognition | None = None,
    provider: ModelProvider | None = None,
    max_concurrency: int = 4,
    on_case: Callable[[CaseEvaluation], None] | None = None,
    timeout_per_metric: float | None = None,
    eval_config: EvalConfig | None = None,
) -> EvaluationReport:
    """并发跑完整数据集并打分。

    **每个样本独立 store**（默认 `in_memory`）：评估是离线批处理，互不污染。

    - `SingleTurnSample`：先跑再评（`run_sample`），单轮指标消费 `run.sample`，
      多轮指标消费 `run.conversation`。
    - `MultiTurnSample`：预录会话，直接打分（不跑 agent）。

    入口先跑 `validate_metrics()`：漏列 / 列名拼错 / 单轮指标配多轮样本都会
    抛 `ValueError`（而不是静默出 0 分）。

    `timeout_per_metric`（秒）给每个指标一个上限；超时记 `status="error"`。
    """
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be >= 1")

    validate_metrics(dataset.samples, metrics)
    thresholds = dict(eval_config.thresholds) if eval_config is not None else {}

    semaphore = asyncio.Semaphore(max_concurrency)
    started = time.monotonic()

    async def _one(index: int, sample: SingleTurnSample | MultiTurnSample) -> CaseEvaluation:
        async with semaphore:
            if isinstance(sample, SingleTurnSample):
                run = await run_sample(
                    sample,
                    settings=settings,
                    agent=agent,
                    store=store,
                    cognition=cognition,
                    provider=provider,
                )
                evaluation = await _score(
                    _columns_of_run(run),
                    metrics,
                    case_id=str(index),
                    error=run.error,
                    output=run.sample.response or "",
                    tokens=_tokens(run),
                    duration_ms=run.duration_ms,
                    timeout_per_metric=timeout_per_metric,
                    thresholds=thresholds,
                )
            else:  # MultiTurnSample：预录会话，直接打分
                evaluation = await _score(
                    sample.to_dict(),
                    metrics,
                    case_id=str(index),
                    output="",
                    timeout_per_metric=timeout_per_metric,
                    thresholds=thresholds,
                )
            if on_case is not None:
                on_case(evaluation)
            return evaluation

    results = await asyncio.gather(*(_one(i, s) for i, s in enumerate(dataset.samples)))
    return EvaluationReport(
        dataset=dataset.name,
        results=tuple(results),
        duration_ms=(time.monotonic() - started) * 1000,
    )


async def _score(
    columns: dict,
    metrics: Sequence[Metric],
    *,
    case_id: str = "0",
    error: str | None = None,
    output: str = "",
    tokens: int = 0,
    duration_ms: float = 0.0,
    timeout_per_metric: float | None = None,
    thresholds: Mapping[str, float] | None = None,
) -> CaseEvaluation:
    """跑全部指标；**指标本身失败不中断**（返回 `status="error"` + reason）。"""
    outcomes: list[MetricResult] = []
    overrides = thresholds or {}
    for metric in metrics:
        cols = {c: columns.get(c) for c in metric.required_columns()}
        try:
            outcomes.append(
                _with_threshold(await _ascore(metric, cols, timeout_per_metric), overrides)
            )
        except TimeoutError:
            outcomes.append(
                MetricResult(
                    metric=getattr(metric, "name", type(metric).__name__),
                    value=0.0,
                    reason=f"指标超时（>{timeout_per_metric}s）",
                    status="error",
                    threshold=getattr(metric, "threshold", 0.5),
                )
            )
        except Exception as exc:  # noqa: BLE001 — 与 MetricResult 的契约一致
            outcomes.append(
                MetricResult(
                    metric=getattr(metric, "name", type(metric).__name__),
                    value=0.0,
                    reason=f"metric 执行失败: {type(exc).__name__}: {exc}",
                    status="error",
                    threshold=getattr(metric, "threshold", 0.5),
                )
            )
    return CaseEvaluation(
        case_id=case_id,
        output=output,
        metrics=tuple(outcomes),
        error=error,
        tokens=tokens,
        duration_ms=duration_ms,
    )


def _with_threshold(result: MetricResult, overrides: Mapping[str, float]) -> MetricResult:
    """把人配的阈值套到结果上（`EvalConfig.thresholds` 生效点）。

    用 `dataclasses.replace` 而不是改指标实例：指标对象在并发里是共享的，
    改实例会串味（一条样本的阈值覆盖另一条）。
    """
    override = overrides.get(result.metric)
    if override is None:
        return result
    return replace(result, threshold=override, threshold_explicit=True)


async def _ascore(
    metric: Metric,
    columns: dict,
    limit: float | None,
) -> MetricResult:
    """跑一个指标，可选时长上限（`asyncio.timeout` 会取消卡住的协程）。"""
    if limit is None:
        return await metric.ascore(**columns)
    async with asyncio.timeout(limit):
        return await metric.ascore(**columns)


def _columns_of_run(run: SampleRun) -> dict:
    """单轮列（`run.sample`）+ 多轮列（`run.conversation`）合并。"""
    columns = dict(run.sample.to_dict())
    if run.conversation is not None:
        columns.update(run.conversation.to_dict())
    return columns


def _tokens(run: SampleRun) -> int:
    return sum((c.usage.input_tokens or 0) + (c.usage.output_tokens or 0) for c in run.model_calls)


def _to_sample_run(
    result: RunResult,
    sample: SingleTurnSample,
    retrieved: list[str],
) -> SampleRun:
    """从 `RunResult` 填样本 + 派生多轮会话（含工具轨迹，不再丢参数）。"""
    filled = replace(
        sample,
        response=result.final.text if result.final is not None else "",
        retrieved_contexts=tuple(retrieved),
    )
    return SampleRun(
        sample=filled,
        conversation=_to_conversation(result.messages),
        model_calls=result.model_calls,
    )


def _to_conversation(messages: list[AnyMessage]) -> MultiTurnSample | None:
    """sec 消息 → ragas 风格消息（HumanMessage / AIMessage / ToolMessage）。"""
    from sec.messages.message import (
        AssistantMessage as SecAssistant,
    )
    from sec.messages.message import (
        ToolResultMessage as SecToolResult,
    )
    from sec.messages.message import (
        UserMessage as SecUser,
    )

    out: list[HumanMessage | AIMessage | ToolMessage] = []
    for m in messages:
        if isinstance(m, SecUser):
            out.append(HumanMessage(content=m.text))
        elif isinstance(m, SecAssistant):
            out.append(
                AIMessage(
                    content=m.text,
                    tool_calls=tuple(
                        ToolCall(name=t.name, args=dict(t.arguments)) for t in m.tool_uses
                    ),
                )
            )
        elif isinstance(m, SecToolResult):
            out.append(ToolMessage(content=m.text))
        # System / Summary / Evidence 消息 ragas 无对应物，跳过
    if not out:
        return None
    return MultiTurnSample(user_input=tuple(out))


def _first_correction(
    remedies: Sequence[Remedy],
    run: SampleRun,
    evaluation: CaseEvaluation,
) -> Correction | None:
    """按顺序问每个 `Remedy`，第一个给出纠正的胜出。"""
    for remedy in remedies:
        correction = remedy.propose(run, evaluation)
        if correction is not None:
            return correction
    return None
