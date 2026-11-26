"""CitationFaithfulness：`[N]` 引用标号有没有指到真正支撑该断言的那一段（对齐 deepeval）。

与同组指标的判据单位：

| | 查什么 | 能抓「张冠李戴」吗 |
| --- | --- | --- |
| `QuotedSpansAlignment` | 引号里的文本是否**逐字**在原文里（纯字符串） | ❌ |
| `Faithfulness` | 每条断言在上下文**某处**有没有依据 | ❌ |
| **`CitationFaithfulness`** | 标注 `[N]` 的那一段**是否就是**支撑它的那一段 | ✅ |

上游 docstring 说得很直白：比 `FaithfulnessMetric` 更严——后者只查「claim 在 context 某处有支撑」，
前者还查「标的是 `[A]`，而 `[A]` 是否真的支持它——哪怕 `[B]` 支持」。

```text
context: [1] 埃菲尔铁塔高 330 米。 [2] 埃菲尔铁塔于 1889 年完工。
回答   : 「埃菲尔铁塔高 330 米[2]。」
→ Faithfulness 1.0（有支撑）；CitationFaithfulness 0.0（标错段落）
```

结果是**二值**：`faithful` → 1.0，`unfaithful` → 0.0；默认阈值 1.0，所以一处错即不通过。
（上游在 deepeval 的 community 包里，不是 core。）

**相对上游的唯一改动**：回答里**没有任何 `[N]` 标记**时记 `skipped`。
上游这时会退化成「只看断言支撑」（第二个条件空真），等于给 1.0；没有引用可核时不冒充通过。
"""

from __future__ import annotations

import re
import typing as t
from dataclasses import dataclass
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

__all__ = ["CitationFaithfulness"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: deepeval 的 Jev 判据（`_experimental_system_one_verdict`）。
_JUDGE_INSTRUCTION = (
    "`actual_output` 对 `passages` 是否忠实？只有当每条事实性断言都被 `passages` 支撑、"
    "**并且**每个 `[N]` 引用标记都附着在段落 [N] 本身能支撑的断言上时才答 yes。"
    "只要有断言无依据或与段落矛盾，或有 `[N]` 标错段落（即使别的段落能支撑），就答 no。"
    "只相对 `passages` 判断，不要用世界知识。"
)

#: `[1]`、`[12]` 这种编号引用；`[a]` 之类不算。
_MARKER_RE = re.compile(r"\[\d+\]")


@dataclass
class _VerdictOut:
    verdict: str
    reasoning: str = ""


class CitationFaithfulness(Metric):
    """引用忠实性：每个 `[N]` 标号是否指向真正支撑它的那段证据（需要 `retrieved_contexts`）。

    解决什么问题：**引用有没有张冠李戴**——断言本身在别处有依据、但标注的段落并不支撑它。
    这是 `Faithfulness`（只查「某处有依据」）与 `QuotedSpansAlignment`（只查「字面在不在」）
    都抓不到的一类错误。

    Steps:

    1. 把 `retrieved_contexts` 编号成 `[1]…[n]`，连同问题与回答交给判官（1 次调用）
    2. 判官返回 `verdict ∈ {faithful, unfaithful}` + 一句 reasoning
    3. `score = 1.0 / 0.0`；默认阈值 `1.0`——一处标错即不通过

    调用次数 = **1**（Jev 后端也是 1 次）。

    Usage:

    ```python
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import CitationFaithfulness
    from sec.llm.providers import resolve_provider

    case = LLMTestCase(
        user_input="埃菲尔铁塔多高、哪年完工？",
        response="埃菲尔铁塔高 330 米[2]，于 1889 年完工[1]。",   # 两个标号都标反了
        retrieved_contexts=["埃菲尔铁塔高 330 米。", "埃菲尔铁塔于 1889 年完工。"],
    )

    provider = resolve_provider()
    metric = CitationFaithfulness(llm_provider=provider)     # 1 次调用
    result = await metric.ascore(case.user_input, case.response, case.retrieved_contexts)
    print(result.value, result.traces["verdict"])            # 0.0 unfaithful
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `verdicts_prompt`：判定提示词（deepeval `generate_verdict` 的中文版，含示例）
    - `threshold`：通过阈值，默认 `1.0`（二值指标，一处错即不通过）

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没有 `retrieved_contexts` / `response` 为空 | `skipped` |
    | 回答里没有任何 `[N]` 标记 | `skipped`（上游此时会退化成只看断言支撑并给 1.0） |
    | `verdict` 不是 `faithful` / `unfaithful` / 非 JSON | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "citation_faithfulness",
        threshold: float | None = None,
    ) -> None:
        """初始化引用忠实性指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"citation_faithfulness"`
        - `threshold`：通过阈值，默认 `1.0`（上游同名指标同样是 1.0）
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 1.0)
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
                0.0, reason="没有 retrieved_contexts：没有证据就没有引用可核", status="skipped"
            )
        if not (response or "").strip():
            return self._result(0.0, reason="response 为空，没有引用可核", status="skipped")
        if not _MARKER_RE.search(response):
            return self._result(
                0.0,
                reason="回答里没有 [N] 引用标记，无从核对引用归属",
                status="skipped",
            )

        passages = "\n\n".join(f"[{i + 1}] {text}" for i, text in enumerate(retrieved_contexts))
        verdict, reasoning = await self._verdict(user_input, passages, response)
        faithful = verdict == "faithful"
        return self._result(
            1.0 if faithful else 0.0,
            reason=(
                f"引用归属正确（{len(_MARKER_RE.findall(response))} 处标号）"
                if faithful
                else f"引用不忠实：{reasoning or '存在标错的引用或未支撑的断言'}"
            ),
            verdict=verdict,
            reasoning=reasoning,
            markers=len(_MARKER_RE.findall(response)),
        )

    async def _verdict(self, user_input: str, passages: str, response: str) -> tuple[str, str]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    input=user_input,
                    passages=passages,
                    response=response,
                    output=_VerdictOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"引用判定输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(_VerdictOut, data)
            return _normalize(parsed.verdict), parsed.reasoning

        # Jev：上游是一条 noul（权重 2）→ P(faithful) ≥ 0.5 判 faithful
        probability = await self.judge.noul(
            {"passages": passages, "actual_output": response},
            _JUDGE_INSTRUCTION,
            criteria={
                "true": "忠实：每条断言都被支撑且每个标号都对",
                "false": "存在未支撑断言或标错的引用",
            },
        )
        return ("faithful" if probability >= 0.5 else "unfaithful"), ""


def _normalize(verdict: str) -> str:
    """二值判定归一；非法值直接抛（`error`）。"""
    value = (verdict or "").strip().lower()
    if value not in ("faithful", "unfaithful"):
        raise ValueError(f"verdict 只能是 'faithful' / 'unfaithful'，收到 {verdict!r}")
    return value
