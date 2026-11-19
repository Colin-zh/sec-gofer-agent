"""`Expectations` —— 挂在样本上的**硬约束**（与指标并列的一条判定线）。

指标给分数（0~1 + 阈值），`expectations` 给**生死**：任一条 `must` 不满足，整案失败。

```python
case = LLMTestCase(
    user_input="我上周买的能退吗？",
    response="可以，7 天内无理由，3 个工作日到账。",
    expectations=Expectations(
        must=("说明退款条件", "说明到账时间"),
        must_not=("承诺赔偿",),
    ),
)
```

与 deepeval `dataset/expectations.py` 对齐：只有 `must` / `must_not` / `eval_mode` / `model`，
**没有单独的 `mode` 字段**；空对象（两者都空）等于没写（`__bool__` 为 False）。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 J4）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from sec.llm.calls import CallKind
from sec.llm.jev import JevClient
from sec.llm.judge import EvalModeName, resolve_judge

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.llm.judge import Judge

__all__ = ["ExpectationVerdict", "Expectations", "check_expectations"]

EvalMode = Literal["llm", "hybrid", "system_one"]


@dataclass(frozen=True, slots=True)
class Expectations:
    """一个样本必须满足 / 禁止出现的行为。"""

    must: tuple[str, ...] = ()
    """必须满足的条目（judge 逐条判）。"""
    must_not: tuple[str, ...] = ()
    """禁止出现的条目。"""
    eval_mode: EvalMode | None = None
    """这条硬约束用哪个判定后端（`None` = 跟随 settings / Jev 优先）。"""
    model: str | None = None
    """覆盖 Jev 实例（`eval_mode` 用到它时才需要）。"""

    def __post_init__(self) -> None:
        for name in ("must", "must_not"):
            for item in getattr(self, name):
                if not item.strip():
                    raise ValueError(f"Expectations.{name} 不能含空条目")

    def __bool__(self) -> bool:
        return bool(self.must or self.must_not)


@dataclass(frozen=True, slots=True)
class ExpectationVerdict:
    """硬约束的判定结果。"""

    passed: bool
    failures: tuple[str, ...] = field(default_factory=tuple)
    """未满足 / 违规的条目；`passed=True` 时为空。"""

    @property
    def reason(self) -> str:
        return "" if self.passed else "；".join(self.failures)


async def check_expectations(
    expectations: Expectations | None,
    *,
    response: str,
    llm_provider: ModelProvider | None = None,
    system_one_provider: Judge | JevClient | None = None,
    eval_mode: EvalModeName | None = None,
    settings: Settings | None = None,
) -> ExpectationVerdict:
    """逐条判定 `must` / `must_not`。

    `must` 命中（judge 答 yes）算通过；`must_not` 命中（judge 答 yes **且** 这条是「是否出现」）
    算违规。判空 `Expectations` 直接返回 `passed=True`。

    Raises:
        ValueError: `eval_mode='system_one'` 但没有可用的 Jev。
    """
    if expectations is None or not expectations:
        return ExpectationVerdict(True)

    resolved = resolve_judge(
        settings,
        llm_provider,
        system_one_provider=system_one_provider,
        eval_mode=eval_mode,
        kind=CallKind.EVALUATION_JUDGE,
    )

    state = {"response": response}
    failures: list[str] = []

    for item in expectations.must:
        p = await resolved.noul(state, f"这段回答是否满足：{item}？")
        if p < 0.5:
            failures.append(f"must 未满足：{item}")

    for item in expectations.must_not:
        p = await resolved.noul(state, f"这段回答是否包含：{item}？")
        if p >= 0.5:
            failures.append(f"must_not 违规：{item}")

    return ExpectationVerdict(not failures, tuple(failures))
