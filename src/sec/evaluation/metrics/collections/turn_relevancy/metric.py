"""TurnRelevancy：逐轮判「回复有没有脱离对话脉络」。

与同组另外两个的区别（都判「切不切题」）：

| 指标 | 判据单位 | 看历史上下文 | 需要 embedding |
| --- | --- | --- | --- |
| `AnswerRelevancy`（ragas） | 整段答案（反推问题比相似度） | ❌ | ✅ |
| `AnswerRelevancyByStatement`（deepeval） | 答案里的每条陈述 | ❌ | ❌ |
| `TurnRelevancy`（本指标） | **每轮 assistant 回复** | ✅ 前 ≤`window_size` 个单元 | ❌ |

每个交互单元一个滑动窗口，只判窗口里**最后一条 assistant** 是否贴合上下文；
LLM 后端读 `prompts/verdicts.md`，Jev 后端走逐窗口 `judge.noul`。

提示词与 `generate_verdicts.txt` / `generate_reason.txt` 逐句对应（仅英译中）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["TurnRelevancy"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _Verdict:
    verdict: str
    reason: str = ""


@dataclass
class _Reason:
    reason: str = ""


@dataclass
class _WindowVerdict:
    """一个窗口的判定结果（进 traces，便于定位哪一轮跑题）。"""

    window: int
    verdict: str
    reason: str = ""
    turns: list[dict[str, str]] = field(default_factory=list)


def _turn_dict(turn: Turn) -> dict[str, str]:
    """对齐 deepeval `convert_turn_to_dict`：role + content（工具调用也带上）。"""
    out = {"role": turn.role, "content": turn.content or ""}
    calls = turn.tools_called or ()
    if calls:
        out["tools_called"] = "\n".join(
            f"{call.name}({call.args}) -> {call.output if call.output is not None else '(无返回)'}"
            for call in calls
        )
    return out


class TurnRelevancy(Metric):
    """逐轮判「回复有没有脱离对话脉络」（多轮，不需要金标）。

    评价的是「切不切题」，**不看对错**：编造但贴合上下文的回复照样算相关。

    解决什么问题：**多轮对话里哪一轮跑题了**——逐轮判定，而且能看到前面的上下文。
    单轮的切题问题用 `AnswerRelevancy*`；这个指标专治「第三轮开始答别的事了」。

    Steps:

    1. 切交互单元（`user … assistant` 成对；末单元必须以 assistant 结尾）
    2. 第 i 个单元的窗口 = 前 ≤`window_size` 个单元拼起来（越靠后看到的上下文越长）
    3. 每个窗口判一次：只看窗口里**最后一条 assistant** 是否贴合上下文 → `yes`/`no`（1 次调用/窗口）
    4. `score = yes 数量 / 窗口数`
    5. 把所有 `no` 的理由汇总成一句 `reason`（1 次调用；`include_reason=False` 可省）

    Usage:

    ```python
    from sec.evaluation import ToolCall, Turn
    from sec.evaluation.metrics import TurnRelevancy
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    turns = (
        Turn(role="user", content="我嗓子疼，该吃什么药？"),
        Turn(role="assistant", content="不太确定，今天天气不错不是吗？"),
        Turn(role="user", content="说正经的，我该吃什么药？"),
        Turn(role="assistant", content="可以先用温盐水漱口，必要时吃止痛药。"),
    )

    metric = TurnRelevancy(llm_provider=provider)      # 2 个单元 → 2 次判定 + 1 次 reason
    result = await metric.ascore(turns)
    print(result.value, result.status)          # 0.5 scored（第一轮跑题）
    print(result.reason)                        # generate_reason 汇总的一句
    for window in result.traces["windows"]:
        print(window["window"], window["verdict"], window["reason"])

    # 省一次调用：不要那句 reason
    cheap = TurnRelevancy(llm_provider=provider, include_reason=False)
    ```

    Attributes:

    - `judge`：实际使用的判官（`LLMJudge` / `JevJudge` / `FallbackJudge`）——报告的 `backend` 取自它
    - `window_size`：滑动窗口长度（按**单元**计），默认 `10`
    - `include_reason`：是否花一次调用写 reason，默认 `True`
    - `verdicts_prompt` / `reason_prompt`：两个提示词（`include_reason=False` 时后者为 `None`）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 切不出交互单元（没有 user+assistant 成对） | `skipped` |
    | 判定输出不是合法 JSON / verdict 不是 yes|no | `error` |
    | 全部窗口都判 yes | `scored`，`value=1.0` |
    """

    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        window_size: int = 10,
        include_reason: bool = True,
        name: str = "turn_relevancy",
        threshold: float | None = None,
    ) -> None:
        """初始化「逐轮相关性」指标。

        Parameters:

        - `llm_provider`：主模型（LLM 路径判定 + 写 reason 都用它）。
          `None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`，
          判定改走 `judge.noul`（deepeval 的 system-one 路径）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `window_size`：滑动窗口长度，按**交互单元**计，默认 `10`（与 deepeval 一致）。
          调大 → 每轮能看到的上下文更长、调用次数不变；调小 → 更局部
        - `include_reason`：是否额外花一次调用写 reason，默认 `True`
        - `name`：报告里的指标名，默认 `"turn_relevancy"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`window_size < 1`
        """
        if window_size < 1:
            raise ValueError("window_size 必须 >= 1")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.window_size = window_size
        self.include_reason = include_reason
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason", base=_PROMPTS) if include_reason else None

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        units = unit_interactions(turns)
        if not units:
            return self._result(
                0.0,
                reason="没有可评的交互单元（需要 user 请求 + assistant 回复成对出现）",
                status="skipped",
            )

        results: list[_WindowVerdict] = []
        for index in range(len(units)):
            window = [
                turn
                for unit in units[max(0, index - self.window_size + 1) : index + 1]
                for turn in unit.turns
            ]
            verdict, reason = await self._judge_window(window)
            results.append(
                _WindowVerdict(
                    window=index + 1,
                    verdict=verdict,
                    reason=reason,
                    turns=[_turn_dict(turn) for turn in window],
                )
            )

        passed = sum(1 for item in results if item.verdict == "yes")
        score = passed / len(results)
        irrelevancies = [item.reason for item in results if item.verdict == "no" and item.reason]
        reason = await self._reason(score, irrelevancies)
        return self._result(
            min(1.0, max(0.0, score)),
            reason=reason or f"{passed}/{len(results)} 轮与上下文相关",
            windows=[item.__dict__ for item in results],
            irrelevancies=irrelevancies,
        )

    async def _judge_window(self, window: list[Turn]) -> tuple[str, str]:
        """判一个窗口；返回 `(verdict, reason)`。"""
        payload = [_turn_dict(turn) for turn in window]
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    messages=json.dumps(payload, ensure_ascii=False, indent=2)
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"逐轮判定输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(_Verdict, data)
            verdict = parsed.verdict.strip().lower()
            if verdict not in {"yes", "no"}:
                raise ValueError(f"verdict 只能是 yes/no，收到 {parsed.verdict!r}")
            return verdict, parsed.reason

        # Jev：逐窗口 noul（deepeval 的 system-one 路径）
        probability = await self.judge.noul(
            {"messages": payload},
            "窗口里最后一条 assistant 消息是否与前面的对话内容相关？",
            criteria={
                "true": "在回答用户前面说的那件事（含糊输入得到含糊回复也算相关）",
                "false": "与前面的对话完全无关，比如答非所问",
            },
        )
        return ("yes" if probability >= 0.5 else "no"), ""

    async def _reason(self, score: float, irrelevancies: list[str]) -> str:
        """deepeval `generate_reason.txt`：把不相关之处汇总成一句。"""
        if self.reason_prompt is None:
            return ""
        raw = await ask(
            self.llm_provider,
            self.reason_prompt.render(
                score=f"{score:.2f}", irrelevancies=irrelevancies or ["(无)"]
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"reason 输出不是合法 JSON：{str(raw)[:60]!r}")
        return from_dict(_Reason, data).reason.strip()
