---
tags: [cognition, knowledge, design, ingestion]
所属模块: src/sec/cognition/knowledge/ingestion.py
status: implemented
---

# 知识录入（ingestion）

> 对应源码：`src/sec/cognition/knowledge/ingestion.py`（21 行）
>
> **只有 2 个函数**：这是刻意的——录入的编排在 [[cognition/knowledge/api]] 的
> `Knowledge.ingest()`，本模块只放「幂等判定」这个可复用的原子能力。

## 两个函数

```python
def content_hashes(texts: list[str]) -> list[str]:
    """逐块的 content_hash（sha256 十六进制）。"""

async def content_hash_exists(db, content_hash: str) -> bool:
    """查 content_hash 列，判断是否已导入。"""
```

## 为什么幂等按 chunk，不按文档

```python
# 文档改了一段
doc_v2 = Document(document_id="handbook", text="...第 1 段不变...第 2 段改了...", version="v2")

# 按 chunk 去重 → 只插入改动的 chunk
# 按文档去重 → 整篇重插，原有 chunk 全变孤儿
```

| 方案 | 问题 |
| --- | --- |
| A. 按 `document_id` 去重（存在就跳过） | 文档改了也不更新 |
| B. 按 `document_id` 全删再插 | 破坏历史；检索有窗口期查不到 |
| **C. 按 `content_hash` 去重** | ✅ 只插新增 chunk；已有 chunk 保留 |

**副作用**：`version()` 归档旧 chunk 后，重新 ingest 相同内容会被去重跳过
（hash 相同）。这是正确的——内容没变就不该重复插入。

## 为什么不用内存 set 做去重

```python
# ❌ 内存去重
seen: set[str] = set()
if hash in seen: continue

# ✅ 持久化去重
if await content_hash_exists(db, hash): continue
```

| 方案 | 问题 |
| --- | --- |
| A. 内存 `set` | 进程重启就丢 → 重复 ingest 会插入重复 chunk |
| **B. 查库** | ✅ 跨进程/跨重启都幂等 |

代价：每个 chunk 一次 SELECT。对于批量 ingest 是可接受的（相比 embedding 成本可忽略）。

## 与其他模块的分工

```
Knowledge.ingest(document, chunk_size=800)        ← api.py（编排）
    ├── split_text(document.text, chunk_size)     ← utils/text
    ├── content_hashes(chunks)                    ← 本模块
    ├── content_hash_exists(db, hash)             ← 本模块
    ├── VectorStore.add(...)                      ← 向量
    ├── KeywordIndex.add(...)                     ← BM25
    └── 同一事务提交                               ← 向量 + BM25 原子
```

**注意**：本模块**不负责**切分、嵌入、写库——那些在 `api.py` 和 `storage`。
只负责「这个 chunk 是否已存在」的判断。

## 未实现（明确记录）

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| `IngestionRequest` / `PreparedRelease` | ❌ | 目标设计里的「先准备全部 chunk 再原子发布」 |
| 批量 prepare 后再 commit | ❌ | 当前是「逐 chunk 一个事务」 |
| 文档级 diff（版本差异） | ❌ | 当前只能靠 `content_hash` 判断是否新增 |

**为什么当前够用**：单文档 ingest 通常是「导入一次」，逐 chunk 事务失败时
已插入的 chunk 无害（幂等会跳过）。

**什么时候需要 `PreparedRelease`**：当「一篇文档要么全进、要么全不进」成为硬要求时
（如合规文档）。当前没有这个需求。

## 对应实现

> `src/sec/cognition/knowledge/ingestion.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 12 | `def content_hashes` | 逐块的 content_hash（用于幂等去重）。 |
| 17 | `async def content_hash_exists` | 查询 content_hash 列，判断是否已导入（持久化幂等，不依赖内存）。 |

## 相关

- [[cognition/knowledge/api]]（`Knowledge.ingest` 编排）
- [[cognition/knowledge/models]]（`content_hash` 字段语义）
- [[cognition/knowledge/publication]]（归档旧版本）
- [[storage/vector_store]]（写入）
