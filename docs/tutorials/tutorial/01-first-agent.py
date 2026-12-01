"""第 1 课：第一个 Agent。

跑法：uv run python tutorial/01-first-agent.py
"""

from sec import Agent, Settings
from sec.storage import SessionStore

# ① 配置：从 .env 读密钥和模型名（密钥永远不写进代码）
#    log_level="WARNING" 关掉框架的 INFO 日志，只看自己的输出
settings = Settings.from_env(log_level="WARNING")

# ② 名片：这个 Agent 是谁
helper = Agent(
    name="helper",  # 名字（后面接多 Agent 时用来区分）
    instructions="你是一个友好的助手。回答简洁，不超过两句话。",  # 它的人格 / 规则
    # 这一课是纯对话。Agent 默认自带全部 7 个内置工具；
    # read_only=True 收窄到只读 4 个（read/ls/grep/find），更安全。
    # 第 2 课再讲怎么真正使用它们。
    read_only=True,
)

# ③ 跑一次（同步版，不需要 async/await）
# store 不传时会按 .env 建；这里显式建一次，下一课（4）要用它做续跑
store = SessionStore()
result = helper.run_sync("用一句话介绍你自己", settings=settings, store=store)

# ④ 拿结果。final 可能为 None（模型没返回 / 被中断），所以要判空
print(result.final.text if result.final else "（模型没返回内容）")


# ─────────────────────────────────────────────────────────
# 换个跑法：在 async 环境里（FastAPI 端点 / Jupyter notebook）
#
#   result = await helper.run("用一句话介绍你自己", settings=settings)
#
# 在事件循环里调 run_sync 会报错并提示你用这一行。
# ─────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────
# 练习 1：换个性格 —— 改上面的 instructions，再跑一次
#
#   instructions="你是一个毒舌的评论家。回答不超过两句话，一定要挑刺。",
#
# 练习 2：换个模型 —— Agent 一个字不改
#
#   strong = Settings.from_env(log_level="WARNING", openai_model="gpt-4o")
#   result = helper.run_sync("用一句话介绍你自己", settings=strong)
#
# 练习 3：看完整的对话结构（应该有 2 条：user / assistant）
#
#   for i, message in enumerate(result.messages):
#       print(f"[{i}] {message.role}: {message.text[:50]}")
# ─────────────────────────────────────────────────────────
