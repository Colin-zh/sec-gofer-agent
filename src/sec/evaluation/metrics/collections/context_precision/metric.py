"""ContextPrecision：检索片段是否对回答问题有用（平均精度）。

**两个上游口径，由一个开关选择**（`batch` 是**口径开关，不是性能开关**）：

| | `batch=False`（默认） | `batch=True` |
| --- | --- | --- |
| 等价于 | ragas `ContextPrecisionWithReference` | deepeval `ContextualPrecisionMetric` |
| 调用 | 每条 context 一次（N 次） | 1 次批量 + 1 次整体 reason |
| 提示词 | `verdicts_ragas.md`（`1/0` + 3 示例） | `verdicts_deepeval.md`（`yes/no` + reason） |
| 分组 | 不分组 | 按 `source` 首次出现顺序合并同源 chunk |
| verdict 校验 | 逐条，无计数约束 | 数量必须等于 node 数 |
| 需要的列 | `user_input` + `reference`（或 `response`）+ `retrieved_contexts` | 同 |

两者共用同一个分数公式（Average Precision）：

```text
score = Σ_{k: 第 k 条相关} precision@k ÷ 相关条数
```

`ContextPrecision` / `ContextUtilization` 是只改 name 的别名（与 ragas 一致）。

**契约**（与上游有意不同）：缺列 / 空上下文 → `skipped`（ragas 抛错、deepeval 给 0）。

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import RetrievedContext
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = [
    "ContextPrecision",
    "ContextPrecisionWithReference",
    "ContextPrecisionWithoutReference",
    "ContextUtilization",
]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _RagasVerdict:
    reason: str = ""
    verdict: int = 0


@dataclass
class _DeepEvalVerdict:
    reason: str = ""
    verdict: str = ""


@dataclass
class _DeepEvalVerdictsOut:
    verdicts: list[_DeepEvalVerdict] = field(default_factory=list)


@dataclass
class _ReasonOut:
    reason: str = ""


def _average_precision(verdicts: list[int]) -> float:
    """平均精度（与 ragas / deepeval 同一个公式）。"""
    cumsum = 0
    numerator = 0.0
    for i, v in enumerate(verdicts):
        cumsum += v
        if v:
            numerator += cumsum / (i + 1)
    return numerator / (cumsum + 1e-10) if cumsum else 0.0


def group_by_source(contexts: tuple[str | RetrievedContext, ...]) -> list[str]:
    """按 `source` **首次出现顺序**合并同源 chunk（deepeval `_group_retrieval_contexts`）。

    纯 `str` 元素保持独立（deepeval 对裸字符串也是 standalone）；`source` 为空的
    `RetrievedContext` 同样保持独立——猜来源比不合并更危险。
    合并后的 node 文本：`Source: {source}\\n{chunk1}\\n---\\n{chunk2}`。
    """
    grouped: dict[str, list[str]] = {}
    order: list[tuple[str, str]] = []  # (kind, key)
    for item in contexts:
        if isinstance(item, RetrievedContext) and item.source:
            if item.source not in grouped:
                order.append(("grouped", item.source))
                grouped[item.source] = []
            grouped[item.source].append(item.context)
        else:
            text = item.context if isinstance(item, RetrievedContext) else item
            order.append(("standalone", text))
    nodes: list[str] = []
    for kind, key in order:
        if kind == "grouped":
            nodes.append(f"Source: {key}\n" + "\n---\n".join(grouped[key]))
        else:
            nodes.append(key)
    return nodes


class _ContextPrecisionBase(Metric):
    #: `batch=True`（deepeval 口径）要看 `source` 做同源合并，所以这里置 True；
    #: ragas 口径下多余信息会被忽略（不会影响分数）。
    accepts_sources = True

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        batch: bool = False,
        name: str,
        threshold: float | None = None,
    ) -> None:
        if not isinstance(batch, bool):
            raise TypeError(f"batch 只能是 bool，收到 {batch!r}")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self.batch = batch
        self._init_threshold(threshold, 0.5)
        self.ragas_prompt = PromptDoc.load("verdicts_ragas", base=_PROMPTS)
        self.deepeval_prompt = PromptDoc.load("verdicts_deepeval", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason_deepeval", base=_PROMPTS)
        # Jev 判据也放文件（与其它指标一致：能被 `prompts()` 内省、被门禁检查、被优化器改）
        self.ragas_judge_prompt = PromptDoc.load("system_one_verdict_ragas", base=_PROMPTS)
        self.deepeval_judge_prompt = PromptDoc.load("system_one_verdict_deepeval", base=_PROMPTS)

    # ── 两个口径 ────────────────────────────────────────────

    async def _score(
        self,
        question: str,
        answer: str,
        contexts: tuple[str | RetrievedContext, ...],
    ) -> MetricResult:
        if self.batch:
            return await self._score_deepeval(question, answer, contexts)
        return await self._score_ragas(question, answer, contexts)

    async def _score_ragas(
        self,
        question: str,
        answer: str,
        contexts: tuple[str | RetrievedContext, ...],
    ) -> MetricResult:
        """ragas 口径：**逐条**判（每条一次调用），`1/0`，不分组。"""
        texts = [c.context if isinstance(c, RetrievedContext) else c for c in contexts]
        verdicts: list[int] = []
        reasons: list[str] = []
        for text in texts:
            verdict, reason = await self._ragas_verdict(question, text, answer)
            verdicts.append(verdict)
            reasons.append(reason)
        score = _average_precision(verdicts)
        return self._result(
            score,
            reason=(
                f"{sum(verdicts)}/{len(verdicts)} 条上下文对得出答案有用"
                if sum(verdicts) == len(verdicts)
                else f"{len(verdicts) - sum(verdicts)}/{len(verdicts)} 条上下文无助于得出答案"
            ),
            verdicts=tuple(verdicts),
            verdict_reasons=tuple(reasons),
            mode="ragas",
        )

    async def _score_deepeval(
        self,
        question: str,
        answer: str,
        contexts: tuple[str | RetrievedContext, ...],
    ) -> MetricResult:
        """deepeval 口径：同源合并 → **一次**批量判定 → 可选整体 reason。"""
        nodes = group_by_source(contexts)
        verdicts, reasons = await self._deepeval_verdicts(question, answer, nodes)
        if len(verdicts) != len(nodes):
            raise ValueError(f"verdict 数量 {len(verdicts)} 与 node 数 {len(nodes)} 不一致")
        binary = [1 if v == "yes" else 0 for v in verdicts]
        score = _average_precision(binary)
        reason = await self._deepeval_reason(score, nodes, verdicts, reasons)
        return self._result(
            score,
            reason=reason,
            verdicts=tuple(verdicts),
            verdict_reasons=tuple(reasons),
            nodes=tuple(nodes),
            mode="deepeval",
        )

    # ── 判定 ────────────────────────────────────────────────

    async def _ragas_verdict(self, question: str, context: str, answer: str) -> tuple[int, str]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.ragas_prompt.render(
                    question=question, context=context, answer=answer, output=_RagasVerdict
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"上下文判定输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(_RagasVerdict, data)
            if parsed.verdict not in (0, 1):
                raise ValueError(f"verdict 只能是 0/1，收到 {parsed.verdict!r}")
            return int(parsed.verdict), parsed.reason
        # Jev：一条 noul（P(有用) ≥ 0.5 记 1）
        probability = await self.judge.noul(
            {"question": question, "answer": answer, "context": context},
            self.ragas_judge_prompt.body,
            criteria={"true": "有用", "false": "无用"},
        )
        return (1 if probability >= 0.5 else 0), ""

    async def _deepeval_verdicts(
        self, question: str, answer: str, nodes: list[str]
    ) -> tuple[list[str], list[str]]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.deepeval_prompt.render(
                    input=question,
                    expected_output=answer,
                    contexts="\n".join(f"[{i + 1}] {node}" for i, node in enumerate(nodes)),
                    document_count=len(nodes),
                    output=_DeepEvalVerdictsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"上下文判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_DeepEvalVerdictsOut, data).verdicts
            verdicts = [_normalize(item.verdict) for item in items]
            return verdicts, [item.reason for item in items]

        questions = {
            f"n{i}": {
                "type": "noul",
                "instructions": self.deepeval_judge_prompt.body,
                "criteria": {"true": "沾边有用", "false": "无用"},
            }
            for i in range(len(nodes))
        }
        answers = await self.judge.decide(
            {"input": question, "expected_output": answer, "nodes": nodes}, questions
        )
        verdicts, reasons = [], []
        for i in range(len(nodes)):
            entry = answers.get(f"n{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 n{i}：{sorted(answers)}")
            verdicts.append("yes" if float(entry["noul"]) >= 0.5 else "no")
            reasons.append("")
        return verdicts, reasons

    async def _deepeval_reason(
        self, score: float, nodes: list[str], verdicts: list[str], reasons: list[str]
    ) -> str:
        """deepeval 的整体 reason（第 2 次调用）；失败也不影响分数。"""
        listed = "\n".join(
            f'{{"verdict": "{v}", "reason": "{r}", "node": {i + 1}}}'
            for i, (v, r) in enumerate(zip(verdicts, reasons, strict=False))
        )
        try:
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=f"{score:.2f}",
                    contexts=f"[\n{listed}\n]",
                    output=_ReasonOut,
                ),
            )
        except Exception:  # noqa: BLE001 — reason 是锦上添花，不因它失败
            return _fallback_reason(score, verdicts)
        data = parse_json(raw)
        if data is None:
            return _fallback_reason(score, verdicts)
        return from_dict(_ReasonOut, data).reason


def _fallback_reason(score: float, verdicts: list[str]) -> str:
    """整体 reason 失败时的确定性替身（不影响分数）。"""
    useful = sum(1 for verdict in verdicts if verdict == "yes")
    return f"{useful}/{len(verdicts)} 个节点有用（得分 {score:.2f}）"


def _normalize(verdict: str) -> str:
    value = (verdict or "").strip().lower()
    if value not in ("yes", "no"):
        raise ValueError(f"verdict 只能是 'yes' / 'no'，收到 {verdict!r}")
    return value


class ContextPrecisionWithReference(_ContextPrecisionBase):
    """有金标：判「这条上下文对得出 `reference` 有没有用」，算平均精度。

    解决什么问题：**相关的上下文有没有排在前面**——不只是「相关不相关」，
    还惩罚「相关但排在后面」。`batch` 决定口径（ragas 逐条 / deepeval 批量 + 分组）。

    Steps:

    1. `batch=False`（默认，ragas）：逐条判 `1/0` → `AP = Σ precision@k ÷ 相关数`
    2. `batch=True`（deepeval）：按 `source` 合并同源 chunk → 一次批量判 `yes/no` →
       同一个 AP 公式 + 一次整体 reason

    Usage:

    ```python
    from sec.evaluation import LLMTestCase, aevaluate
    from sec.evaluation.metrics import ContextPrecisionWithReference
    from sec.evaluation.sample import RetrievedContext
    from sec.llm.providers import resolve_provider

    case = LLMTestCase(
        user_input="退款要多久？",
        reference="退款 3 个工作日原路退回。",
        retrieved_contexts=[
            RetrievedContext("退款 3 个工作日原路退回。", source="refund.md"),
            RetrievedContext("退货政策：7 天无理由。", source="refund.md"),
            "会员积分规则",
        ],
    )
    provider = resolve_provider()

    metric = ContextPrecisionWithReference(llm_provider=provider)      # ragas 口径：3 次调用
    result = await metric.ascore(case.user_input, case.reference, case.retrieved_contexts)
    print(result.value, result.traces["verdicts"])                    # 1,0,0 → 1.0

    # deepeval 口径：同源合并成 2 个 node，1 次批量判定 + 1 次 reason
    metric = ContextPrecisionWithReference(llm_provider=provider, batch=True)
    result = await metric.ascore(case.user_input, case.reference, case.retrieved_contexts)
    print(result.value, result.traces["nodes"])
    ```

    Attributes:

    - `batch`：**口径开关**（不是性能开关）。`False`=ragas 逐条；`True`=deepeval 批量 + 分组
    - `ragas_prompt` / `deepeval_prompt` / `reason_prompt`：三份 LLM 提示词
    - `ragas_judge_prompt` / `deepeval_judge_prompt`：Jev 判据（后者译自 deepeval
      `_experimental_system_one_verdict`；ragas 无 Jev 路径，那条是它 instruction 的直译）
    - `judge`：实际使用的判官（Jev 时逐条 `noul`）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `user_input` / 参考答案 / 上下文 | `skipped`（上游 ragas 抛错、deepeval 给 0） |
    | 输出非法 JSON / verdict 非法 / 数量不符（`batch=True`） | `error` |
    | 全部 verdict 为 0 | `0.0`（分母用 `cumsum + 1e-10`） |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        batch: bool = False,
        name: str = "context_precision_with_reference",
        threshold: float | None = None,
    ) -> None:
        """初始化有金标版上下文精确率。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `batch`：**口径开关**。`False`（默认）= ragas（逐条 `1/0`、不分组）；
          `True` = deepeval（批量 `yes/no`、按 `source` 合并、额外整体 reason）。
          切换会改变分数，历史结果不可跨配置比较
        - `name`：报告里的指标名，默认 `"context_precision_with_reference"`
        - `threshold`：通过阈值，默认 `0.5`
        """
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            batch=batch,
            name=name,
            threshold=threshold,
        )

    async def ascore(
        self,
        user_input: str,
        reference: str,
        retrieved_contexts: tuple[str | RetrievedContext, ...],
    ) -> MetricResult:
        if not user_input or not reference or not retrieved_contexts:
            return self._result(
                0.0,
                reason="缺 user_input/reference/retrieved_contexts，不适用",
                status="skipped",
            )
        return await self._score(user_input, reference, retrieved_contexts)


class ContextPrecisionWithoutReference(_ContextPrecisionBase):
    """无金标：同上，但把「答案」换成模型自己的 `response` 当标尺。

    ⚠️ `batch=True` 时**上游没有对应物**（deepeval 只有带 `expected_output` 的版本），
    属于 sec 扩展：用 deepeval 的提示词 + `response` 当标尺。
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        batch: bool = False,
        name: str = "context_precision_without_reference",
        threshold: float | None = None,
    ) -> None:
        """初始化无金标版上下文精确率（参数含义同 `ContextPrecisionWithReference`）。"""
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            batch=batch,
            name=name,
            threshold=threshold,
        )

    async def ascore(
        self,
        user_input: str,
        response: str,
        retrieved_contexts: tuple[str | RetrievedContext, ...],
    ) -> MetricResult:
        if not user_input or not response or not retrieved_contexts:
            return self._result(
                0.0,
                reason="缺 user_input/response/retrieved_contexts，不适用",
                status="skipped",
            )
        return await self._score(user_input, response, retrieved_contexts)


class ContextPrecision(ContextPrecisionWithReference):
    """`ContextPrecisionWithReference` 的 legacy 名（ragas 同名，只改 `name`）。"""

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        batch: bool = False,
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            batch=batch,
            name="context_precision",
            threshold=threshold,
        )


class ContextUtilization(ContextPrecisionWithoutReference):
    """`ContextPrecisionWithoutReference` 的 legacy 名（`name="context_utilization"`）。"""

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        batch: bool = False,
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            batch=batch,
            name="context_utilization",
            threshold=threshold,
        )
