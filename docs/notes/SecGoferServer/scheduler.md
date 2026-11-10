---
tags: [apps, server, design, scheduler]
所属模块: —（规划中，代码未建）
status: planned
---

# 定时任务（server 自建）

> **⏸ 规划中。** SDK 没有调度能力，desktop 也是自建的（`CronScheduler`）。

## 职责

按 cron 定期把一段 prompt 交给某个 agent 跑，结果存进新会话。

## 表结构

```sql
CREATE TABLE scheduled_tasks (
    id         TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    name       TEXT NOT NULL,
    cron       TEXT NOT NULL,        -- 5 段 cron（分 时 日 月 周）
    prompt     TEXT NOT NULL,
    agent_id   TEXT NOT NULL,        -- harness 里的 agent
    enabled    INTEGER NOT NULL DEFAULT 1,
    last_run_at   REAL,
    last_status   TEXT,
    next_run_at   REAL
);
```

## 执行模型

```python
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

scheduler = AsyncIOScheduler(timezone="Asia/Shanghai")

async def _fire(task_id: str) -> None:
    """触发一次：新建 session + 起一个 run（复用 RunManager）。"""
    task = await task_repo.get(task_id)
    if not task.enabled:
        return
    session_id = new_id()
    await store.create_session(session_id, user_id=task.user_id, name=f"[定时] {task.name}")
    await runs.start(
        session_id=session_id,
        task=task.prompt,
        definition=await load_agent_definition(task.agent_id),
        settings=settings,
        user_id=task.user_id,
    )
```

**关键设计**：定时任务**不走 WS**，直接调 `RunManager.start()`。
结果看会话列表（名字带 `[定时]` 前缀）。

## 关键实现点

### ① 进程启动时注册所有启用的任务

```python
async def _bootstrap(app: FastAPI) -> None:
    for task in await task_repo.list_enabled():
        app.state.scheduler.add_job(
            _fire, CronTrigger.from_crontab(task.cron), args=[task.id],
            id=task.id, replace_existing=True,
        )
```

**不持久化 APScheduler 的 jobstore**：任务定义在我们自己的表里（`scheduled_tasks`），
启动时全部重建。这样「改 cron」只需要 `UPDATE` + `replace_existing=True`。

### ② 一个任务同时只跑一个

```python
if runs.active(f"[task:{task.id}]"):
    logger.warning("task %s still running; skip", task.id)
    return
```

用 `RunManager` 的 session 锁不够（每次新建 session）。所以要一个额外的
「任务级锁」——可以用 `RunManager` 的 `_active` 加 key 前缀。

### ③ 失败不重试

cron 任务失败就等下一个周期。**不做重试**：

| 方案 | 问题 |
| --- | --- |
| 失败重试 N 次 | 如果是「LLM 服务挂了」，重试只是把账单乘以 N |
| **等下一个周期** | 简单；失败信息写 `last_status`，人去看 |

## 与 SDK 的关系

定时任务**完全在 SDK 之外**：

| 能力 | 谁提供 |
| --- | --- |
| cron 解析 / 触发 | APScheduler |
| 跑 agent | SDK `run_definition()`（经 `RunManager`） |
| 存任务定义 | server 自己的表 |

SDK 不需要知道「这是个定时任务」——对它来说就是一次普通的 run。

## 未实现（本期不做）

| 能力 | 理由 |
| --- | --- |
| 手动「立即执行一次」 | 用 `POST /sessions` + `POST /messages` 等价，不新增端点 |
| 任务依赖（A 完成再跑 B） | 那是 workflow，SDK 明确不做 |
| 分布式调度（多实例只跑一次） | 需要分布式锁，属平台 |

## 相关

- [[SecGoferServer/runs]]（执行入口）
- [[SecGoferServer/api]]（`/tasks` 路由）
- [[agent/agent]]（任务绑定的 agent）
