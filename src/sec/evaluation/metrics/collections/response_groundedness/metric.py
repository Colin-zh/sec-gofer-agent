"""ResponseGroundedness：回答整段被检索上下文支撑到什么程度（对齐 ragas 双判官）。

**ragas 口径（1:1 迁移）**：

```text
judge1（一套指令 + 3 个示例） ──> rating ∈ {0,1,2}
judge2（另套措辞 + 3 个示例） ──> rating ∈ {0,1,2}
score = (r1/2 + r2/2) / 2          # 两次调用
rating 非法 → 重试（max_retries=5）
```

双判官不是冗余：两个不同措辞的提示词各打一次，取平均，抵消单判官的立场偏差与抖动。

与同组指标的判据单位：

| | 判据单位 | 调用 | 能定位到句吗 |
| --- | --- | --- | --- |
| `ResponseGroundedness` | **整段回答**（3 档） | 2 | ❌ |
| `Faithfulness` | 每条**断言** | 2~3 | ✅ |
| `Hallucination` | 每条**上下文** | 1 | 到「哪段证据」 |
| `QuotedSpansAlignment` | 每个**引用片段** | 0 | 到「哪句引用」 |

**相对上游的唯一改动**：空输入/空上下文 → `skipped`（ragas 直接给 0.0）。
`0.0` 会被读成「完全没被支撑」，而实际是「没东西可判」。

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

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

__all__ = ["ResponseGroundedness"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: 三档 = ragas 的 0 / 1 / 2（Jev 侧用 `judge.score` 取期望档位）。
_LEVELS: tuple[str, ...] = ("不被支撑", "部分支撑", "完全支撑")


@dataclass
class _RatingOut:
    rating: int


class ResponseGroundedness(Metric):
    """回答整体被上下文支撑的程度：两个判官各打 0/1/2，取平均（需要 `retrieved_contexts`）。

    解决什么问题：**整段回答有没有跑出检索结果**——不拆断言、不逐条核对，只要一个粗分。
    想定位「哪句没依据」用 `Faithfulness`；想抓「与证据说反」用 `Hallucination`。

    Steps:

    1. `judge1` 按 ragas 第一套指令 + 3 个示例给 `rating ∈ {0,1,2}`（1 次调用）
    2. `judge2` 按另一套措辞 + 3 个示例再给一次（1 次调用）
    3. `score = (r1/2 + r2/2) / 2`；`rating` 非法就重试，`max_retries` 次仍未拿到合法值 → `error`

    调用次数 = **2**（Jev 后端为 2 次 `decide`）。

    Usage:

    ```python
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import ResponseGroundedness
    from sec.llm.providers import resolve_provider

    case = LLMTestCase(
        user_input="退款多久到账？",
        response="退款将在 3 个工作日内原路退回。",
        retrieved_contexts=["退款将在 3 个工作日内原路退回。", "退回运费由买家承担。"],
    )
    provider = resolve_provider()

    metric = ResponseGroundedness(llm_provider=provider)      # 2 次调用
    result = await metric.ascore(case.response, case.retrieved_contexts)
    print(result.value, result.traces["ratings"])             # 1.0, (2.0, 2.0)
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `judge1_prompt` / `judge2_prompt`：两个判官的提示词（各含 3 个上游示例）
    - `max_retries`：`rating` 非法（非 0/1/2 或不可解析）时的重试次数，默认 5
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没有上下文 / 空 `response` | `skipped`（ragas 给 0.0，读起来像「完全没支撑」） |
    | `rating` 非法且重试耗尽 | `error` |
    | Jev 档位越界 | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        max_retries: int = 5,
        name: str = "response_groundedness",
        threshold: float | None = None,
    ) -> None:
        """初始化整段落据度指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `max_retries`：`rating` 非法时的重试次数（ragas 同名参数），默认 5
        - `name`：报告里的指标名，默认 `"response_groundedness"`
        - `threshold`：通过阈值，默认 `0.5`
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
        self._init_threshold(threshold, 0.5)
        self.max_retries = max_retries
        self.judge1_prompt = PromptDoc.load("judge1", base=_PROMPTS)
        self.judge2_prompt = PromptDoc.load("judge2", base=_PROMPTS)

    async def ascore(
        self,
        response: str,
        retrieved_contexts: tuple[str, ...],
    ) -> MetricResult:
        retrieved_contexts = self._texts(retrieved_contexts)
        if not retrieved_contexts:
            return self._result(
                0.0,
                reason="没有 retrieved_contexts：落据度是相对证据的概念，无证据即不适用",
                status="skipped",
            )
        if not (response or "").strip():
            return self._result(0.0, reason="response 为空，没有可评估的断言", status="skipped")

        context = "\n".join(retrieved_contexts)
        r1 = await self._rating(self.judge1_prompt, response, context)
        r2 = await self._rating(self.judge2_prompt, response, context)
        score = (r1 / 2.0 + r2 / 2.0) / 2.0
        return self._result(
            score,
            reason=f"两个判官给分 {r1:g} / {r2:g}（满分 2）",
            ratings=(r1, r2),
        )

    async def _rating(self, prompt: PromptDoc, response: str, context: str) -> float:
        """一个判官的 0/1/2 评分；非法值重试（同 ragas `max_retries`），耗尽则抛。"""
        state = {"response": response, "context": context}
        if not isinstance(self.judge, LLMJudge):
            # Jev：三档有序判定 → 期望档位（0~2）
            position = await self.judge.score(state, prompt.body, levels=list(_LEVELS))
            rating = min(2.0, max(0.0, position))
            return round(rating)

        last = ""
        for _ in range(self.max_retries):
            raw = await ask(
                self.llm_provider,
                prompt.render(response=response, context=context, output=_RatingOut),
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
