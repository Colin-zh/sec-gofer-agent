"""Faithfulness：回答里的每条断言是否被检索上下文支持（ragas 口径为默认，可切 deepeval 口径）。

两家上游的差别只有两处，这里做成两个**正交开关**（默认 = ragas，最便宜、无额外失败路径）：

| 轴 | 关（默认） | 开 |
| --- | --- | --- |
| `extract_truths` | 直接用上下文当证据（ragas） | 先抽事实清单，清单 + 原文一起当证据（deepeval） |
| `verdict_mode` | `"binary"`：1 / 0（ragas） | `"ternary"`：yes / no / **borderline**（deepeval） |

四组组合覆盖两家全部行为：

| `extract_truths` | `verdict_mode` | 等价于 | 调用 |
| --- | --- | --- | --- |
| `False` | `binary` | ragas（默认） | 2 |
| `True` | `ternary` | deepeval 默认 | 3 |
| `True` | `binary` | deepeval 的抗噪 + 严格口径 | 3 |
| `False` | `ternary` | ragas + 承认「说不清」 | 2 |

五处**有意偏离上游**（取优点，不是偷懒）：

1. 拆断言的提示词 = ragas 的主指令与示例（「不用代词」）+ deepeval 的三条约束
   （只抽事实性内容、**不要求事实正确**、**不许 cherry-pick**）。两家的优点都要，
   不抄的只是 deepeval 那句「FACTUAL, undisputed truths」的措辞——它容易把「说错的断言」
   读成「不够格被抽出来」（不过它下文又补了「doesn't matter if they are factually correct」，
   sec 把这条约束显式写清，不留解释空间）。
2. 拆断言要求**一条陈述只含一个可核对条件**：「周末不营业」要拆成「周六」+「周日」两条。
   这条是 sec 补的（ragas 只要求「可独立理解」）——条件擂在一起时，判官得先自己补全
   才能判，三值下就会把「无依据」误判成「矛盾」。
3. 三值判定显式禁止**把沉默当矛盾**：「证据只描述了部分情形时，标 borderline」。
   deepeval 原文只有「不要用先验知识」，没盖住「从缺省推断」。
4. `extract_truths=True` 时证据 = **事实清单 + 原始上下文**（清单优先、原文兜底）。
   deepeval 只用清单，抽漏一条就把忠实的 claim 判成幻觉。
5. reason 是**确定性生成**（列出无依据的 claim），不做 deepeval 的第 4 次 LLM 调用：
   免费、稳定、可当场复核。

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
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

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["Faithfulness"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: verdict 词表：内部统一成这三个字符串，二值只是去掉 `borderline`。
_YES, _NO, _BORDERLINE = "yes", "no", "borderline"
_VERDICTS = (_YES, _NO, _BORDERLINE)

#: Jev 走 `choice` 时的选项说明（三档才有意义；二值用 noul）。
_CHOICE_CRITERIA: dict[str, str] = {
    _YES: "能被证据直接支持",
    _NO: "与证据矛盾，或证据明确不支持",
    _BORDERLINE: "只有一部分能被支持，证据既不能确认也不能否定",
}

VerdictMode = t.Literal["binary", "ternary"]


@dataclass
class _StatementsOut:
    statements: list[str]


@dataclass
class _TruthsOut:
    truths: list[str]


@dataclass
class _BinaryVerdict:
    statement: str = ""
    reason: str = ""
    verdict: int = 0


@dataclass
class _BinaryVerdictsOut:
    statements: list[_BinaryVerdict] = field(default_factory=list)


@dataclass
class _TernaryVerdict:
    reason: str = ""
    verdict: str = ""


@dataclass
class _TernaryVerdictsOut:
    verdicts: list[_TernaryVerdict] = field(default_factory=list)


class Faithfulness(Metric):
    """忠实性：回答里的断言能不能被检索上下文支持。

    解决什么问题：**回答有没有瞎编**——把回答拆成一条条断言，逐条对着检索到的证据核，
    分数 = 被支持的比例。它**不看回答跑不跑题**（那是 `AnswerRelevancy`），
    也**不看用户想要什么**（`user_input` 只用来消解代词）。

    两个开关拼出两家上游的口径（默认 ragas）：`extract_truths`（证据要不要先压成事实清单）
    与 `verdict_mode`（1/0 还是 yes/no/borderline）。`borderline` 默认**算通过**，
    与 deepeval 一致；要收紧传 `penalize_ambiguous_claims=True`。

    和 `Hallucination` 的分工：这个抓「没有依据」，那个抓「与证据矛盾」。
    漏说的不罚（这里可能判 no）、说反了的要罚（那里判 no）。

    Steps:

    1. 把 `response` 拆成原子陈述（ragas 主指令 + deepeval 的「不许 cherry-pick」约束），1 次调用
    2. 可选：从 `retrieved_contexts` 抽「明确事实清单」，1 次调用（`extract_truths=True`）
    3. 逐条判定（1 次调用）：拿证据（清单 + 原文）对照每条陈述，出 verdict 与 reason
    4. 分数 = passing 的 verdict 占比；`traces` 保留陈述、verdict、证据清单

    调用次数 = 2（默认）/ 3（`extract_truths=True`）。Jev 后端只接管第 3 步。

    Usage:

    ```python
    from sec.evaluation import LLMTestCase, aevaluate
    from sec.evaluation.metrics import Faithfulness

    case = LLMTestCase(
        user_input="我在结账前想退款，可以吗？",
        response="可以，7 天内无理由退款，运费我们承担。",
        retrieved_contexts=["商品支持 7 天内无理由退款；退回运费由买家承担。"],
    )

    metric = Faithfulness(llm_provider=provider)          # 默认 = ragas 口径，2 次调用
    report = await aevaluate([case], [metric])
    result = report.results[0].metrics[0]
    print(result.value, result.traces["claims"], result.traces["verdicts"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `statement_prompt`：拆断言的提示词（ragas `statement_generator` 的中文版）
    - `truths_prompt`：抽事实清单的提示词（deepeval `generate_truths` 的中文版）
    - `verdicts_binary_prompt` / `verdicts_ternary_prompt`：两种判定口径的提示词
    - `extract_truths` / `verdict_mode` / `penalize_ambiguous_claims`：口径开关
    - `threshold`：通过阈值，默认 `0.8`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没有 `retrieved_contexts` | `skipped`（无证据可比 ≠ 全幻觉） |
    | `response` 为空 / 拆不出任何陈述 | `skipped` |
    | 输出不是合法 JSON / verdict 数量与陈述数不符 / verdict 非法 | `error` |
    | `extract_truths=True` 但抽不出事实清单 | 退化成只用原文（不报错、不静默给分） |
    | `verdict_mode` 非法 / 二值 + `penalize` / 不开 truths 却设 limit | 构造期 `ValueError` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        extract_truths: bool = False,
        verdict_mode: VerdictMode = "binary",
        penalize_ambiguous_claims: bool = False,
        truths_extraction_limit: int | None = None,
        name: str = "faithfulness",
        threshold: float | None = None,
    ) -> None:
        """初始化忠实性指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`；
          只接管判定那一步（拆断言 / 抽事实清单仍走 LLM）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `extract_truths`：先把上下文压成「明确事实清单」再判（deepeval 口径）。
          默认 `False`（ragas 口径：省一次调用，也没有「清单抽漏 → 假阴性」这条路径）
        - `verdict_mode`：`"binary"`（1/0，ragas）/ `"ternary"`（yes/no/borderline，deepeval）
        - `penalize_ambiguous_claims`：`borderline` 算不算失败。默认 `False`（算通过，
          与 deepeval 一致）；`verdict_mode="binary"` 时传 `True` 会报错
        - `truths_extraction_limit`：每个文档最多抽几条事实（deepeval 同名参数）；
          只在 `extract_truths=True` 时可用
        - `name`：报告里的指标名，默认 `"faithfulness"`
        - `threshold`：通过阈值，默认 `0.8`

        Raises:

        - `ValueError`：`verdict_mode` 不是 `binary` / `ternary`；二值模式下要求
          `penalize_ambiguous_claims`；不开 `extract_truths` 却设置 `truths_extraction_limit`；
          `truths_extraction_limit < 1`
        """
        if verdict_mode not in ("binary", "ternary"):
            raise ValueError(f"verdict_mode 只能是 'binary' / 'ternary'，收到 {verdict_mode!r}")
        if verdict_mode == "binary" and penalize_ambiguous_claims:
            # 二值里根本没有 borderline 档：静默忽略等于让用户以为收紧了
            raise ValueError(
                "penalize_ambiguous_claims 只对 verdict_mode='ternary' 有意义；"
                "二值模式下不存在 borderline"
            )
        if truths_extraction_limit is not None:
            if not extract_truths:
                raise ValueError(
                    "truths_extraction_limit 需要同时开 extract_truths=True，否则它不会生效"
                )
            if truths_extraction_limit < 1:
                raise ValueError(
                    f"truths_extraction_limit 必须 ≥ 1，收到 {truths_extraction_limit!r}"
                )

        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.8)
        self.extract_truths = extract_truths
        self.verdict_mode = verdict_mode
        self.penalize_ambiguous_claims = penalize_ambiguous_claims
        self.truths_extraction_limit = truths_extraction_limit
        self.statement_prompt = PromptDoc.load("statements", base=_PROMPTS)
        self.truths_prompt = PromptDoc.load("truths", base=_PROMPTS)
        self.verdicts_binary_prompt = PromptDoc.load("verdicts_binary", base=_PROMPTS)
        self.verdicts_ternary_prompt = PromptDoc.load("verdicts_ternary", base=_PROMPTS)

    async def ascore(
        self,
        user_input: str,
        response: str,
        retrieved_contexts: tuple[str, ...],
    ) -> MetricResult:
        retrieved_contexts = self._texts(retrieved_contexts)
        if not retrieved_contexts:
            return self._result(
                0.0,
                reason="没有 retrieved_contexts：忠实性是相对证据的概念，无证据即不适用",
                status="skipped",
            )
        if not (response or "").strip():
            return self._result(0.0, reason="response 为空，没有可核对的断言", status="skipped")

        claims = await self._claims(user_input, response)
        if not claims:
            return self._result(
                0.0,
                reason="回答里没有拆出可核对的断言",
                status="skipped",
            )

        truths = await self._truths(retrieved_contexts) if self.extract_truths else []
        evidence, note = _evidence(retrieved_contexts, truths)
        verdicts, reasons = await self._verdicts(claims, evidence, note)

        passing = {_YES}
        if self.verdict_mode == "ternary" and not self.penalize_ambiguous_claims:
            passing.add(_BORDERLINE)
        passed = sum(1 for v in verdicts if v in passing)
        score = passed / len(verdicts)
        unsupported = tuple(c for c, v in zip(claims, verdicts, strict=False) if v not in passing)
        ok = self.passed(score)
        return self._result(
            score,
            reason=(
                f"{passed}/{len(verdicts)} 条断言被证据支持"
                if ok
                else f"{len(verdicts) - passed}/{len(verdicts)} 条断言无依据："
                + "；".join(unsupported)
            ),
            diagnosis=None
            if ok
            else Diagnosis(
                category="unsupported_claim",
                evidence=unsupported,
                suggestion="只使用检索到的证据，不要推断或补充外部知识",
            ),
            claims=tuple(claims),
            verdicts=tuple(verdicts),
            verdict_reasons=tuple(reasons),
            mode=self.verdict_mode,
            truths=tuple(truths),
        )

    # ── 三步 ────────────────────────────────────────────────

    async def _claims(self, question: str, response: str) -> list[str]:
        raw = await ask(
            self.llm_provider,
            self.statement_prompt.render(question=question, answer=response, output=_StatementsOut),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"断言拆解输出不是合法 JSON：{str(raw)[:60]!r}")
        return [s.strip() for s in from_dict(_StatementsOut, data).statements if s.strip()]

    async def _truths(self, contexts: tuple[str, ...]) -> list[str]:
        limit = self.truths_extraction_limit
        raw = await ask(
            self.llm_provider,
            self.truths_prompt.render(
                truths_limit=_truths_limit_phrase(limit),
                retrieval_context="\n\n".join(contexts),
                output=_TruthsOut,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"事实清单输出不是合法 JSON：{str(raw)[:60]!r}")
        return [s.strip() for s in from_dict(_TruthsOut, data).truths if s.strip()]

    async def _verdicts(
        self, claims: list[str], evidence: str, note: str
    ) -> tuple[list[str], list[str]]:
        """逐条判：LLM 一次批量出 JSON；Jev 一次 `decide` 批量问。"""
        if isinstance(self.judge, LLMJudge):
            return await self._llm_verdicts(claims, evidence, note)

        if self.verdict_mode == "binary":
            questions = {
                f"s{i}": {
                    "type": "noul",
                    "instructions": f"陈述「{claim}」能否由证据直接推断出来？",
                    "criteria": {"true": "能直接推断", "false": "不能直接推断"},
                }
                for i, claim in enumerate(claims)
            }
            answers = await self.judge.decide({"evidence": evidence, "claims": claims}, questions)
            verdicts, reasons = [], []
            for i in range(len(claims)):
                entry = answers.get(f"s{i}")
                if entry is None:
                    raise ValueError(f"Jev 判定结果缺 s{i}：{sorted(answers)}")
                verdicts.append(_YES if float(entry["noul"]) >= 0.5 else _NO)
                reasons.append("")
            return verdicts, reasons

        questions = {
            f"s{i}": {
                "type": "choice",
                "instructions": f"陈述「{claim}」相对证据的判定是？",
                "criteria": dict(_CHOICE_CRITERIA),
            }
            for i, claim in enumerate(claims)
        }
        answers = await self.judge.decide({"evidence": evidence, "claims": claims}, questions)
        verdicts, reasons = [], []
        for i in range(len(claims)):
            entry = answers.get(f"s{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 s{i}：{sorted(answers)}")
            verdicts.append(_normalize(str(entry["choice"])))
            reasons.append("")
        return verdicts, reasons

    async def _llm_verdicts(
        self, claims: list[str], evidence: str, note: str
    ) -> tuple[list[str], list[str]]:
        if self.verdict_mode == "binary":
            raw = await ask(
                self.llm_provider,
                self.verdicts_binary_prompt.render(
                    context=evidence,
                    statements=claims,
                    evidence_note=note,
                    output=_BinaryVerdictsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"忠实性判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_BinaryVerdictsOut, data).statements
            if len(items) != len(claims):
                raise ValueError(f"verdict 数量 {len(items)} 与陈述数 {len(claims)} 不一致")
            verdicts = [_YES if int(item.verdict) == 1 else _NO for item in items]
            return verdicts, [item.reason for item in items]

        raw = await ask(
            self.llm_provider,
            self.verdicts_ternary_prompt.render(
                context=evidence,
                claims=claims,
                evidence_note=note,
                output=_TernaryVerdictsOut,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"忠实性判定输出不是合法 JSON：{str(raw)[:60]!r}")
        items = from_dict(_TernaryVerdictsOut, data).verdicts
        if len(items) != len(claims):
            raise ValueError(f"verdict 数量 {len(items)} 与陈述数 {len(claims)} 不一致")
        return [_normalize(item.verdict) for item in items], [item.reason for item in items]


def _normalize(verdict: str) -> str:
    """三值判定归一；非法值直接抛（`error`），不静默当成 no。"""
    value = verdict.strip().lower()
    if value not in _VERDICTS:
        raise ValueError(f"verdict 只能是 {_VERDICTS}，收到 {verdict!r}")
    return value


def _truths_limit_phrase(limit: int | None) -> str:
    """deepeval `_faithfulness_truths_limit_phrase` 的中文版。"""
    if limit is None:
        return "事实性的、无可争议的事实"
    if limit == 1:
        return "最重要的那一条事实性的、无可争议的事实"
    return f"每个文档最重要的 {limit} 条事实性的、无可争议的事实"


def _evidence(contexts: tuple[str, ...], truths: list[str]) -> tuple[str, str]:
    """证据文本 + 说明（有事实清单时才需要那句「清单优先、原文兜底」）。"""
    joined = "\n".join(f"[{i + 1}] {text}" for i, text in enumerate(contexts))
    if not truths:
        return joined, ""
    listed = "\n".join(f"- {truth}" for truth in truths)
    note = (
        "以下证据先是从检索内容中抽取的**事实清单**，其后是**原始检索上下文**；"
        "清单里没有、但原文明确支持的内容，也算支持。"
    )
    return f"事实清单：\n{listed}\n\n原始检索上下文：\n{joined}", note
