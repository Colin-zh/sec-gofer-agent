"""FactualCorrectness：`response` 里的事实有多少能被 `reference` 支持（ragas 同名指标）。

**不掺语义相似度，也不用检索上下文**——`reference` 是**金标答案**（人写的正确答案），
不是 `retrieved_contexts`。要「回答 vs 检索内容」看 `Faithfulness`。

算法与 ragas `factual_correctness/` 逐步对应：

1. **拆 claim**：`response` → claim 列表（`atomicity` / `coverage` 决定拆法，各有一组示例）
2. **判支持（NLI）**：claim 逐条对 `reference` **原文**判 `verdict=1`（能直接推断）/ `0`
3. **算 tp / fp**：`tp = sum(verdicts)`、`fp = 条数 - tp`
4. **反向**（`recall`/`f1` 才做）：`reference` 拆 claim → 对 `response` 判 → `fn = 判 0 的条数`
5. **出分**：`precision = tp/(tp+fp)`、`recall = tp/(tp+fn)`、`f1 = fbeta(tp, fp, fn, beta)`

调用次数：`precision` 2 次（拆 + 判）；`recall` / `f1` 4 次（两个方向各 2 次）。

NLI（Natural Language Inference）= **文本蕴含判定**：判的是「这条陈述能否由那段文本推断出来」，
不是字符串匹配、也不是相似度。措辞不同但意思相同 → `1`；信息不足或矛盾 → `0`。
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["FactualCorrectness"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

_Mode = t.Literal["precision", "recall", "f1"]
_Level = t.Literal["low", "high"]


@dataclass
class _DecomposeIn:
    response: str
    atomicity: str
    coverage: str


@dataclass
class _Claims:
    claims: list[str]


@dataclass
class _NLIIn:
    context: str
    statements: list[str]


@dataclass
class _StatementVerdict:
    statement: str
    reason: str = ""
    verdict: int = 0


@dataclass
class _NLIOut:
    statements: list[_StatementVerdict] = field(default_factory=list)


def _decompose_prompt(atomicity: str, coverage: str) -> PromptDoc:
    """按 `atomicity` / `coverage` 选示例组（ragas 是同一 instruction + 4 组示例）。"""
    if atomicity == "low" and coverage == "low":
        return PromptDoc.load("decompose_low_low", base=_PROMPTS)
    if atomicity == "low" and coverage == "high":
        return PromptDoc.load("decompose_low_high", base=_PROMPTS)
    if atomicity == "high" and coverage == "low":
        return PromptDoc.load("decompose_high_low", base=_PROMPTS)
    return PromptDoc.load("decompose_high_high", base=_PROMPTS)


class FactualCorrectness(Metric):
    """事实正确性：`response` 的每一条 claim 能不能被 `reference`（金标答案）支持。

    与 `AnswerCorrectness` 的分工：那个是「事实 F1 + 语义相似度」的加权综合分；
    这个只算事实，但可以只算 `precision`（答的有多少是对的）或 `recall`
    （金标里的要点覆盖了多少），还能调 claim 的粒度与覆盖率。

    | mode | 问什么 | 公式 | 调用 |
    | --- | --- | --- | --- |
    | `precision` | 答的 claim 里有多少被金标支持 | `tp/(tp+fp)` | 2 |
    | `recall` | 金标的 claim 里有多少被答到 | `tp/(tp+fn)` | 4 |
    | `f1`（默认） | 两者的 F-beta | `fbeta(tp, fp, fn, beta)` | 4 |

    `atomicity` / `coverage` 会改变「拆成几条 claim」，也就改变了尺子：

    | 组合 | 拆法 | 倾向 |
    | --- | --- | --- |
    | `low` + `low`（默认） | 少量宽 claim、只覆盖部分信息 | 最宽松（部分错会被宽 claim 藏住） |
    | `high` + `high` | 一条事实一条 claim、覆盖全部信息 | 最严格 |

    解决什么问题：**答案里的事实有多少被金标答案支持**。
    当你要分清「答漏了」还是「答多了」、或者只想衡量事实而不想被措辞影响时用它。
    只看 `reference`（金标答案），不看检索上下文——「答得有没有根据」是 `Faithfulness` 的事。

    Steps:

    1. 拆 `response` 的 claim（`atomicity`/`coverage` 选示例组，1 次调用）
    2. 正向 NLI：claim 逐条对 `reference` **原文**判 0/1（1 次调用）
       → `tp = 判 1 的条数`、`fp = 条数 - tp`
    3. `mode != precision` 时反向：拆 `reference` 的 claim（1 次）+ 对 `response` 判 0/1（1 次）
       → `fn = 判 0 的条数`
    4. 出分：`precision = tp/(tp+fp)`、`recall = tp/(tp+fn)`、`f1 = fbeta(tp, fp, fn, beta)`
    5. `round(score, 2)`（与 ragas 一致）

    Usage:

    ```python
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import FactualCorrectness
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    case = LLMTestCase(
        user_input="爱因斯坦哪年出生，提出了什么理论？",
        response="爱因斯坦 1879 年出生于德国乌尔姆，并提出了相对论。",
        reference="爱因斯坦 1879 年 3 月 14 日出生于德国乌尔姆。他提出了相对论。",
    )

    metric = FactualCorrectness(llm_provider=provider)   # 默认 f1 / low / low
    result = await metric.ascore(case.response, case.reference)
    print(result.value, result.status)          # 0.86 左右 scored
    print(result.traces["tp"], result.traces["fp"], result.traces["fn"])

    # 只看「答的对不对」（便宜一半：只跑一个方向）
    precision_only = FactualCorrectness(llm_provider=provider, mode="precision")

    # 更严格：一条事实一条 claim，且必须覆盖全部信息
    strict = FactualCorrectness(llm_provider=provider, atomicity="high", coverage="high")

    # 偏召回：漏掉金标要点扣得更狠（beta > 1）
    recall_heavy = FactualCorrectness(llm_provider=provider, beta=2.0)
    ```

    Attributes:

    - `mode`：`precision` / `recall` / `f1`
    - `beta`：F-beta 的 `β`（`>1` 偏召回，`<1` 偏精确）
    - `atomicity` / `coverage`：claim 拆解粒度与覆盖率
    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `decompose_prompt` / `nli_prompt`：两个提示词（拆解按参数选示例组）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | `response` / `reference` 为空 | `skipped`（不调用模型） |
    | `response` 拆不出 claim | `skipped`（ragas 这时给 0 分） |
    | `recall`/`f1` 时 `reference` 拆不出 claim | `skipped` |
    | NLI 返回的 verdict 条数与 claim 数不一致 | `error` |
    | 解析失败 / `verdict` 不是 0/1 | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        mode: _Mode = "f1",
        beta: float = 1.0,
        atomicity: _Level = "low",
        coverage: _Level = "low",
        name: str = "factual_correctness",
        threshold: float | None = None,
    ) -> None:
        """初始化事实正确性指标。

        Parameters:

        - `llm_provider`：主模型（拆 claim 必用它）。`None` → 从 `settings` /
          `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`，
          NLI 那一步改走 `judge.decide`（逐条 noul；ragas 没有 Jev，这是 sec 扩展）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `mode`：`"precision"` / `"recall"` / `"f1"`（默认）
        - `beta`：F-beta 的 `β`，默认 `1.0`；`>1` 更看重召回（FN 扣分更重）
        - `atomicity`：claim 拆解原子性，`"low"`（默认，宽 claim）/ `"high"`（一条事实一条）
        - `coverage`：claim 覆盖率，`"low"`（默认，可只覆盖部分）/ `"high"`（必须覆盖全部）
        - `name`：报告里的指标名，默认 `"factual_correctness"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`mode` / `atomicity` / `coverage` 取值非法，或 `beta <= 0`
        """
        if mode not in ("precision", "recall", "f1"):
            raise ValueError(f"mode 只能是 precision / recall / f1，收到 {mode!r}")
        if atomicity not in ("low", "high") or coverage not in ("low", "high"):
            raise ValueError("atomicity / coverage 只能是 low 或 high")
        if beta <= 0:
            raise ValueError("beta 必须 > 0")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.mode = mode
        self.beta = beta
        self.atomicity = atomicity
        self.coverage = coverage
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.decompose_prompt = _decompose_prompt(atomicity, coverage)
        self.nli_prompt = PromptDoc.load("nli", base=_PROMPTS)

    async def ascore(self, response: str, reference: str) -> MetricResult:
        if not response.strip() or not reference.strip():
            return self._result(0.0, reason="缺 response/reference", status="skipped")

        resp_claims = await self._claims(response)
        if not resp_claims:
            return self._result(0.0, reason="response 里拆不出可核验的 claim", status="skipped")
        resp_verdicts = await self._nli(resp_claims, reference)
        tp = sum(1 for verdict in resp_verdicts if verdict)
        fp = len(resp_verdicts) - tp

        fn = 0
        ref_claims: list[str] = []
        if self.mode != "precision":
            ref_claims = await self._claims(reference)
            if not ref_claims:
                return self._result(
                    0.0, reason="reference 里拆不出可核验的 claim", status="skipped"
                )
            ref_verdicts = await self._nli(ref_claims, response)
            fn = sum(1 for verdict in ref_verdicts if not verdict)

        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        if self.mode == "precision":
            score = precision
        elif self.mode == "recall":
            score = recall
        else:
            b2 = self.beta**2
            denominator = b2 * precision + recall
            score = (1 + b2) * precision * recall / denominator if denominator else 0.0

        return self._result(
            # ragas 内部也 round 两位：0.857 → 0.86
            round(min(1.0, max(0.0, score)), 2),
            reason=f"{self.mode} · tp={tp} fp={fp} fn={fn}",
            mode=self.mode,
            atomicity=self.atomicity,
            coverage=self.coverage,
            tp=tp,
            fp=fp,
            fn=fn,
            precision=round(precision, 4),
            recall=round(recall, 4),
            claims=resp_claims,
            reference_claims=ref_claims,
        )

    async def _claims(self, text: str) -> list[str]:
        """拆 claim（ragas `ClaimDecompositionPrompt`，示例组按 atomicity/coverage 选）。"""
        raw = await ask(
            self.llm_provider,
            self.decompose_prompt.render(
                input_data=_DecomposeIn(
                    response=text, atomicity=self.atomicity, coverage=self.coverage
                ),
                output=_Claims,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"claim 拆解输出不是合法 JSON：{str(raw)[:60]!r}")
        return [
            claim.strip() for claim in from_dict(_Claims, data).claims if claim and claim.strip()
        ]

    async def _nli(self, claims: list[str], context: str) -> list[int]:
        """逐条判「claim 能否由 context 直接推断」→ 0/1 列表。

        LLM 后端用 ragas 的 NLI 提示词（一次判完）；Jev 后端逐条 noul（sec 扩展）。
        """
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.nli_prompt.render(
                    input_data=_NLIIn(context=context, statements=claims), output=_NLIOut
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"NLI 输出不是合法 JSON：{str(raw)[:60]!r}")
            verdicts = from_dict(_NLIOut, data).statements
            if len(verdicts) != len(claims):
                raise ValueError(f"verdict 数量 {len(verdicts)} 与 claim 数 {len(claims)} 不一致")
            out: list[int] = []
            for item in verdicts:
                if item.verdict not in (0, 1):
                    raise ValueError(f"verdict 只能是 0/1，收到 {item.verdict!r}")
                out.append(item.verdict)
            return out

        answers = await self.judge.decide(
            {"context": context, "statements": claims},
            {
                f"s{i}": {
                    "type": "noul",
                    "instructions": f"第 {i + 1} 条陈述能否由 context 直接推断？",
                    "criteria": {
                        "true": "上下文能直接推断出这条",
                        "false": "推断不出，或与上下文矛盾",
                    },
                }
                for i in range(len(claims))
            },
        )
        out = []
        for i in range(len(claims)):
            entry = answers.get(f"s{i}")
            if entry is None:
                raise ValueError(f"NLI 判定结果缺 s{i}：{sorted(answers)}")
            out.append(1 if float(entry["noul"]) >= 0.5 else 0)
        return out
