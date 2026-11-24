"""评估报告：把一批 `MetricResult` 汇总成「一眼看出哪里变差了」的结构。

口径（见 docs/notes/SecGoferAgent/evaluation/指标清单.md）：
- `score_by_metric` 只平均 `status == "scored"` 的结果（skipped/error 不计入均分）
- `passed` = 所有 scored 指标都过（skipped 不计入失败）
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field

from sec.evaluation.classifiers import ClassificationResult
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
    cache_hits: int = 0
    """命中了结果缓存、因而没调模型的指标数。"""
    repeats: int = 1
    """同一输入被采样了几次（`multi_responses` 的长度）。"""
    repeat_passes: int = 0
    """这 n 次里有几次「本次全部 scored 指标都过」。"""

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
    cache_enabled: bool = False
    """这次是否带了结果缓存（`evaluate(..., cache=...)`）。"""

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed_cases(self) -> int:
        """通过的**样本数**（不是 bool——报告级看的是计数，单样本看 `CaseEvaluation.passed`）。"""
        return sum(1 for r in self.results if r.passed)

    @property
    def all_passed(self) -> bool:
        """所有样本都过。想要一个布尔值用这个，不要用 `passed_cases`（空报告会返回 0）。"""
        return self.total > 0 and self.passed_cases == self.total

    @property
    def pass_rate(self) -> float:
        return self.passed_cases / self.total if self.total else 0.0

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
    def metric_names(self) -> tuple[str, ...]:
        """报告里出现过的**所有**指标名（含 skipped / error 的）。

        `score_by_metric` 只收 `scored`，用它渲染表格会让「全 skipped 的指标」
        整行消失——那是本轮最该被看见的信息（例：「工具根本没被调用」）。
        """
        names = {m.metric for r in self.results for m in r.metrics}
        return tuple(sorted(names))

    @property
    def skipped_by_metric(self) -> dict[str, int]:
        """每个指标被跳过（不适用 / 无数据）的次数。"""
        counts: dict[str, int] = {}
        for result in self.results:
            for m in result.metrics:
                if m.status == "skipped":
                    counts[m.metric] = counts.get(m.metric, 0) + 1
        return counts

    @property
    def errors_by_metric(self) -> dict[str, int]:
        """每个指标判定失败（解析失败 / 超时）的次数。"""
        counts: dict[str, int] = {}
        for result in self.results:
            for m in result.metrics:
                if m.status == "error":
                    counts[m.metric] = counts.get(m.metric, 0) + 1
        return counts

    @property
    def skipped(self) -> int:
        """跳过的判定数（指标 + 分类器）。

        分类器默认 `skip_unlabeled=True`，所以「没声明期望标签」的样本会整条跳过；
        不把它算进来，报告就会显示「跳过 470 条、通过率 100%」——典型的假绿。
        """
        return (
            sum(1 for r in self.results for m in r.metrics if m.status == "skipped")
            + self.skipped_classifications
        )

    @property
    def skipped_classifications(self) -> int:
        """跳过的分类器判定数（样本没声明期望标签）。"""
        return sum(1 for r in self.results for c in r.classifications if c.status == "skipped")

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
            for c in result.classifications:
                if c.status == "error":
                    out.append((result.case_id, c.classifier, f"[error] {c.reason}"))
                elif c.judged and not c.passed:
                    out.append(
                        (
                            result.case_id,
                            c.classifier,
                            f"期望 {c.expected!r}，判成 {c.label!r}"
                            + (f"（{c.reason}）" if c.reason else ""),
                        )
                    )
        return tuple(out)

    @property
    def total_tokens(self) -> int:
        return sum(r.tokens for r in self.results)

    @property
    def cache_hits(self) -> int:
        return sum(r.cache_hits for r in self.results)

    @property
    def repeats(self) -> int:
        """本次评估的最大采样次数（`n`）。报告必须显示它，否则 pass@k 不可比。"""
        return max((r.repeats for r in self.results), default=1)

    @property
    def repeat_passes(self) -> int:
        """所有 case 的「整次通过」累计数（`pass^k` 的分子来源）。"""
        return sum(r.repeat_passes for r in self.results)

    @property
    def repeat_runs(self) -> int:
        """所有 case 的采样次数累计（`n × case 数`）。"""
        return sum(r.repeats for r in self.results)

    def _repeat_stats(self, k: int) -> tuple[float, float]:
        """逐 case 算 `(pass@k, pass^k)` 再按 case 平均（C7）。

        `pass@k` = 至少一次成功；`pass^k` = k 次都成功。都用无偏估计。
        """
        import math

        n = self.repeats
        if k < 1:
            raise ValueError(f"k 必须 ≥ 1，收到 {k}")
        if k > n:
            raise ValueError(f"k={k} 超过采样次数 n={n}（每个 case 至少要跑 k 次才能谈 pass@k）")
        pairs = [(r.repeats, r.repeat_passes) for r in self.results if r.repeats == n]
        if not pairs:
            return 0.0, 0.0
        at_least_one = sum(
            1.0 - (math.comb(n - c, k) / math.comb(n, k) if n - c >= k else 0.0) for _n, c in pairs
        ) / len(pairs)
        every = sum(
            (math.comb(c, k) / math.comb(n, k)) if c >= k else 0.0 for _n, c in pairs
        ) / len(pairs)
        return at_least_one, every

    def pass_at_k(self, k: int) -> float:
        """`pass@k`：给 k 次机会，至少一次成功（能力上限）。"""
        return self._repeat_stats(k)[0]

    def pass_hat_k(self, k: int) -> float:
        """`pass^k`：连续 k 次每一次都成功（可靠性）。"""
        return self._repeat_stats(k)[1]

    @property
    def backends(self) -> dict[str, int]:
        """实际用到的判定后端 → 次数（`LLMJudge` / `JevJudge` / `FallbackJudge`）。

        报告靠它自证「这次到底走没走 Jev」——配置生效与否不需要翻代码。
        """
        counts: dict[str, int] = {}
        for result in self.results:
            for outcome in (*result.metrics, *result.classifications):
                name = (outcome.traces or {}).get("backend")
                if name:
                    counts[str(name)] = counts.get(str(name), 0) + 1
        return counts

    @property
    def classifier_stats(self) -> dict[str, dict[str, t.Any]]:
        """每个分类器：标签分布 + pass / fail / skip 计数。

        只统计 `judged`（样本声明了期望标签）的才算 pass/fail；
        `skip_unlabeled=True` 跳过的进 `skip`——它**不是**失败。
        """
        stats: dict[str, dict[str, t.Any]] = {}
        for result in self.results:
            for c in result.classifications:
                entry = stats.setdefault(
                    c.classifier,
                    {"labels": {}, "pass": 0, "fail": 0, "skip": 0, "err": 0},
                )
                if c.status == "skipped":
                    entry["skip"] += 1
                    continue
                if c.status == "error":
                    entry["err"] += 1
                    continue
                if c.label is None:
                    continue
                entry["labels"][c.label] = entry["labels"].get(c.label, 0) + 1
                if c.expected is None:
                    continue
                if c.label == c.expected:
                    entry["pass"] += 1
                else:
                    entry["fail"] += 1
        return stats

    def _config_line(self) -> str:
        """配置摘要：报告第二行。让「配置有没有生效」在报告里可见。"""
        scored = [m for r in self.results for m in r.metrics if m.status == "scored"]
        total = len(scored)
        parts: list[str] = []
        if total:
            parts.append(f"judged {sum(1 for m in scored if m.threshold_explicit)}/{total}")
        backends = self.backends
        if backends:
            rendered = ", ".join(f"{name}×{n}" for name, n in sorted(backends.items()))
            parts.append(f"backend {rendered}")
        if self.cache_enabled:
            parts.append(f"cache on · hits {self.cache_hits}")
        else:
            parts.append("cache off")
        if self.repeats > 1:
            parts.append(f"repeats {self.repeats}")
        return "config: " + " · ".join(parts)

    def render(self) -> str:
        case_word = "cases" if self.repeats > 1 else ""
        lines = [
            f"dataset: {self.dataset}   passed {self.passed_cases}/{self.total}"
            f"{' ' + case_word if case_word else ''}   "
            f"skipped {self.skipped}   errors {self.errors}   "
            f"tokens {self.total_tokens}   {self.duration_ms / 1000:.1f}s"
        ]
        lines.append(self._config_line())
        if self.repeats > 1:
            n = self.repeats
            note = (
                f"（n={n}；pass@1 = {self.pass_at_k(1):.2f}；"
                f"runs {self.repeat_passes}/{self.repeat_runs}"
                + (
                    "，有 repeat 未过 → 上面的 passed 是**按 case 均值**算的"
                    if self.repeat_passes < self.repeat_runs
                    else ""
                )
                + "）"
            )
            lines.append(
                f"pass@{n} {self.pass_at_k(n):.2f} · pass^{n} {self.pass_hat_k(n):.2f}  {note}"
            )
        if not self.results:
            return "\n".join(lines)

        scores = self.score_by_metric
        names = self.metric_names
        if not names:
            lines.extend(self._render_classifiers())
            return "\n".join(lines)
        skipped_by = self.skipped_by_metric
        errors_by = self.errors_by_metric
        width = max((len(n) for n in names), default=6)
        lines.append("")
        lines.append(
            f"{'metric':<{width}}   {'mean':>6}  {'min':>6}  {'fail':>4}  {'skip':>4}  {'err':>3}"
        )
        for name in names:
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
            # 没打分时显示 `—`（不是 0.00：0 是「质量为零」，`—` 是「没判」）
            mean_str = f"{scores[name]:>6.2f}" if name in scores else f"{'—':>6}"
            min_str = f"{min(values):>6.2f}" if values else f"{'—':>6}"
            lines.append(
                f"{name:<{width}}   {mean_str}  {min_str}  {fails:>4}  "
                f"{skipped_by.get(name, 0):>4}  {errors_by.get(name, 0):>3}"
            )

        lines.extend(self._render_classifiers())

        if self.unjudged:
            lines.append("")
            lines.append(f"未判指标（未配阈值，passed 仅供参考）: {', '.join(self.unjudged)}")

        if self.failures:
            lines.append("")
            lines.append("失败明细:")
            for case_id, metric, reason in self.failures:
                lines.append(f"  {case_id}  {metric}={reason}")
        return "\n".join(lines)

    def _render_classifiers(self) -> list[str]:
        """分类器表：标签分布 + pass / fail / skip。"""
        stats = self.classifier_stats
        if not stats:
            return []
        width = max(len(name) for name in stats)
        label_width = max(
            (
                len(", ".join(f"{k}={v}" for k, v in sorted(e["labels"].items())))
                for e in stats.values()
            ),
            default=6,
        )
        header = (
            f"{'classifier':<{width}}   {'labels':<{label_width}}   "
            f"{'pass':>4}  {'fail':>4}  {'skip':>4}  {'err':>3}"
        )
        out = ["", header]
        for name in sorted(stats):
            entry = stats[name]
            labels = ", ".join(f"{k}={v}" for k, v in sorted(entry["labels"].items())) or "—"
            out.append(
                f"{name:<{width}}   {labels:<{label_width}}   "
                f"{entry['pass']:>4}  {entry['fail']:>4}  {entry['skip']:>4}  {entry['err']:>3}"
            )
        return out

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
