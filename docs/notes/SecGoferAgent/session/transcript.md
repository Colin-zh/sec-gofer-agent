# transcript（转写视图）

> 所属模块：`src/sec/session/transcript.py`

## 职责

把**会话树**压成前端能直接渲染的「转写」：一串 `TranscriptMessage`，每条只有
`role` / `text` / `process`（思考 + 工具调用）/ `duration_ms`。

SDK 提供的不是 UI，而是**投影**。树里有大量只有模型关心的东西——`tool_use` 和
`tool_result` 分成两条 entry、`reasoning` 藏在 content 块里、`retry` 之后旧回复
仍挂在别的分支上——任何前端都要做同一套压缩。

## 核心抽象

| 概念 | 说明 |
| --- | --- |
| `ProcessStep` | 一步过程：`kind="reasoning"`（思考片段）或 `kind="tool"`（一次工具调用，含结果） |
| `TranscriptMessage` | 一条可渲染消息，`role` 只可能是 `user` / `assistant` |
| `transcript(session)` | 沿 **leaf 路径**压出消息串 |
| `preview_of(session)` | 首条用户消息摘要（会话列表用） |
| `display_name(name, preview)` | `name` → 预览 → 「新对话」 |
| `preview_args(arguments)` | 工具参数压成一行（`path: /tmp/x, content: a`） |

## 关键决策

### ① `tool_result` 合并进上一条 assistant

模型看到的顺序是 `assistant(tool_use) → tool_result → assistant(text)`；前端要的是
「一条回复 + 它用了什么工具」。

配对**按 `tool_use_id`，不按位置**——并行调用时 tool_result 的顺序不保证（见
`runtime/dispatch.py` 的并行批次）。

不合并的后果（实测）：web 把 `tool_result` 条目画成「一次空回复 + 一段裸错误信息 +
七个操作按钮」。

### ② 中间轮合并进最终回复

模型为了调工具会输出**多条** assistant：`(tool_use) → (tool_use) → (text)`。

**没有文本**的那些只贡献过程步骤，不单独成条：

```
合并前（3 条）                     合并后（1 条）
[user]                            [user]
[assistant text="" process=2]     [assistant text="…" process=4]
[assistant text="…" process=1]
```

不合并的后果（实测）：前端渲染出「处理过程」夹在回复之间，看起来像上一轮的残留 ——
用户以为是「处理过程跑到用户输入上方」。

**规则**：一个 turn = 最多两条可渲染消息（user + assistant）。
新 turn 开始时还有缓冲的步骤，补成一条只有 `process` 的 assistant（不丢信息）。

`tool_result` 的配对表要跟着变形：工具落在缓冲里时记 `("buffer", idx)`，
合并进消息后重写成 `("message", msg_idx, step_idx)`。

⚠️ **`flush_buffered()` 也要重写**：新 turn 开始时把缓冲补成一条只有 `process`
的 assistant，同样要把 `("buffer", i)` 改成 `("message", 新消息下标, i)`。
漏了这一步的话，下一个 `tool_result` 还按 `("buffer", i)` 去索引**已经清空**的
`buffered` → `IndexError: list index out of range` → `GET /session` 直接 500。
触发条件是「工具执行中间插了 steer / follow-up」（用户消息一插入就触发 flush）。

### ③ 只走 leaf 路径

`Session.collect()` 而不是 `snapshot.entries`。后者含所有分支，
`retry` / `fork` 之后的废弃旧回复会一起被画出来。

`stop_at_first_kept=False` 是有意的：compaction 之前的条目仍在树上，前端要能看到
（压缩不该让历史凭空消失）。

### ④ 耗时 = 该 turn 最后一条 assistant 的时间 − 用户消息时间

一个 turn 可能有多轮工具循环。用户感知的等待是**整段**，不是最后一次模型调用。

毫秒取整后为 0 就不填（`耗时 0 毫秒` 比不显示更困惑）。

### ⑤ 为什么不放 server

放 server 意味着 desktop（`sec-main`）、web、将来的 CLI 各写一遍。已经踩过：
web 自己算会话名回落、自己和工具参数摘要，两处规则和 server 漂移过一次。

### ⑥ `display_name` / `clip_preview` 放在 `utils`

不在本模块——`storage` 要用它们（`SessionSummary.display_name`），而 `storage`
**不能** import `sec.session.*`（`session/__init__` 会 eager import
`session.session`，它反过来依赖 `storage.session_store` → 成环）。

纯字符串规则放最底层是这个分层的必然结果，不是随手找地方塞。

## 参考分析

- **LangChain 的 `messages_to_dict`**：只做序列化，不做投影，前端拿到的是原始
  content 块数组。
- **Vercel AI SDK 的 `UIMessage`**：把「工具调用状态」（`pending` / `running` /
  `done` / `error`）作为一等字段——比这里的 `is_error: bool` 更细，但代价是前端
  必须理解状态机。
- **本次选择**：只压结构、不引入状态机。`is_error` 够表达「成没成」，
  中间的流式状态归 `ws/reducer.ts`（它本来就是前端的事）。

## 未实现

- 流式期不做投影：那时只有事件帧，没有树（见 `runtime/dispatch.py`）
- `SummaryMessage`（compaction 摘要）没有特殊渲染，目前按普通 `user` 文本出现
- 不支持「只返回某个子树」：`fork` 出来的分支要自己 `Session.from_snapshot`
