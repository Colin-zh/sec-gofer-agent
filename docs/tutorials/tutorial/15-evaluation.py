"""第 15 课：评估 —— 怎么知道 Agent「变差了」。

演示四件事（前三件用假 provider，**不需要 API key**）：

| 阶段 | 用什么 | 回答什么问题 |
| --- | --- | --- |
| ① 离线回归 | `Dataset` + 4 个离线指标 + `render()` | 改了 prompt 有没有变差？**秒级、零成本** |
| ② LLM 指标 | `GEval` / `Faithfulness` | 「答得对不对」不好用字符串匹配时怎么办 |
| ③ 自愈 | `Remedy` + `max_attempts` | 一次没过，能不能自己纠正一次 |
| ④ 两版对比 | `diff()` + `HarnessBounds` | 新版本能不能采纳；哪些字段**不许**自动改 |

跑法：

    uv run python tutorial/15-evaluation.py            # 全部（用假 provider）
    uv run python tutorial/15-evaluation.py --real     # 用 .env 里的真模型跑 ①

设计文档：`docs/notes/SecGoferAgent/evaluation/评估总览.md`
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Sequence

from sec import Agent, Settings
from sec.evaluation import (
    EvaluationDataset,
    ExactMatch,
    GEval,
    LLMTestCase,
    RetryWithHint,
    StringPresence,
    diff,
    evaluate,
    run_eval,
    run_sample,
)
from sec.llm.base import Completed, StreamEvent
from sec.messages.content import ToolUseContent
from sec.messages.message import AnyMessage, AssistantMessage, Message
from sec.rsi import DiffVerdict, HarnessBounds, check_diff
from sec.tools import tool
from sec.tools.tool import ToolSpec

SETTINGS = Settings(openai_api_key="dummy", storage_backend="in_memory")


# ── 假 provider：按任务关键词 + 是否已调用工具 决定回答 ──


class FakeClassifier:
    """第一次调 `lookup`，拿到结果后给结论。

    `answers` 控制「正确答案」——第二阶段会故意让它答错，用来自愈。
    """

    def __init__(self, answers: dict[str, str]) -> None:
        self.answers = answers
        self.calls = 0

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: object = None,
        *,
        on_call: object = None,
    ) -> AssistantMessage:
        raise NotImplementedError("本示例只用 stream")

    async def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: object = None,
        *,
        on_call: object = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls += 1
        task = next(
            (
                getattr(m, "text", "") or ""
                for m in reversed(messages)
                if getattr(m, "role", "") == "user"
            ),
            "",
        )
        already_tool = any(getattr(m, "role", "") == "tool_result" for m in messages)

        if not already_tool:
            key = "high" if "high" in task else "low"
            yield Completed(
                Message.assistant(
                    "查一下风险等级",
                    tool_uses=(
                        ToolUseContent(id=f"t{self.calls}", name="lookup", arguments={"key": key}),
                    ),
                    stop_reason="tool_use",
                )
            )
            return

        key = "high" if "high" in task else "low"
        yield Completed(Message.assistant(f"结论：{self.answers.get(key, '未知')}"))

    async def aclose(self) -> None:
        return None


@tool(read_only=True)
def lookup(key: str) -> str:
    """查风险等级（模拟外部系统）。"""
    return {"high": "高风险", "low": "低风险"}.get(key, "未知")


def build_agent() -> Agent:
    return Agent(name="classifier", instructions="先查再答。", tools=(lookup,), read_only=True)


def build_dataset() -> EvaluationDataset:
    return EvaluationDataset(
        "risk-smoke",
        (
            LLMTestCase(user_input="risk high 怎么处理", reference="结论：高风险"),
            LLMTestCase(user_input="risk low 怎么处理", reference="结论：低风险"),
            LLMTestCase(user_input="risk high 复核", reference="结论：高风险"),
        ),
    )


# ── ① 离线回归 ─────────────────────────────────────────


async def demo_offline() -> None:
    """四个离线指标 + 报告。这是每天都会跑的那一层。"""
    print("=" * 66)
    print("① 离线回归：改了 prompt 有没有变差？")
    print("=" * 66)

    # 驱动层先跑 agent，评估层只评（M1：agent 不再是 evaluate 的参数）
    filled = await run_eval(
        build_dataset(),
        agent=build_agent(),
        settings=SETTINGS,
        provider=FakeClassifier({"high": "高风险", "low": "中风险"}),  # ← low 故意答错
    )
    report = await evaluate(filled, [ExactMatch(), StringPresence()])
    print(report.render())
    print()
    print("要点：")
    print("  · `passed` 是「**所有**指标都过」，不是均分过 —— 门禁语义")
    print("  · `score_by_metric` 看「哪个维度退化」，`failures` 看「哪条没过」")
    print("  · 这两个指标**不调 LLM**：改一行 prompt 跑一遍，1 秒出结果、零成本\n")


# ── ② LLM 指标 ─────────────────────────────────────────


class FakeJudge:
    """模拟 judge：按 prompt 里的关键词返回预设 JSON。"""

    def __init__(self, payload: str) -> None:
        self.payload = payload
        self.calls = 0

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: object = None,
        *,
        on_call: object = None,
    ) -> AssistantMessage:
        self.calls += 1
        return Message.assistant(self.payload)

    async def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: object = None,
        *,
        on_call: object = None,
    ) -> AsyncIterator[StreamEvent]:
        raise NotImplementedError
        yield  # 让它成为 async generator

    async def aclose(self) -> None:
        return None


async def demo_llm_metric() -> None:
    """字符串匹配测不了的，用 LLM 打分。"""
    print("=" * 66)
    print("② LLM 指标：答得「好」但措辞不同，怎么判定？")
    print("=" * 66)

    judge = FakeJudge('{"score": 0.85, "reason": "结论明确，理由充分"}')
    sample = LLMTestCase(user_input="解释为什么 high 风险要人工复核")
    run = await run_sample(
        sample,
        settings=SETTINGS,
        agent=build_agent(),
        provider=FakeClassifier({"high": "高风险", "low": "低风险"}),
    )
    print(f"Agent 输出: {run.sample.response!r}")

    assert sample.user_input is not None
    assert run.sample.response is not None
    result = await GEval(llm_provider=judge, criteria="结论明确、有理由", threshold=0.7).ascore(
        user_input=sample.user_input, response=run.sample.response
    )
    print(f"GEval → value={result.value} passed={result.passed} reason={result.reason!r}")
    print(f"（judge 被调用 {judge.calls} 次，用 CallKind.EVALUATION_JUDGE 单独记账）")
    print()
    print("要点：")
    print("  · judge 失败**不抛异常**：返回 value=0.0 + status=error，其他指标照跑")
    print("  · `Faithfulness` 没有检索上下文时返回 `skipped`（不计入失败，不调 LLM）\n")


# ── ③ 自愈 ─────────────────────────────────────────────


async def demo_self_heal() -> None:
    """第一次答错 → 诊断 → 注入纠正 → 再跑一次。"""
    print("=" * 66)
    print("③ 自愈：一次没过，自己纠正一次")
    print("=" * 66)

    sample = LLMTestCase(user_input="risk high 怎么处理", reference="结论：高风险")

    # 第一版：第一次答错
    wrong = FakeClassifier({"high": "中风险", "low": "低风险"})
    once = await run_sample(
        sample, settings=SETTINGS, agent=build_agent(), provider=wrong, metrics=[ExactMatch()]
    )
    print(f"不开自愈: output={once.sample.response!r}  provider 调用 {wrong.calls} 次")

    # 第二版：允许 2 次尝试 + RetryWithHint
    class CorrectsAfterHint(FakeClassifier):
        """看到「上次的问题」就答对（第 1 轮仍按原逻辑答错）。"""

        async def stream(self, messages, tools=(), options=None, *, on_call=None):  # noqa: ANN001
            self.calls += 1
            hinted = any("上次的问题" in (getattr(m, "text", "") or "") for m in messages)
            if hinted:
                yield Completed(Message.assistant("结论：高风险"))
                return
            self.calls -= 1  # 交给父类计数
            async for event in super().stream(messages, tools, options, on_call=on_call):
                yield event

    correcting = CorrectsAfterHint({"high": "中风险", "low": "低风险"})
    healed = await run_sample(
        sample,
        settings=SETTINGS,
        agent=build_agent(),
        provider=correcting,
        metrics=[ExactMatch()],
        remedies=[RetryWithHint()],
        max_attempts=2,
    )
    print(
        f"开自愈:   output={healed.sample.response!r}  provider 调用 {correcting.calls} 次"
        f"（多花了 {correcting.calls - wrong.calls} 次调用换一个正确答案）"
    )
    print()
    print("要点：")
    print("  · 纠正作为**新 turn** 注入（不是 steering，否则会把已答错的内容再答一遍）")
    print("  · `max_attempts` 默认 1 —— 自愈 = 额外 LLM 调用 = 悄悄变贵，要显式开")
    print("  · 只影响这一次 run：不改 `Agent.instructions`（否则偶发问题会变永久规则）\n")


# ── ④ 两版对比 + 实验边界 ───────────────────────────────


def demo_diff_and_bounds() -> None:
    """新版本能不能采纳？哪些字段不许自动改？"""
    print("=" * 66)
    print("④ 两版对比 + 实验边界")
    print("=" * 66)

    # 用两个手搓的报告演示 diff 的判据
    from sec.evaluation.metrics import MetricResult
    from sec.evaluation.report import CaseEvaluation, EvaluationReport

    def make_report(**scores: float) -> EvaluationReport:
        metrics = tuple(MetricResult(metric=k, value=v) for k, v in scores.items())
        return EvaluationReport(
            dataset="d", results=(CaseEvaluation(case_id="c", metrics=metrics),)
        )

    baseline = make_report(exact_match=0.90, faithfulness=0.90)
    improved = make_report(exact_match=0.95, faithfulness=0.92)
    traded = make_report(exact_match=0.95, faithfulness=0.50)

    print("baseline → improved:")
    print(diff(baseline, improved).render())
    print()
    print("baseline → traded（准确率涨了，忠实度掉了）:")
    print(diff(baseline, traded).render())
    print()
    print("判据：**任一指标退化就拒绝** —— 通过率 +5% 但 faithfulness -40% 不算变好\n")

    # 实验边界
    bounds = HarnessBounds(stage=2)
    cases: list[tuple[str, list[str], DiffVerdict]] = [
        ("只改 prompt", ["instructions"], check_diff(["instructions"], bounds=bounds)),
        ("只改 max_steps", ["runtime.max_steps"], check_diff(["runtime.max_steps"], bounds=bounds)),
        (
            "改 prompt + 放松记忆",
            ["instructions", "policy.memory"],
            check_diff(["instructions", "policy.memory"], bounds=bounds),
        ),
        (
            "改护栏",
            ["guardrails"],
            check_diff(["guardrails"], bounds=bounds, meta_touched=True),
        ),
    ]
    print(f"{'改动':<22} {'采纳':<6} 理由")
    for label, _fields, verdict in cases:
        mark = "✅" if verdict.accepted else "❌"
        print(f"{label:<22} {mark:<6} {verdict.reason}")
    print()
    print("要点：")
    print("  · `pinned` 字段**也参与 diff**，但结论是「拒绝」而不是「忽略」——")
    print("    否则「同时改了 prompt 和 temperature，指标涨了」时无法归因")
    print("  · `guardrails` / 指标阈值 / 数据集**永久**不可配（连覆盖开关都不给）\n")


async def main() -> None:
    args = set(sys.argv[1:])
    if "--help" in args or "-h" in args:
        print(__doc__)
        return

    await demo_offline()
    await demo_llm_metric()
    await demo_self_heal()
    demo_diff_and_bounds()

    print("=" * 66)
    print("小结")
    print("=" * 66)
    print("  ① 离线指标：每天跑，秒级、零成本，能进 CI")
    print("  ② LLM 指标：测「好不好」而不是「像不像」，要 money，所以要按需跑")
    print("  ③ 自愈：一次纠正，默认关闭（每次重试都是真金白银）")
    print("  ④ 对比 + 边界：能采纳 + 能归因，才谈得上自动优化")


if __name__ == "__main__":
    asyncio.run(main())
