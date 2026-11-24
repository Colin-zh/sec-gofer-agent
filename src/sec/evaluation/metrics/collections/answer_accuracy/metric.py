"""AnswerAccuracy：与参考答案的一致度（ragas 语义 + sec 开发模式）。

| 项 | 取值 |
| --- | --- |
| 判据 | `user_answer` 覆盖 `reference_answer` 的程度 |
| 档位 | `rating ∈ {0, 2, 4}` → `0 / 0.5 / 1` |
| 调用 | **2 次**（ragas 原版就是双判官，第 2 个把两段文本互换）|
| 省钱 | `dual_judge=False` 退化为 1 次单判官 |
| 后端 | `eval_mode="system_one"` 时走 `judge.score`（三级），返回 P(等级) 的期望位置 |

与 ragas 的差别：不做 `max_retries=5`（重试属可用性，交给 `repeats` / `Remedy`）；
档位非法 → `error`（ragas 返回 NaN，NaN 在聚合里会被静默丢掉）。
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from pathlib import Path

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["AnswerAccuracy"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: ragas 的三档；别的值一律算解析失败（不四舍五入、不猜）
_RATINGS = frozenset({0, 2, 4})

#: Jev 后端的等价三级（位置 0/1/2 → 0 / 0.5 / 1）
_LEVELS = ["与参考答案不一致", "与参考答案部分一致", "与参考答案完全一致"]


@dataclass
class _JudgeIn:
    """对齐 ragas `AnswerAccuracyInput`：`query` / `user_answer` / `reference_answer`。"""

    query: str
    user_answer: str
    reference_answer: str


@dataclass
class _Rating:
    rating: int


def _as_int(value: t.Any, *, field: str) -> int:
    """`4` / `"4"` / `4.0` 都收；其他一律 `ValueError`（pydantic 的宽松转换，显式化）。"""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field} 不是整数：{value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        return int(value.strip())
    raise ValueError(f"{field} 不是整数：{value!r}")


class AnswerAccuracy(Metric):
    """答案准确度：判断 `response` 与参考答案 `reference` 的一致程度（**需要金标**）。

    只回答一个问题：「这段话和标准答案对得上吗」。不看措辞漂不漂亮、不看篇幅、
    也不看是否切题（那是 `AnswerRelevancy` 的事）。

    判据是 ragas 原版的三档（`rating ∈ {0, 2, 4}`）：

    - `4` → 完全一致：所有术语、话题、数字、指标、日期、单位都对得上
    - `2` → 部分一致：大体一致，但某些要点缺失或有轻微出入
    - `0` → 不一致：答非所问，或关键要点错误

    最终分数 = `rating / 4`，即 `0 / 0.5 / 1`。

    **双判官**（默认）：第 2 个判官把两段文本的**值互换**再判一次，用来抵「谁写在前面」
    带来的位置偏差，两个分数取平均。这是 ragas 的做法，所以我们默认也跑两次；
    `dual_judge=False` 才是「省一次调用」的开关。

    解决什么问题：**回答和标准答案对不对得上**——上线前的正确性闸门。
    它不看措辞漂不漂亮、不看篇幅、也不看是否切题；只要术语/数字/日期/单位与参考答案
    对得上就算一致，换个说法不算错。

    Steps:

    1. 两段文本交给第 1 个判官，要求给 `rating ∈ {0, 2, 4}`（完全一致 / 部分一致 / 不一致）
    2. `dual_judge=True`（默认）时，把 `user_answer` 与 `reference_answer`
       **值互换**再问第 2 个判官
    3. 每个 `rating` 除以 4 得 0 / 0.5 / 1，多个判官取**平均**
    4. 与 `threshold` 比较得出是否通过（阈值只影响判定，不改分数）

    Usage:

    ```python
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import AnswerAccuracy
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()               # 按 .env / sec.configure() 现造
    case = LLMTestCase(
        user_input="法国的首都是哪里？",
        response="巴黎是法国的首都。",
        reference="巴黎是法国的首都。",
    )

    metric = AnswerAccuracy(llm_provider=provider)          # 默认双判官（2 次调用）
    result = await metric.ascore(case.user_input, case.response, case.reference)
    print(result.value, result.status)          # 1.0 scored

    # 省一次调用：单判官（失去抗位置偏差）
    cheap = AnswerAccuracy(llm_provider=provider, dual_judge=False)
    ```

    Attributes:

    - `judge`：实际使用的判官（`LLMJudge` 或 `JevJudge`）——报告里的 `backend` 取自它
    - `dual_judge`：是否跑两个判官
    - `judge_primary` / `judge_swapped`：两个提示词（单判官时 `judge_swapped` 为 `None`）
    - `threshold`：通过阈值，默认 `0.5`（`0.5` 意味着「部分一致也算过」）

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `user_input` / `response` / `reference`（或全空白） | `skipped`（不调用模型） |
    | 输出不是合法 JSON，或 `rating` 不是 0/2/4 | `error`（ragas 返回 NaN，聚合时会被静默丢掉） |
    | 真算出 0 | `scored` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        dual_judge: bool = True,
        name: str = "answer_accuracy",
        threshold: float | None = None,
    ) -> None:
        """初始化答案准确度指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官（`JevClient` 或 `Judge`）。给了它即隐含
          `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`。
          `system_one` 缺 Jev → `ValueError`；`hybrid` 缺 Jev → 退化 LLM 并告警
        - `settings`：显式配置；`None` → `current_settings()`
        - `dual_judge`：是否跑双判官（默认 `True`，与 ragas 一致）。`False` 时只跑
          `judge_primary`，省一次调用
        - `name`：报告里的指标名，默认 `"answer_accuracy"`
        - `threshold`：通过阈值，默认 `0.5`。只在决策时使用，不影响分数本身
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.dual_judge = dual_judge
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.judge_primary = PromptDoc.load("judge_primary", base=_PROMPTS)
        # 只在开启时才加载：单判官模式下它是一个死引用
        self.judge_swapped = PromptDoc.load("judge_swapped", base=_PROMPTS) if dual_judge else None

    async def ascore(self, user_input: str, response: str, reference: str) -> MetricResult:
        missing = [
            label
            for label, value in (
                ("user_input", user_input),
                ("response", response),
                ("reference", reference),
            )
            if not value or not value.strip()
        ]
        if missing:
            return self._result(0.0, reason=f"缺 {missing}", status="skipped")

        if isinstance(self.judge, LLMJudge):
            assert self.judge_swapped is not None or not self.dual_judge
            parts = [
                await self._rate(
                    self.judge_primary,
                    _JudgeIn(
                        query=user_input,
                        user_answer=response,
                        reference_answer=reference,
                    ),
                )
            ]
            if self.judge_swapped is not None:
                # ragas 的抗偏差做法：同一个 input 结构，把两段文本**互换值**再问一次
                parts.append(
                    await self._rate(
                        self.judge_swapped,
                        _JudgeIn(
                            query=user_input,
                            user_answer=reference,
                            reference_answer=response,
                        ),
                    )
                )
            score = sum(parts) / len(parts) / 4.0
            reason = "" if len(parts) == 1 else f"两个判官：{[p / 4 for p in parts]}"
            return self._result(min(1.0, max(0.0, score)), reason=reason)

        # Jev：三级有序判定 → 期望位置 / 2
        position = await self.judge.score(
            {"question": user_input, "user_answer": response, "reference_answer": reference},
            "待评估回答与参考答案的一致程度？",
            levels=_LEVELS,
        )
        return self._result(min(1.0, max(0.0, position / 2.0)))

    async def _rate(self, prompt: PromptDoc, data: t.Any) -> float:
        raw = await self._ask(prompt.render(input_data=data))
        parsed = parse_json(raw)
        if parsed is None:
            raise ValueError(f"评分输出不是合法 JSON：{str(raw)[:60]!r}")
        # ragas 那边 pydantic 会把 `"4"` 宽松转成 `4`；我们显式转，不静默接受别的
        rating = _as_int(parsed.get("rating"), field="rating")
        if rating not in _RATINGS:
            raise ValueError(f"评分必须是 0/2/4，收到 {rating!r}")
        return float(rating)

    async def _ask(self, prompt: str) -> str:
        assert self.llm_provider is not None
        from sec.evaluation.metrics._llm import ask

        return await ask(self.llm_provider, prompt)
