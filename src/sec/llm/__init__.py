"""llm 包 —— 模型抽象层。

屏蔽底层模型差异，提供统一的 chat/stream/structured 接口，
支持 OpenAI、Anthropic、本地模型及路由/fallback。
"""
