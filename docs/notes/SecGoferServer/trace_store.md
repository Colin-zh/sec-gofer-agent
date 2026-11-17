---
tags: [apps, server, design, observability]
所属模块: —（规划中，代码未建）
status: planned
---

# trace 持久化（server 自建）

> **⏸ 规划中。** SDK 只给**内存** `TraceRecorder`，持久化是 server 的活。

## 职责

订阅 SDK 的 `span_start` / `span_end` 事件，落库，供 `/traces` 页面查询。

## 为什么不用 OTel exporter

| 方案 | 问题 |
| --- | --- |
| OTLP → collector → Jaeger/Tempo | 本地工具要跑一整套 collector |
| OTel SQLite exporter | 生态里没有稳定的；且 schema 不是我们要的「树 + 时间轴」 |
| **自己订阅事件 + 落 SQLite** | 一次 `INSERT`，前端直接查 |

SDK 的 `attach()` 已经能挂 OTel（[[observability/otel]]）——那是给「有 collector」的场景。
本地部署用自己落库。

## 表结构

```sql
CREATE TABLE traces (
    id          TEXT PRIMARY KEY,       -- trace_id（一次 run 一个）
    session_id  TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    started_at  REAL NOT NULL,
    ended_at    REAL,
    stop_reason TEXT
);
CREATE INDEX ix_traces_session ON traces(session_id, started_at DESC);

CREATE TABLE trace_spans (
    id          TEXT PRIMARY KEY,       -- span_id
    trace_id    TEXT NOT NULL REFERENCES traces(id) ON DELETE CASCADE,
    parent_id   TEXT,                   -- 三级 parent 关系
    kind        TEXT NOT NULL,          -- agent / turn / model / tool / custom
    name        TEXT NOT NULL,
    started_at  REAL NOT NULL,
    ended_at    REAL,
    attrs_json  TEXT NOT NULL DEFAULT '{}',
    error       TEXT
);
CREATE INDEX ix_spans_trace ON trace_spans(trace_id, started_at);
```

**两级不是一张表**：`trace_spans` 会被大量插入（每次模型调用 + 每次工具），
`traces` 只每个 run 一行。分开查更快（列表页只扫 `traces`）。

## 事件映射

| SDK 事件 | 落库动作 |
| --- | --- |
| `Event.SPAN_START` | `INSERT INTO trace_spans(... ended_at=NULL)` |
| `Event.SPAN_END` | `UPDATE trace_spans SET ended_at=?, attrs_json=?, error=?` |
| `Event.AGENT_START` | `INSERT INTO traces(...)` |
| `Event.AGENT_END` | `UPDATE traces SET ended_at=?, stop_reason=?` |

**关键**：`span_start` 和 `span_end` 是**分开**两个事件（不是一次回调带完整 span），
所以要用 `span_id` 做 upsert。

## 关键实现点

### ① 批量写，不要一条一 flush

```python
class TraceStore:
    def __init__(self, db: Database, *, flush_interval: float = 0.5) -> None:
        self._queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()
        self._flush_task = asyncio.create_task(self._flush_loop())

    async def _flush_loop(self) -> None:
        while True:
            batch = [await self._queue.get()]
            await asyncio.sleep(self.flush_interval)      # 攒 0.5 秒
            while not self._queue.empty():
                batch.append(self._queue.get_nowait())
            await self._write_batch(batch)
```

**理由**：一次 run 可能几十个 span，每条一 `commit` 会让 SQLite 抖动。

### ② 敏感字段脱敏

SDK 的 `TraceRecorder` 已有脱敏（`utils/redact`），但 **`span.attrs` 是原始 dict**。
落库前再过一遍 `redact_value()`，避免 API key / 用户手机号进 trace 表。

### ③ 失败不阻塞 run

```python
def _sink(event: SpanEndEvent) -> None:
    try:
        self._queue.put_nowait((event.type, event.attrs))
    except asyncio.QueueFull:
        logger.warning("trace queue full; dropping span %s", event.span_id)
```

**trace 落库失败不能影响 agent 运行**——这是观测的铁律（和 SDK 里
`compact_failed` 不中断 run 同理）。

### ④ 子 run 的 span 用各自 `trace_start` 当基准（不能全用主 run 的 `started_at`）

`TraceRecorder.freeze_all()` 里每个 `Span.start_ms` 是相对**它自己那根 run** 的
`trace_start`（子 run 的 `agent_start` 时间）。落库时若全拿主 run 的
`started_at` 当基准：

```
子 run 的 `run` span  → off=0（错，应=父 `agent:*` 的 off）
它的父 `agent:*`      → off≈8s
→ 子 run 的时间线整体被平移到主 run 起点，时间关系错位
```

**修复**：`run_starts()` 暴露 `session_id → trace_start`，`_flatten_entities`
给每个 span 打 `run_key`，`_write` 按 `run_key` 取 `starts[run_key]` 当基准。
回归测试：`apps/server/tests/test_trace_store.py`。

### ⑤ 聚合指标反规范化到 `traces`（列表页免扫 spans）

`traces` 表加 `duration_ms / input_tokens / output_tokens / cache_read_tokens /
cost_usd / errors / warns / status` 列。`flush()` 写库时顺带从 span 树聚合好，
`list_traces` 直接单表读，不再「拉全量 spans + Python 解析 JSON」。
`status` 也能直接下推 SQL（`?status=error`）。

升级兼容：`engine._add_missing_columns` 登记新列（`ADD COLUMN`）；
`ensure_tables()` 里跑一次幂等的 `_backfill_aggregates()`，给老数据补算聚合，
顺带把 0 时长的老 trace 用 spans 的最晚结束时间重算 `duration_ms` / `ended_at`。

### ⑥ `trace_spans` 主键就是 `span_id`，所以**同一批 span 不能写两次**

`_write` 先按 `trace_id` 删旧 span，然后 `INSERT`（主键 = `span.span_id`）。
如果一个 span 已经被**另一个 trace_id** 写过，再插一次就撞主键：

```
asyncpg.exceptions.UniqueViolationError: duplicate key value violates unique constraint "trace_spans_pkey"
```

而 `_write` 是**一个事务**——撞主键会让整条新 trace 一起回滚，表现为
「后面的 run 全都没有 trace」（实测：一个会话只看得见第一条）。

**币在哪里**：`TraceRecorder` 挂在**会话级常驻 bus** 上（`runs.bus_for` 按 session 缓存），
而 `as_tool` 子 run 是**独立 `session_id`** 的 state，**不随主 run 的 `agent_start` 重置**。
于是第 2 轮的 `freeze_all()` 把第 1 轮已落库的子 run 也一并交了出来。

**修复**：`flush()` 写完就调 `recorder.forget(roots.keys())` 丢弃这些 run 的状态。
回归测试：`apps/server/tests/test_trace_store.py::test_second_run_with_subagent_does_not_collide`。

## 与 SDK `TraceRecorder` 的关系

| | SDK `TraceRecorder` | server `TraceStore` |
| --- | --- | --- |
| 作用域 | 一次 run（内存） | 跨 run（DB） |
| 输出 | `render_tree()` 文本 | SQL → 前端树形组件 |
| 生命周期 | run 结束即丢 | 保留到手动删 |

两者**并存**：`TraceRecorder` 给 CLI 调试用，`TraceStore` 给 web 用。

## 未实现（本期不做）

| 能力 | 理由 |
| --- | --- |
| trace 搜索（按 attrs 过滤） | P3 先做列表 + 详情；搜索等有真实需求 |
| 跨 run 的因果链（handoff / subagent 串联） | 需要 `trace_id` 传递协议，SDK 侧要先支持 |
| trace 采样（只存 N%） | 本地工具不需要；量大时再说 |

## 相关

- [[observability/tracing]]（SDK 的 span 模型）
- [[observability/otel]]（想接 collector 时用这个）
- [[SecGoferServer/api]]（`/traces` 路由）
- [[SecGoferWeb/前端总览]]（trace 页面的消费方）
