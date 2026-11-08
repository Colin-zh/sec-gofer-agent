"""第 10 课：中断与恢复（cancel + CANCELLED + 续跑）。

跑法：uv run python tutorial/10-interrupt.py
"""

import asyncio
import threading
import time

from sec import Agent, Settings
from sec.storage import SessionStore
from sec.tools import tool


@tool(read_only=True)
def slow_step(seconds: float) -> str:
    """一个很慢的步骤（模拟长任务）。"""
    time.sleep(seconds)
    return f"slept {seconds}s"


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")
    store = SessionStore("in_memory")
    agent = Agent(name="worker", instructions="按用户要求调用工具。", tools=(slow_step,))

    # ① 在另一个线程里跑，3 秒后请求中断
    cancel = threading.Event()
    result: list[object] = []

    def run_in_thread() -> None:
        result.append(
            agent.run_sync(
                "用 slow_step 睡 30 秒",
                settings=settings,
                store=store,
                cancel=cancel,  # ← 中断标志
            )
        )

    thread = threading.Thread(target=run_in_thread)
    thread.start()
    time.sleep(3)
    print("① 3 秒到，发送中断信号")
    cancel.set()
    thread.join(timeout=60)

    if not result:
        print("  （超时未返回）")
        return

    interrupted = result[0]
    print(f"② 返回：cancelled={interrupted.cancelled}")  # type: ignore[attr-defined]
    print(f"   session_id={(interrupted.session_id or '')[:12]}...")  # type: ignore[attr-defined]

    # ③ 会话状态是 CANCELLED（不是 FAILED）
    snapshot = asyncio.run(store.load(interrupted.session_id or ""))  # type: ignore[attr-defined]
    if snapshot:
        print(f"③ session 状态：{snapshot.status}（应为 CANCELLED）")

    # ④ 续跑：传回同一个 session_id，从断点继续
    resumed = agent.run_sync(
        "继续，这次只调用一次 slow_step 睡 1 秒",
        settings=settings,
        store=store,
        session_id=interrupted.session_id,  # type: ignore[attr-defined]
    )
    print("\n④ 续跑回答：", (resumed.final.text if resumed.final else "（无）")[:80])
    print("   消息数：", len(resumed.messages))


if __name__ == "__main__":
    main()
