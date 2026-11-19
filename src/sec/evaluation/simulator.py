"""会话模拟器：让 LLM 扮用户，把你的 chatbot 跑成一段多轮会话。

两阶段（与 deepeval 一致）：

```text
ConversationalGolden  ──simulate──▶  ConversationalTestCase  ──▶  evaluate()
（场景 / 人设 / 期望结果）            （已发生的 turns）
```

**回调契约**（对齐 deepeval `model_callback`）：

```python
async def my_chatbot(*, user_input: str, turns=(), thread_id=None) -> Turn | str:
    return await my_dialog_engine(user_input, history=turns)
```

- **只有 `user_input` 必填**：其余参数按 `inspect.signature` 探测，只传你声明的；
- 返回 `Turn` 或 `str`（`str` 自动包成 `role="assistant"`）；
- `turns` 是**历史**（含本轮 user turn），chatbot 需要无状态重放。

`max_user_simulations` 优先级：**显式参数 > 环境变量 `SEC_SIM_MAX_TURNS` > 默认 10**。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 H3 / D12）
"""

from __future__ import annotations

import inspect
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sec.evaluation.sample import ConversationalTestCase, Turn

if TYPE_CHECKING:
    from sec.llm.base import ModelProvider

__all__ = [
    "DEFAULT_MAX_USER_TURNS",
    "ConversationSimulator",
    "ConversationalGolden",
]

DEFAULT_MAX_USER_TURNS = 10
"""deepeval `ConversationSimulator.simulate(max_user_simulations=10)` 同值。"""

_ENV_MAX_TURNS = "SEC_SIM_MAX_TURNS"

_SIMULATOR_SYSTEM = (
    "你在扮演一个用户，与一个 AI 客服/助手对话。"
    "严格按给定场景与人设说话，一次只说一轮用户发言，不要扮演助手、不要加解释。"
    "如果目标已达成或没必要继续，回复唯一标记 <END>。"
)


@dataclass(frozen=True, slots=True)
class ConversationalGolden:
    """**待模拟**的会话规格（不是评测样本）。"""

    scenario: str
    """会话场景（必填）。"""
    user_description: str | None = None
    """模拟用户的人设（越具体，模拟越像）。"""
    expected_outcome: str | None = None
    """期望结果（既给模拟器判断何时结束，也能作为评估口径）。"""
    reference_contexts: tuple[str, ...] | None = None
    name: str | None = None
    tags: tuple[str, ...] | None = None
    metadata: dict[str, Any] | None = None
    expected_labels: dict[str, str] | None = None
    chatbot_role: str | None = None

    def __post_init__(self) -> None:
        if not self.scenario.strip():
            raise ValueError("ConversationalGolden.scenario 不能为空")


class ConversationSimulator:
    """让一个 LLM 扮用户，按 `scenario` 与你的 chatbot 来回若干轮。"""

    def __init__(self, provider: ModelProvider, *, model: str = "") -> None:
        self.provider = provider
        self.model = model or str(getattr(provider, "model", "") or type(provider).__name__)

    async def simulate(
        self,
        golden: ConversationalGolden,
        *,
        model_callback: Any,
        max_user_simulations: int | None = None,
    ) -> ConversationalTestCase:
        """跑一段模拟会话。

        Args:
            golden: 场景规格。
            model_callback: 你的 chatbot（见模块文档的回调契约）。
            max_user_simulations: 用户发言上限；`None` → 环境变量 → 默认 10。

        Raises:
            ValueError: 上限 <= 0。
        """
        limit = _resolve_limit(max_user_simulations)
        if not callable(model_callback):
            raise ValueError("model_callback 必须可调用")

        turns: list[Turn] = []
        for _ in range(limit):
            user_text = await self._next_user_turn(golden, turns)
            if user_text.strip() == "<END>":
                break
            turns.append(Turn(role="user", content=user_text))
            reply = await _call_callback(model_callback, user_text, tuple(turns))
            turns.append(_as_turn(reply))
            if _looks_done(reply):
                break

        return ConversationalTestCase(
            turns=tuple(turns),
            scenario=golden.scenario,
            user_description=golden.user_description,
            expected_outcome=golden.expected_outcome,
            chatbot_role=golden.chatbot_role,
            reference_contexts=golden.reference_contexts,
            expected_labels=golden.expected_labels,
            name=golden.name,
            tags=golden.tags,
            metadata=golden.metadata,
        )

    async def _next_user_turn(
        self,
        golden: ConversationalGolden,
        history: Sequence[Turn],
    ) -> str:
        """让模拟器说出下一句用户发言（`<END>` 表示结束）。"""
        from sec.llm.base import complete_from_stream
        from sec.messages.message import Message

        lines = [f"场景：{golden.scenario}"]
        if golden.user_description:
            lines.append(f"你的人设：{golden.user_description}")
        if golden.expected_outcome:
            lines.append(f"你想达成的结果：{golden.expected_outcome}")
        if history:
            lines.append("对话至今：")
            for turn in history:
                who = "你" if turn.role == "user" else "助手"
                lines.append(f"  {who}：{turn.content}")
        lines.append("现在说你的下一句用户发言（只说这一句；若已达成目标就只回 <END>）：")

        # 走 `complete_from_stream`：只实现 `stream()` 的 provider 也能用
        response = await complete_from_stream(
            self.provider,
            [
                Message.system(_SIMULATOR_SYSTEM),
                Message.user("\n".join(lines)),
            ],
        )
        return (response.text or "").strip()


def _resolve_limit(explicit: int | None) -> int:
    """`显式 > SEC_SIM_MAX_TURNS > 默认 10`。"""
    if explicit is not None:
        limit = explicit
    else:
        raw = os.environ.get(_ENV_MAX_TURNS)
        limit = int(raw) if raw and raw.strip().isdigit() else DEFAULT_MAX_USER_TURNS
    if limit <= 0:
        raise ValueError("max_user_simulations must be greater than 0")
    return limit


async def _call_callback(callback: Any, user_input: str, turns: Sequence[Turn]) -> Any:
    """按签名探测：**只传回调声明的参数**（`user_input` 语义必传）。

    四种形态都支持：

    | 回调签名 | 怎么传 |
    | --- | --- |
    | `(user_input)` / `(input)` | 关键字 |
    | `(*, user_input, turns, thread_id)` | 声明了哪个传哪个 |
    | `(**kwargs)` | 三个都传 |
    | `()` / `(*args)` | 位置 / 无参 |
    """
    params = inspect.signature(callback).parameters
    kinds = {name: p.kind for name, p in params.items()}
    has_var_kw = any(kind is inspect.Parameter.VAR_KEYWORD for kind in kinds.values())
    has_var_pos = any(kind is inspect.Parameter.VAR_POSITIONAL for kind in kinds.values())

    kwargs: dict[str, Any] = {}
    for name, kind in kinds.items():
        if (
            kind is not inspect.Parameter.POSITIONAL_OR_KEYWORD
            and kind is not inspect.Parameter.KEYWORD_ONLY
        ):
            continue
        if name in ("user_input", "input"):
            kwargs[name] = user_input
        elif name == "turns":
            kwargs[name] = list(turns)
        elif name in ("thread_id", "session_id"):
            kwargs[name] = "simulated"

    if kwargs:
        result = callback(**kwargs)
    elif has_var_kw:
        result = callback(user_input=user_input, turns=list(turns), thread_id="simulated")
    elif has_var_pos:
        result = callback(user_input)
    else:
        result = callback()
    return await result if inspect.isawaitable(result) else result


def _as_turn(reply: Any) -> Turn:
    if isinstance(reply, Turn):
        return reply
    return Turn(role="assistant", content=str(reply))


def _looks_done(reply: Any) -> bool:
    text = reply.content if isinstance(reply, Turn) else str(reply)
    return "<END>" in text
