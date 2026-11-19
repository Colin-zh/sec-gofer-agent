"""断言层：把评估报告变成 pytest 断言（CI 里的一条红/绿）。

```python
# tests/test_refund.py
def test_refund_answer():
    assert_test(case, metrics=[Faithfulness()], threshold=0.8)
```

三条纪律（对应 deepeval 的 `check_at_least_one_metric_has_threshold` / `flaky`）：

1. **必须至少一个非 flaky 且配了阈值的指标**——否则 case 永远既不能 pass 也不能 fail
   （「假绿」比红更危险）。
2. `flaky=True` 的样本失败只 `warnings.warn`，不阻塞 CI。
3. `Expectations`（硬约束）也算：任一条 `must` 不满足 → 整案失败。

**同步入口**：pytest 里没有 running loop，直接调。async 上下文请 `await evaluate(...)`
再自己判 `report.all_passed`（这里不提供 async 版本——避免与 D1 的单一入口打架）。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 J）
"""

from __future__ import annotations

import asyncio
import warnings
from typing import TYPE_CHECKING, cast

from sec.evaluation.expectations import check_expectations
from sec.evaluation.metrics.result import DEFAULT_THRESHOLD
from sec.evaluation.runner import evaluate
from sec.evaluation.sample import ConversationalTestCase, LLMTestCase
from sec.utils.aio import run_sync

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sec.evaluation.eval_config import EvalConfig
    from sec.evaluation.metrics.base import Metric
    from sec.evaluation.report import EvaluationReport
    from sec.llm.base import ModelProvider
    from sec.llm.jev import JevClient
from sec.llm.judge import EvalModeName, Judge

__all__ = ["assert_test"]


def assert_test(
    test_cases: (
        LLMTestCase | ConversationalTestCase | Sequence[LLMTestCase | ConversationalTestCase]
    ),
    metrics: Sequence[Metric] = (),
    *,
    system_one_provider: Judge | JevClient | None = None,
    eval_mode: EvalModeName | None = None,
    llm_provider: ModelProvider | None = None,
    threshold: float | None = None,
    require_judged: bool = True,
    eval_config: EvalConfig | None = None,
) -> EvaluationReport:
    """跑评估并断言；不通过就 raise（`flaky` 样本只 warn）。返回报告便于调试。

    Args:
        test_cases: 一个或一组样本（**必须已带 `response`**）。
        metrics: 指标。
        provider: 主模型（`None` → `current_settings()` 现造）。
        system_one_provider: 具体的 Jev 实例（给了它即隐含 `eval_mode='system_one'`）。
        eval_mode: `llm` / `hybrid` / `system_one`。
        threshold: **所有指标的阈值简写**（覆盖各指标自带阈值）。
        require_judged: 要求至少一个非 flaky 且配了阈值的指标（防「假绿」）。
        eval_config: 阈值 / 采样等固定条件（与 `threshold` 二选一，给了 `threshold` 时它优先合并）。

    Raises:
        ValueError: `require_judged` 不满足，或缺 judge 但有 `expectations`。
        AssertionError: 有失败且样本不全是 flaky。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "assert_test 是同步入口；async 上下文里请 `report = await evaluate(...)` "
            "再自行断言 `report.all_passed`"
        )

    if isinstance(test_cases, (LLMTestCase, ConversationalTestCase)):
        cases: list[LLMTestCase | ConversationalTestCase] = [test_cases]
    else:
        cases = list(test_cases)
    if require_judged and threshold is None:
        _require_judged(metrics)

    config = _config_with_threshold(metrics, threshold, eval_config)
    report = cast("EvaluationReport", evaluate(cases, metrics, eval_config=config))

    failures = list(report.failures)
    for index, case in enumerate(cases):
        expectations = getattr(case, "expectations", None)
        if not expectations:
            continue
        verdict = run_sync(
            check_expectations(
                expectations,
                response=getattr(case, "response", "") or "",
                llm_provider=llm_provider,
                system_one_provider=system_one_provider,
                eval_mode=eval_mode,
            )
        )
        for item in verdict.failures:
            failures.append((getattr(case, "name", None) or str(index), "<expectations>", item))

    if not failures:
        return report

    summary = "；".join(f"{case_id}.{metric}: {reason}" for case_id, metric, reason in failures[:5])
    message = f"{len(failures)} 处失败（前 5 条）：{summary}"
    flaky_all = all(getattr(case, "flaky", False) for case in cases)
    if flaky_all:
        warnings.warn(f"flaky 样本失败（不阻塞 CI）：{message}", stacklevel=2)
        return report
    raise AssertionError(message)


def _require_judged(metrics: Sequence[Metric]) -> None:
    """至少一个**非 flaky 且配了阈值**的指标（阈值 ≠ 默认 0.5）。"""
    if not any(
        getattr(m, "threshold", DEFAULT_THRESHOLD) != DEFAULT_THRESHOLD
        and not getattr(m, "flaky", False)
        for m in metrics
    ):
        raise ValueError(
            "至少需要一个非 flaky 且配了阈值的指标"
            "（threshold 显式传，或 assert_test(threshold=…)），"
            "否则每个用例既不能 pass 也不能 fail"
        )


def _config_with_threshold(
    metrics: Sequence[Metric],
    threshold: float | None,
    eval_config: EvalConfig | None,
) -> EvalConfig | None:
    """把 `threshold` 简写合并进 `EvalConfig.thresholds`。"""
    if threshold is None:
        return eval_config
    from sec.evaluation.eval_config import EvalConfig

    merged = dict(eval_config.thresholds) if eval_config is not None else {}
    for metric in metrics:
        merged.setdefault(getattr(metric, "name", type(metric).__name__), threshold)
    base = eval_config or EvalConfig()
    return base.variant(thresholds=merged)
