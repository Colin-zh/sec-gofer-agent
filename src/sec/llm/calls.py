"""LLM 调用用途标记 + 调用记录。

provider 完成一次调用后，通过构造时注入的 `on_call` 回调上报 `ModelCallRecord`；
业务侧用 `call_kind(...)` 标记「这段调用是干什么的」（默认 `chat`）。

见 docs/notes/SecGoferAgent/llm/calls.md。
"""

from __future__ import annotations

import contextvars
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

from sec.messages.usage import Usage


class CallKind(StrEnum):
    """LLM 调用用途（命名空间式，前缀可聚合，如 `memory.*`）。"""

    CHAT = "chat"
    CONTEXT_SUMMARIZE = "context.summarize"
    MEMORY_EXTRACT = "memory.extract"
    MEMORY_GATE = "memory.gate"
    PROCEDURAL_EXTRACT = "procedural.extract"
    GUARDRAILS_VALIDATE = "guardrails.validate"
    GUARDRAILS_SUGGEST = "guardrails.suggest"
    EVALUATION_JUDGE = "evaluation.judge"  # 离线评估的 judge（GEval / faithfulness 等）
    EVALUATION_SYNTHESIS = "evaluation.synthesis"  # 合成测试集出题
    EVALUATION_OPTIMIZE = "evaluation.optimize"  # 优化器改写指令
    # ---- 预留占位（调用点尚未实现）----
    MEMORY_WRITE_GATE = "memory.write_gate"  # 写方向门控 LLM 化
    MEMORY_CONFLICT = "memory.conflict"  # 语义矛盾判定 LLM 化
    LLM_ROUTE = "llm.route"  # 模型路由分类


@dataclass(frozen=True, slots=True)
class ModelCallRecord:
    """一次完成的 LLM 调用（provider 产出，供计量/观测消费）。"""

    provider: str
    model: str
    usage: Usage
    kind: str = CallKind.CHAT
    input: str = ""
    """发给模型的 messages（脱敏截断，仅 trace 用）。"""
    output: str = ""
    """模型回复正文（脱敏截断，仅 trace 用）。"""
    reasoning: str = ""
    """模型的推理 / 思维链（脱敏截断，仅 trace 用）。

    轨迹类指标（`PlanAdherence` 抽「agent 声明的计划」）需要它——只记正文的话，
    计划要么被埋在正文里、要么根本看不到。"""
    latency_ms: float | None = None


ModelCallHook = Callable[[ModelCallRecord], Awaitable[None]]

_CALL_KIND: contextvars.ContextVar[str] = contextvars.ContextVar(
    "sec_call_kind", default=CallKind.CHAT
)


@contextmanager
def call_kind(kind: str) -> Generator[None, None, None]:
    """标记当前上下文中的 LLM 调用用途（协程安全）。"""
    token = _CALL_KIND.set(str(kind))
    try:
        yield
    finally:
        _CALL_KIND.reset(token)


def current_call_kind() -> str:
    """读取当前调用用途（默认 `chat`）。"""
    return _CALL_KIND.get()
