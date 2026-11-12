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

## 连接与身份

```text
ws://host/ws?session_id=<id>&user=<user_id>
```

**身份走 query 而不是 header**：浏览器的 `WebSocket` 构造器**不能设自定义 header**，
所以 HTTP 那边的 `X-Sec-User` 在 WS 上用不了。`?user=` 是唯一可行的透传方式，
和 server 的 `current_user` 语义一致（缺省 `local`）。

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
| `Event.MESSAGE_END` | `message_end` | **一次模型输出结束**（不一定整个 run 结束）；前端据此把 streaming 压入 entries |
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

### ① **bus 的生命周期 = session，不是 run**

```python
# ❌ 曾经的写法：每个 run 一个 bus
async def start(...):
    bus = EventBus()
    ...

# ✅ 现在：每个 session 一个常驻 bus
def bus_for(self, session_id, user_id="local") -> EventBus:
    bus = self._buses.get(session_id)
    if bus is None:
        bus = EventBus()
        self._bus_setup(bus, user_id)     # guardrails 等
        self._buses[session_id] = bus
    return bus
```

**为什么**：前端 `send()` 走 **REST**（`POST /messages`），WS 只是收流式。
如果 bus 跟着 run 生灭，WS 在**连接时**订阅的那个 bus 和 REST 触发的 run 用的
那个 bus 是**两个不同的对象** → 事件全丢 → 前端只能靠刷新页面看到结果。

改成 session 级之后，订阅者比 run 活得久：

```
WS 连接（订阅 session bus）
   ↓
REST /messages → runs.start() → 复用同一个 bus → 事件被订阅者收到
```

### ② **连接即订阅**，不管此刻有没有 run

```python
bus = manager.bus_for(session_id, user_id)
for name in _WATCHED:      # 含 AGENT_START / AGENT_END
    bus.on(name, _sink)
```

**不要在 `start()` 里再 subscribe** —— 那会让 `AGENT_END` 挂两个 handler，
前端收到两条 `run_end`（实测过）。

### ③ `_sink` 里**动态取** run_id

```python
def _sink(event, _ctx=None):
    handle = manager.active(session_id)     # ← 现场查，不从闭包拿
    if handle is None: return
    frame = _frame_of(event, handle.run_id)
```

因为 run 可能是 REST 触发的，WS 在启动时并不知道它的 `run_id`。

### ④ `run_start` / `run_end` / `approval_required` 全部**事件驱动**

| 帧 | 来源 | 为什么 |
| --- | --- | --- |
| `run_start` | `Event.AGENT_START` | REST 和 WS 都会触发，前端不该猜 run_id |
| `run_end` | `Event.AGENT_END` | 同上 |
| `approval_required` | `AGENT_END` 后 `create_task` 查 session | 它不是事件，是 run **结束后**的状态 |

**没有 `_finish()` task 了**：旧实现靠「启动 run 后挂一个等待任务」，只有 WS
触发的 run 才有那个任务 → REST 触发时前端永远收不到 `run_end`。

### ⑤ 订阅必须在 run 启动**之前**

```python
handle = await manager.start(
    ...,
    subscribe=lambda bus, run_id: _subscribe(bus, run_id, sink, sink_holder),
)
```

`RunManager.start()` 内部先建 bus、**调 subscribe**、最后才 `create_task`。

**顺序错会怎样**：run 可能几十毫秒就跑完，先启动再订阅 → 只能收到
`run_start` + `run_end`，中间的 `text_delta` / `tool_*` **全部丢失**（实测）。

回调要带 `run_id`：`_sink` 用它填帧的 `run_id`，`subscribe` 之前它是 `None`。

### ⑥ `send` 和 `approve`/`deny` 共用 `_launch()`

审批续跑也是一次新 run（`manager.start`）。如果那段代码漏了 subscribe +
`_finish`，前端会**永远等不到 `run_end`**（实测卡死）。

所以两处都走同一个 `_launch()`：启动 → 订阅 → 发 `run_start` → 挂 `_finish`。

### ⑦ 断开时把 sink 标记失效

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

### ⑧ 断线重连不回放（靠 HTTP 补历史）

WS 只推**增量**。前端重连后：

1. `GET /sessions/{id}` 拉完整消息树
2. 重新订阅 WS 拿后续增量

**不做**「事件序列号 + 回放」：那需要服务端缓冲，且 `run` 通常几十秒，
刷新重连后看历史 + 后续更重要。

### ⑨ 取消走 SDK 的 `task.cancel()`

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
