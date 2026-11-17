"""会话树 →「转写视图」：前端渲染需要的那个投影。

## 职责

SDK 提供的不是 UI，而是**投影**。树里有大量只有模型关心的东西——`tool_use` /
`tool_result` 分开成两条 entry、`reasoning` 藏在 content 块里、`retry` 之后
旧回复仍挂在别的分支上——任何前端（desktop / web / CLI）都要做同一套压缩。

三处各写一遍必然漂移（实测：web 把 `tool_result` 当成一次「空回复 + 裸报错」渲染）。

## 核心抽象

| 概念 | 说明 |
| --- | --- |
| `ProcessStep` | 一步过程：思考片段，或一次工具调用（含结果） |
| `TranscriptMessage` | 一条可渲染消息：只有 `user` / `assistant` |
| `transcript()` | 沿 **leaf 路径**压出一串 `TranscriptMessage` |

## 关键决策

### ① `tool_result` 合并进上一条 assistant，不单独成条

模型看到的顺序是 `assistant(tool_use) → tool_result → assistant(text)`；前端要的是
「一条回复 + 它用的工具」。所以 `tool_result` 被贴回**发起它的那个 step**
（按 `tool_use_id` 配对，不按位置——并行调用时顺序不保证）。

### ② 只走 leaf 路径

`Session.collect()` 而不是 `snapshot.entries`。后者含所有分支，
`retry` / `fork` 之后的废弃旧回复会一起被画出来。

### ③ 耗时 = 该 turn 最后一条 assistant 的时间 − 用户消息时间

一个 turn 可能有多轮工具循环。用户感知的等待是**整段**，不是最后一次模型调用。

### ④ 不引入「视图状态」

`TranscriptMessage` 是纯数据（可 `json.dumps`）。展开/折叠哪些过程、当前滚动位置
——那些是 UI 的事，SDK 不猜。

## 未实现

- 流式期不做投影：那时只有事件帧，没有树（见 `runtime/dispatch.py`）
- 不处理 compaction 摘要节点的特殊渲染（`SummaryMessage` 目前按 `user` 文本出现）
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from sec.utils.text import PREVIEW_CHARS, clip_preview, display_name

if TYPE_CHECKING:
    from sec.session.session import Session

__all__ = [
    "PREVIEW_CHARS",
    "ProcessStep",
    "TranscriptMessage",
    "clip_preview",
    "display_name",
    "preview_args",
    "preview_of",
    "transcript",
]

_ARG_DETAIL_CHARS = 60
"""工具参数里单个值的截断长度（一行要塞进侧栏）。"""

_RESULT_DETAIL_CHARS = 200
"""工具结果的截断长度。"""


def preview_args(arguments: dict[str, Any] | None, limit: int = 3) -> str:
    """工具参数压成一行：`path: /tmp/x, content: a`。

    **为什么只取前几个**：参数可能是几 KB 的文件内容，摘要行放不下也不该放。
    """
    parts: list[str] = []
    for key, value in list((arguments or {}).items())[:limit]:
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        parts.append(f"{key}: {clip_preview(text, _ARG_DETAIL_CHARS)}")
    return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class ProcessStep:
    """一步过程：思考片段（`kind="reasoning"`）或工具调用（`kind="tool"`）。"""

    kind: Literal["reasoning", "tool"]
    label: str
    """思考全文 / 工具名。"""
    detail: str = ""
    """工具参数摘要，结果到了之后追加 `→ 结果`。"""
    tool_use_id: str | None = None
    """工具调用 id（`tool_end` 靠它配对；并行同名工具不会串）。"""
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class TranscriptMessage:
    """一条可渲染消息。`role` 只有 `user` / `assistant`。"""

    id: str
    parent_id: str | None
    role: Literal["user", "assistant"]
    text: str
    timestamp: float
    process: tuple[ProcessStep, ...] = ()
    stop_reason: str = ""
    """这条 assistant 怎么结束的（`stop` / `max_steps` / `refrained` …）。

    前端要显示「回答被截断」这类提示 —— 只靠实时帧不够，刷新后看历史
    也得能看出来。"""
    duration_ms: int | None = None
    """该 turn 的墙钟耗时。流式期由调用方填，历史消息由 `transcript()` 算。"""
    handoff: dict[str, str] | None = None
    """交接说明（`metadata.sec.handoff`）：`{from, to}`。只有交接产生的 user 消息有。"""


def preview_of(session: Session) -> str:
    """首条用户消息的摘要（会话列表 / 详情页头部共用）。"""
    for entry in session.collect(stop_at_first_kept=False):
        message = entry.message
        if _role_of(message) != "user":
            continue
        text = _text_of(message)
        if text.strip():
            return clip_preview(text)
    return ""


def transcript(session: Session) -> tuple[TranscriptMessage, ...]:
    """把会话的 leaf 路径压成可渲染消息串。

    `stop_at_first_kept=False`：压缩后的会话里，`SummaryMessage` 之前的条目仍然
    存在于树上，前端要能看到（压缩不该让历史凭空消失）。

    **一次用户输入 = 最多两条可渲染消息**：一条 user，一条 assistant（带全部过程）。

    模型会为了调工具输出多条 assistant：`(tool_use) → (tool_use) → (text)`。
    中间那些**没有文本**的只贡献过程步骤，不该单独成条 —— 否则前端会渲染出
    「处理过程」夹在回复之间，看起来像上一轮的残留（用户实测抱怨过）。
    """
    messages: list[TranscriptMessage] = []
    turn_started_at: float | None = None
    last_assistant: int | None = None
    # 还没落到某条消息上的过程步骤（来自「无文本」的中间 assistant）
    buffered: list[ProcessStep] = []
    buffered_at: tuple[str, str | None, float] | None = None
    # tool_use_id → ("buffer", 下标) 或 ("message", messages 下标, 下标)
    pending: dict[str, tuple[Any, ...]] = {}

    #: 最近一条 assistant 的 `stop_reason`。**`max_steps` 时它是 `tool_use`
    #: 且那条消息没有正文**，会走下面的 `buffered` 分支 —— 不看这个变量的话，
    #: 前端只能看到「停在工具调用上」但不知道是步数用尽（`stop_reason` 丢了）。
    last_stop = ""

    def flush_buffered() -> None:
        """把缓冲的步骤补成一条只有过程的 assistant（新 turn 开始时）。"""
        nonlocal buffered, buffered_at
        if not buffered:
            return
        entry_id, parent_id, timestamp = buffered_at or ("", None, 0.0)
        messages.append(
            TranscriptMessage(
                id=f"{entry_id}#process",
                parent_id=parent_id,
                role="assistant",
                text="",
                timestamp=timestamp,
                process=tuple(buffered),
                stop_reason=last_stop,
            )
        )
        # **必须重映射 `pending`**：缓冲里的工具 id 现在落在刚 append 的这条消息上。
        # 不重映射的话，下一个 tool_result 还按 ("buffer", i) 去索引 `buffered`，
        # 而它已被清空 → `IndexError: list index out of range`（实测：steer/followup
        # 插在工具执行中间时，GET /session 直接 500）。
        msg_index = len(messages) - 1
        for tool_id, target in list(pending.items()):
            if target[0] == "buffer":
                pending[tool_id] = ("message", msg_index, target[1])
        buffered = []
        buffered_at = None

    for entry in session.collect(stop_at_first_kept=False):
        message = entry.message
        role = _role_of(message)

        if role == "user":
            flush_buffered()
            turn_started_at = _timestamp_of(message)
            last_assistant = None
            messages.append(
                TranscriptMessage(
                    id=entry.id,
                    parent_id=entry.parent_id,
                    role="user",
                    text=_text_of(message),
                    timestamp=_timestamp_of(message),
                    handoff=_handoff_of(message),
                )
            )
            continue

        if role == "assistant":
            last_stop = str(getattr(message, "stop_reason", "") or "")
            steps: list[ProcessStep] = []
            reasoning = str(getattr(message, "reasoning", "") or "")
            if reasoning.strip():
                steps.append(ProcessStep(kind="reasoning", label=reasoning))
            text = _text_of(message)
            settled = bool(text.strip())
            for use in getattr(message, "tool_uses", None) or []:
                steps.append(
                    ProcessStep(
                        kind="tool",
                        label=use.name,
                        detail=preview_args(use.arguments),
                        tool_use_id=use.id,
                    )
                )
                pending[use.id] = (
                    ("message", len(messages), len(steps) - 1)
                    if settled
                    else ("buffer", len(buffered) + len(steps) - 1)
                )

            if not text.strip():
                # 中间轮：只贡献过程步骤，不单独成条
                if buffered_at is None:
                    buffered_at = (entry.id, entry.parent_id, _timestamp_of(message))
                buffered.extend(steps)
                continue

            # 最终回复：把前面缓冲的步骤一起带上
            messages.append(
                TranscriptMessage(
                    id=entry.id,
                    parent_id=entry.parent_id,
                    role="assistant",
                    text=text,
                    timestamp=_timestamp_of(message),
                    process=tuple(buffered + steps),
                    stop_reason=str(getattr(message, "stop_reason", "") or ""),
                )
            )
            # 缓冲里的工具 id 现在落在新消息的 process 上（下标 = 缓冲长度 + steps 下标）
            buffered_len = len(buffered)
            for tool_id, target in list(pending.items()):
                if target[0] == "buffer":
                    pending[tool_id] = ("message", len(messages) - 1, buffered_len + target[1])
            buffered = []
            buffered_at = None
            last_assistant = len(messages) - 1
            continue

        # 其余（tool_result / summary）：把结果贴回发起它的那一步
        for part in getattr(message, "content", ()) or ():
            if getattr(part, "type", "") != "tool_result":
                continue
            target = pending.get(part.tool_use_id)
            if target is None:
                continue
            detail_extra = clip_preview(part.content, _RESULT_DETAIL_CHARS)
            if target[0] == "buffer":
                index = target[1]
                step = buffered[index]
                buffered[index] = _with_result(step, detail_extra, bool(part.is_error))
            else:
                _, msg_index, step_index = target
                step = messages[msg_index].process[step_index]
                steps = list(messages[msg_index].process)
                steps[step_index] = _with_result(step, detail_extra, bool(part.is_error))
                messages[msg_index] = _replace_process(messages[msg_index], steps)

    flush_buffered()
    return tuple(_stamp_duration(messages, turn_started_at, last_assistant))


def _with_result(step: ProcessStep, extra: str, is_error: bool) -> ProcessStep:
    """把工具结果追加到步骤的 `detail` 上。"""
    return ProcessStep(
        kind=step.kind,
        label=step.label,
        detail=" → ".join(filter(None, (step.detail, extra))),
        tool_use_id=step.tool_use_id,
        is_error=is_error,
    )


def _stamp_duration(
    messages: list[TranscriptMessage],
    turn_started_at: float | None,
    last_assistant: int | None,
) -> list[TranscriptMessage]:
    if turn_started_at is None or last_assistant is None:
        return messages
    elapsed = messages[last_assistant].timestamp - turn_started_at
    # 毫秒级取整后为 0 就当作「没测到」——`耗时 0 毫秒` 比不显示更让人困惑
    if int(elapsed * 1000) <= 0:
        return messages
    target = messages[last_assistant]
    messages[last_assistant] = TranscriptMessage(
        id=target.id,
        parent_id=target.parent_id,
        role=target.role,
        text=target.text,
        timestamp=target.timestamp,
        process=target.process,
        # **手工重建必须把所有字段带过来** —— 漏 `stop_reason` 的话
        # 「回答被截断」的提示就永远显示不出来（实测：DB 里有 `stop`，
        # 到 API 变成空串，查了一下午）
        stop_reason=target.stop_reason,
        duration_ms=int(elapsed * 1000),
    )
    return messages


def _replace_process(message: TranscriptMessage, steps: list[ProcessStep]) -> TranscriptMessage:
    return replace(message, process=tuple(steps))


def _role_of(message: Any) -> str:
    return str(getattr(message, "role", "") or "")


def _text_of(message: Any) -> str:
    return str(getattr(message, "text", "") or "")


def _timestamp_of(message: Any) -> float:
    return float(getattr(message, "timestamp", 0.0) or 0.0)


def _handoff_of(message: Any) -> dict[str, str] | None:
    """交接说明（`metadata.sec.handoff`）→ `{from, to}`；普通消息返回 None。"""
    metadata = getattr(message, "metadata", None) or {}
    handoff = metadata.get("sec.handoff")
    if isinstance(handoff, dict) and handoff.get("from") and handoff.get("to"):
        return {"from": str(handoff["from"]), "to": str(handoff["to"])}
    return None
