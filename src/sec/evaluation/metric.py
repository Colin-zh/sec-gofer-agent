"""评估指标：`Metric` 协议 + `MetricResult` + 4 个离线指标。

**离线指标不调 LLM**：改 prompt 后秒级回归、能进 CI、零成本。

契约见 docs/notes/SecGoferAgent/evaluation/metric.md：

| 字段 | 为什么必要 |
| --- | --- |
| `score` 0~1 | 可聚合 / 排序 / 画趋势 |
| `threshold` | 每个指标自己定「多少算过」 |
| `reason` | 失败时能看「为什么」 |
| `diagnosis` | 让「分数低」能驱动动作（P0.5 起填充） |
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from sec.evaluation.dataset import CaseRun

__all__ = [
    "Contains",
    "Diagnosis",
    "ExactMatch",
    "Metric",
    "MetricResult",
    "Regex",
    "ToolCall",
]


@dataclass(frozen=True, slots=True)
class Diagnosis:
    """「为什么没通过」的机读版本 —— 三段各有一个消费者。

    | 字段 | 谁消费 |
    | --- | --- |
    | `category` | **程序**（选哪个 Remedy） |
    | `evidence` | 报告（人看） |
    | `suggestion` | **模型**（塞回 prompt 让它改） |
    """

    category: str
    evidence: tuple[str, ...] = ()
    suggestion: str = ""


@dataclass(frozen=True, slots=True)
class MetricResult:
    """一个指标在一个用例上的判定。"""

    metric: str
    score: float
    threshold: float = 1.0
    reason: str = ""
    diagnosis: Diagnosis | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.score <= 1.0:
            raise ValueError(f"MetricResult.score must be 0..1, got {self.score}")

    @property
    def passed(self) -> bool:
        return self.score >= self.threshold


@runtime_checkable
class Metric(Protocol):
    """指标协议：结构化满足即可，不必继承。

    `async` 是为了让 LLM judge 能 `await`；规则式指标直接 return（零成本但签名统一）。

    `name` 声明为**只读属性**：实现方几乎都是 frozen dataclass，可写字段
    不满足协变要求（pyright 会报 `name is not read-only in protocol`）。
    """

    @property
    def name(self) -> str: ...

    async def measure(self, run: CaseRun) -> MetricResult: ...


# ── P0：四个离线指标（不调 LLM）────────────────────────────


@dataclass(frozen=True, slots=True)
class ExactMatch:
    """输出 == 期望（可选归一化空白与大小写）。"""

    name: str = "exact_match"
    normalize: bool = True
    threshold: float = 1.0

    async def measure(self, run: CaseRun) -> MetricResult:
        expected = run.case.expected
        if expected is None:
            return MetricResult(
                metric=self.name,
                score=1.0,
                threshold=self.threshold,
                reason="case 无 expected，跳过（不计入失败）",
            )
        got, want = run.output, expected
        if self.normalize:
            got, want = _norm(got), _norm(want)
        ok = got == want
        return MetricResult(
            metric=self.name,
            score=1.0 if ok else 0.0,
            threshold=self.threshold,
            reason="" if ok else f"期望 {_clip(expected)!r}，实际 {_clip(run.output)!r}",
            diagnosis=None
            if ok
            else Diagnosis(category="output_mismatch", evidence=(_clip(run.output),)),
        )


@dataclass(frozen=True, slots=True)
class Contains:
    """输出包含**全部**关键片段。

    `fragments` 为空时退化为「包含 `case.expected`」。
    """

    fragments: tuple[str, ...] = ()
    name: str = "contains"
    ignore_case: bool = False
    threshold: float = 1.0

    async def measure(self, run: CaseRun) -> MetricResult:
        fragments = self.fragments or (
            (run.case.expected,) if run.case.expected is not None else ()
        )
        if not fragments:
            return MetricResult(
                metric=self.name, score=1.0, threshold=self.threshold, reason="无片段可检查"
            )
        haystack = run.output.lower() if self.ignore_case else run.output
        missing = tuple(
            f for f in fragments if (f.lower() if self.ignore_case else f) not in haystack
        )
        score = (len(fragments) - len(missing)) / len(fragments)
        return MetricResult(
            metric=self.name,
            score=score,
            threshold=self.threshold,
            reason="" if not missing else f"缺少片段: {list(missing)}",
            diagnosis=None if not missing else Diagnosis(category="missing_fact", evidence=missing),
        )


@dataclass(frozen=True, slots=True)
class Regex:
    """输出匹配正则（`search`，不要求整串匹配）。"""

    pattern: str
    name: str = "regex"
    flags: int = 0
    threshold: float = 1.0

    async def measure(self, run: CaseRun) -> MetricResult:
        match = re.search(self.pattern, run.output, self.flags)
        return MetricResult(
            metric=self.name,
            score=1.0 if match else 0.0,
            threshold=self.threshold,
            reason="" if match else f"未匹配 /{self.pattern}/",
            diagnosis=None
            if match
            else Diagnosis(category="format_mismatch", evidence=(_clip(run.output),)),
        )


@dataclass(frozen=True, slots=True)
class ToolCall:
    """工具调用集合是否符合期望。

    | `mode` | 判定 |
    | --- | --- |
    | `exact`（默认） | 实际集合 == 期望集合（多调、少调都失败） |
    | `subset` | 期望集合 ⊆ 实际集合（允许多调） |

    期望集合为空时用 `case.expected_tools`。
    """

    expected: tuple[str, ...] = ()
    name: str = "tool_call"
    mode: str = "exact"
    threshold: float = 1.0

    def __post_init__(self) -> None:
        if self.mode not in ("exact", "subset"):
            raise ValueError(f"ToolCall.mode must be 'exact' or 'subset', got {self.mode!r}")

    async def measure(self, run: CaseRun) -> MetricResult:
        expected = set(self.expected or run.case.expected_tools)
        actual = set(run.tool_calls)
        if not expected and not actual:
            ok, reason = True, ""
        elif self.mode == "exact":
            ok = actual == expected
            reason = (
                ""
                if ok
                else f"期望 {sorted(expected)}，实际 {sorted(actual)}"
                f"（多调 {sorted(actual - expected)}，漏调 {sorted(expected - actual)}）"
            )
        else:
            missing = expected - actual
            ok = not missing
            reason = "" if ok else f"漏调 {sorted(missing)}"
        extra = tuple(sorted(actual - expected))
        return MetricResult(
            metric=self.name,
            score=1.0 if ok else 0.0,
            threshold=self.threshold,
            reason=reason,
            diagnosis=None
            if ok
            else Diagnosis(
                category="tool_misuse", evidence=extra or tuple(sorted(expected - actual))
            ),
        )


def _norm(text: str) -> str:
    """归一化：折叠空白 + 去首尾 + 小写。"""
    return " ".join(text.split()).lower()


def _clip(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit] + "…"
