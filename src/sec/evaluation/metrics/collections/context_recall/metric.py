"""ContextRecall：reference 的每句话能否归因到检索上下文（对齐 ragas 同名指标）。

**ragas 口径（1 次调用）**：把所有 context 拼成一段，连同 `reference` 一起交给模型，
由模型**自己拆句**并逐句给 `attributed ∈ {0,1}`：

```text
score = attributed 数 ÷ statement 数
```

**Jev 路径**：Jev 只会回答 yes/no，没法顺手拆句，所以先用**规则拆句**
（等价 deepeval 的 `split_sentences`：按 `.!?` 后空白切）再逐句 `noul`。
两种后端的拆句方式不同（LLM 拆 vs 规则拆），分数不能跨后端比较——见 `指标详解`。

契约（与上游有意不同）：

| 情况 | ragas | deepeval | sec |
| --- | --- | --- | --- |
| 没 `reference` | 抛错 | 缺列报错 | `skipped` |
| 没检索到任何东西 | 抛错 | 缺列报错 | **`0.0` + `retrieval_miss` 诊断**（可判定） |
| `classifications` 为空 | `nan` | `0` | `skipped` |

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

import re
import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["ContextRecall"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: 规则拆句：一段「非句末标点」+ 可选的句末标点算一句。
#:
#: deepeval 的 `split_sentences` 只切 `.!?`（`(?<=[.!?])\s+`），**中文句号根本不切**；
#: 这里补上 `。！？；`（sec 增补，理由同 `QuotedSpansAlignment` 的中文兼容）。
_SENTENCE_END = re.compile(r"[^.!?\u3002\uff01\uff1f\uff1b]+[.!?\u3002\uff01\uff1f\uff1b]?")


def split_sentences(text: str) -> list[str]:
    """把 `reference` 拆成句子（Jev 路径用；LLM 路径由模型自己拆）。"""
    return [m.group(0).strip() for m in _SENTENCE_END.finditer(text or "") if m.group(0).strip()]


@dataclass
class _Classification:
    statement: str = ""
    reason: str = ""
    attributed: int = 0


@dataclass
class _ClassificationsOut:
    classifications: list[_Classification] = field(default_factory=list)


class ContextRecall(Metric):
    """检索召回：金标（reference）里的每句话，有多少能在检索上下文里找到支撑。

    解决什么问题：**该检索到的有没有检索到**——分母是 reference 的句子数，
    不是 context 的条数。它不惩罚「检索多了」（那是 `ContextPrecision`）。

    Steps:

    1. 把 `retrieved_contexts` 拼成一段，与 `question` / `reference` 一起交给模型（**1 次调用**）
    2. 模型自己拆句，逐句给 `attributed ∈ {0,1}` + reason（ragas 的 3 个 few-shot）
    3. `score = attributed 数 ÷ statement 数`

    Jev 后端：规则拆句（`split_sentences`）→ 逐句 `noul`（判据来自
    `prompts/system_one_verdict.md`，译自 deepeval `_experimental_system_one_verdict`）。

    Usage:

    ```python
    from sec.evaluation.metrics import ContextRecall
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    metric = ContextRecall(llm_provider=provider)      # 1 次调用
    result = await metric.ascore(
        user_input="退款要多久？运费谁出？",
        retrieved_contexts=(
            "退款将在 3 个工作日内原路退回。",
            "退回运费由买家承担。",
        ),
        reference="退款 3 个工作日原路退回，退回运费由买家承担。",
    )
    print(result.value, result.status)                 # 1.0, scored
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `verdicts_prompt`：逐句归因提示词（ragas `ContextRecallPrompt` 的中文版，含 3 个 few-shot）
    - `score_prompt`：Jev 判据（deepeval `_experimental_system_one_verdict` 的译文）
    - `threshold`：通过阈值，默认 `0.7`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没 `reference` | `skipped` |
    | 没检索到任何东西 | `0.0` + `Diagnosis(retrieval_miss)`（可判定：确实没检索到） |
    | `classifications` 为空 | `skipped`（上游给 `nan` / `0`） |
    | `attributed` 不是 0/1、或输出不是合法 JSON | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "context_recall",
        threshold: float | None = None,
    ) -> None:
        """初始化检索召回指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"context_recall"`
        - `threshold`：通过阈值，默认 `0.7`
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.7)
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_verdict", base=_PROMPTS)

    async def ascore(
        self,
        user_input: str,
        retrieved_contexts: tuple[str, ...],
        reference: str | None,
    ) -> MetricResult:
        if not reference:
            return self._result(0.0, reason="用例没标 reference，不适用", status="skipped")
        retrieved = self._texts(retrieved_contexts)
        if not retrieved:
            # 「确实没检索到」是可判定的：recall = 0，并给出可执行的诊断
            return self._result(
                0.0,
                reason="没有检索到任何内容",
                diagnosis=Diagnosis(category="retrieval_miss", suggestion="先检索再回答"),
            )

        statements, attributed, reasons = await self._classify(user_input, retrieved, reference)
        if not statements:
            return self._result(0.0, reason="reference 里没拆出可核对的句子", status="skipped")

        score = sum(attributed) / len(attributed)
        missing = tuple(s for s, a in zip(statements, attributed, strict=False) if not a)
        ok = self.passed(score)
        return self._result(
            score,
            reason=(
                f"{sum(attributed)}/{len(attributed)} 条金标信息都能在检索内容里找到"
                if ok
                else f"{len(missing)}/{len(attributed)} 条金标信息没检索到："
                + "；".join(missing[:3])
            ),
            diagnosis=None
            if ok
            else Diagnosis(
                category="retrieval_miss",
                evidence=missing,
                suggestion="扩大检索范围或改写查询",
            ),
            statements=tuple(statements),
            attributed=tuple(attributed),
            verdict_reasons=tuple(reasons),
        )

    # ── 两条后端 ────────────────────────────────────────────

    async def _classify(
        self, question: str, contexts: tuple[str, ...], reference: str
    ) -> tuple[list[str], list[int], list[str]]:
        context = "\n".join(contexts)
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    question=question or "（无）",
                    context=context,
                    answer=reference,
                    output=_ClassificationsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"归因判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_ClassificationsOut, data).classifications
            statements, attributed, reasons = [], [], []
            for item in items:
                if item.attributed not in (0, 1):
                    raise ValueError(f"attributed 只能是 0/1，收到 {item.attributed!r}")
                statements.append(item.statement)
                attributed.append(int(item.attributed))
                reasons.append(item.reason)
            return statements, attributed, reasons

        # Jev：规则拆句 → 逐句 noul
        statements = split_sentences(reference)
        if not statements:
            return [], [], []
        questions = {
            f"s{i}": {
                "type": "noul",
                "instructions": self.score_prompt.body,
                "criteria": {"true": "能归因到检索内容", "false": "找不到支撑"},
            }
            for i in range(len(statements))
        }
        answers = await self.judge.decide(
            {"sentence": statements, "retrieval_context": list(contexts)}, questions
        )
        attributed, reasons = [], []
        for i in range(len(statements)):
            entry = answers.get(f"s{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 s{i}：{sorted(answers)}")
            attributed.append(1 if float(entry["noul"]) >= 0.5 else 0)
            reasons.append("")
        return statements, attributed, reasons
