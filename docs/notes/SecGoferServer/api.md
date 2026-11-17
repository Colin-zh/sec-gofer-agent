---
tags: [apps, server, design, api]
所属模块: —（规划中，代码未建）
status: planned
---

# REST 路由契约

> **⏸ 规划中。** 六个域，全部薄封装 SDK。流式与审批走 WS（见 [[SecGoferServer/ws]]）。

## 通用约定

| 约定 | 说明 |
| --- | --- |
| 身份 | `X-Sec-User` 头（缺省 `"local"`）；值走 `encodeURIComponent` + server `unquote`（非 ASCII user id 也能透传）；反代注入 |
| 错误 | `{"error": {"code": "...", "message": "..."}}`；SDK 的 `StorageError` → 404/409 |
| 分页 | `?limit=&offset=`；返回 `{"items": [...], "total": N}` |
| 时间 | Unix 秒（float），与 SDK 的 `SessionRow.created_at` 一致 |

## ① sessions（`api/sessions.py`）

| 方法 | 路径 | 说明 | SDK |
| --- | --- | --- | --- |
| `GET` | `/sessions` | 列表（**不含消息正文**） | `store.list_sessions(user_id=, status=, limit=, offset=)` |
| `POST` | `/sessions` | 新建 | `store.create_session(id, user_id=, name=)` |
| `GET` | `/sessions/{id}` | 完整树（消息 + 状态 + 待审批 + 累计用量） | `store.load(...)` + `load_totals(...)` |
| `PATCH` | `/sessions/{id}` | 重命名 | `store.rename(id, name, user_id=)` |
| `DELETE` | `/sessions/{id}` | 删除 | `store.delete(id, expected_version)` |
| `POST` | `/sessions/{id}/fork` | 从某条消息分叉 | `store.fork(id, from_entry_id=, name=, user_id=)` |
| `POST` | `/sessions/{id}/messages` | 发消息 → 202 `{run_id}` | `RunManager.start(...)` |
| `POST` | `/sessions/{id}/cancel` | 取消 | `RunManager.cancel(run_id)` |

**`GET /sessions/{id}` 的响应**（前端首屏就要这些）：

```json
{
  "id": "...", "name": "...", "status": "idle",
  "active_leaf_id": "...",
  "entries": [{"id": "...", "parent_id": null, "role": "user", "content": [...], "timestamp": 0.0}],
  "pending_approval": [{"tool_use_id": "...", "name": "bash", "arguments": {}, "suggestion": null}],
  "totals": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
}
```

**`DELETE` 需要 `expected_version`**（SDK 的乐观锁）——前端从 `GET` 拿到的 `version` 带上。

## ② agents（`api/agents.py`）

> **✅ 已实现**（`api/agents.py` + `agent_registry.py`）。
> 供给模型（builtin + 每用户）见 [[SecGoferServer/agents]]。


| 方法 | 路径 | 说明 | SDK |
| --- | --- | --- | --- |
| `GET` | `/agents` | 当前用户的**合并视图**（builtin + `workspace/{user_id}/`，同名 user 覆盖 builtin）；每项带 `scope ∈ {builtin, user}` | `harness.load_all()` ×2 |
| `GET` | `/agents/{id}` | 单份定义（含 `definition` / `runtime`） | `load_all()` 的 `LoadedAgent` |
| `PUT` | `/agents/{id}` | 保存（写回目录）。**builtin 只读 → 403** | `harness.save(loaded, directory=)` |
| `GET` | `/agents/{id}/diff?against=<dir>` | 两份目录的差异 | `harness.diff(a, b)` |

**目录快照自动失效**：`AgentRegistry` 缓存每用户目录，但每次取用前比一次
「目录签名」（agent 目录名 + `harness.yaml` 的 mtime）。在宿主上直接增删/编辑目录
（git、编辑器）**不用重启也不用 PUT** 就能生效 —— 否则前端一直看到旧列表（实测）。

**为什么 agent 存目录不存 DB**：harness 的设计目的就是「可进 git / 可 diff / 可分享」。
进 DB 就失去 diff 能力。

**代价**：多实例部署时目录要共享（NFS / 挂载），否则各实例看到的 agent 不同——文档必须写明。

## ③ tools（`api/tools.py`）

> **✅ 已实现**（`api/tools.py` + `mcp_manager.py`）


| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/tools` | 内置 + MCP 工具清单（`ToolSpec` + `ToolAnnotations`） |
| `GET` | `/tools/{name}` | 单个 spec + 注解 |
| `POST` | `/mcp/servers` | 连接一个 MCP server（stdio / sse / http） |
| `GET` | `/mcp/servers` | 已连接列表（`revision` / `generation` / `connected`） |
| `DELETE` | `/mcp/servers/{name}` | 断开 |

**注意**：`McpClient` 是 `async with` 生命周期，server 要长期持有连接 →
`app.state.mcp: dict[str, McpClient]`，在 lifespan 里统一 `aclose()`。

## ④ memory / knowledge（`api/memory.py` / `api/knowledge.py`）

> **✅ 已实现**（`api/memory.py` / `api/knowledge.py`）


| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/memories?scope=&kind=` | 查记忆（语义 / 情节） |
| `POST` | `/memories` | 手动写一条 |
| `DELETE` | `/memories/{id}` | 删除（`Memory.clear` + `KeywordIndex.delete_by_scope` 防幽灵） |
| `GET` | `/knowledge/corpora` | 语料库列表 |
| `POST` | `/knowledge/ingest` | 录入文档（分块 + 向量 + 关键词双索引） |
| `GET` | `/knowledge/search?q=` | 检索（BM25 + 向量 + RRF） |

**前置条件**：`Cognition.build(embedder=, db=, provider=, backend=)` 要在 lifespan 里构造一次
（embedder 是共享的）。

## ⑤ traces（`api/traces.py`）

> **✅ 已实现**（`api/traces.py` + `trace_store.py`）


| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/traces?session_id=` | trace 列表 |
| `GET` | `/traces/{id}` | span 树（`parent_id` 关系） |
| `DELETE` | `/traces/{id}` | 删除 |

**数据来源**：server 自建的 `trace_store`（见 [[SecGoferServer/trace_store]]），**不是** SDK 的
`TraceRecorder`（那个只在内存）。

## ⑥ tasks（`api/tasks.py`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/tasks` | 定时任务列表 |
| `POST` | `/tasks` | 新建（`name` / `cron` / `prompt` / `agent_id`） |
| `PATCH` | `/tasks/{id}` | 启停 / 改 cron |
| `DELETE` | `/tasks/{id}` | 删除 |

## 关键决策

### 决策 1：`POST /messages` 返回 202，不同步等

```http
POST /sessions/{id}/messages
{"text": "分析这份财报"}

202 Accepted
{"run_id": "...", "ws": "/ws?session_id=..."}
```

**理由**：agent run 是分钟级。同步返回会让反代超时（nginx 默认 60s）。

### 决策 2：不提供「重新生成」

desktop 有 `retry_message(assistant_index)`。web 上等价于：
`POST /sessions/{id}/fork`（从该条之前分叉）+ `POST /messages`。

**不新增专用端点**：语义相同，多一个端点就多一份实现。

### 决策 3：审批端点放 sessions 域，不单独开

```http
POST /sessions/{id}/approvals/{tool_use_id}/approve
{"arguments": {...}}      # 可选：采纳模型建议

POST /sessions/{id}/approvals/{tool_use_id}/deny
```

**批准后 server 自动续跑**（见 [[SecGoferServer/runs]] 决策 ③），前端不需要再发 `/messages`。

## 相关

- [[SecGoferServer/服务总览]]（SDK 依赖边界）
- [[SecGoferServer/runs]]（`/messages` 的实现）
- [[SecGoferServer/ws]]（流式与审批帧）
- [[session/session]]（会话树语义）
- [[storage/session_store]]（`list_sessions` / `rename` / `fork`）


## 本轮新增 / 变更

| 端点 | 变化 |
| --- | --- |
| `POST /sessions/{sid}/retry/{entry_id}` | **新增**。重新生成某条回复，不重复追加提问。返回 202 + `run_id` |
| `PUT /sessions/{sid}/messages/{eid}/feedback` | **变更**。body 变成 `{rating?, marked?}` 两个正交字段，至少传一个 |
| `GET /sessions/{sid}` | **变更**。`messages` 只含 `user` / `assistant`（`tool_result` 合并进 `process`）；新增 `process[]` 与 `duration_ms` |
| `GET /feedback/stats` | **变更**。多一个 `marked` 计数 |
| `GET /sessions` | **变更**。`SessionSummaryOut` 多一个 `preview`（首条用户消息前 40 字） |
| WS `run_end` | **变更**。多 `duration_ms`；**帧序固定为 `run_end` → `approval_required`** |
| WS `message_end` | **变更**。多 `timestamp` |

### `PUT /feedback` 的三个可独立字段

`rating` / `marked` / `reason` 各自独立，**靠 `model_fields_set` 判断「显式传了没」**：

```python
provided = body.model_fields_set
if "rating" in provided:
    row.rating = body.rating or ""      # 传 null = 取消评价
if "marked" in provided:
    row.marked = bool(body.marked)
```

**只看值分不出来**：`rating=None` 既可能是「没传」也可能是「传了 null 要清除」。
前端「取消点赞」发的就是 `{"rating": null}` —— 用 `if body.rating is not None`
会把它当「没传」跳过，前端点了取消却没变化（实测 422 + 状态不变）。

### `POST /messages` 的 `mode`

`{"text": "...", "mode": "replace" | "steer" | "followup"}`，默认 `replace`。

- `replace`：有 active run 就**取消并等待**，然后以 `fresh=True` 起新 run

  **`fresh=True` 不能省**：`runs.start()` 会传 `resume_turn=False` 给 SDK。
  否则 session 处于 `CANCELLED`（刚被取消）+ 有 pending turn 时，
  `runner` 的自动判据会把它当成「断点续跑」—— **新消息丢失**，
  旧任务被接着跑完（实测：用户点「停止后发送」，看到的是旧任务的答案）
- `steer` / `followup`：投进当前 run 的 `Mailbox`，**不启动新 run**；没有 active run 时
  退化成 `replace`

WS 的 `send` 帧同理，投递成功会回 `{"type": "queued", "mode": ...}`。

**为什么 `replace` 不报 409**：desktop 的语义就是「停止当前后发送」，
让用户自己先点停止再重发是多余的两步。

### 响应模型必须是有类型的

`GET /sessions` 之前返回 `dict[str, Any]` —— 后果是 OpenAPI 里**不会出现**
`SessionSummaryOut`，前端只能手抄一份同名 interface（然后漂移）。
现在返回 `SessionsOut(items=[...])`。

同理 `ProcessStepOut` / `MessageOut` 的字段**不写 default**：Pydantic 会把有
default 的字段标成 required（openapi 语义），生成的 TS 就会是必填——
这样前端构造流式步骤时补全 `detail: ""` / `is_error: false`，比用 `Omit` 放宽更好。

### 为什么 `run_end` 必须在 `approval_required` **之前**

两个帧原来分别由 `_sender()`（队列）和 `asyncio.create_task(_emit_pending)`（直接 send）
发出 —— 谁先到取决于事件循环调度，测试里表现为「固定顺序失败、随机顺序通过」。

而且 `ws.send_json` **不能并发调用**（Starlette 会卡死）。

修法：待审批检查放一个**哨兵帧**进同一个队列，由 `_sender()` 串行处理。
`_pending_frame()` 只查询、返回帧，不自己发送。

### 审批续跑前必须 `wait_idle()`

`AGENT_END` 帧发出时 `_drive()` 的 `finally` 还没执行，`_slots[session_id]` 仍在
—— 直接 `start()` 会撞 `RunConflictError`（偶发，取决于调度）。

## 会话级配置（`PATCH /sessions/{id}`）

对话时生效的三个开关，**不是** agent 声明的一部分：

| 字段 | 默认 | 语义 |
| --- | --- | --- |
| `agent_id` | `""` | 用哪个 agent（空 = 服务端 default） |
| `memory_enabled` | `true` | 长期记忆开关 |
| `knowledge_corpora` | `[]` | 用户**追加**的语料库 |

### 为什么知识只能加不能减

agent 在 `KnowledgeBinding` 里配的是**它的能力边界**（一个「代码审查员」不该被
用户砍掉生产规范库）。所以运行时取**并集**：

```python
corpora = agent_corpora | session_corpora or None
```

### 关记忆不动知识 / 技能

`Cognition` 支持 `memory=None` 的组合（四象限：只有知识库是合法状态）。
`_cognition_for(memory_enabled)` 只摘掉 `memory`，`knowledge` 和 `procedural`
原样保留 —— 不需要新造「记忆策略」概念。

### 这些配置怎么进 run

`RunManager._drive` 每轮开头读一次 snapshot：

```python
snapshot = await store.load(session_id)
cognition = self._cognition_for(snapshot.memory_enabled)
corpora   = agents.corpora_for(snapshot.agent_id) | snapshot.knowledge_corpora
```

**之前的 bug**：`_drive` 既没传 `cognition` 也没传 `corpora` ——
记忆和知识**从来没进过对话**（`/api/memories` 能查不等于 agent 会用）。

## 实现后的补充说明

### `GET /api/tools` 不给「可执行」的入口

只列 spec + annotations，**不暴露 `POST /tools/{name}/call`**：工具执行必须走
agent run（有审批、有事件、有 trace）。单独开一个「直接调工具」的端点等于绕过
全部护栏。

### `SearchHitOut` 没有 `corpus`

字段来自 SDK 的 `EvidenceRef`（统一证据引用）——它**不复制全文**，只存引用 +
摘要。要 corpus 得回表查，试跑界面用不上。

### `api/agents` 的 `PUT` 只改三样

`name` / `description` / `instructions`（+ runtime 的 max_steps / max_handoffs）。
**绑定关系（工具 / 技能 / handoff）不从 REST 改**：那是目录结构的表达，改了要
重新解析 yaml，属于「编辑文件」而不是「改字段」。
