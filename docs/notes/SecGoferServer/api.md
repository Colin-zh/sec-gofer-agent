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
| 身份 | `X-Sec-User` 头（缺省 `"local"`）；反代注入 |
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

| 方法 | 路径 | 说明 | SDK |
| --- | --- | --- | --- |
| `GET` | `/agents` | 列出 workspace 里的 agent | `harness.load_all(workspace/agents)` |
| `GET` | `/agents/{id}` | 单份定义（含 `definition` / `runtime`） | `load_all()` 的 `LoadedAgent` |
| `PUT` | `/agents/{id}` | 保存（写回目录） | `harness.save(loaded, directory=)` |
| `GET` | `/agents/{id}/diff?against=<rev>` | 两版差异 | `harness.diff(a, b)` |

**为什么 agent 存目录不存 DB**：harness 的设计目的就是「可进 git / 可 diff / 可分享」。
进 DB 就失去 diff 能力。

**代价**：多实例部署时目录要共享（NFS / 挂载），否则各实例看到的 agent 不同——文档必须写明。

## ③ tools（`api/tools.py`）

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
