"""WebSocket：把 SDK 的 EventBus 事件转成前端协议。

契约见 `docs/notes/SecGoferServer/ws.md`。

**为什么用 Queue 解耦**：`EventBus` 的回调是同步的，WS 写是 async。
直接在回调里 `await ws.send_json` 会在事件派发路径上串行 IO，拖慢 run。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from sec import Event, SessionStatus
from sec.runtime.hooks import (
    AgentEndEvent,
    AgentStartEvent,
    GuardrailTriggeredEvent,
    HandoffEvent,
    MemoryMaintenanceEvent,
    MessageEndEvent,
    ModelCallEvent,
    ProviderStreamEvent,
    SpanStartEvent,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    TurnStartEvent,
    TurnSteeringEvent,
)
from sec.session.transcript import preview_args
from sec_server.runs import RunHandle, RunManager

router = APIRouter()

# SDK 事件 → 前端帧
_WATCHED = (
    Event.AGENT_START,  # → run_start 帧（前端据此建流式 buffer）
    Event.GUARDRAIL_TRIGGERED,  # → guardrail 帧（对话里显示「护栏改了什么」）
    Event.MEMORY_MAINTENANCE,  # → memory 帧（正文出完后还在整理记忆）
    Event.PROVIDER_STREAM_EVENT,
    Event.MESSAGE_END,  # 一轮模型输出结束 → 前端把 streaming 压入 entries
    Event.TOOL_EXECUTION_START,
    Event.TOOL_EXECUTION_END,
    Event.MODEL_CALL,
    Event.HANDOFF,
    Event.TURN_START,  # → turn_start 帧（followup 开新 turn，排队栏该摘掉它）
    Event.TURN_STEERING,  # → turn_steering 帧（steer 被消费，排队栏该摘掉它）
    Event.SPAN_START,  # → delegate 帧（`agent:*` 自定义 span = as_tool 委派）
    Event.AGENT_END,
)


async def _launch(
    ws: WebSocket,
    manager: RunManager,
    store: Any,
    *,
    session_id: str,
    task: str,
    user_id: str,
    agent_id: str | None,
    sink: Any,
    sink_holder: dict[str, Any],
    queue: asyncio.Queue[dict[str, Any]],
) -> RunHandle | None:
    """启动一次 run 并把它的帧接到这个 WS 上。

    **`send` 和 `approve`/`deny` 续跑都走这里** —— 否则续跑的 run 没有订阅者，
    前端永远等不到 `run_end`（实测卡死）。
    """
    try:
        handle = await manager.start(
            session_id=session_id,
            task=task,
            agent_id=agent_id,
            user_id=user_id,
        )
    except Exception as exc:  # noqa: BLE001 — 冲突 / 校验失败都走 error 帧
        await ws.send_json({"type": "error", "message": str(exc)})
        return None
    return handle


async def _pending_frame(
    store: Any, session_id: str, user_id: str, run_id: str
) -> dict[str, Any] | None:
    """run 结束后若是 `waiting_input`，返回待审批帧。

    **只返回帧、不发送**：`ws.send_json` 不能并发调用（Starlette 会卡死）。
    所有出站帧统一由 `_sender()` 从队列里取出来发。
    """
    with contextlib.suppress(Exception):
        snapshot = await store.load(session_id, user_id=user_id)
        if snapshot is None or snapshot.status != SessionStatus.WAITING_INPUT:
            return None
        pending = [
            {
                "tool_use_id": p.tool_use_id,
                "name": p.name,
                "arguments": p.arguments,
                "suggestion": p.suggestion,
            }
            for p in snapshot.pending_approval
        ]
        if pending:
            return {"type": "approval_required", "run_id": run_id, "pending": pending}
    return None


def _frame_of(event: Any, run_id: str) -> dict[str, Any] | None:
    """一个事件 → 0 或 1 个前端帧。"""
    match event:
        case ProviderStreamEvent():
            kind = "text_delta" if event.kind == "text" else "reasoning_delta"
            return {"type": kind, "run_id": run_id, "data": event.data}
        case MessageEndEvent():
            return {
                "type": "message_end",
                "run_id": run_id,
                "stop_reason": event.message.stop_reason,
            }
        case ToolExecutionStartEvent():
            return {
                "type": "tool_start",
                "run_id": run_id,
                "tool_use_id": event.tool_use_id,
                "name": event.name,
                "arguments": event.arguments,
                # 参数摘要由 SDK 算（和历史消息的 `process[].detail` 同一份逻辑）
                "detail": preview_args(event.arguments),
            }
        case ToolExecutionEndEvent():
            return {
                "type": "tool_end",
                "run_id": run_id,
                "tool_use_id": event.tool_use_id,
                "is_error": event.is_error,
                "preview": event.result_preview,
            }
        case HandoffEvent():
            return {
                "type": "handoff",
                "run_id": run_id,
                "from_agent": event.from_agent,
                "to_agent": event.to_agent,
            }
        case ModelCallEvent():
            usage = event.usage
            return {
                "type": "usage",
                "run_id": run_id,
                "input_tokens": (usage.input_tokens or 0) if usage else 0,
                "output_tokens": (usage.output_tokens or 0) if usage else 0,
                "cost_usd": (usage.cost_usd if usage else None),
            }
        case GuardrailTriggeredEvent():
            # 护栏触发：告诉前端「这段内容被谁改/拦了」。**纯通知**，不影响流程。
            return {
                "type": "guardrail",
                "run_id": run_id,
                "validator": event.validator,
                "on": event.on,
                "action": event.action,
                "reason": event.reason,
                "changed": event.changed,
                "instance_id": event.instance_id,
                "text": event.text,
            }
        case MemoryMaintenanceEvent():
            # 记忆整理：正文已经出完了，但还在调 LLM 抽事实 —— 界面要显示进度，
            # 否则用户只能看着「生成中」干等。
            return {
                "type": "memory",
                "run_id": run_id,
                "stage": event.stage,
                "target": event.target,
                "turns": event.turns,
                "detail": event.detail,
            }
        case AgentStartEvent():
            # REST `/messages` 和 WS `send` 都会走到这里 —— 前端无论如何都能收到
            # `run_start`，不需要它自己猜「这次 run 的 id 是什么」。
            return {"type": "run_start", "run_id": run_id, "session_id": ""}
        case TurnStartEvent():
            # followup 被消费 = 新 turn 开始：前端据此把排队栏里那条 followup 摘掉
            return {
                "type": "turn_start",
                "run_id": run_id,
                "turn": event.turn,
                "input": event.input,
            }
        case TurnSteeringEvent():
            # steer 被消费：前端据此把排队栏里那条 steer 摘掉
            return {
                "type": "turn_steering",
                "run_id": run_id,
                "turn": event.turn,
                "text": event.text,
            }
        case SpanStartEvent() if event.name.startswith("agent:"):
            # as_tool 委派：子 agent 跑的时候在父树里开一个 `agent:<name>` span。
            # 只在「委派」类 span 发帧，其余自定义 span（git/embedding/maintenance）
            # 太多太吵，不进对话。
            return {
                "type": "delegate_start",
                "run_id": run_id,
                "agent": event.name[len("agent:") :],
            }
        case AgentEndEvent():
            # run 收尾：前端据此清 buffer + 对账（换成事件驱动后不再需要 _finish task）
            return {"type": "run_end", "run_id": run_id, "stop_reason": "stop", "error": None}
        case _:
            return None


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket, session_id: str, user: str = "local") -> None:
    """一个连接一个 session。切 session 时前端重连（不做多路复用）。

    **身份走 query 参数**：浏览器的 `WebSocket` 构造器不能设自定义 header，
    所以 `X-Sec-User` 在 WS 上用不了；`?user=alice` 是唯一可行的透传方式。
    """
    await ws.accept()
    user_id = (user or "local").strip() or "local"
    manager: RunManager = ws.app.state.runs
    store = ws.app.state.store

    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1000)
    # `started_at` 用来算 `run_end` 的耗时（前端要显示「耗时 X 秒」）。
    sink_holder: dict[str, Any] = {"alive": True, "started_at": None}

    def _sink(event: Any, _ctx: Any = None) -> None:
        # `EventBus.dispatch` 的 handler 签名是 (event, ctx)；只关心 event。
        # **run_id 动态取**：run 可能由 REST `/messages` 触发（前端走 REST），
        # 那时 `sink_holder` 里没有 run_id —— 用 `active()` 现场查。
        if not sink_holder.get("alive", True):
            return
        # **滤掉子 run 的事件**：as_tool 子 run 和主 run 共享同一个 bus，子 run 的
        # 事件（agent_start/turn_start/tool_*/agent_end）带子 session 的 session_id。
        # 不滤的话，子 run 的 agent_end 会被当成主 run 的 run_end —— 前端提前清流、
        # 通知侧栏刷新，委派提示也一闪而没（实测）。
        event_sid = getattr(event, "session_id", "") or ""
        if event_sid and event_sid != session_id:
            return
        handle = manager.active(session_id)
        if handle is None:
            return
        if isinstance(event, AgentStartEvent):
            sink_holder["started_at"] = time.monotonic()
        if isinstance(event, AgentEndEvent) and sink_holder["started_at"] is not None:
            duration = int((time.monotonic() - sink_holder["started_at"]) * 1000)
            sink_holder["started_at"] = None
        else:
            duration = None

        frame = _frame_of(event, handle.run_id)
        if frame is not None and frame.get("type") == "message_end":
            frame["timestamp"] = time.time()
        if frame is not None and frame.get("type") == "run_end":
            frame["duration_ms"] = duration
        if frame is None:
            return
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(frame)
            if isinstance(event, AgentEndEvent):
                # run 结束后可能是「挂起等审批」—— 那不是 EventBus 事件而是
                # session 状态，所以要补一次查询。
                #
                # **必须也走 queue**（放哨兵，不发新 task）：否则 `_emit_pending`
                # 的 `ws.send_json` 和 `_sender` 的 `ws.send_json` 会并发，
                # `run_end` 与 `approval_required` 的先后就变成了调度竞态
                # （实测：固定测试顺序下挂起状态偶发错位）。
                queue.put_nowait({"__check_pending__": handle.run_id})

    async def _sender() -> None:
        while True:
            frame = await queue.get()
            run_id = frame.pop("__check_pending__", None)
            if run_id is not None:
                extra = await _pending_frame(store, session_id, user_id, run_id)
                if extra is not None:
                    await ws.send_json(extra)
                continue
            await ws.send_json(frame)

    # **连接即订阅**该 session 的常驻 bus —— 不管此刻有没有 run。
    # 这样「REST 发消息 + WS 收流式」才能工作（前端 send() 走的是 REST）。
    # 只在这里订阅**一次**：bus 是 session 级常驻对象，之后的每个 run 都复用它。
    # 不要在 `_launch` 里再 subscribe —— 那会让 `AGENT_END` 挂两个 handler，
    # 前端会收到两条 `run_end`（实测过）。
    bus = manager.bus_for(session_id, user_id)
    for name in _WATCHED:
        bus.on(name, _sink)
    # trace 订阅由 `RunManager.bus_for()` 保证（幂等），这里不用再挂

    handle = manager.active(session_id)
    if handle is not None:
        await ws.send_json({"type": "run_start", "run_id": handle.run_id, "session_id": session_id})

    sender = asyncio.create_task(_sender())
    try:
        while True:
            raw = await ws.receive_json()
            await _handle_client_frame(
                ws, manager, store, session_id, raw, sink_holder, queue, _sink, user_id
            )
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sender
        # SDK 的 EventBus 没有 `off()`；断开时把 sink 标记失效即可
        # （`_sink` 会检查 `_alive["ok"]`，之后的事件直接丢弃）。
        sink_holder["alive"] = False


async def _handle_client_frame(
    ws: WebSocket,
    manager: RunManager,
    store: Any,
    session_id: str,
    frame: dict[str, Any],
    sink_holder: dict[str, Any],
    queue: asyncio.Queue[dict[str, Any]],
    sink: Any,
    user_id: str,
) -> None:
    """前端 → server 的控制帧。"""
    kind = frame.get("type")

    if kind == "ping":
        await ws.send_json({"type": "pong"})
        return

    if kind == "send":
        text = str(frame.get("text") or "").strip()
        mode = str(frame.get("mode") or "replace")
        if not text:
            await ws.send_json({"type": "error", "message": "empty text"})
            return
        # steer / followup：投进当前 run 的 mailbox，不启动新 run
        if mode in {"steer", "followup"} and manager.deliver(session_id, text, mode):
            await ws.send_json({"type": "queued", "mode": mode, "text": text})
            return
        try:
            handle = await manager.start(
                session_id=session_id,
                task=text,
                agent_id=frame.get("agent_id"),
                user_id=user_id,
            )
        except Exception as exc:  # noqa: BLE001 — 冲突 / 校验失败都走 error 帧
            await ws.send_json({"type": "error", "message": str(exc)})
            return
        return

    if kind == "cancel":
        handle = manager.active(session_id)
        if handle is not None:
            await manager.cancel(handle.run_id)
            await ws.send_json(
                {"type": "run_end", "run_id": handle.run_id, "stop_reason": "cancelled"}
            )
        return

    if kind in {"approve", "deny"}:
        tool_use_id = str(frame.get("tool_use_id") or "")
        if not tool_use_id:
            await ws.send_json({"type": "error", "message": "missing tool_use_id"})
            return
        await _resolve_approval(
            ws,
            manager,
            store,
            session_id,
            kind,
            tool_use_id,
            frame,
            user_id,
            sink=sink,
            sink_holder=sink_holder,
            queue=queue,
        )
        return

    await ws.send_json({"type": "error", "message": f"unknown frame type: {kind!r}"})


async def _resolve_approval(
    ws: WebSocket,
    manager: RunManager,
    store: Any,
    session_id: str,
    kind: str,
    tool_use_id: str,
    frame: dict[str, Any],
    user_id: str,
    *,
    sink: Any,
    sink_holder: dict[str, Any],
    queue: asyncio.Queue[dict[str, Any]],
) -> None:
    """审批后**必须再跑一次 run()**（SDK 的 approve 只写 tool_result）。"""
    from sec import approve, deny

    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        await ws.send_json({"type": "error", "message": "session not found"})
        return
    last_user = next(
        (e.message.text for e in reversed(snapshot.entries) if e.message.role == "user"), ""
    )
    try:
        if kind == "approve":
            agent = manager.agent_factory(snapshot.agent_id or "")
            await approve(
                store,
                agent.registry(),
                session_id,
                tool_use_id,
                frame.get("arguments"),
                user_id=user_id,
            )
        else:
            await deny(store, session_id, tool_use_id, user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        await ws.send_json({"type": "error", "message": str(exc)})
        return
    # 上一个 run 的 `_drive` 可能还没走完 finally（slot 还在），直接 start 会冲突
    await manager.wait_idle(session_id)
    await _launch(
        ws,
        manager,
        store,
        session_id=session_id,
        task=last_user,
        user_id=user_id,
        agent_id=None,
        sink=sink,
        sink_holder=sink_holder,
        queue=queue,
    )
