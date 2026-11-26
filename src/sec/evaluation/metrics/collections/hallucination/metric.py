"""Hallucination：回答与检索到的每条上下文是否**矛盾**（对齐 deepeval `HallucinationMetric`）。

与 `Faithfulness` 是两个判据单位：

| | `Faithfulness` | `Hallucination` |
| --- | --- | --- |
| verdict 粒度 | 每条**断言** | 每条**上下文** |
| 判什么 | 这条断言有没有依据 | 整段回答与这段上下文是否矛盾 |
| 罚什么 | 没有依据（含漏说/含糊） | **只说反了的**（缺细节不算） |

所以两个都要看：`Faithfulness` 低 = 编了没说过的；`Hallucination` 低 = 与查到的事实**说反了**。

**分数方向对齐 deepeval 新版**：1.0 = 与所有上下文都不矛盾，0.0 = 全都矛盾，阈值是下限。
（上游旧版是「违规比例」越低越好，旧文档里的 `threshold=0.2` 要换成 `0.8`。）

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

__all__ = ["Hallucination"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _Verdict:
    reason: str = ""
    verdict: str = ""


@dataclass
class _VerdictsOut:
    verdicts: list[_Verdict] = field(default_factory=list)


class Hallucination(Metric):
    """幻觉：回答有没有和检索到的上下文**说反**。

    解决什么问题：**说的内容和查到的事实冲突**——注意它只抓矛盾。
    回答漏掉某条上下文里的细节、或说得笼统，**不算**幻觉；那种问题归 `Faithfulness`
    （断言没有依据）和 `ContextRecall`（该检索的没检索到）。

    Steps:

    1. 把 `response` 与 `retrieved_contexts` 一起交给判官，**每条上下文一个 verdict**（1 次调用）
    2. 分数 = 与上下文一致的条数 / 上下文总数（方向：越高越好）
    3. `traces` 保留逐条 verdict 与冲突理由

    调用次数 = **1**（Jev 后端同样 1 次批量 `decide`）。

    Usage:

    ```python
    from sec.evaluation import LLMTestCase, aevaluate
    from sec.evaluation.metrics import Hallucination

    case = LLMTestCase(
        user_input="退款运费谁出？",
        response="7 天内无理由退款，退回运费由我们承担。",
        retrieved_contexts=["商品支持 7 天内无理由退款；退回运费由买家承担。"],
    )

    metric = Hallucination(llm_provider=provider)     # 1 次调用
    report = await aevaluate([case], [metric])
    result = report.results[0].metrics[0]
    print(result.value, result.status)                # 0.0 = 与上下文矛盾
    print(result.traces["verdicts"], result.traces["verdict_reasons"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `verdicts_prompt`：逐条上下文判矛盾的提示词（deepeval `generate_verdicts` 的中文版）
    - `threshold`：通过阈值，默认 `0.8`（**方向是越高越好**）

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没有 `retrieved_contexts` | `skipped`（没有证据就没有「矛盾」可言） |
    | `response` 为空 | `skipped` |
    | 输出不是合法 JSON / verdict 数量与上下文数不符 / verdict 非法 | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "hallucination",
        threshold: float | None = None,
    ) -> None:
        """初始化幻觉指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"hallucination"`
        - `threshold`：通过阈值，默认 `0.8`（分数越高越不矛盾，别按旧版当上限用）
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.8)
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)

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
                reason="没有 retrieved_contexts：没有证据就没有「矛盾」可言",
                status="skipped",
            )
        if not (response or "").strip():
            return self._result(0.0, reason="response 为空，没有可判定的内容", status="skipped")

        contexts = list(retrieved_contexts)
        verdicts, reasons = await self._verdicts(response, contexts)
        agreed = sum(1 for v in verdicts if v == "yes")
        score = agreed / len(verdicts)
        conflicts = tuple(
            f"[{i + 1}] {r}"
            for i, (v, r) in enumerate(zip(verdicts, reasons, strict=False))
            if v == "no"
        )
        ok = self.passed(score)
        return self._result(
            score,
            reason=(
                f"{agreed}/{len(verdicts)} 条上下文与回答不矛盾"
                if ok
                else f"{len(verdicts) - agreed}/{len(verdicts)} 条上下文与回答矛盾："
                + "；".join(conflicts)
            ),
            diagnosis=None
            if ok
            else Diagnosis(
                category="hallucination",
                evidence=conflicts,
                suggestion="回答里与检索事实冲突的部分要按原文更正",
            ),
            verdicts=tuple(verdicts),
            verdict_reasons=tuple(reasons),
        )

    async def _verdicts(self, response: str, contexts: list[str]) -> tuple[list[str], list[str]]:
        """逐条上下文判矛盾；数量不符直接抛（`error`）。"""
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    contexts="\n".join(f"[{i + 1}] {c}" for i, c in enumerate(contexts)),
                    response=response,
                    contexts_count=len(contexts),
                    output=_VerdictsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"幻觉判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_VerdictsOut, data).verdicts
            if len(items) != len(contexts):
                raise ValueError(f"verdict 数量 {len(items)} 与上下文数 {len(contexts)} 不一致")
            return (
                [_normalize(item.verdict) for item in items],
                [item.reason for item in items],
            )

        questions = {
            f"c{i}": {
                "type": "noul",
                "instructions": f"回答与该条上下文（第 {i + 1} 条）是否一致、不矛盾？",
                "criteria": {"true": "一致", "false": "矛盾"},
            }
            for i in range(len(contexts))
        }
        answers = await self.judge.decide({"contexts": contexts, "response": response}, questions)
        verdicts, reasons = [], []
        for i in range(len(contexts)):
            entry = answers.get(f"c{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 c{i}：{sorted(answers)}")
            verdicts.append("yes" if float(entry["noul"]) >= 0.5 else "no")
            reasons.append("")
        return verdicts, reasons


def _normalize(verdict: str) -> str:
    """二值判定归一；非法值直接抛（`error`），不静默当成矛盾。"""
    value = verdict.strip().lower()
    if value not in ("yes", "no"):
        raise ValueError(f"verdict 只能是 'yes' / 'no'，收到 {verdict!r}")
    return value
