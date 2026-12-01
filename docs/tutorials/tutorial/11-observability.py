"""第 11 课：观测与成本（metrics + tracing + model_calls）。

跑法：uv run python tutorial/11-observability.py
"""

from sec import Agent, EventBus, Settings
from sec.observability import attach
from sec.storage import SessionStore


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")

    # ① 一行挂上 metrics + tracing
    bus = EventBus()
    attach(bus)

    agent = Agent(name="reader", instructions="用工具查文件再回答。", read_only=True)
    store = SessionStore()

    result = agent.run_sync(
        "用 read 看一下 pyproject.toml 有几行",
        settings=settings,
        store=store,
        bus=bus,
    )
    print("回答：", (result.final.text if result.final else "（无）")[:60])

    # ② 成本拆分明细：每次 LLM 调用一条
    print("\n--- model_calls（每次 LLM 调用）---")
    for call in result.model_calls:
        usage = call.usage
        print(
            f"  {call.kind:<20} {call.model:<18} "
            f"in={usage.input_tokens} out={usage.output_tokens} {call.latency_ms:.0f}ms"
        )

    # ③ 辅助调用（摘要 / 抽取 / 门控 / 护栏）单独看
    print(f"\n--- 辅助调用：{len(result.aux_usage)} 次 ---")
    for call in result.aux_usage:
        print(f"  {call.kind}")

    # ④ 会话累计（跨 run 持久化）
    totals = result.session_totals
    if totals:
        print("\n--- 会话累计 ---")
        print(f"  input={totals.input_tokens} output={totals.output_tokens}")
        print(f"  cost_usd={totals.cost_usd}")

    # ⑤ 跨 run 聚合指标（p50 / p90）
    print("\n=== 指标（跨 run）===")
    print(bus.metrics.render_text())

    # ⑥ 单次时间线（含工具入参与结果）
    print("=== trace 树 ===")
    print(bus.tracing.render_tree())


if __name__ == "__main__":
    main()
