---
tags: [storage, design, core]
所属模块: src/sec/storage/engine.py
---

# 异步数据库引擎设计

> 对应源码：`src/sec/storage/engine.py`

## 职责（先看这个）

**engine = 数据库的「大门」**：创建异步连接、管理连接池、建表、关连接。其他 storage 模块（models / session_store）都从它拿会话。

```python
db = Database(url="sqlite+aiosqlite:///sec.db")
await db.create_tables()      # 建表
async with db.session() as s: # 拿一个异步会话执行操作
    ...
await db.close()
```

## 核心抽象（重点代码 + 说明）

```python
class Database:
    def __init__(self, url: str): ...           # create_async_engine，默认 aiosqlite
    async def create_tables(self) -> None: ...  # 建表（Base.metadata.create_all）
    def session(self) -> AsyncSession: ...      # 异步会话（上下文管理器）
    async def close(self) -> None: ...          # 释放连接池
```

- **默认 aiosqlite**（零配置），URL 换成 `postgresql+asyncpg://` 即切 PostgreSQL
- **生命周期**：启动建表、关闭释放，由 [[runner]] 或使用方管理

## 关键决策

### ① `create_all` 只建表，**不加列**

`Base.metadata.create_all` 对**已存在**的表什么都不做。改了模型加一个字段，
旧库不会自动多一列 → 新代码 INSERT 时报 500（实测：`feedback.marked`）。

所以 `_add_missing_columns()` 里维护一张登记表：

```python
(("sessions", "name", "VARCHAR(200) DEFAULT ''"),
 ("feedback", "marked", "BOOLEAN DEFAULT FALSE NOT NULL"))
```

**加字段时别忘登记**。补列只做 `ALTER TABLE ... ADD COLUMN`（sqlite / postgres
都支持），不重建表 —— 已有数据不会丢。


### 决策：SQLAlchemy 异步 ORM，而非纯 SQL 或自建抽象

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 纯 aiosqlite | 手写 SQL | 简单 | 换后端要重写 | 低 |
| B. SQLAlchemy 异步 | ORM 映射 | 可换 PostgreSQL/MySQL | 引入 ORM 复杂度 | 高 |
| C. 自建抽象接口 | Protocol + 多种实现 | 可插拔 | P2 只有一种实现，抽象过早 | 中 |

**选择 B**。依赖里已有 SQLAlchemy，异步 ORM 天然支持换后端；自建抽象等真有多后端需求时再加。

## 参考分析（开源框架）

| 框架 | 持久化 | 借鉴点 |
| --- | --- | --- |
| **SQLAlchemy**（开源） | 异步 ORM | create_async_engine / AsyncSession |
| **LangChain** | BaseChatMessageHistory 抽象 | 存储接口抽象 |

本设计用 SQLAlchemy 异步引擎，暂不引入 LangChain 式的存储抽象（P2 只有一种后端）。

## 对应实现

> `src/sec/storage/engine.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 24 | `class Database` | 数据库大门：异步引擎 + 建表 + 会话 + 关闭。 |

## 相关

- [[settings]]（database_url 来源）
- [[models]]（ORM 映射）
- [[session_store]]（消费引擎）
- [[存储总览]]
- [[存储总览]]
