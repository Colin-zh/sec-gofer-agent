---
tags: [utils, design, id]
所属模块: src/sec/utils/id.py
---

# ID 生成设计（UUIDv7）

> 对应源码：`src/sec/utils/id.py`。

## 职责（先看这个）

**统一 ID 生成**：业务实体 ID 用 **UUIDv7（时间有序）**，trace ID 保留 **UUIDv4（随机）**。一处封装，避免各模块散落 `uuid.uuid4()`。

```python
from sec.utils.id import new_id, new_trace_id, new_span_id

session_id = new_id()        # 01a17617-4190-77a0-...（v7，含时间戳，32 hex）
trace_id = new_trace_id()    # 纯随机 v4（32 hex，W3C 兼容）
span_id = new_span_id()      # v4 截 16 hex（64 bit，OTel span_id）
```

## 核心抽象（重点代码 + 说明）

```python
# src/sec/utils/id.py
import uuid
from uuid_utils import uuid7

def new_id() -> str:
    """业务实体 ID：UUIDv7（时间有序），32 hex。用于 session / session entry / 向量记录。"""
    return uuid7().hex

def new_trace_id() -> str:
    """trace ID：UUIDv4（随机），32 hex，W3C trace_id 兼容。"""
    return uuid.uuid4().hex

def new_span_id() -> str:
    """span ID：UUIDv4 截 16 hex（64 bit 全随机），符合 OTel span_id 规范。"""
    return uuid.uuid4().hex[:16]
```

- `uuid7().hex` 返回 32 字符（128 bit），与 `uuid4().hex` 长度/格式完全一致，**替换零成本**。
- `uuid_utils.uuid7()` 额外提供 `.timestamp`（毫秒），可用于「从 ID 反推创建时间」（调试/分析用）。

## 关键决策（含方案对比）

### 决策 1：业务实体 ID 用 UUIDv7，而非 UUIDv4

| 方案 | 排序 | 数据库主键 | 可提取时间 | 分布式 |
| --- | --- | --- | --- | --- |
| UUIDv4（随机） | 无意义 | 随机插入 → B-tree 页分裂、索引碎片 | ❌ | ✅ |
| **UUIDv7（时间有序）** | **字典序 ≈ 时间序** | **顺序追加 → 插入快、索引小** | ✅（前 48 bit 时间戳） | ✅ |

**选 v7**：session 树节点、向量记录天然「按时间追加」，v7 让：

1. 落盘/查询按 ID 排序 ≈ 按时间排序（不用额外 `ORDER BY timestamp`）；
2. 数据库主键顺序插入（消息量大的核心收益）；
3. 调试时从 ID 直接看出创建时间。

### 决策 2：用 `uuid-utils`（Rust 实现），而非纯 Python / 自实现

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| `uuid7`（纯 Python） | 无编译依赖 | 慢（Python 层拼接） |
| **`uuid-utils`（Rust/PyO3）** | **快；API 兼容 uuid.UUID；自带 uuid7** | 需 wheel（macOS/Linux/Windows 均有预构建） |
| 自实现（`int(time.time()*1000) << 80 \| 0x7 << 76 \| random`） | 零依赖 | 需自己保证单调性/随机质量，易错 |

**选 `uuid-utils`**：性能好、API 与标准库一致（`.hex`/`.version`/`str()`）、维护活跃。

> Python 3.12 标准库尚无 `uuid.uuid7()`（3.14 才加入），先用 `uuid-utils`，未来可平滑切换。

### 决策 3：trace_id 保留 UUIDv4（不换 v7）

| ID | 类型 | 理由 |
| --- | --- | --- |
| `session.id` | v7 | 会按时间排序、落盘 |
| `SessionEntry.id` | v7 | 树节点按时间追加 |
| `vector_id`（记忆/知识/事件） | v7 | 向量表主键，顺序插入 |
| `repo_store` 临时文件后缀 | v7 | 文件按时间排序 |
| **`trace_id`** | **v4** | 不参与排序、不落盘做主键；**随机性对 trace 更安全**（不可预测，避免伪造/枚举） |
| **`span_id`** | **v4 截 16 hex** | 64 bit 全随机；**不用 v7 截断**——v7[:16] 只剩 12 bit 随机（同毫秒仅 4096 个），且 span 排序由 start_time 保证，不需要 ID 时间序 |

> W3C 允许 trace_id 为任意 128 bit；v4 与 v7 都是合法值，此处选 v4 是「安全优先」。span_id 同理，选**全随机 64 bit** 而非时间序截断。

## 参考分析（只引开源框架）

| 参考 | 借鉴点 |
| --- | --- |
| **RFC 9562（UUIDv7）** | 48 bit 时间戳 + 版本 + 随机，时间有序 |
| **PostgreSQL 18** | 原生 `uuidv7()` 函数，官方推荐做主键 |
| **pi coding agent** | session ID 用 UUIDv7（如 `01a17617-4190-77a0-a20f-04b972ae05b7`） |
| **uuid-utils** | Rust 实现、API 兼容标准库、自带 uuid7 |

## 对应实现

> `src/sec/utils/id.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 13 | `def new_id` | 业务实体 ID：UUIDv7（时间有序），32 hex。 |
| 21 | `def new_trace_id` | trace ID：UUIDv4（随机），32 hex，W3C trace_id 兼容。 |
| 29 | `def new_span_id` | span ID：UUIDv4 截 16 hex（64 bit 全随机），符合 OTel span_id 规范。 |

## 相关

- [[session]]（session.id / SessionEntry.id 用 v7）
- [[vector_store]]（vector_id 用 v7）
- [[repo_store]]（临时文件后缀用 v7）
- [[tracing]]（trace_id 用 v4，W3C 兼容）
- [[通用函数总览]]（本模块 MOC）
