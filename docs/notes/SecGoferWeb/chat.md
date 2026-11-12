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

## 流式验证（实测）

用真 provider（DeepSeek）跑一次「介绍一下你自己」：

```text
delta#1: '我是'
delta#2: ' Deep'
delta#3: 'Se'
delta#4: 'ek'
delta#5: ' '
...
text_delta 数: 20        ← >1 就是真流式
帧序列: run_start → reasoning_delta × N → text_delta × 20 → message_end → run_end
```

**为什么有时看起来「不是流式」**：

| 原因 | 表现 |
| --- | --- |
| 用了假 provider（只 yield `Completed`，没有 `TextDelta`） | 只有 `message_end`，一次出现整段 |
| `send()` 里 `await reload()` | run 刚启动就重拉 REST → 覆盖本地 entries，闪一下再流式 |
| provider 不返回增量（某些自建服务） | 同第一条 |

第二条已修：`send()` **不再 await reload**，只等 `POST /messages` 返回 202；
追加全靠 WS 帧，`run_end` 时再对账。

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

## 「从此分叉」

消息 hover 时显示 `⑂ 从此分叉`（`opacity: 0` → `0.7`，进入时才显形，不干扰阅读）。

点了之后：

```
POST /sessions/{id}/fork  {from_entry_id, name}
   ↓  server 复制「从根到这条消息」的路径（entry id 全部重分配）
新会话 id → window.location.assign(`/chat/${newId}`)
```

**原会话不变**——这是和「重新生成」的区别：desktop 的 `retry_message` 是原地重来，
web 用「分叉」表达同一个意图，历史全部保留。

## 审批卡片：三个按钮

见 [[SecGoferServer/approval-rules]]：

| 按钮 | 行为 |
| --- | --- |
| 批准 | 只这一次（`remember=null`） |
| 批准并记住 | `remember="tool"`，**带二次确认**（整个工具以后都放行） |
| 只记住这次 | `remember="exact"`，参数改一个字符就再问 |

「批准并记住」写规则后派发 `window` 事件 `sec:rules-changed`，`/rules` 页监听并刷新。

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


### 顶栏

见 `[[侧栏与占位页]]` 的「顶栏」一节。要点：**会话名在上、session id + 状态在下**，
左侧收起侧栏，最右执行 Trace。`pin` / 最小化浮窗在 web 端无意义，已去掉。

## 输入栏（对齐 desktop `_build_composer`）

```
┌─ composer ─────────────────────────────────────────────┐
│ 给助手发消息…                                           │
│                                                         │
│ Enter 换行 · ⌘+Enter 发送 · ⌘⇧+Enter 引导 · ⌘⌥+Enter 追加 │
│ [默认] [mode · 普通] [reload]           [↑ 发送 ▾]      │
└─────────────────────────────────────────────────────────┘
```

| 位置 | desktop | web |
| --- | --- | --- |
| 输入框 | `CommandInput`，高 70px，placeholder 带快捷键说明 | `textarea`，`min-height: 70px` |
| 左下三个 chip | `agent` / `mode · 普通` / `reload`（`ComposerButton`） | 同 |
| 右下 | **组合按钮**：左主操作 + `▾` 选模式 | 同 |
| 顶栏右侧 | 只有 `trace` | 只有 `trace` |

**顶栏的停止 / reload 已删除**：它们属于输入栏（desktop 就是这样分的）。
顶栏只留「收起侧栏 + 会话信息 + trace」。

### 「停止」出现的条件

```ts
const stopping = running && input.trim() === "";
```

**只在「正在跑**且**输入框为空」时**才是停止。有输入内容时按钮仍是发送/引导/追加
—— 否则用户想「再发一条」时会误点停止（desktop 的 `_update_send_button` 同款判断）。

停止态是**白底 + 灰边 + 深灰字**（desktop 的 `QPushButton#primary[stopping="true"]`），
**不用红色**：停止是普通动作，不是危险操作。

### 三个 chip 的真实能力

| chip | 现状 |
| --- | --- |
| `默认`（agent） | 跳 `/tools?kind=agent`（多 agent 选择待接） |
| `mode · 普通` | 提示「需要 `POST /sessions/{id}/permission`，暂未实现」 |
| `reload` | **可用**：重新拉当前会话（desktop 是重载 agent/技能/MCP，web 没有这些东西） |

**不做假按钮**：点了没反应比不显示更糟，所以两个待接的都给出明确提示。

## 输入：换行 / 发送 / steer / followup

**完全对齐 desktop 的 `PromptInput.keyPressEvent`**：

| 按键 | 动作 | desktop |
| --- | --- | --- |
| `Enter` | **换行** | 交给 `QTextEdit` 插换行 |
| `Ctrl/⌘ + Enter` | 发送（停止当前后发送） | `ControlModifier` → `submitted` |
| `Ctrl/⌘ + Shift + Enter` | steer · 引导当前任务 | → `steer_requested` |
| `Ctrl/⌘ + Alt + Enter` | followup · 排队追加 | → `followup_requested` |

**裸 Enter 是换行，不是发送** —— 这是 desktop 的语义，也是「一次输入里包含多行」
（贴代码、写长 prompt）必需的行为。web 同时接受 `metaKey`（macOS 的 ⌘），
因为那里的 Control 键不顺手。

### 🔴 IME（输入法）保护

中文/日文输入法组合期间按 `Enter` 是**选词**，不是发送：

```ts
if (native.isComposing || native.keyCode === 229) return null;
```

`keyCode === 229` 是 Safari / 旧 Chrome 的写法（`isComposing` 不可靠时用它）。
不加这个判断，用拼音输入会「打着打着就把半截字发出去了」。

### 三种模式在服务端怎么落地

| mode | server 行为 |
| --- | --- |
| `replace` | 有 active run 就 `cancel()` + `wait_idle()`，然后新 run（对齐 desktop 的「停止当前后发送」） |
| `steer` | `mailbox.steer(text)`，**不启动新 run** |
| `followup` | `mailbox.follow_up(text)`，**不启动新 run** |

语义细节见 `SecGoferAgent/runtime/mailbox.md`。

### 乐观追加

提交时立刻把用户消息画出来（`optimisticUser`），**REST 对账要等到 `run_end`**。

⚠️ 不要在 `reasoning_delta` / `tool_start` 时清掉它 —— 那样消息会在整个 run 期间
从界面上消失（bug 实测过）。只有 `hydrate`（REST 返回）才清。

`pendingUsers` 是**数组**：steer / followup 可以在同一轮追加多条。

## 按钮点了没反应？先看 console

七个操作的真实落点：

| 按钮 | 落点 | 失败表现 |
| --- | --- | --- |
| 复制 / 分享 | `copyText()`（clipboard → execCommand 降级） | 无请求；headless / 非安全上下文会静默失败 |
| 标记 / 点赞 / 点踩 | `PUT /feedback` | **500 = DB 少列**（`feedback.marked` 忘了登记） |
| 分支 / 重试 | `POST /fork` / `POST /retry` | 409 / 404 |

`navigator.clipboard.writeText` 在「非安全上下文 / 无用户手势 / 页面未聚焦」时
会抛 `NotAllowedError`，所以 `copyText()` 里有 `execCommand("copy")` 兜底。

## 「新对话」是草稿态

**点「新对话」不建会话**，只跳到 `/chat/new`；第一次按发送时才
`POST /sessions` 落库，然后 `navigate(/chat/{id}, {replace: true})`。

**为什么**：原来点一次就建一条空会话，侧栏留一堆「新对话」垃圾记录（用户抱怨过）。
草稿态还有个附带好处——「点进新对话又切回旧会话」不产生任何数据。

### ⚠️ 进草稿态必须手动清 state

`/chat/{id}` → `/chat/new` 走的是**同一个 `<Route>`**，React 复用组件实例，
`useReducer` 里的 `state.entries` 还是上一个会话的消息。

只把 `sessionId` 换成 `new` 是不够的 —— 页面会显示**刚删掉那个对话的内容**
（标题已经变「新对话」，正文还在）。所以草稿分支要显式重置：

```tsx
if (isDraft) {
  setDetail(null);
  dispatch({ kind: "hydrate", entries: [], pending: [] });
  return;
}
```

草稿态的头部显示 `尚未保存 · 发送后创建`，不把路由字符串 `new` 当会话 id。

## 记住「最后在看的会话」

`ChatPage` 每次进会话时写 `localStorage["sec:last-session"]`（草稿态 `new` 不写）。
占位页（`/tools` `/memory` …）右上角的「返回」按钮读它跳回来 ——
问的是「哪个会话」，不是「哪一页」。

## 侧栏同步

侧栏的列表**不会**自己知道别处发生了什么。三类动作后会广播
`sec:sessions-changed`：

| 动作 | 为什么 |
| --- | --- |
| 草稿态第一次提交 | 新建了会话 |
| `fork` | 多了一个会话（并且要跳过去） |
| `run_end` | 消息数 / 状态 / 预览都变了 |

侧栏监听这个事件重新拉列表。**不用整页刷新**（那会丢侧栏滚动位置）。

## 助手消息操作栏

```
[复制][标记][赞][踩][分支][重试][分享] │ 11:39:32 · 耗时 6 秒
└── 按钮在前                            └── 时间在所有图标**之后**，整组靠左
```

**既不是「时间在最前」，也不是「推到最右」**：

- 时间放**按钮之后**（做完动作才看元信息）
- **时间在前、耗时在后**：`11:39:32 · 耗时 6 秒` —— 先回答「什么时候」，
  再回答「花了多久」；反过来读起来像先报成绩再报时间
- 整组**靠左** —— 不加 `spacer` 推到右边

desktop 是 `[按钮们] addStretch(1) [时间]`（时间贴右），web 改成紧凑靠左，
因为窄窗口下贴右会让「时间」和「会话正文」形成两条互不相关的右边界。

### 分享 ≠ 复制

| 操作 | 产物 | 用途 |
| --- | --- | --- |
| 复制 | 剪贴板里的**纯文本正文** | 粘到别处继续用 |
| 分享 | 下载一个 `.md` **文件**（含会话标题、角色、时间） | 存档 / 发给别人 |

**之前两者都只是往剪贴板塞 Markdown，唯一差别是多了个 `**助手**` 前缀** ——
用户问「差别是什么」时我自己也答不上来。现在分享走 `Blob` + `<a download>`，
对齐 desktop 的 `_session_action("export", ...)`（导出文件）。

### 激活态用填充图标

| 状态 | 图标 | 激活色 |
| --- | --- | --- |
| 未激活 | `mark` / `like` / `dislike`（线性） | — |
| 标记 | `mark-active` | **蓝** `#3b82f6` |
| 点赞 | `like-active` | **绿** `#22a06b` |
| 点踩 | `dislike-active` | 红 `#dc3545` |

**颜色写在 SVG 的 `fill` 里**（不是 CSS `currentColor`）：`Icon` 组件只替换
`#5b6472`，所以 `*-active.svg` 保留自己的色值。

导航点跟着走：`.jump-dot.marked` 用**标记的蓝**，`.jump-dot.active`（当前视口）
用绿 —— 两者语义不同（「这条被标记」vs「你正在看这段」），颜色不该混。

**再点一次 = 取消**，`title` 同步变成「取消标记 / 取消点赞 / 取消点踩」，
让人知道这是开关而不是一次性的。

服务端为此要求：`{"rating": null}` 表示**清除评价**（写空串），
`{"marked": true}` 不动评价 —— 靠 `FeedbackBody.model_fields_set` 区分
「没传」和「传了 null」（见 `SecGoferServer/api.md`）。

## 用户消息上方的时间

每条用户消息气泡**上方**（右对齐、11px 灰字）显示时间：

| 情况 | 显示 |
| --- | --- |
| 今天 | `今天 11:17` |
| 昨天 | `昨天 11:17` |
| 今年 | `11-12 11:17` |
| 更早 | `2025-11-12 11:17` |

**为什么用「今天/昨天」而不是绝对日期**：三天内的对话是绝大多数场景，
`今天 11:17` 一秒能读懂，`2026-11-12 11:17` 要数位数——而且在小屏上占宽度。

`<time dateTime={ISO}>` + `title={完整时间}`：机器可读，悬停能看完整时间戳。

**连续同一分钟的多条会显示相同时间**（如两条 `今天 11:10`）。这是有意的：
每条输入都要能独立确认「什么时候说的」，合并显示会让人以为漏了一条。

## 会话定位与回到最新

对齐 desktop 的 `Conversation` 导航：

| 功能 | desktop | web |
| --- | --- | --- |
| 每条用户输入的位置锚点 | `_add_user_marker`（`—` 按钮） | **左侧** `.jump-rail` 的 `.jump-dot` |
| 点击跳转 | `_jump_to_user` | `scrollIntoView({block: "center"})` |
| 当前视口高亮 | `_update_navigation` | `onScroll` 算「视口顶部附近的那条」 |
| 回到最新 | `scroll_to_bottom` | 离开底部时出现的「↓ 回到最新」 |

### 导航列在**左侧**

desktop 的 `_navigation.setGeometry(0, ...)` 就是贴左边缘（宽 26px，覆盖在内容上）。
`.transcript` 的 `padding-left: 40px` 给它让位。

### mark 联动导航点

`set_bubble_marked(bubble, marked)` 在 desktop 里改的是**那条 assistant 所属的
user 消息**的锚点：

```python
marker.setText("●" if marked else "—")
marker.setStyleSheet(self._user_marker_style(marked))   # 绿 #22a06b + 加粗
```

web 同款：遍历消息，记住「最近一条 user」，遇到 `feedback.marked` 的 assistant
就把那个 user id 收进 `markedUsers` → 锚点渲染 `●` 并加 `.marked` 类。

**实测**：点某条的「标记」→ 它前面那条用户输入的「—」立刻变绿色 `●`。

**`behavior: "auto"` 用于跟随，`"smooth"` 只给用户点击** —— smooth 滚动会持续触发
`onScroll`，让 `atBottom` 在中途变 false，滚动就停在半路（实测）。

## 交互对齐 sec-desktop

对照 `sec-main/sec/apps/desktop/conversation.py`，六条硬约束：

| # | 约束 | desktop 依据 | web 实现 |
| --- | --- | --- | --- |
| ① | 用户消息是**右对齐气泡**（`#e9edf3`，圆角 14px） | `MessageBubble` 的 `userBubble` | `.bubble-user` |
| ② | 助手消息**没有气泡**，透明背景铺满 | `agentMessage` 的 `background: transparent` | `.agent-body` |
| ③ | 思考 / 工具调用收进**可折叠**的「处理过程」 | `ProcessGroup` + `ActivityBubble` | `.process` / `.process-steps` |
| ④ | 操作栏**生成完成后**才出现，右侧带耗时与时间 | `_build_action_row` 的 `bar.setVisible(False)` | `.agent-actions` 只在 `text !== ""` 时渲染 |
| ⑤ | 正文用 **Markdown** | `body.setMarkdown(text)` | `react-markdown` + `remark-gfm` |
| ⑥ | 提交后**立刻**画出用户消息 | Qt 直接 append | `optimisticUser` action |

### 七个操作（和 desktop 一一对应）

| 操作 | desktop | web |
| --- | --- | --- |
| 复制 | `QApplication.clipboard()` | `navigator.clipboard` |
| 标记 | 本地 QSettings `feedback/{sid}/marks` | `PUT /feedback {marked:true}`（落库，跨设备） |
| 点赞 / 点踩 | 本地 QSettings（互斥） | `PUT /feedback {rating}`（互斥，再点取消） |
| 分支 | `fork_session(sid)` | `POST /sessions/{sid}/fork` |
| 重试 | `runtime.retry_message(index)` | `POST /sessions/{sid}/retry/{entry_id}` |
| 分享 | 导出会话到文件 | 复制成 Markdown |
| — | — | 耗时 + 时间戳 |

**「标记」和「赞踩」是两个正交维度**（落库时也是两列）：只标记不清评价，
只评价不动标记。desktop 用两个 key 存，我们用一行两列。

### 为什么「重试」要做成 `regenerate` 而不是重发

「重发最后一条用户消息」会在历史里留下**两份相同的提问**。正确语义是
**把 leaf 指回那条提问、重新生成**（SDK 的 `Agent.regenerate`）——
旧回复仍在树里，只是离开了 leaf 路径。

### 耗时从哪来

| 时机 | 来源 |
| --- | --- |
| 流式期 | `run_end.duration_ms`（服务端 `monotonic()` 差，比前端算的准） |
| 刷新后 | `_serialize_messages` 按 `assistant.timestamp − user.timestamp` 算 |

只算**最后一个 assistant**（一个 turn 可能有多轮工具循环，用户感知的等待是整段）。

### 处理过程的数据从哪来

| 时机 | 来源 |
| --- | --- |
| 流式期 | `reasoning_delta` / `tool_start` / `tool_end` 帧 → `reducer` 累积成 `ProcessStep[]` |
| 刷新后 | `GET /sessions/{id}` 的 `messages[].process`（server 把 `tool_result` 合并进去） |

**`tool_result` 不作为独立消息返回**：否则前端会把它画成「一次空回复 + 一段裸报错」
（实测很难看）。`_serialize_messages` 负责合并，且**只取 leaf 路径**（`Session.collect()`），
不是 `snapshot.entries` —— 后者含所有 `retry` / `fork` 弃用的旧分支。
