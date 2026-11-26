"""评估执行器：`run_sample()`（跑一个）+ `evaluate()`（批量跑 + 打分）。

**复用 runtime，不写第二套执行循环**——评估要测的是「生产路径的行为」。

设计文档：docs/notes/SecGoferAgent/evaluation/指标清单.md

```text
① agent = agent(sample) if callable else agent
② bus 订阅 retrieve_completed 收集证据文本
③ 独立 session（不复用历史）
④ await agent.run(sample.user_input, ...)
⑤ 填 LLMTestCase(response / retrieved_contexts) + 派生 ConversationalTestCase(工具轨迹)
⑥ for metric: 内省 required_columns → ascore(**columns) → CaseEvaluation
```
"""

from __future__ import annotations

import asyncio
import time
import typing as t
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from sec.config import current_settings
from sec.evaluation.classifiers import (
    ClassificationResult,
    Classifier,
    validate_classifiers,
)
from sec.evaluation.eval_config import EvalConfig
from sec.evaluation.metrics._llm import metered_tokens, reset_token_meter
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.remedy import Correction, Remedy
from sec.evaluation.report import CaseEvaluation, EvaluationReport
from sec.evaluation.sample import (
    ConversationalTestCase,
    EvaluationDataset,
    LLMTestCase,
    RetrievedContext,
    SampleRun,
    ToolCall,
    flatten_context_columns,
)
from sec.evaluation.validation import validate_metrics
from sec.observability.attach import attach
from sec.observability.tracing import TraceRecorder
from sec.runtime.hooks import Event, EventBus
from sec.utils.aio import run_sync

if TYPE_CHECKING:
    from sec.agent.agent import Agent
    from sec.agent.definition import AgentDefinition
    from sec.cognition.api import Cognition
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.messages.message import AnyMessage
    from sec.observability.tracing import Span
    from sec.runtime.runner import RunResult
    from sec.storage.session_store import SessionStore

__all__ = ["AgentSelector", "evaluate", "run_sample"]

type AgentSelector = "Agent | Callable[[LLMTestCase], Agent]"


async def run_sample(
    sample: LLMTestCase,
    *,
    agent: Agent | Callable[[LLMTestCase], Agent],
    settings: Settings | None = None,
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
    settings = settings or current_settings()
    store = store or _SessionStore("in_memory")

    # 配置错就在入口炸（漏列 / 列名拼错 / 样本类型错配），
    # 不要让它变成一条 status="error" 的指标结果。
    validate_metrics((sample,), metrics)
    thresholds = dict(eval_config.thresholds) if eval_config is not None else {}

    bus = EventBus()
    recorder = TraceRecorder(redact=True)
    attach(bus, tracing=recorder, metrics=None, otel=False)
    retrieved: list[str | RetrievedContext] = []

    def _collect(event: object, _ctx: object = None) -> None:
        retrieved.extend(contexts_from_retrieve_event(event))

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
        run = _to_sample_run(result, sample, retrieved, trace=recorder.span)
        partial = await _score(
            _columns_of_run(run),
            metrics,
            error=run.error,
            output=_as_text(run.sample.response),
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
            trace=recorder.span,
            duration_ms=duration_ms,
            error=error,
        )

    run = _to_sample_run(result, sample, retrieved, trace=recorder.span)
    return replace(run, duration_ms=duration_ms)


class PendingReport:
    """`evaluate()` 在**异步上下文**里的返回值：必须 `await`。

    为什么包一层而不是直接返回 coroutine：忘了 `await` 时，裸 coroutine 只会在
    后面报 `AttributeError: 'coroutine' object has no attribute 'render'`——
    看不出真正原因（实测在 IPython 里踩到：单元格里有 `await dataset.map(...)`
    整格就跑在事件循环里，后面的 `evaluate()` 于是返回 awaitable）。

    这里有话直说：

    ```python
    report = evaluate(...)        # ← 忘了 await
    report.render()
    # TypeError: evaluate() 在异步上下文里返回 awaitable；请写 `report = await evaluate(...)`
    ```
    """

    __slots__ = ("_awaitable",)

    def __init__(self, awaitable: t.Any) -> None:
        self._awaitable = awaitable

    def __await__(self) -> t.Generator[t.Any, None, EvaluationReport]:
        return self._awaitable.__await__()

    def __repr__(self) -> str:
        return "<evaluate() 尚未 await —— 请写 `report = await evaluate(...)`>"

    def __getattr__(self, name: str) -> t.NoReturn:
        raise TypeError(
            f"evaluate() 在异步上下文里返回的是 awaitable，不能直接访问 {name!r}；"
            "请写成 `report = await evaluate(...)`"
        )


def evaluate(
    test_cases: Sequence[LLMTestCase | ConversationalTestCase] | EvaluationDataset,
    metrics: Sequence[Metric] = (),
    classifiers: Sequence[Classifier] = (),
    *,
    label: str | None = None,
    definition: AgentDefinition | None = None,
    eval_config: EvalConfig | None = None,
    timeout_per_metric: float | None = None,
    on_case: Callable[[CaseEvaluation], None] | None = None,
    max_concurrency: int = 4,
    cache: Any = None,
) -> t.Any:
    """给**已有的输入输出对**打分（同步入口）。

    - **同步**（脚本 / pytest）：`report = evaluate([case], metrics=[...])` → `EvaluationReport`
    - **异步**（`async def` / IPython 单元格里已 `await` 过）：请改用
      `report = await aevaluate(...)`——它对类型检查友好，也不会忘 `await`。

    为什么返回 `Any`：同一个函数要在两种上下文里都安全，返回类型只能是
    「报告 或 awaitable」。这种联合类型在 `await` 处无法通过类型检查，
    所以异步路径单独提供 `aevaluate()`（返回类型明确）。

    判定方式：`asyncio.get_running_loop()` —— 有 loop 就返回 coroutine（调用方必须
    `await`），没有就在**常驻 loop** 上跑完（`sec.utils.aio.run_sync`）。

    为什么不用 `asyncio.run`：它会关闭 loop，而你手建的 `JevClient` / `Provider`
    的连接池绑在那个 loop 上，之后 `aclose()` 会抛 `Event loop is closed`
    （IPython 里必现）。

    **本函数只评，不跑应用**（与 deepeval 的边界一致）：样本要自带 `response`。
    要跑应用请用 `run_eval()`（`dataset.map` 的 sec 版）。

    Args:
        test_cases: 样本列表，或 `EvaluationDataset`（取它的 `samples` 与 `name`）。
        metrics: 指标；空列表 → 只出空报告（便于先跑通链路）。
        label: 这次评估的名字（落盘后报告能自证身份）。
        definition: 评的是哪一版 agent（可选，进报告）。
        eval_config: 阈值 / 采样等固定条件。
        timeout_per_metric: 单指标上限（秒）。
        on_case: 每完成一个样本回调一次（进度）。

    Raises:
        ValueError: 入口校验失败（缺列 / 列名拼错 / 单双轮错配 / 缺 trace）。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return run_sync(
            _evaluate(
                test_cases,
                metrics,
                classifiers,
                label=label,
                definition=definition,
                eval_config=eval_config,
                timeout_per_metric=timeout_per_metric,
                on_case=on_case,
                max_concurrency=max_concurrency,
                cache=cache,
            )
        )
    return PendingReport(
        _evaluate(
            test_cases,
            metrics,
            classifiers,
            label=label,
            definition=definition,
            eval_config=eval_config,
            timeout_per_metric=timeout_per_metric,
            on_case=on_case,
            max_concurrency=max_concurrency,
            cache=cache,
        )
    )


async def aevaluate(
    test_cases: Sequence[LLMTestCase | ConversationalTestCase] | EvaluationDataset,
    metrics: Sequence[Metric] = (),
    classifiers: Sequence[Classifier] = (),
    *,
    label: str | None = None,
    definition: AgentDefinition | None = None,
    eval_config: EvalConfig | None = None,
    timeout_per_metric: float | None = None,
    on_case: Callable[[CaseEvaluation], None] | None = None,
    max_concurrency: int = 4,
    cache: t.Any = None,
) -> EvaluationReport:
    """`evaluate()` 的**异步版**（参数完全相同）。

    异步上下文（`async def` / Jupyter / IPython 里已 `await` 过的单元格）
    **用这个**：

    ```python
    report = await aevaluate(dataset, metrics=[Faithfulness()])
    ```

    与 `evaluate()` 的关系：同一个实现，只是这里直接 `await`，
    所以不会出现「忘了 await，拿到 coroutine」这种事。
    """
    return await _evaluate(
        test_cases,
        metrics,
        classifiers,
        label=label,
        definition=definition,
        eval_config=eval_config,
        timeout_per_metric=timeout_per_metric,
        on_case=on_case,
        max_concurrency=max_concurrency,
        cache=cache,
    )


async def _evaluate(
    test_cases: Sequence[LLMTestCase | ConversationalTestCase] | EvaluationDataset,
    metrics: Sequence[Metric],
    classifiers: Sequence[Classifier],
    *,
    label: str | None,
    definition: AgentDefinition | None,
    eval_config: EvalConfig | None,
    timeout_per_metric: float | None,
    on_case: Callable[[CaseEvaluation], None] | None,
    max_concurrency: int,
    cache: Any,
) -> EvaluationReport:
    """`evaluate` 的异步实现。"""
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be >= 1")

    samples, dataset_name = _unpack(test_cases)
    if cache is not None and any(_repeat_responses(s) for s in samples):
        raise ValueError("repeats 与 cache 互斥：缓存会让 n 次采样拿到同一结果（pass^k 假性 100%）")
    validate_metrics(samples, metrics)
    validate_classifiers(samples, classifiers)
    thresholds = dict(eval_config.thresholds) if eval_config is not None else {}

    semaphore = asyncio.Semaphore(max_concurrency)
    started = time.monotonic()

    async def _one(index: int, sample: LLMTestCase | ConversationalTestCase) -> CaseEvaluation:
        async with semaphore:
            responses = _repeat_responses(sample)
            if len(responses) > 1:
                return await _score_repeats(
                    index,
                    sample,
                    responses,
                    metrics,
                    classifiers,
                    thresholds,
                    timeout_per_metric,
                    cache,
                    on_case,
                )
            # 每个样本单独计量：指标里的每次 `ask` 都会累加到 token 计数
            reset_token_meter()
            case_started = time.monotonic()
            evaluation = await _score(
                sample.to_dict(),
                metrics,
                case_id=sample.name or str(index),
                error=None,
                output=_as_text(getattr(sample, "response", "")),
                timeout_per_metric=timeout_per_metric,
                thresholds=thresholds,
                classifiers=classifiers,
                sample=sample,
                result_cache=cache,
            )
            # token / 耗时只能在指标跑完之后取（传进去时还是 0）
            evaluation = replace(
                evaluation,
                tokens=metered_tokens(),
                duration_ms=(time.monotonic() - case_started) * 1000,
                repeats=1,
                repeat_passes=1 if evaluation.passed else 0,
            )
            if on_case is not None:
                on_case(evaluation)
            return evaluation

    results = await asyncio.gather(*(_one(i, s) for i, s in enumerate(samples)))
    return EvaluationReport(
        dataset=dataset_name,
        label=label,
        definition=definition,
        results=tuple(results),
        duration_ms=(time.monotonic() - started) * 1000,
        cache_enabled=cache is not None,
    )


def _repeat_responses(sample: LLMTestCase | ConversationalTestCase) -> tuple[str, ...]:
    """样本自带的重复采样（`multi_responses`）。

    契约：**`evaluate` 自己不跑应用**——n 次采样由 `run_eval(repeats=n)` 产生。
    """
    if isinstance(sample, ConversationalTestCase):
        return ()
    raw = sample.multi_responses or ()
    responses = tuple(r for r in raw if isinstance(r, str))
    if len(responses) <= 1:
        return ()
    return responses


async def _score_repeats(
    index: int,
    sample: LLMTestCase | ConversationalTestCase,
    responses: tuple[str, ...],
    metrics: Sequence[Metric],
    classifiers: Sequence[Classifier],
    thresholds: Mapping[str, float],
    timeout_per_metric: float | None,
    cache: t.Any,
    on_case: Callable[[CaseEvaluation], None] | None,
) -> CaseEvaluation:
    """同一输入的 n 次采样各评一遍，再合并成一条 `CaseEvaluation`。

    - `metrics`：各 repeat 的均值（`value` 平均）；`repeat_passes` 单独统计
    - `repeat_passes`：几次「本次全部 scored 指标都过」
    """
    per_repeat: list[CaseEvaluation] = []
    for repeat in responses:
        one = replace(sample, response=repeat, multi_responses=None)
        per_repeat.append(
            await _score(
                one.to_dict(),
                metrics,
                case_id=sample.name or str(index),
                output=repeat,
                timeout_per_metric=timeout_per_metric,
                thresholds=thresholds,
                classifiers=classifiers,
                sample=one,
                result_cache=cache,
            )
        )
    merged = _merge_repeats(per_repeat)
    if on_case is not None:
        on_case(merged)
    return merged


def _merge_repeats(repeats: list[CaseEvaluation]) -> CaseEvaluation:
    """把 n 次重复的结果合并成一条（均值 + 通过次数）。"""
    first = repeats[0]
    by_metric: dict[str, list[t.Any]] = {}
    for repeat in repeats:
        for outcome in repeat.metrics:
            by_metric.setdefault(outcome.metric, []).append(outcome)

    merged_metrics: list[t.Any] = []
    for outcomes in by_metric.values():
        scored = [o for o in outcomes if o.status == "scored"]
        if not scored:
            merged_metrics.append(outcomes[0])
            continue
        # 理由取**最差那次**的（失败明细要能指导行动，而不是「均值」这种废话）
        worst = next((o for o in scored if o.status == "scored" and not o.passed), scored[0])
        merged_metrics.append(
            replace(
                scored[0],
                value=sum(o.value for o in scored) / len(scored),
                reason=f"{worst.reason}（{len(scored)} 次采样，最差一次）",
                diagnosis=worst.diagnosis,
            )
        )

    return replace(
        first,
        metrics=tuple(merged_metrics),
        repeats=len(repeats),
        repeat_passes=sum(1 for r in repeats if r.passed),
        tokens=sum(r.tokens for r in repeats),
        duration_ms=sum(r.duration_ms for r in repeats),
        cache_hits=sum(r.cache_hits for r in repeats),
    )


def _as_text(value: object) -> str:
    """样本的 `response` 归一到 str（`None` → `""`；非字符串说明上游脏了）。"""
    return value if isinstance(value, str) else ""


def _unpack(
    test_cases: Sequence[LLMTestCase | ConversationalTestCase] | EvaluationDataset,
) -> tuple[tuple[LLMTestCase | ConversationalTestCase, ...], str]:
    if isinstance(test_cases, EvaluationDataset):
        return test_cases.samples, test_cases.name
    items = tuple(test_cases)
    # 常见误用：`evaluate([dataset], ...)` —— 外面套了一层 list。
    # 以前会一路走到 `dataset.to_dict()` 才崩成 AttributeError（看不出怎么改）。
    bad = sorted(
        {
            type(item).__name__
            for item in items
            if not isinstance(item, LLMTestCase | ConversationalTestCase)
        }
    )
    if bad:
        if "EvaluationDataset" in bad:
            raise ValueError(
                "evaluate() 不接受把 `EvaluationDataset` 放进 list："
                "直接传 `evaluate(dataset, ...)`，或传 `evaluate(dataset.samples, ...)`"
            )
        raise ValueError(f"evaluate() 只接受 LLMTestCase / ConversationalTestCase，收到 {bad}")
    return items, "cases"


async def run_eval(
    dataset: EvaluationDataset,
    *,
    agent: Agent | Callable[[LLMTestCase], Agent],
    settings: Settings | None = None,
    store: SessionStore | None = None,
    cognition: Cognition | None = None,
    provider: ModelProvider | None = None,
    max_concurrency: int = 4,
    repeats: int = 1,
) -> EvaluationDataset:
    """**驱动层**：跑 agent，把 goldens 填成带 `response` 的样本（不评分）。

    与 `evaluate` 的分工（D4）：`run_eval` 跑应用，`evaluate` 只评。链式用法：

        filled = await run_eval(goldens, agent=agent)
        report = evaluate(filled, metrics=[...])

    单条失败**不中断整批**：该样本 `response` 留空、`error` 记在 `SampleRun` 里
    （`run_eval` 只返回样本，失败信息可从返回值中缺失的 `response` 观察；
    需要细节请直接用 `run_sample`）。
    """
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be >= 1")

    resolved_settings = settings or current_settings()
    semaphore = asyncio.Semaphore(max_concurrency)

    if repeats < 1:
        raise ValueError("repeats must be >= 1")

    async def _one(
        index: int, sample: LLMTestCase | ConversationalTestCase
    ) -> tuple[int, LLMTestCase | ConversationalTestCase]:
        async with semaphore:
            if isinstance(sample, ConversationalTestCase):
                return index, sample  # 预录会话无需跑
            responses: list[str] = []
            last: LLMTestCase | None = None
            for _ in range(repeats):
                # 每次一棵**独立 session**：否则第二次开始是「续聊」，不是独立尝试
                run = await run_sample(
                    sample,
                    settings=resolved_settings,
                    agent=agent,
                    store=store,
                    cognition=cognition,
                    provider=provider,
                )
                last = run.sample if isinstance(run.sample, LLMTestCase) else None
                if run.sample.response:
                    responses.append(run.sample.response)
            if last is None:
                return index, sample
            if repeats == 1:
                return index, last
            return index, replace(
                last,
                response=responses[0] if responses else "",
                multi_responses=tuple(responses) if len(responses) > 1 else None,
            )

    # gather 的结果按 index 重排——**不能按 id()**：`run.sample` 是 `replace()` 出来的
    # 新对象，`id` 与原样本对不上（曾经因此返回「完成顺序」，实测踩到）
    pairs = await asyncio.gather(*(_one(i, s) for i, s in enumerate(dataset.samples)))
    ordered = [sample for _, sample in sorted(pairs, key=lambda pair: pair[0])]
    return EvaluationDataset(dataset.name, tuple(ordered))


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
    classifiers: Sequence[Classifier] = (),
    sample: LLMTestCase | ConversationalTestCase | None = None,
    result_cache: Any = None,
) -> CaseEvaluation:
    """跑全部指标；**指标本身失败不中断**（返回 `status="error"` + reason）。"""
    outcomes: list[MetricResult] = []
    cache_hits = 0
    overrides = thresholds or {}
    for metric in metrics:
        cols = {c: columns.get(c) for c in metric.required_columns()}
        if not getattr(metric, "accepts_sources", False):
            # 不接受来源的指标永远拿纯文本（签名不用改；RetrievedContext 在这里摊平）
            cols = flatten_context_columns(cols)
        cache_key: str | None = None
        if result_cache is not None and sample is not None:
            from sec.evaluation.cache import metric_config_key

            cache_key = metric_config_key(metric, sample, cols)
            hit = result_cache.get(cache_key)
            if hit is not None:
                cache_hits += 1
                outcomes.append(_with_threshold(hit, overrides))
                continue
        try:
            scored = _with_threshold(await _ascore(metric, cols, timeout_per_metric), overrides)
            if (
                cache_key is not None
                and result_cache is not None
                and scored.status != "error"  # 错误可能是瞬时的（限流/网络），不固化
            ):
                result_cache.set(cache_key, scored)
            outcomes.append(scored)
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
    classifications = await _classify(classifiers, columns, sample, timeout_per_metric)
    return CaseEvaluation(
        case_id=case_id,
        output=output,
        metrics=tuple(outcomes),
        classifications=classifications,
        error=error,
        tokens=tokens,
        duration_ms=duration_ms,
        cache_hits=cache_hits,
    )


async def _classify(
    classifiers: Sequence[Classifier],
    columns: dict,
    sample: LLMTestCase | ConversationalTestCase | None,
    timeout_per_metric: float | None,
) -> tuple[ClassificationResult, ...]:
    """跑分类器；**单个失败不中断**（记 `status="error"`）。"""
    if not classifiers:
        return ()
    out: list[ClassificationResult] = []
    multi = isinstance(sample, ConversationalTestCase)
    for classifier in classifiers:
        # 多轮样本没有 `response` 列——以前会导致 state 为空、分类器纯猜
        cols = (
            {"turns": sample.turns}
            if multi and sample is not None
            else {c: columns.get(c) for c in classifier.required_columns()}
        )
        expected = classifier.expected_of(sample) if sample is not None else None
        if classifier.skip_unlabeled and expected is None:
            # 没被要求判 → 不调模型（`status="skipped"` 会进 `report.skipped`，
            # 否则「跳过 470 条、通过率 100%」就是假绿）
            out.append(
                ClassificationResult(
                    classifier=classifier.name,
                    label=None,
                    expected=None,
                    reason="样本未声明期望标签（skip_unlabeled=True）",
                    status="skipped",
                )
            )
            continue
        try:
            if timeout_per_metric is None:
                result = await classifier.aclassify(**cols)
            else:
                async with asyncio.timeout(timeout_per_metric):
                    result = await classifier.aclassify(**cols)
        except TimeoutError:
            result = ClassificationResult(
                classifier=classifier.name,
                label=None,
                expected=expected,
                reason=f"分类超时（>{timeout_per_metric}s）",
                status="error",
            )
        out.append(
            result
            if result.expected is not None
            else ClassificationResult(
                classifier=result.classifier,
                label=result.label,
                expected=expected,
                reason=result.reason,
                status=result.status,
                traces=result.traces,
            )
        )
    return tuple(out)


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
    sample: LLMTestCase,
    retrieved: list[str | RetrievedContext],
    *,
    trace: Span | None = None,
) -> SampleRun:
    """从 `RunResult` 填样本 + 派生多轮会话（含工具轨迹，不再丢参数）。"""
    filled = replace(
        sample,
        response=result.final.text if result.final is not None else "",
        retrieved_contexts=tuple(retrieved),
        # 工具调用必须回填：否则 `run_eval` 出来的样本永远 `tools_called=None`，
        # `ToolCallAccuracy` / `ToolCallF1` 在这条主路径上根本没数据可用（实测踩到）。
        tools_called=_tools_called(result.messages) or sample.tools_called,
        trace=trace if trace is not None else sample.trace,
    )
    return SampleRun(
        sample=filled,
        conversation=_to_conversation(result.messages, retrieved),
        trace=filled.trace,
        model_calls=result.model_calls,
    )


def _tools_called(messages: list[AnyMessage]) -> tuple[ToolCall, ...]:
    """从消息流里提**实际发生过的**工具调用（含执行结果）。

    只收有 `tool_use` 的 assistant 消息；结果按 `tool_use_id` 回填到对应调用上
    （`output=None` 表示「调了但没结果」——比如被审批挂起）。
    """
    from sec.messages.content import ToolResultContent, ToolUseContent

    outputs: dict[str, object] = {}
    for message in messages:
        for part in getattr(message, "content", ()) or ():
            if isinstance(part, ToolResultContent):
                outputs[part.tool_use_id] = part.content

    calls: list[ToolCall] = []
    for message in messages:
        for part in getattr(message, "content", ()) or ():
            if isinstance(part, ToolUseContent):
                calls.append(
                    ToolCall(
                        name=part.name,
                        args=dict(part.arguments or {}),
                        output=outputs.get(part.id),
                    )
                )
    return tuple(calls)


def contexts_from_retrieve_event(event: object) -> list[str | RetrievedContext]:
    """`RetrieveCompletedEvent` → 评测用上下文列表。

    有结构化 `hits` 就用它（**完整正文 + 来源 + locator**）；没有就退化成
    `documents`（旧行为：截断 200 字的纯文本）。这样老事件、老测试都不受影响。
    """
    hits: tuple[object, ...] = tuple(getattr(event, "hits", ()) or ())
    if hits:
        return [
            RetrievedContext(
                context=str(getattr(hit, "content", "") or ""),
                source=str(getattr(hit, "source", "") or ""),
                score=getattr(hit, "score", None),
                hit_id=str(getattr(hit, "id", "") or ""),
                locator=str(getattr(hit, "locator", "") or ""),
            )
            for hit in hits
        ]
    documents: tuple[object, ...] = tuple(getattr(event, "documents", ()) or ())
    return [str(text) for text in documents]


def _to_conversation(
    messages: list[AnyMessage],
    retrieval: list[str | RetrievedContext],
) -> ConversationalTestCase | None:
    """sec 消息 → `Turn` 列表（**唯一派生点**，委托 `sample.turns_of`）。"""
    from sec.evaluation.sample import turns_of

    turns = turns_of(messages, retrieval_context=tuple(retrieval))
    if not turns:
        return None
    return ConversationalTestCase(turns=turns)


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
