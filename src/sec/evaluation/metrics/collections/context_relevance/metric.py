"""ContextRelevance：检索内容与问题是否相关。

**两个上游口径，由一个开关选择**（`batch` 是**口径开关，不是性能开关**）：

| | `batch=False`（默认） | `batch=True` |
| --- | --- | --- |
| 等价于 | ragas `ContextRelevance` | deepeval `ContextualRelevancyMetric` |
| 判定单位 | 全部 context **拼成一段**整体 | **每条 context** 一次，内部再**拆 statement** |
| 档位 | 3 档（0 无 / 1 部分 / 2 有），双判官平均 | 二值 `yes/no`；`score = yes ÷ statement` |
| 调用 | **固定 2**（judge1 + judge2） | **N**（每条 context 一次）+ 1 次整体 reason |
| 分母 | 无（一次整体评分） | **statement 数** |
| 需要金标 | ❌（只看问题） | ❌（只看问题） |

同一份数据两者数值不可比：ragas 的 1.0 是「拼起来的证据够回答问题」，**不代表每条都干净**；
deepeval 的分数更接近「噪声比例」（1 条完美证据 + 9 条噪声 → 约 0.1）。

与 `ContextRecall` / `ContextPrecision` 的分界：那两个比的是 **reference**，这个比的是**问题**。

契约（与上游有意不同）：问题与 context 完全重复 / context 被问题包含 → `skipped`（上游给 0.0）。

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.context_recall.metric import split_sentences
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["ContextRelevance"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: Jev 三档（ragas 的 0/1/2）。
_LEVELS: tuple[str, ...] = ("不相关", "部分相关", "完全相关")


@dataclass
class _RatingOut:
    rating: int = 0


@dataclass
class _Verdict:
    statement: str = ""
    verdict: str = ""
    reason: str = ""


@dataclass
class _VerdictsOut:
    verdicts: list[_Verdict] = field(default_factory=list)


@dataclass
class _ReasonOut:
    reason: str = ""


class ContextRelevance(Metric):
    """检索内容与问题是否相关（不需要金标）。

    解决什么问题：**检索回来的东西和问题有没有关系**。它只看问题，不看 reference / response，
    所以最便宜、也最粗；要判断「漏没漏金标要的」用 `ContextRecall`，
    「排得好不好」用 `ContextPrecision`。

    Steps:

    - `batch=False`（默认，ragas）：全部 context 拼成一段 → **双判官**各给 0/1/2 →
      `score = (r1/2 + r2/2) / 2`（2 次调用）
    - `batch=True`（deepeval）：**逐条 context** 抽 statement + 判 `yes/no` →
      `score = yes 数 ÷ statement 总数`；末尾再写 1 次整体 reason（N + 1 次调用）

    Usage:

    ```python
    from sec.evaluation.metrics import ContextRelevance
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    contexts = ("退款将在 3 个工作日内原路退回。", "会员积分：消费 1 元积 1 分。")

    # ragas 口径：双判官整体评分（2 次调用）
    metric = ContextRelevance(llm_provider=provider)
    result = await metric.ascore("退款要多久？", contexts)
    print(result.value, result.traces["ratings"])

    # deepeval 口径：逐条 context 拆 statement 算 yes 占比（2 + 1 次调用）
    metric = ContextRelevance(llm_provider=provider, batch=True)
    result = await metric.ascore("退款要多久？", contexts)
    print(result.value, result.traces["verdicts"])
    ```

    Attributes:

    - `batch`：**口径开关**（不是性能开关）。`False`=ragas 双判官整体；`True`=deepeval 逐条拆句
    - `judge1_prompt` / `judge2_prompt`：ragas 的两套判官提示词（各 3 个示例）
    - `verdicts_prompt` / `reason_prompt`：deepeval 的逐条判定与整体 reason
    - `score_prompt` / `jev_verdict_prompt`：两条后端的 Jev 判据
    - `max_retries`：ragas 口径下 rating 非法时的重试次数，默认 5
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `user_input` / 没有检索上下文 | `skipped` |
    | 问题与 context 完全重复、或 context 被问题包含 | `skipped`（上游给 0.0） |
    | ragas 口径 rating 非法且重试耗尽 | `error`（上游给 `nan`） |
    | deepeval 口径 verdicts 为空 | `skipped`（上游给 0） |
    | verdict 非法 / 非 JSON | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        batch: bool = False,
        max_retries: int = 5,
        name: str = "context_relevance",
        threshold: float | None = None,
    ) -> None:
        """初始化检索相关性指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `batch`：**口径开关**。`False`（默认）= ragas 双判官整体 3 档；
          `True` = deepeval 逐条 context 拆 statement 算占比。切换会改变分数
        - `max_retries`：`rating` 非法时重试次数（仅 ragas 口径），默认 5
        - `name`：报告里的指标名，默认 `"context_relevance"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`max_retries < 1`
        """
        if max_retries < 1:
            raise ValueError(f"max_retries 必须 ≥ 1，收到 {max_retries!r}")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self.batch = batch
        self.max_retries = max_retries
        self._init_threshold(threshold, 0.5)
        self.judge1_prompt = PromptDoc.load("judge1", base=_PROMPTS)
        self.judge2_prompt = PromptDoc.load("judge2", base=_PROMPTS)
        self.verdicts_prompt = PromptDoc.load("verdicts_deepeval", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason_deepeval", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_score_ragas", base=_PROMPTS)
        self.jev_verdict_prompt = PromptDoc.load("system_one_verdict_deepeval", base=_PROMPTS)

    async def ascore(self, user_input: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        contexts = self._texts(retrieved_contexts)
        if not user_input or not contexts:
            return self._result(0.0, reason="缺 user_input / 检索上下文，不适用", status="skipped")
        joined = "\n".join(contexts)
        if not joined.strip():
            return self._result(0.0, reason="检索上下文为空，不适用", status="skipped")
        if user_input.strip() == joined.strip() or joined.strip() in user_input.strip():
            # 检索内容就是问题本身（或其子串）→ 退化输入，判 0 分没有意义
            return self._result(
                0.0, reason="检索上下文与问题重复（疑似退化输入）", status="skipped"
            )

        if self.batch:
            return await self._score_deepeval(user_input, contexts)
        return await self._score_ragas(user_input, joined)

    # ── ragas：双判官整体 3 档 ──────────────────────────────

    async def _score_ragas(self, question: str, context: str) -> MetricResult:
        r1 = await self._rating(self.judge1_prompt, question, context)
        r2 = await self._rating(self.judge2_prompt, question, context)
        score = (r1 / 2.0 + r2 / 2.0) / 2.0
        return self._result(
            score,
            reason=f"两个判官给分 {r1:g} / {r2:g}（满分 2）",
            ratings=(r1, r2),
            mode="ragas",
        )

    async def _rating(self, prompt: PromptDoc, question: str, context: str) -> float:
        state = {"user_input": question, "context": context}
        if not isinstance(self.judge, LLMJudge):
            position = await self.judge.score(state, prompt.body, levels=list(_LEVELS))
            return float(min(2.0, max(0.0, round(position))))

        last = ""
        for _ in range(self.max_retries):
            raw = await ask(
                self.llm_provider,
                prompt.render(user_input=question, context=context, output=_RatingOut),
            )
            data = parse_json(raw)
            if data is None:
                last = f"不是合法 JSON：{str(raw)[:60]!r}"
                continue
            try:
                rating = int(from_dict(_RatingOut, data).rating)
            except (TypeError, ValueError) as exc:
                last = f"rating 不可解析：{exc}"
                continue
            if rating not in (0, 1, 2):
                last = f"rating 越界：{rating}"
                continue
            return float(rating)
        raise ValueError(f"连续 {self.max_retries} 次没拿到 0/1/2 的 rating（最后一次：{last}）")

    # ── deepeval：逐条 context 拆 statement ─────────────────

    async def _score_deepeval(self, question: str, contexts: tuple[str, ...]) -> MetricResult:
        per_context: list[dict[str, tuple[str, ...]]] = []
        statements: list[str] = []
        verdicts: list[str] = []
        reasons: list[str] = []
        for context in contexts:
            ctx_statements, ctx_verdicts, ctx_reasons = await self._context_verdicts(
                question, context
            )
            per_context.append({"statements": ctx_statements, "verdicts": ctx_verdicts})
            statements.extend(ctx_statements)
            verdicts.extend(ctx_verdicts)
            reasons.extend(ctx_reasons)

        if not statements:
            return self._result(
                0.0,
                reason="检索上下文里没抽到可判定的 statement",
                status="skipped",
                mode="deepeval",
            )

        passed = sum(1 for v in verdicts if v == "yes")
        score = passed / len(verdicts)
        relevant = tuple(s for s, v in zip(statements, verdicts, strict=False) if v == "yes")
        irrelevant = tuple(r for v, r in zip(verdicts, reasons, strict=False) if v == "no")
        reason = await self._reason(score, question, relevant, irrelevant)
        return self._result(
            score,
            reason=reason,
            verdicts=tuple(verdicts),
            statements=tuple(statements),
            verdict_reasons=tuple(reasons),
            per_context=per_context,
            mode="deepeval",
        )

    async def _context_verdicts(
        self, question: str, context: str
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """一条 context → (statements, verdicts, reasons)。"""
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(input=question, context=context, output=_VerdictsOut),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"相关性判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_VerdictsOut, data).verdicts
            statements = tuple(item.statement for item in items)
            verdicts = tuple(_normalize(item.verdict) for item in items)
            reasons = tuple(item.reason for item in items)
            return statements, verdicts, reasons

        # Jev：规则拆句（中文句末标点也切）→ 逐句 noul
        statements = tuple(split_sentences(context))
        if not statements:
            return (), (), ()
        questions = {
            f"s{i}": {
                "type": "noul",
                "instructions": self.jev_verdict_prompt.body,
                "criteria": {"true": "与问题相关", "false": "与问题无关"},
            }
            for i in range(len(statements))
        }
        answers = await self.judge.decide(
            {"input": question, "statements": list(statements)}, questions
        )
        verdicts, reasons = [], []
        for i in range(len(statements)):
            entry = answers.get(f"s{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 s{i}：{sorted(answers)}")
            verdicts.append("yes" if float(entry["noul"]) >= 0.5 else "no")
            reasons.append("")
        return statements, tuple(verdicts), tuple(reasons)

    async def _reason(
        self,
        score: float,
        question: str,
        relevant: tuple[str, ...],
        irrelevant: tuple[str, ...],
    ) -> str:
        """deepeval 的整体 reason（失败不影响分数）。"""
        try:
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=f"{score:.2f}",
                    input=question,
                    # 变量名与上游一致（`irrelevant_statements` 装的其实是 reason——上游的命名 bug，
                    # 但模板要能逐字对比，所以不擅自改名）
                    irrelevant_statements="\n".join(f"- {r}" for r in irrelevant[:5]) or "（无）",
                    relevant_statements="\n".join(f"- {s}" for s in relevant[:5]) or "（无）",
                    output=_ReasonOut,
                ),
            )
        except Exception:  # noqa: BLE001 — reason 是锦上添花
            return _fallback_reason(score, relevant, irrelevant)
        data = parse_json(raw)
        if data is None:
            return _fallback_reason(score, relevant, irrelevant)
        return from_dict(_ReasonOut, data).reason


def _fallback_reason(score: float, relevant: tuple[str, ...], irrelevant: tuple[str, ...]) -> str:
    total = len(relevant) + len(irrelevant)
    return f"得分 {score:.2f}：{len(relevant)}/{total} 条 statement 与问题相关"


def _normalize(verdict: str) -> str:
    value = (verdict or "").strip().lower()
    if value not in ("yes", "no"):
        raise ValueError(f"verdict 只能是 'yes' / 'no'，收到 {verdict!r}")
    return value
