---
tags: [apps, server, design, ws]
所属模块: —（规划中，代码未建）
status: planned
---

# WS 协议（流式与审批）

> **⏸ 规划中。** 前端唯一的事件来源：`ws://host/ws?session_id=...`

## 职责

把 SDK 的 `EventBus` 事件**翻译**成前端能直接渲染的协议，并把前端的控制指令
（取消 / 审批）转回 SDK 调用。

## 为什么用 WebSocket 而不是 SSE

| | SSE | WebSocket |
| --- | --- | --- |
| server → client | ✅ | ✅ |
| **client → server** | ❌（要另开 POST） | ✅ 同一连接 |
| 审批延迟 | 一个 POST 往返 | 帧直发 |
| 连接数 | 2 | 1 |

审批是**双向**的：用户点「批准」要立刻传回 server 触发续跑。WS 少一条连接、少一套生命周期。

## 协议（server → client）

```typescript
type ServerFrame =
  | { type: "run_start";        run_id: string; session_id: string }
  | { type: "text_delta";       run_id: string; data: string }
  | { type: "reasoning_delta";  run_id: string; data: string }
  | { type: "message_end";      run_id: string; stop_reason: string }
  | { type: "tool_start";       run_id: string; tool_use_id: string; name: string; arguments: unknown }
  | { type: "tool_end";         run_id: string; tool_use_id: string; is_error: boolean; preview: string }
  | { type: "handoff";          run_id: string; from_agent: string; to_agent: string }
  | { type: "approval_required"; run_id: string; pending: PendingApproval[] }
  | { type: "usage";            run_id: string; input_tokens: number; output_tokens: number; cost_usd: number | null }
  | { type: "run_end";          run_id: string; stop_reason: string; error?: string }
  | { type: "error";            run_id?: string; message: string };

type PendingApproval = {
  tool_use_id: string;
  name: string;
  arguments: Record<string, unknown>;
  suggestion: Record<string, unknown> | null;   // 模型建议的替代参数
};
```

## 协议（client → server）

```typescript
type ClientFrame =
  | { type: "send"; text: string }                                  // 新消息
  | { type: "cancel" }                                              // 取消当前 run
  | { type: "approve"; tool_use_id: string; arguments?: unknown }   // 批准（可采纳建议）
  | { type: "deny"; tool_use_id: string }                           // 拒绝
  | { type: "ping" };
```

## 事件映射（SDK → 前端）

| SDK 事件 | 前端帧 | 备注 |
| --- | --- | --- |
| `Event.PROVIDER_STREAM_EVENT` | `text_delta` / `reasoning_delta` | `kind` 决定哪个 |
| `Event.MESSAGE_END` | `message_end` | 一次模型输出结束（不一定整个 run 结束） |
| `Event.TOOL_EXECUTION_START` | `tool_start` | 前端开始显示「正在调 read...」 |
| `Event.TOOL_EXECUTION_END` | `tool_end` | `result_preview` 已截断到 300 字符 |
| `Event.HANDOFF` | `handoff` | 前端可以显示「已转交给 billing」 |
| `Event.MODEL_CALL` | `usage` | 增量 token / 成本 |
| — | `approval_required` | **不是**事件，是 `RunResult.approval_pending` 之后查 `pending_approval` |
| `Event.AGENT_END` | `run_end` | |

**`approval_required` 的特殊性**：它不是 EventBus 事件，而是 run **结束后**的状态。
所以流程是：`run()` 返回 → `result.approval_pending is True` → 读
`SessionSnapshot.pending_approval` → 发 `approval_required` 帧。

## 关键实现点

### ① 一个 run 一个订阅，断开即取消订阅

```python
@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket, session_id: str) -> None:
    await ws.accept()
    manager = request.app.state.runs
    queue: asyncio.Queue[ServerFrame] = asyncio.Queue()

    def _sink(frame: ServerFrame) -> None:
        queue.put_nowait(frame)          # bus 回调是同步的 → 用 queue 解耦

    handle = manager.active(session_id)
    if handle is not None:
        _subscribe(handle.bus, _sink)
    ...
```

`EventBus.on()` 的回调可以是同步函数，所以必须用 `asyncio.Queue` 把「事件」
和「WS 写」解耦，否则会在事件派发路径上做 IO。

### ② 断线重连不回放（靠 HTTP 补历史）

WS 只推**增量**。前端重连后：

1. `GET /sessions/{id}` 拉完整消息树
2. 重新订阅 WS 拿后续增量

**不做**「事件序列号 + 回放」：那需要服务端缓冲，且 `run` 通常几十秒，
刷新重连后看历史 + 后续更重要。

### ③ 取消走 SDK 的 `task.cancel()`

```python
elif frame["type"] == "cancel":
    await manager.cancel(handle.run_id)
```

SDK 会把未完成的 tool_use 补 `cancelled` 结果（见 [[runtime/loop]]），
所以前端不需要自己处理「悬空的工具调用」。

## 相关

- [[SecGoferServer/runs]]（`handle.bus` 的来源）
- [[SecGoferServer/api]]（历史靠 HTTP 拉）
- [[SecGoferWeb/chat]]（前端消费方）
- [[runtime/hooks]]（25 个事件的定义）
