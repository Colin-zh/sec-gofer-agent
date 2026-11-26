"""Arena：成对比较（两版逐样本谁更好）。**不需要绝对阈值**。

与 `ReportDiff` 的分工：

| 判据 | 回答 | 前提 |
| --- | --- | --- |
| `diff()` + 噪声下限 | 分数涨了多少，超没超过噪声 | 需要**绝对阈值** |
| **arena** | 两版逐样本谁更好 | **不需要阈值**（指标噪声大时更稳） |

两处比 deepeval 多做一步：

1. **交换顺序双判**（`swap=True`）：deepeval 只把名字 mask 成 dummy 消**名字偏置**，
   位置偏置还在；我们 A/B 与 B/A 各判一次，一致计胜、矛盾计平局。
2. **允许平局**：`TIE` 选项。deepeval 强制出胜者，会放大噪声。

`position_bias = 矛盾次数 / 已判次数`——**这个数字能直接量化 judge 的可靠性**，
M5 之后会喂给 `rsi/guard` 的噪声下限。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 C）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sec.llm.calls import CallKind, call_kind
from sec.llm.judge import judge_and_provider

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sec.config.settings import Settings
    from sec.evaluation.metrics.result import Status
    from sec.evaluation.sample import LLMTestCase
    from sec.llm.base import ModelProvider
    from sec.llm.judge import EvalModeName, SystemOneProvider

__all__ = [
    "ArenaGEval",
    "ArenaReport",
    "ArenaTestCase",
    "ArenaVerdict",
    "Contestant",
    "TIE",
]

TIE = "__TIE__"
"""judge 判「分不出高下」时的哨兵（写进 options，不是标签名）。"""

_SHARED_FIELDS = (
    "user_input",
    "reference",
    "reference_contexts",
    "reference_tool_calls",
    "rubric",
)
"""**必须相同**的字段——不同就说明变量没控住，归因会混。"""


@dataclass(frozen=True, slots=True)
class Contestant:
    """一个参赛者：名字 + 它跑出来的完整用例。"""

    name: str
    case: LLMTestCase
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ArenaTestCase:
    """同一输入下的多个参赛者。"""

    contestants: tuple[Contestant, ...]
    name: str | None = None

    def __post_init__(self) -> None:
        if len(self.contestants) < 2:
            raise ValueError("ArenaTestCase 至少需要 2 个 contestant")
        names = [c.name for c in self.contestants]
        if len(names) != len(set(names)):
            raise ValueError(f"contestant 名字必须唯一：{names}")
        baseline = self.contestants[0].case
        for other in self.contestants[1:]:
            for field_name in _SHARED_FIELDS:
                if getattr(baseline, field_name) != getattr(other.case, field_name):
                    raise ValueError(
                        f"contestant {other.name!r} 的 {field_name} 与基线不同——"
                        "arena 要求除输出外其它字段一致，否则赢在别处、归因就混了"
                    )


@dataclass(frozen=True, slots=True)
class ArenaVerdict:
    """一个样本的胜负结论。"""

    case_id: str
    winner: str | None
    """`None` = 平局（交换顺序后矛盾，或 judge 判 tie）。"""
    votes: dict[str, int] = field(default_factory=dict)
    disagreements: int = 0
    """交换顺序后矛盾的次数（0 或 1）。"""
    reason: str = ""
    status: Status = "scored"


@dataclass(frozen=True, slots=True)
class ArenaReport:
    """一批样本的 arena 结果。"""

    verdicts: tuple[ArenaVerdict, ...]

    @property
    def wins(self) -> dict[str, int]:
        """胜场（不含平局）。"""
        counts: dict[str, int] = {}
        for verdict in self.verdicts:
            if verdict.winner is None or verdict.status != "scored":
                continue
            counts[verdict.winner] = counts.get(verdict.winner, 0) + 1
        return counts

    @property
    def ties(self) -> int:
        return sum(1 for v in self.verdicts if v.status == "scored" and v.winner is None)

    @property
    def position_bias(self) -> float:
        """交换顺序后矛盾的比例——**越高说明 judge 越受位置影响**。"""
        scored = [v for v in self.verdicts if v.status == "scored"]
        if not scored:
            return 0.0
        return round(sum(v.disagreements for v in scored) / len(scored), 3)

    def render(self) -> str:
        lines = [f"arena：{len(self.verdicts)} 个样本"]
        for name, count in sorted(self.wins.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {name:<20} 胜 {count}")
        lines.append(f"  平局 {self.ties} · 位置偏置率 {self.position_bias}")
        return "\n".join(lines)


class ArenaGEval:
    """用 judge 判「两版谁更好」（criteria + steps，与 GEval 同源）。"""

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        criteria: str,
        steps: Sequence[str] = (),
        name: str = "arena",
        allow_tie: bool = True,
    ) -> None:
        if not criteria.strip():
            raise ValueError("ArenaGEval 需要 criteria")
        self.provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.criteria = criteria
        self.steps = tuple(steps)
        self.name = name
        self.allow_tie = allow_tie

    async def acompare(self, case: ArenaTestCase, *, swap: bool = True) -> ArenaVerdict:
        """判一个样本。`swap=True` 时两轮（A/B 与 B/A）各判一次。"""
        names = [c.name for c in case.contestants]
        first = await self._judge_once(case, order=names)
        if not swap:
            return ArenaVerdict(
                case_id=case.name or "",
                winner=first,
                votes={name: int(name == first) for name in names},
                reason="单轮判定（未消位置偏置）",
            )

        second_raw = await self._judge_once(case, order=list(reversed(names)))
        votes = {name: 0 for name in names}
        for name in (first, second_raw):
            if name in votes:
                votes[name] += 1

        if first == second_raw:
            # 两轮一致：要么共同判定某版更好，要么两轮都说 TIE
            if first == TIE:
                return ArenaVerdict(
                    case_id=case.name or "",
                    winner=None,
                    votes=votes,
                    reason="两轮都判平局",
                )
            return ArenaVerdict(
                case_id=case.name or "",
                winner=first,
                votes=votes,
                disagreements=0,
                reason="交换顺序后一致",
            )
        return ArenaVerdict(
            case_id=case.name or "",
            winner=None,
            votes=votes,
            disagreements=1,
            reason=f"交换顺序后矛盾（{first} vs {second_raw}）→ 计平局",
        )

    async def _judge_once(self, case: ArenaTestCase, *, order: Sequence[str]) -> str:
        """按给定顺序问一次；把名字 mask 成 A/B 消名字偏置，判完反查。"""
        by_name = {c.name: c for c in case.contestants}
        masked = ["A", "B"]
        mapping = {masked[i]: order[i] for i in range(2)}

        state = {f"输出{masked[i]}": _output_of(by_name[order[i]].case) for i in range(2)}
        instructions = [self.criteria]
        if self.steps:
            instructions.append("判定步骤：")
            instructions.extend(f"{i}. {step}" for i, step in enumerate(self.steps, 1))
        instructions.append("只回答 A、B 或 TIE。")

        options = {"A": "第一个输出更好", "B": "第二个输出更好"}
        if self.allow_tie:
            options[TIE] = "分不出高下"

        with call_kind(CallKind.EVALUATION_JUDGE):
            answer = await self.judge.choice(state, "\n".join(instructions), options=options)
        label = str(answer).strip().strip("\"'`")
        if label == TIE:
            return TIE
        return mapping.get(label, TIE)


async def compare(
    cases: Sequence[ArenaTestCase],
    metric: ArenaGEval,
    *,
    swap: bool = True,
) -> ArenaReport:
    """跑一批 arena 样本，返回胜场 / 平局 / 位置偏置率。"""
    verdicts: list[ArenaVerdict] = []
    for index, case in enumerate(cases):
        entry = case if case.name else ArenaTestCase(case.contestants, name=str(index))
        verdicts.append(await metric.acompare(entry, swap=swap))
    return ArenaReport(tuple(verdicts))


def _output_of(case: LLMTestCase) -> str:
    from sec.evaluation.sample import flatten_texts

    context = ""
    texts = flatten_texts(case.retrieved_contexts)
    if texts:
        context = "\n（检索到的线索：" + "；".join(texts) + "）"
    return f"{case.response or ''}{context}"


__all__ += ["compare"]
