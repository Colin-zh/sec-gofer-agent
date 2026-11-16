"""记忆门控：LLM 判断要不要检索 + 提炼 query。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sec.cognition.memory.semantic import MemoryEntry
from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind, call_kind
from sec.messages.message import AnyMessage, Message
from sec.prompt import SchemaPrompt, from_dict, parse_json


@dataclass
class GateInput:
    """门控输入：最近对话上下文 + 用户最新输入。"""

    context: str
    user_text: str


@dataclass
class GateDecisionOut:
    retrieve: bool
    query: str


class MemoryGatePrompt(SchemaPrompt[GateInput, GateDecisionOut]):
    """记忆检索门控提示词（结构化 JSON 输出）。"""

    input_model = GateInput
    output_model = GateDecisionOut
    instruction = (
        "你是记忆检索门控。判断：只凭下面给出的对话上下文，能否回答用户最新的一句。\n"
        "  ① 上下文里已经有答案（用户刚说过 / 助手刚查过）→ retrieve=false、query 为空\n"
        "  ② 需要用户的长期信息（偏好、项目、以前说过的事）而上下文里没有 → "
        "retrieve=true、query=提炼的检索词\n"
        "  ③ 与个人记忆无关（问候、常识、纯代码问题）→ retrieve=false、query 为空"
    )
    examples = (
        (GateInput(context="", user_text="你好"), GateDecisionOut(retrieve=False, query="")),
        (
            GateInput(context="", user_text="上次说的那个项目进展如何"),
            GateDecisionOut(retrieve=True, query="项目进展"),
        ),
        (
            GateInput(context="", user_text="Python 里 list 和 tuple 有什么区别"),
            GateDecisionOut(retrieve=False, query=""),
        ),
    )


# 上下文进 prompt 的预算：太多会推高每次门控的成本（每个 turn 都跑一次）
_MAX_CONTEXT_MESSAGES = 6
_MAX_CONTEXT_CHARS = 400


@dataclass(frozen=True, slots=True)
class MemoryGateDecision:
    """读方向门控决策。"""

    retrieve: bool
    query: str


@dataclass(frozen=True, slots=True)
class WriteGateDecision:
    """写方向门控决策（新颖性评估）。"""

    action: Literal["write", "skip", "update", "conflict"]
    reason: str = ""
    related_id: str | None = None  # 相关旧记忆 ID（update/conflict 时）


class MemoryGate:
    """门控：判断要不要检索 + 提炼 query（失败降级为检索，不漏）。"""

    def __init__(self, provider: ModelProvider, *, enabled: bool = True) -> None:  # noqa: D107
        self._provider = provider
        self._enabled = enabled

    async def decide(
        self,
        user_text: str,
        *,
        context: Sequence[AnyMessage] = (),
    ) -> MemoryGateDecision:
        """判断要不要检索。

        `context` = 最近的对话消息（**含当前用户输入**）。为什么需要它：
        只给一句话时，「数据库用什么」这种无主语的短语无法区分「接着上文问自己的事」
        和「问一个通用技术问题」，门控只能保守地判「不查」。给出上下文后，它可以按
        「上下文里是否已经够答」来判断——这也是把召回决策交还给模型的本意。
        """
        text = user_text.strip()
        if not self._enabled:
            return MemoryGateDecision(retrieve=True, query=text)
        rendered = _render_context(context)
        prompt = MemoryGatePrompt().to_string(GateInput(context=rendered, user_text=text))
        try:
            with call_kind(CallKind.MEMORY_GATE):
                response = await self._provider.complete([Message.user(prompt)])
        except Exception:
            # 门控失败降级为检索（不漏）
            return MemoryGateDecision(retrieve=True, query=text)
        data = parse_json(response.text)
        if data is None:
            return MemoryGateDecision(retrieve=True, query=text)
        try:
            out = from_dict(GateDecisionOut, data)
        except Exception:
            return MemoryGateDecision(retrieve=True, query=text)
        return MemoryGateDecision(retrieve=out.retrieve, query=out.query or text)

    def evaluate(
        self,
        candidate: MemoryEntry,
        related: tuple[tuple[str, MemoryEntry], ...] = (),
    ) -> WriteGateDecision:
        """写方向：新颖性评估（结构化，语义矛盾 LLM 后置）。

        related = 同 subject+type 的已有记忆 (id, entry)。
        - 无 related → write（全新）
        - 有 + 内容逐字相同 → skip（重复）
        - 有 + 内容不同 → update（语义矛盾 conflict 后置 LLM）
        """
        if not related:
            return WriteGateDecision(action="write", reason="全新信息")
        best_id, best = related[0]
        if candidate.content.strip() == best.content.strip():
            # 内容相同，但用户显式确认了推断 → update（conflict 会判定 upgrade）
            if best.source == "assistant" and candidate.source == "user":
                return WriteGateDecision(
                    action="update", reason="用户显式确认推断", related_id=best_id
                )
            return WriteGateDecision(action="skip", reason="内容重复")
        return WriteGateDecision(action="update", reason="内容变化", related_id=best_id)


def _render_context(context: Sequence[AnyMessage]) -> str:
    """把最近若干条消息压成一行一条（截断，控制门控成本）。"""
    lines: list[str] = []
    for message in list(context)[-_MAX_CONTEXT_MESSAGES:]:
        text = (message.text or "").strip().replace("\n", " ")
        if not text:
            continue
        if len(text) > _MAX_CONTEXT_CHARS:
            text = text[:_MAX_CONTEXT_CHARS] + "…"
        lines.append(f"{message.role}: {text}")
    return "\n".join(lines)
