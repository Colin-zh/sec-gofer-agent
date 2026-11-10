---
tags: [apps, web, design]
所属模块: —（规划中，代码未建）
status: planned
---

# 聊天页（流式 + 审批）

> **⏸ 规划中。** 唯一有状态归并逻辑的页面；其余页面都是 CRUD。

## 数据来源

```text
首屏:  GET /sessions/{id}          → 完整消息树 + pending_approval
      ↓
实时:  WS /ws?session_id=...       → text_delta / tool_* / approval_required / run_end
      ↓
最后:  run_end 后 invalidate(['session', id])
```

## 流式帧归并（`ws/reducer.ts`）

**核心问题**：WS 推的是**增量**（`text_delta`），而 UI 要的是**消息列表**。

```typescript
type ChatState = {
  entries: Entry[];          // 已确认的消息树（来自 REST）
  streaming: StreamBuffer | null;  // 正在生成的那条
};

type StreamBuffer = {
  runId: string;
  text: string;              // 累积的正文
  reasoning: string;         // 累积的思维链
  tools: Map<string, ToolRun>;  // tool_use_id → { name, arguments, result? }
};
```

归并规则：

| 帧 | 动作 |
| --- | --- |
| `run_start` | 新建 `streaming = { runId, text: "", tools: new Map() }` |
| `text_delta` | `streaming.text += data` |
| `reasoning_delta` | `streaming.reasoning += data` |
| `tool_start` | `streaming.tools.set(id, { name, arguments })` |
| `tool_end` | 更新对应 tool 的 `result` / `is_error` |
| `handoff` | 在 streaming 末尾插一条「已转交给 X」的系统卡片 |
| `message_end` | **把 `streaming` 压入 `entries`**（一条 assistant 消息 + N 条 tool_result），然后重置 |
| `run_end` | 清空 `streaming`，`invalidate(['session', id])` 拉最终状态 |

**为什么在 `message_end` 就落 `entries`**：一次 run 可能有多轮「模型 → 工具 → 模型」，
每轮结束都该成为一条独立消息。`run_end` 只是整个 run 的收尾。

**`run_end` 后为什么还要重拉**：流式期间拿到的 `usage` / `stop_reason` 可能不全；
且 server 可能补了 `pending_approval`。最后对一次账，保证 UI 和 DB 一致。

## 审批卡片

```tsx
function ApprovalCard({ pending }: { pending: PendingApproval }) {
  const [args, setArgs] = useState(pending.suggestion ?? pending.arguments);
  return (
    <Card tone="warning">
      <div>要执行 <code>{pending.name}</code></div>
      <pre>{JSON.stringify(args, null, 2)}</pre>
      {pending.suggestion && (
        <button onClick={() => setArgs(pending.suggestion!)}>采纳建议</button>
      )}
      <button onClick={() => send({ type: "approve", tool_use_id: pending.tool_use_id, arguments: args })}>
        批准
      </button>
      <button onClick={() => send({ type: "deny", tool_use_id: pending.tool_use_id })}>拒绝</button>
      <button onClick={() => rememberRule(pending)}>批准并记住</button>
    </Card>
  );
}
```

**批准后不重发 `/messages`**：server 会自己续跑（见 [[SecGoferServer/runs]] 决策 ③），
前端只需等新的 `run_start` 帧。

## 关键实现点

### ① WS 单例 + 按 session 切换

```typescript
// 一个页面一个连接，切 session 时先 unsubscribe 旧的
const ws = useWs(sessionId);
useEffect(() => {
  ws.subscribe((frame) => dispatch(frame));
  return () => ws.unsubscribe();
}, [sessionId]);
```

**不做**「全局单连接 + 多路复用」：一个标签页同时看两个 session 的场景极少，
而多路复用会让协议复杂一倍。

### ② 滚动跟随

```typescript
const atBottom = useRef(true);
onScroll={(e) => { atBottom.current = isAtBottom(e.target); }}
useEffect(() => {
  if (atBottom.current) scrollToBottom();
}, [entries.length, streaming?.text]);
```

**只在用户本来就在底部时跟随**——否则用户往上翻历史时会被强制拉回。

### ③ 失败重连

```typescript
// 指数退避：1s / 2s / 4s / 8s，最多 30s
ws.onclose = () => setTimeout(reconnect, Math.min(30000, 1000 * 2 ** attempt++));
```

重连后**不要求回放**：先 `invalidate(['session', id])` 拉历史，再重新订阅后续增量。

## 不做的

| 能力 | 理由 |
| --- | --- |
| 消息编辑后重发 | 用「从该条分叉」替代（`POST /sessions/{id}/fork`） |
| 多选批量删除 | 单条够了 |
| 富文本 / Markdown 编辑器 | 输入框纯文本；渲染用 Markdown 只读 |

## 相关

- [[SecGoferWeb/前端总览]]（技术栈与页面清单）
- [[SecGoferServer/ws]]（帧协议）
- [[SecGoferServer/api]]（`GET /sessions/{id}` 的响应结构）
- [[runtime/hooks]]（事件来源）
