"""16 · 用 sec Agent 跑评估：先跑应用，再评产出。

演示一条完整链路（和真实用法完全一致）：

    数据集(goldens)  ──run_eval──▶  带 response 的样本  ──evaluate──▶  报告

关键分工（别混）：`run_eval` 只**跑应用**，`evaluate` 只**评已有产出**。
这是刻意的边界——测的是「产出质量」，不是「应用能不能启动」。

跑法：

    .venv/bin/python tutorial/16-eval-agent.py

需要 `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`（按 `Settings.provider`）。
"""

from __future__ import annotations

import asyncio

from sec import Agent, Settings, tool
from sec.evaluation import EvaluationDataset, LLMTestCase, aevaluate, run_eval
from sec.evaluation.metrics import AnswerAccuracy

# ── ① 工具：你的 agent 实际能做什么 ────────────────────────────


#: 政策库：**按关键词命中**，不要用精确 key ——
#: 模型会把 `topic` 说成「耳机退货」「退款到账时间」等任意说法，
#: 精确匹配会静默落到兜底文案，于是 agent 答「查不到」（实测踩到）。
_POLICIES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("退", "退换", "退货", "无理由"), "签收后 7 天内无理由退款，需商品完好、配件齐全。"),
    (("到账", "多久", "时间", "几天"), "审核通过后 3 个工作日内退回原支付渠道。"),
)


@tool
def refund_policy(topic: str) -> str:
    """查退款政策（退款条件 / 到账时间）。

    Args:
        topic: 要查的主题，如「退款条件」「到账时间」。
    """
    for keywords, text in _POLICIES:
        if any(word in topic for word in keywords):
            return text
    return "没有相关政策，请转人工客服。"


def build_agent() -> Agent:
    """建一个只读客服 agent。"""
    return Agent(
        name="refund-bot",
        instructions=(
            "你是退款客服。回答售后问题；涉及政策时必须调用 refund_policy 查，"
            "不要凭印象回答。查不到就说不知道，并建议转人工。"
        ),
        tools=(refund_policy,),
        read_only=True,
    )


# ── ② 数据集：golden 只有输入与期望答案，没有 response ─────────


def build_goldens() -> EvaluationDataset:
    return EvaluationDataset.from_rows(
        "refund",
        [
            {"问题": "我上周买的耳机能退吗？", "答案": "签收后 7 天内无理由退款"},
            {"问题": "退款多久到账？", "答案": "3 个工作日内退回原支付渠道"},
        ],
        column_map={"问题": "user_input", "答案": "reference"},
    )


# ── ③ 跑起来 ─────────────────────────────────────────────────


async def main() -> None:
    settings = Settings.from_env()
    agent = build_agent()
    goldens = build_goldens()

    print(f"golden 集：{len(goldens)} 条（还没有 response）\n")

    # 阶段①：跑应用，回填 response（不评分）
    filled = await run_eval(goldens, agent=agent, settings=settings)
    for case in filled.samples:
        if not isinstance(case, LLMTestCase):
            continue
        print(f"  Q: {case.user_input}")
        print(f"  A: {(case.response or '（空）')[:60]}")
        print(f"  error: {case.error}\n")
    print(f"跑失败 {filled.failed} 条；明细 {filled.errors}\n")

    # 阶段②：只评已有产出（不再调用应用）
    # 异步上下文里用 aevaluate（等价于 evaluate，但返回类型明确、不会忘 await）
    report = await aevaluate(
        filled,
        metrics=[
            # 显式给阈值 → 报告才把它算作「已判定」（默认阈值只作参考）
            AnswerAccuracy(threshold=0.8),
            # RAG 指标（Faithfulness / ContextRecall …）要求样本带 retrieved_contexts，
            # 这个 golden 集没有检索，所以不放进来。
        ],
        label="refund-bot-v1",
    )
    print(report.render())
    print(f"通过 {report.passed_cases}/{report.total}，通过率 {report.pass_rate:.0%}")
    print(f"未判指标（没配阈值）：{report.unjudged}")
    # 指标/分类器里的模型调用都计在这里（含判官调用）
    print(f"本次 token：{sum(r.tokens for r in report.results)}")


if __name__ == "__main__":
    asyncio.run(main())
