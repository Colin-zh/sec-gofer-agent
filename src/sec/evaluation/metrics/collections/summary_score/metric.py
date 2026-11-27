"""SummaryScore：摘要质量（默认 deepeval 口径，可切 ragas 廉价口径）。

解决什么问题：
    「这段摘要作为文本好不好」——两个问题：**有没有编**（对齐原文）和**有没有漏**（问题能不能答）。
    结构化压缩另走 `CompactScore`（见设计文档）。

两档口径（**分数不可跨档比较**）：

| `check_fidelity` | 判定模型 | 判据 | 调用 |
| --- | --- | --- | --- |
| `True`（默认） | deepeval `SummarizationMetric` | `min(对齐, 覆盖)`，`borderline` 算失败 | 4~6 |
| `False` | ragas `SummaryScore` | `qa_score`（摘要能否回答原文能答的问题）；不查幻觉 | 3 |

Steps（`check_fidelity=True`）：
    1. 从 `source` 生成 N 个 yes/no 问题（给了 `assessment_questions` 就跳过）
    2. 用 `source` 和 `response` 各答一遍 → `coverage = 原文答 yes 且摘要也答 yes ÷ 原文答 yes`
    3. 把 `response` 拆 claims → 逐条判 `yes/no/borderline` → `alignment = yes 比例`
    4. `score = min(alignment, coverage)`；`include_reason` 时再 1 次写理由

Steps（`check_fidelity=False`）：
    1. 从 `source` 抽 keyphrases → 生成问题 → 只用 `response` 回答
    2. `score = answers == "1" 的比例`

Usage:
    ```python
    metric = SummaryScore(llm_provider=provider)
    r = await metric.ascore(source="……长文……", response="……摘要……")
    print(r.value, r.traces["alignment"], r.traces["coverage"])
    ```

Attributes:
    check_fidelity (`bool`): 是否启用 deepeval 的「对齐」维度（默认 `True`）。
    assessment_questions (`tuple[str, ...] | None`): 固定题集，给了就不生成（省 1 次 + 可复现）。
    n_questions (`int`): 自动生成的问题数，默认 5（deepeval 默认）。
    include_reason (`bool`): 是否写整体理由（默认 `True`）。
    name (`str`): 报告中的指标名，默认 `"summary_score"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - 空 `source` / 空 `response` → `skipped`
    - 生成 0 个问题、或抽 0 条 claims → `skipped`（**不静默给 1.0**；ragas 在这里会除零）
    - verdict 非 yes/no/borderline、或数量不符 → `error`
    - `profile` 记进 `traces`（`"full"` / `"fast"`），跨档不可比
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["SummaryScore"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _Questions:
    questions: list[str] = field(default_factory=list)


@dataclass
class _Keyphrases:
    keyphrases: list[str] = field(default_factory=list)


@dataclass
class _Answers:
    """两种情况共用一个形状：deepeval 是 `yes/no`，ragas 是 `1/0`。"""

    answers: list[str] = field(default_factory=list)


@dataclass
class _Verdict:
    verdict: str = ""
    reason: str = ""


@dataclass
class _Verdicts:
    verdicts: list[_Verdict] = field(default_factory=list)


@dataclass
class _Reason:
    reason: str = ""


class SummaryScore(Metric):
    """摘要质量：默认 deepeval 口径（min 对齐/覆盖），可切 ragas 口径（只测信息量）。

    解决什么问题：
        「摘要有没有编、有没有漏」——不带结构的自由文本摘要。

    Steps:
        1. full 档：生成/复用题集 → 两侧答题 → coverage；拆 claims → alignment → min
        2. fast 档：keyphrases → 问题 → 仅摘要答题 → 比例

    Usage:
        ```python
        metric = SummaryScore(llm_provider=provider, check_fidelity=True)
        result = await metric.ascore(source=原文, response=摘要)
        ```

    Attributes:
        check_fidelity: 是否查幻觉（默认 `True`）。
        assessment_questions: 固定题集。
        n_questions: 自动生成的问题数。
        include_reason: 是否写理由。
        name: 指标名（默认 `"summary_score"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        空输入 / 0 问题 / 0 claims → `skipped`；非法 verdict → `error`。
    """

    #: 单轮指标。
    sample_type = "single"

    def __init__(
        self,
        llm_provider: t.Any = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: t.Any = None,
        check_fidelity: bool = True,
        assessment_questions: tuple[str, ...] | None = None,
        n_questions: int = 5,
        include_reason: bool = True,
        name: str = "summary_score",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            system_one_provider (`SystemOneProvider | None`):
                Jev 后端；给了就走 Jev（full 档：2 条 noul + 1 条 4 档 score）。
            eval_mode (`EvalModeName | None`):
                `"llm"` / `"system_one"`。
            settings (`Settings | None`):
                配置对象，一般不传。
            check_fidelity (`bool`):
                `True`（默认）= deepeval 口径；`False` = ragas 口径（只测信息量）。
            assessment_questions (`tuple[str, ...] | None`):
                固定题集；给了就**不生成问题**（省 1 次调用且可复现）。仅供 full 档使用。
            n_questions (`int`):
                自动生成的问题数，默认 `5`（deepeval 默认）。
            include_reason (`bool`):
                是否写整体理由，默认 `True`。
            name (`str`):
                指标名，默认 `"summary_score"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。

        Raises:
            ValueError: `assessment_questions` 给了空元组，或 `n_questions < 1`。
        """
        if assessment_questions is not None and not assessment_questions:
            raise ValueError("assessment_questions 给了就必须至少一条（或传 None 让指标自己生成）")
        if n_questions < 1:
            raise ValueError("n_questions 至少为 1")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.check_fidelity = check_fidelity
        self.assessment_questions = (
            tuple(assessment_questions) if assessment_questions is not None else None
        )
        self.n_questions = n_questions
        self.include_reason = include_reason
        self.questions_prompt = PromptDoc.load("generate_questions", base=_PROMPTS)
        self.answers_prompt = PromptDoc.load("generate_answers", base=_PROMPTS)
        self.alignment_prompt = PromptDoc.load("alignment", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason", base=_PROMPTS)
        self.keyphrases_prompt = PromptDoc.load("keyphrases", base=_PROMPTS)
        self.ragas_questions_prompt = PromptDoc.load("questions", base=_PROMPTS)
        self.ragas_answers_prompt = PromptDoc.load("answers", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 0.5)

    # ── 公共小工具 ──

    async def _list_of(
        self, prompt: PromptDoc, key: str, output: type, **values: t.Any
    ) -> list[str]:
        raw = await ask(self.llm_provider, prompt.render(output=output, **values))
        data = parse_json(raw)
        if data is None or not isinstance(data, dict):
            raise ValueError(f"{prompt.name} 输出不是合法 JSON：{str(raw)[:60]!r}")
        items = data.get(key)
        if not isinstance(items, list):
            raise ValueError(f"{prompt.name} 输出缺少 {key} 列表：{str(raw)[:60]!r}")
        return [str(item).strip() for item in items if str(item).strip()]

    # ── full 档（deepeval 口径）──

    async def _questions(self, source: str) -> list[str]:
        if self.assessment_questions is not None:
            return list(self.assessment_questions)
        return await self._list_of(
            self.questions_prompt, "questions", _Questions, n=self.n_questions, text=source
        )

    async def _answers(self, text: str, questions: list[str]) -> list[str]:
        return await self._list_of(
            self.answers_prompt, "answers", _Answers, text=text, questions=questions
        )

    async def _claims(self, response: str) -> list[str]:
        """摘要拆 claim（复用 `CompactScore` 的 claim 拆解思路：按句/按断言）。"""
        return [
            segment.strip()
            for segment in response.replace("\n", "。").split("。")
            if segment.strip()
        ]

    async def _alignment(self, claims: list[str], source: str) -> tuple[float, list[str]]:
        raw = await ask(
            self.llm_provider,
            self.alignment_prompt.render(claims=claims, source=source, output=_Verdicts),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"对齐输出不是合法 JSON：{str(raw)[:60]!r}")
        verdicts = list(from_dict(_Verdicts, data).verdicts)
        if len(verdicts) != len(claims):
            raise ValueError(f"verdict 数量 {len(verdicts)} 与 claim 数 {len(claims)} 不符")
        bad: list[str] = []
        ok = 0
        for claim, item in zip(claims, verdicts, strict=False):
            value = (item.verdict or "").strip().lower()
            if value not in ("yes", "no", "borderline"):
                raise ValueError(f"verdict 只能是 yes/no/borderline，收到 {item.verdict!r}")
            if value == "yes":
                ok += 1
            else:
                bad.append(f"{claim}（{value}: {item.reason}）")
        return ok / len(claims), bad

    async def _score_full(self, source: str, response: str) -> MetricResult:
        questions = await self._questions(source)
        if not questions:
            return self._result(0.0, reason="生成不出任何问题，无法判定", status="skipped")
        source_answers = await self._answers(source, questions)
        summary_answers = await self._answers(response, questions)
        if len(source_answers) != len(questions) or len(summary_answers) != len(questions):
            return self._result(0.0, reason="答题数量与问题数不符", status="error")

        answerable = [
            index
            for index, value in enumerate(source_answers)
            if (value or "").strip().lower() == "yes"
        ]
        if not answerable:
            return self._result(
                0.0, reason="原文自己都答不上任何问题，题集不可用", status="skipped"
            )
        covered = sum(
            1 for index in answerable if (summary_answers[index] or "").strip().lower() == "yes"
        )
        coverage = covered / len(answerable)

        claims = await self._claims(response)
        if not claims:
            return self._result(0.0, reason="摘要拆不出任何断言，无法判定对齐", status="skipped")
        alignment, bad_claims = await self._alignment(claims, source)

        score = min(alignment, coverage)
        reason = ""
        if self.include_reason:
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=round(score, 4),
                    contradictions="\n".join(bad_claims) or "（无）",
                    extra_info="（无）",
                    unanswered=(
                        "\n".join(
                            questions[i]
                            for i in answerable
                            if (summary_answers[i] or "").strip().lower() != "yes"
                        )
                        or "（无）"
                    ),
                    output=_Reason,
                ),
            )
            parsed = parse_json(raw)
            if parsed is not None:
                reason = from_dict(_Reason, parsed).reason.strip()

        return self._result(
            float(score),
            reason=reason,
            diagnosis=None
            if score >= 1.0
            else Diagnosis(
                category="summary_quality",
                evidence=(
                    f"alignment={alignment:.2f}",
                    f"coverage={coverage:.2f}",
                ),
            ),
            profile="full",
            alignment=round(alignment, 4),
            coverage=round(coverage, 4),
            claims=len(claims),
            questions=len(questions),
            uncovered_questions=[
                questions[i]
                for i in answerable
                if (summary_answers[i] or "").strip().lower() != "yes"
            ],
            unfaithful_claims=bad_claims,
        )

    # ── fast 档（ragas 口径）──

    async def _score_fast(self, source: str, response: str) -> MetricResult:
        keyphrases = await self._list_of(
            self.keyphrases_prompt, "keyphrases", _Keyphrases, text=source
        )
        if not keyphrases:
            return self._result(0.0, reason="抽不出关键短语，无法生成问题", status="skipped")
        questions = await self._list_of(
            self.ragas_questions_prompt, "questions", _Questions, text=source, keyphrases=keyphrases
        )
        if not questions:
            return self._result(0.0, reason="生成不出任何问题，无法判定", status="skipped")
        answers = await self._list_of(
            self.ragas_answers_prompt, "answers", _Answers, summary=response, questions=questions
        )
        if len(answers) != len(questions):
            return self._result(0.0, reason="答题数量与问题数不符", status="error")
        hits = sum(1 for value in answers if (value or "").strip() in ("1", "yes"))
        score = hits / len(answers)
        return self._result(
            float(score),
            profile="fast",
            answers=answers,
            questions=len(questions),
            keyphrases=len(keyphrases),
        )

    async def ascore(self, response: str, source: str) -> MetricResult:
        """判摘要质量（`source` = 被概括的原文，`response` = 摘要）。"""
        if not (source or "").strip() or not (response or "").strip():
            return self._result(0.0, reason="source/response 不能为空", status="skipped")
        if not isinstance(self.judge, LLMJudge):
            # Jev 路径：full 档用上游那 3 条陈述；fast 档没有 Jev 等价物
            if not self.check_fidelity:
                return self._result(
                    0.0,
                    reason="fast 档（ragas 口径）只支持 LLM 后端",
                    status="skipped",
                )
            questions = await self._questions(source)
            if not questions:
                return self._result(0.0, reason="生成不出任何问题", status="skipped")
            source_answers = await self._answers(source, questions)
            answerable = [i for i, v in enumerate(source_answers) if (v or "").lower() == "yes"]
            if not answerable:
                return self._result(0.0, reason="原文答不上任何问题", status="skipped")
            answers = await self.judge.decide(
                {
                    "source": source,
                    "summary": response,
                    "questions": [questions[i] for i in answerable],
                },
                {
                    "faithful": {
                        "type": "noul",
                        "instructions": "摘要的每条断言是否都与原文事实一致？",
                        "criteria": {"true": "一致", "false": "有编造"},
                    },
                    "covers": {
                        "type": "noul",
                        "instructions": "摘要是否覆盖了原文的主要内容？",
                        "criteria": {"true": "覆盖", "false": "漏"},
                    },
                    "preserved": {
                        "type": "score",
                        "instructions": "摘要在多大程度上保留了原文的重要信息？",
                        "levels": ["几乎没有", "不到一半", "大部分", "全部"],
                    },
                },
            )
            faithful = float(answers["faithful"]["noul"])
            covers = float(answers["covers"]["noul"])
            preserved = float(answers["preserved"]["score"])
            score = min(faithful, covers, preserved)
            return self._result(
                float(score),
                profile="full",
                backend="Jev",
                faithful=round(faithful, 4),
                covers=round(covers, 4),
                preserved=round(preserved, 4),
            )
        try:
            if self.check_fidelity:
                return await self._score_full(source, response)
            return await self._score_fast(source, response)
        except ValueError as exc:
            # 解析失败 / verdict 非法 / 数量不符：都是 `error`，不猜分数
            return self._result(0.0, reason=str(exc), status="error")
