"""评估报告：把一批 `MetricResult` 汇总成「一眼看出哪里变差了」的结构。

口径（见 docs/notes/SecGoferAgent/evaluation/指标清单.md）：
- `score_by_metric` 只平均 `status == "scored"` 的结果（skipped/error 不计入均分）
- `passed` = 所有 scored 指标都过（skipped 不计入失败）
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sec.evaluation.classifier import ClassificationResult
from sec.evaluation.metrics.result import MetricResult

__all__ = ["Candidate", "CaseEvaluation", "EvaluationReport", "ReportDiff", "diff"]


@dataclass(frozen=True, slots=True)
class CaseEvaluation:
    """一个样本的全部指标判定。"""

    case_id: str
    output: str = ""
    metrics: tuple[MetricResult, ...] = ()
    classifications: tuple[ClassificationResult, ...] = ()
    error: str | None = None
    tokens: int = 0
    duration_ms: float = 0.0

    @property
    def passed(self) -> bool:
        """**所有 scored 指标都过**才算过（skipped 不计入失败）。

        注意：这里看的是 `passed`（对生效阈值的机械比较），为了不破坏自愈循环
        （`runner.run_sample` 用 `partial.passed` 决定要不要再纠正一次）。
        「算不算已判定」看 `judged`。
        """
        if self.error is not None:
            return False
        scored = [m for m in self.metrics if m.status == "scored"]
        labeled = [c for c in self.classifications if c.judged]
        return all(m.passed for m in scored) and all(c.passed for c in labeled)

    @property
    def judged(self) -> bool:
        """至少有一个指标是「人配了阈值」的（否则这条结论不具备判定资格）。"""
        return any(m.judged for m in self.metrics)


@dataclass(frozen=True, slots=True)
class EvaluationReport:
    """一次评估的完整结果。"""

    dataset: str
    label: str | None = None
    """这次评估的名字（`baseline` / `v2` …）——报告要能**自证身份**。"""
    definition: object | None = None
    """评的是哪一版 agent（`AgentDefinition`，用 `object` 避免 import 环）。"""
    results: tuple[CaseEvaluation, ...] = ()
    duration_ms: float = 0.0

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0

    @property
    def unjudged(self) -> tuple[str, ...]:
        """**没配阈值**的指标（结果仍按默认 0.5 算了 `passed`，但不算「已判定」）。

        ragas 故意不设 threshold，因为它只测量。sec 需要闸门，但把「未判」显式列出来：
        一个全部指标都没配阈值的 `pass_rate` 没有解释力，不该被读成“质量合格”。
        """
        names = {
            m.metric
            for r in self.results
            for m in r.metrics
            if m.status == "scored" and not m.threshold_explicit
        }
        return tuple(sorted(names))

    @property
    def label_distribution(self) -> dict[str, dict[str, int]]:
        """每个分类器的标签分布——**看分布比看均分有意义**。"""
        buckets: dict[str, dict[str, int]] = {}
        for result in self.results:
            for classification in result.classifications:
                if classification.status != "scored" or classification.label is None:
                    continue
                bucket = buckets.setdefault(classification.classifier, {})
                bucket[classification.label] = bucket.get(classification.label, 0) + 1
        return buckets

    @property
    def unjudged_classifiers(self) -> tuple[str, ...]:
        """样本**没声明期望**的分类器名（与 `unjudged` 指标并列）。"""
        names = {
            c.classifier
            for r in self.results
            for c in r.classifications
            if c.status == "scored" and c.expected is None
        }
        return tuple(sorted(names))

    @property
    def judged_metrics(self) -> tuple[str, ...]:
        """已配阈值的指标名（与人配的阈值或指标自带非默认阈值）。"""
        names = {m.metric for r in self.results for m in r.metrics if m.judged}
        return tuple(sorted(names))

    @property
    def score_by_metric(self) -> dict[str, float]:
        """每个指标的均分（只统计 scored）。"""
        buckets: dict[str, list[float]] = {}
        for result in self.results:
            for m in result.metrics:
                if m.status == "scored":
                    buckets.setdefault(m.metric, []).append(m.value)
        return {name: sum(scores) / len(scores) for name, scores in buckets.items()}

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.results for m in r.metrics if m.status == "skipped")

    @property
    def errors(self) -> int:
        run_errors = sum(1 for r in self.results if r.error is not None)
        metric_errors = sum(1 for r in self.results for m in r.metrics if m.status == "error")
        return run_errors + metric_errors

    @property
    def failures(self) -> tuple[tuple[str, str, str], ...]:
        """`(case_id, metric, reason)`；运行失败用 `metric="<run>"`，指标错误前缀 `[error]`。"""
        out: list[tuple[str, str, str]] = []
        for result in self.results:
            if result.error is not None:
                out.append((result.case_id, "<run>", result.error))
                continue
            for m in result.metrics:
                if m.status == "error":
                    out.append((result.case_id, m.metric, f"[error] {m.reason}"))
                elif m.status == "scored" and not m.passed:
                    out.append((result.case_id, m.metric, m.reason))
        return tuple(out)

    @property
    def total_tokens(self) -> int:
        return sum(r.tokens for r in self.results)

    def render(self) -> str:
        lines = [
            f"dataset: {self.dataset}   passed {self.passed}/{self.total}   "
            f"skipped {self.skipped}   errors {self.errors}   "
            f"tokens {self.total_tokens}   {self.duration_ms / 1000:.1f}s"
        ]
        if not self.results:
            return "\n".join(lines)

        scores = self.score_by_metric
        width = max((len(n) for n in scores), default=6)
        lines.append("")
        lines.append(f"{'metric':<{width}}   {'mean':>6}  {'min':>6}  {'fail':>4}")
        for name in sorted(scores):
            values = [
                m.value
                for r in self.results
                for m in r.metrics
                if m.metric == name and m.status == "scored"
            ]
            fails = sum(
                1
                for r in self.results
                for m in r.metrics
                if m.metric == name and m.status == "scored" and not m.passed
            )
            lines.append(f"{name:<{width}}   {scores[name]:>6.2f}  {min(values):>6.2f}  {fails:>4}")

        if self.unjudged:
            lines.append("")
            lines.append(f"未判指标（未配阈值，passed 仅供参考）: {', '.join(self.unjudged)}")

        if self.failures:
            lines.append("")
            lines.append("失败明细:")
            for case_id, metric, reason in self.failures:
                lines.append(f"  {case_id}  {metric}={reason}")
        return "\n".join(lines)

    def __str__(self) -> str:
        return self.render()


# ── P3：两版对比 ────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Candidate:
    """一版配置 + 它的评估结果（可序列化 → 能存能比）。"""

    label: str
    report: EvaluationReport
    definition: object | None = None
    """`AgentDefinition`（用 `object` 避免 evaluation → agent 的 import）。"""


@dataclass(frozen=True, slots=True)
class ReportDiff:
    """两版报告的差异。"""

    per_metric: dict[str, float] = field(default_factory=dict)
    """`candidate - baseline`（正 = 变好）。"""

    @property
    def regressed(self) -> dict[str, float]:
        return {k: v for k, v in self.per_metric.items() if v < 0}

    @property
    def improved(self) -> dict[str, float]:
        return {k: v for k, v in self.per_metric.items() if v > 0}

    @property
    def accepted(self) -> bool:
        """有改善且**无回退**——RSI 采纳候选的判据。"""
        return bool(self.improved) and not self.regressed

    def render(self) -> str:
        if not self.per_metric:
            return "(无可比指标)"
        lines = [f"{'metric':<24} {'delta':>8}"]
        for name in sorted(self.per_metric):
            delta = self.per_metric[name]
            mark = "+" if delta > 0 else ("" if delta == 0 else "")
            lines.append(f"{name:<24} {mark}{delta:>7.3f}")
        verdict = "ACCEPTED" if self.accepted else "REJECTED"
        lines.append("")
        lines.append(f"verdict: {verdict}")
        return "\n".join(lines)


def diff(baseline: EvaluationReport, candidate: EvaluationReport) -> ReportDiff:
    """比较两份报告（只看两版都有的指标）。"""
    a, b = baseline.score_by_metric, candidate.score_by_metric
    return ReportDiff(per_metric={k: b[k] - a[k] for k in a if k in b})
