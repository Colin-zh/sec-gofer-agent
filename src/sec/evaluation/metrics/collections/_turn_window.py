"""多轮「逐窗口」指标的共用骨架（`TurnFaithfulness` / `TurnContext*` 同构）。

三个上游多轮指标（deepeval 的 `TurnContextual{Precision,Recall,Relevancy}Metric`）流程完全一样：

```text
1. 切交互单元（unit_interactions）
2. 每个单元一个滑动窗口（turn_windows，window_size=10，证据按窗口累积）
3. 每个窗口算一个分（窗口内 N 次调用）
4. 会话分 = 各窗口分的均值；末尾写一段整体 reason
```

差别只在第 3 步「窗口内怎么判」，所以把 1/2/4 抽到这里。

**与上游的差异（有意）**：窗口内没有检索上下文（或抽不出可判定的对象）→ **跳过该窗口**；
所有窗口都被跳过 → `skipped`。上游这时给 `1.0`（"There were no retrieval contexts…"），
等于「没检索到 = 完美」，与仓库契约冲突。
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path  # noqa: F401 — 供子类构造 prompts 路径

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.units import Window, turn_windows, unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["TurnWindowMetric", "WindowOutcome"]


@dataclass(frozen=True, slots=True)
class WindowOutcome:
    """一个窗口的判定结果；`score=None` 表示该窗口被跳过。"""

    score: float | None
    reason: str = ""
    trace: dict[str, t.Any] = field(default_factory=dict)


class TurnWindowMetric(Metric):
    """逐窗口打分的基类。子类只需实现 `_window_score(window)` 和加载提示词。"""

    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        window_size: int = 10,
        include_reason: bool = True,
        name: str,
        threshold: float | None = None,
    ) -> None:
        if window_size < 1:
            raise ValueError(f"window_size 必须 ≥ 1，收到 {window_size!r}")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self.window_size = window_size
        self.include_reason = include_reason
        self._init_threshold(threshold, 0.5)
        self.final_reason_prompt: PromptDoc | None = None

    # ── 子类实现 ────────────────────────────────────────────

    async def _window_score(self, window: Window, **ctx: t.Any) -> WindowOutcome:
        """判一个窗口。返回 `WindowOutcome(score=None)` 表示「该窗口不可评」。

        `ctx` 是 `ascore` 传下来的额外上下文（例如 `expected_outcome`），
        **不要**存成实例属性——同一个指标实例会被并发复用到多个样本上。
        """
        raise NotImplementedError

    # ── 骨架 ────────────────────────────────────────────────

    async def _aggregate(
        self, turns: tuple[Turn, ...], *, label: str, **ctx: t.Any
    ) -> MetricResult:
        units = unit_interactions(turns)
        if not units:
            return self._result(
                0.0,
                reason="没有可评的交互单元（需要 user 请求 + assistant 回复成对出现）",
                status="skipped",
            )

        windows = turn_windows(units, self.window_size)
        outcomes = [await self._window_score(window, **ctx) for window in windows]
        scored = [outcome for outcome in outcomes if outcome.score is not None]
        if not scored:
            return self._result(
                0.0,
                reason="所有窗口里都没有可评的检索内容（没有证据就没有「" + label + "」可言）",
                status="skipped",
                windows=[],
            )

        score = sum(outcome.score or 0.0 for outcome in scored) / len(scored)
        reasons = [outcome.reason for outcome in scored]
        if self.include_reason and self.final_reason_prompt is not None:
            reason = await self._final_reason(score, reasons, label)
        else:
            worst = min(scored, key=lambda o: o.score or 0.0)
            reason = (
                f"{len(scored)} 个窗口的均值（{len(units)} 个单元，最低窗口得分 {worst.score:.2f}）"
            )
        return self._result(
            score,
            reason=reason,
            windows=[
                {"index": windows[i].index, "score": outcome.score, "reason": outcome.reason}
                for i, outcome in enumerate(outcomes)
                if outcome.score is not None
            ],
            skipped_windows=sum(1 for outcome in outcomes if outcome.score is None),
            window_reasons=tuple(reasons),
        )

    async def _final_reason(self, score: float, reasons: list[str], label: str) -> str:
        """整体 reason（上游 `generate_final_reason`）；失败退回确定性摘要。"""
        from sec.evaluation.metrics._llm import ask
        from sec.prompt import from_dict, parse_json

        assert self.final_reason_prompt is not None
        try:
            raw = await ask(
                self.llm_provider,
                self.final_reason_prompt.render(
                    final_score=f"{score:.2f}",
                    success="通过" if self.passed(score) else "未通过",
                    reasons="\n".join(f"- {r}" for r in reasons if r) or "（无）",
                    output=_ReasonOut,
                ),
            )
        except Exception:  # noqa: BLE001 — reason 是锦上添花
            return f"{label} 得分 {score:.2f}（{len(reasons)} 个窗口的平均）"
        data = parse_json(raw)
        if data is None:
            return f"{label} 得分 {score:.2f}（{len(reasons)} 个窗口的平均）"
        return from_dict(_ReasonOut, data).reason


@dataclass
class _ReasonOut:
    reason: str = ""


def _prompts_dir(name: str) -> Path:
    """`collections/<name>/prompts`（子类 `__init__` 里用）。"""
    return Path(__file__).resolve().parent / name / "prompts"
