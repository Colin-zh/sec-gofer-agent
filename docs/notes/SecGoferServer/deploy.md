---
tags: [apps, server, deploy, docker]
所属模块: docker-compose.yml
status: implemented
---

# Docker 部署

> 三个文件：`apps/server/Dockerfile` · `apps/web/Dockerfile` · `docker-compose.yml`

## 一条命令

```bash
cp .env.example .env             # 填 OPENAI_API_KEY（只有这一项必填）
docker compose up --build -d
open http://localhost:8080
```

**只有一份 `.env.example`**——本地开发和容器部署共用。差异只在
`SEC_DATABASE_URL`：宿主的填 `127.0.0.1`，容器内由 compose 拼成 `db:5432`。

## 拓扑

```text
浏览器 :8080
   │
   ▼
┌─ web（nginx）─────────────────────────┐
│  /            → 静态文件（SPA fallback）│
│  /api/*       → server:8000           │
│  /ws          → server:8000（WS 升级） │
└───────────────────┬───────────────────┘
                    ▼
┌─ server（uvicorn --workers 1）────────┐
│  FastAPI + RunManager                  │
│  /data ← 卷（harness 目录 + 技能）      │
└───────────────────┬───────────────────┘
                    ▼
┌─ db（pgvector/pgvector:pg16）─────────┐
│  sessions / messages / feedback /     │
│  approval_rules / semantic_memories   │
└───────────────────────────────────────┘
```

## 为什么是这些选择

### ① server 用 `--workers 1`

run 的状态机在**进程内存**（`RunManager._slots`），多 worker 会让「同一会话的第二个
请求落到别的进程」→ 互斥失效、`cancel` 找不到 run。

这与 SDK 的边界一致（`runtime/state.py` 已决策不做多 worker 抢占）。

**水平扩展路径**：多实例 + 按 `session_id` 分片（session 级粘性）。留给平台。

### ② 构建上下文是**仓库根**（server）

`sec` 是 editable 依赖，server 要拷 `src/`：

```bash
docker build -f apps/server/Dockerfile .    # ← 最后那个点是仓库根
```

`.dockerignore` 排除了 `docs/`（仅放行 `docs/notes/`）、`tests/`、`.venv/`，上下文很小。

### ③ `pgvector/pgvector:pg16` 而不是官方 postgres

SDK 的语义记忆用 `vector` 类型，官方镜像没有扩展。

### ④ web 用两阶段构建

`node:22-alpine` 构建 → `nginx:alpine` 托管。最终镜像只有静态文件 + nginx（~50MB），
没有 node_modules。

### ⑤ nginx 承担三件事

| 路径 | 行为 | 为什么 |
| --- | --- | --- |
| `/` | `try_files $uri /index.html` | SPA 路由：`/chat/xxx` 刷新不能 404 |
| `/api/` | 反代 + `proxy_read_timeout 3600s` | agent run 是分钟级，默认 60s 会断 |
| `/ws` | 反代 + `Upgrade`/`Connection` 头 | 不加这两个头 WS 握手失败 |

**同源部署** → 不需要 CORS（`SEC_CORS_ORIGINS=""`）。只有 `npm run dev` 时才用 CORS。

## 身份从哪来

```nginx
proxy_set_header X-Sec-User $http_x_sec_user;
```

nginx 把浏览器传的 `X-Sec-User` 原样转给 server。**这等于信任客户端**——
只适合内网/单用户。

**生产要么**：
- 在前面加一层认证（OAuth2 Proxy / Authelia），由它注入 `X-Sec-User`
- 或改成读 `Authorization: Bearer <jwt>`，server 验签后取 `sub`

SDK 的 `user_id` 是唯一身份入口，接入点在 `deps.py::current_user`。

## 环境变量

| 变量 | 必需 | 说明 |
| --- | --- | --- |
| `OPENAI_API_KEY` | ✅ | compose 里用 `${...:?}` 强制要求 |
| `OPENAI_BASE_URL` | — | DeepSeek / Ollama / vLLM 的兼容端点 |
| `OPENAI_MODEL` | — | 默认 `gpt-4o-mini` |
| `SEC_WEB_PORT` | — | 对外端口，默认 8080 |
| `SEC_WORKSPACE` | 容器内固定 | `/data`（卷） |
| `SEC_DATABASE_URL` | 容器内固定 | compose 拼成 `db:5432`；容器里不能复用宿主的 `127.0.0.1` |
| `SEC_DOCKER_DATABASE_URL` | — | 连**外部** PostgreSQL 时覆盖（`host.docker.internal` 之类） |

### 为什么 `.env` 里有两个数据库变量

只有一个概念——「连哪个库」；两个名字是**防止本地和容器互相踩**：

```
你本机                      容器内部
127.0.0.1:5432   ┌──────┐   127.0.0.1 = 容器自己  ✗
   你的 PG  ◄────┤ 宿主  │
                 └──────┘
   compose 网络：
   server 容器 ──► db:5432  （服务名，不是 IP）
```

| 变量 | 谁读 | 该填什么 |
| --- | --- | --- |
| `SEC_DATABASE_URL` | 本地跑 SDK / `make serve` | `127.0.0.1` 或 sqlite 文件 |
| `SEC_DOCKER_DATABASE_URL` | **只有** `docker compose` | 一般**不填**（compose 默认拼 `db:5432`）；只连外部库时才填 |

**如果 compose 读 `SEC_DATABASE_URL` 会怎样**：你 `cp .env.example .env` 填了
`127.0.0.1`，容器起来后连的是它自己 → 连接被拒，server 起不来。

所以 compose 刻意用 `settings.database_url` **以外**的变量名，默认值写死 `db:5432`。

## 常见问题

### 启动即退出：`type "vector" does not exist`

**两个原因叠加**：

1. `pgvector/pgvector` 镜像**带扩展文件但要手动启用**——`CREATE EXTENSION vector`
2. `initdb` 脚本只在**首次创建数据卷**时执行；卷已存在就不会重跑

所以两处都做了：

| 位置 | 做什么 |
| --- | --- |
| `deploy/init-db.sql`（挂到 `docker-entrypoint-initdb.d`） | 首次初始化建扩展 |
| `main.py` 的 lifespan | 兜底 `CREATE EXTENSION IF NOT EXISTS vector`（SQLite 上抛错被吞） |

### 启动即退出：`relation "approval_rules" does not exist`

server 自己的表（`feedback` / `approval_rules`）不在 SDK 的惰性建表路径里，
而 `ApprovalRuleStore.load()` 是**只读**、不会触发建表。

已在 `main.py` 的 lifespan 里显式 `create_tables()`。如果自己改过 schema 流程，
记得保留这一步（或用迁移工具预建）。

### WS 连不上（握手 400/502）

nginx 少了：

```nginx
proxy_http_version 1.1;
proxy_set_header Upgrade $http_upgrade;
proxy_set_header Connection "upgrade";
```

### 页面正常但图标全破（返回 `text/html` 的 `favicon.png`）

**症状**：标签页 / 页面里所有图标都显示「无法正常显示的格式」，控制台报
`Resource interpreted as Image but transferred as text/html`。

**两个原因叠加，缺一不可**：

| 层 | 问题 |
| --- | --- |
| Dockerfile | **漏了 `COPY public ./public`** —— `vite build` 会把 `public/` 搬进 `dist/`，但 `public/` 根本没进构建阶段 → 镜像里 `dist/` 只有 `index.html` + `assets/` |
| nginx | `location / { try_files $uri $uri/ /index.html; }` 把**缺失的静态资源回落成 HTML** → 浏览器拿 HTML 当图片 |

**为什么难查**：`curl /favicon-96.png` 返回 **200**（不是 404），只是 `Content-Type: text/html`。
「200 但内容不对」比 404 隐蔽得多。

**修法**（两处都必要）：

```dockerfile
COPY public ./public        # ← 必须，否则 favicon 根本不进镜像
RUN npm run build
```

```nginx
# 静态资源缺失就 404，不要回落 index.html
location ~* \.(png|jpe?g|webp|svg|ico|webmanifest|txt)$ {
    try_files $uri =404;
    expires 7d;
}
```

第二条是**防复发**：没有它，下次漏拷任何静态资源都会重演「200 + HTML」这种假象。

### `manifest.webmanifest` 的 MIME 不对（Chrome 拒绝装 PWA）

nginx 自带的 `mime.types` **没有 `.webmanifest` 扩展** → 落到 `application/octet-stream`。

```nginx
location ~* \.webmanifest$ {
    try_files $uri =404;
    default_type application/manifest+json;
}
```

**不能**在 server 块里写 `types { application/manifest+json webmanifest; }` —— 那会**覆盖**全局
类型表（不是追加），导致所有 js/css 变成 `octet-stream`。

### 长任务在 60 秒断

`proxy_read_timeout` 默认 60s。已设 3600s（`/api/` 和 `/ws` 都设了）。

### 容器里 agent 找不到工具/技能

`SEC_WORKSPACE=/data` 是卷挂载点。宿主的 harness 目录要挂进去：

```yaml
volumes:
  - ./my-agents:/data/agents:ro
```

### `docker compose up` 后 8080 被占

```bash
SEC_WEB_PORT=9080 docker compose up -d
```

## 镜像体积

| 镜像 | 大小 | 说明 |
| --- | --- | --- |
| `sec-server` | ~265 MB | python:3.12-slim + 依赖 + SDK |
| `sec-web` | ~50 MB | nginx:alpine + 静态文件 |

server 想更小可以换 `python:3.12-alpine`，但要处理 `asyncpg` / `jieba` 的编译。

## 未实现

| 能力 | 说明 |
| --- | --- |
| K8s manifest | 单机 compose 够用 |
| 多实例 + 队列 | 见「为什么 `--workers 1`」 |
| 迁移工具（Alembic） | 现在靠 `create_tables()` + `ADD COLUMN` 补列 |
| secrets 管理 | compose 里明文，生产用 Docker secrets / Vault |
| 镜像签名 / SBOM | 发布流程的事 |

## 相关

- [[SecGoferServer/服务总览]]（server 职责与缺口）
- [[SecGoferServer/runs]]（为什么单 worker）
- [[SecGoferServer/api]]（nginx 反代的路径）
- [[SecGoferServer/ws]]（WS 升级头）

## 看数据库里的内容

`db` 服务把 5432 映射到宿主机 **5433**（`SEC_DB_PORT` 可改；默认避开本机 5432）。

### DBeaver / TablePlus

| 字段 | 值 |
| --- | --- |
| 类型 | PostgreSQL |
| Host | `127.0.0.1` |
| Port | `5433` |
| Database | `sec` |
| Username | `sec` |
| Password | `sec` |
| JDBC URL | `jdbc:postgresql://127.0.0.1:5433/sec` |

（首次连接 DBeaver 会提示下载驱动，接受即可。）

### 不装客户端

```bash
make db        # 进 psql，Ctrl+D 退出
make tables    # 只看表名 + 行数
```

### 表

| 表 | 谁写的 | 内容 |
| --- | --- | --- |
| `sessions` | SDK `SessionStore` | 会话元信息（name / status / version / active_leaf / 累计用量） |
| `messages` | SDK `SessionStore` | **消息树**（`parent_id` 连成树，`content` 是整条消息的 JSON） |
| `semantic_memories` / `episodic_memories` | SDK `MemoryStore` | 长期记忆（前者带 `vector` 列，需要 pgvector） |
| `knowledge` | SDK `KnowledgeStore` | 知识库分块 + 向量 |
| `feedback` | **server 自建** | 点赞 / 点踩 / 标记（`rating` 和 `marked` 是两个正交字段） |
| `approval_rules` | **server 自建** | 「批准并记住」的规则 |

**`messages` 看起来"多"是正常的**：`n_live_tup` 数的是树上的**全部节点**（包含
`retry` / `fork` 后不在 leaf 路径上的旧回复、每次工具调用的 `tool_result`）。
`GET /api/sessions/{id}` 返回的 `messages` 只是 **leaf 路径**上的，条数会更少。

### 常用查询

```sql
-- 最近会话（`updated_at` 每次写入都会刷新）
SELECT left(id, 8) AS id, name, status,
       to_timestamp(created_at)::timestamp(0) AS created,
       to_timestamp(updated_at)::timestamp(0) AS updated
FROM sessions ORDER BY updated_at DESC LIMIT 10;

-- 某个会话的消息树（按时间）
SELECT left(id, 8) AS id, role,
       to_timestamp(timestamp)::timestamp(0) AS at,
       left(content, 80) AS preview
FROM messages WHERE session_id = '<完整 id>'
ORDER BY timestamp;

-- 谁被标记 / 点赞过
SELECT left(entry_id, 8) AS entry, rating, marked, to_timestamp(updated_at)::timestamp(0)
FROM feedback ORDER BY updated_at DESC;
```

### 历史数据：`created_at` 是 0 怎么办

早期版本 `create_session` 没写时间戳（已修）。存量数据可以按 UUIDv7 反推：

```sql
UPDATE sessions s
SET created_at = COALESCE(
      (SELECT MIN(m.timestamp) FROM messages m WHERE m.session_id = s.id),
      (('x' || substr(replace(s.id, '-', ''), 1, 12))::bit(48)::bigint) / 1000.0
    )
WHERE s.created_at = 0;
```

UUIDv7 的前 48 位就是毫秒时间戳 —— 这也是为什么「拿 id 前 8 位当会话名」看起来
全是 `01a1c...`（同一个时间段的会话前缀相同）。
