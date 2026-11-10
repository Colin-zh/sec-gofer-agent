---
tags: [cognition, knowledge, design, publication]
所属模块: src/sec/cognition/knowledge/publication.py
status: implemented
---

# 知识发布与归档（publication）

> 对应源码：`src/sec/cognition/knowledge/publication.py`（26 行）
>
> **一个函数**：`archive_document()`。发布是**破坏性操作**，和「录入」（幂等追加）
> 语义不同，所以单独一个模块。

## 唯一的函数

```python
async def archive_document(
    store, document_id: str, *, scopes: tuple[str, ...]
) -> int:
    """把该文档现存 chunk 标记过期；返回归档条数。"""
    if not scopes:
        raise ValueError("knowledge scopes must not be empty")
    if not document_id.strip():
        raise ValueError("document_id must be nonempty")
    hits = await store.search(
        document_id, top_k=10_000, document_id=document_id, scopes=scopes
    )
    now = time.time()
    for hit in hits:
        await store.update(hit.id, expires_at=now)
    return len(hits)
```

## 三个设计点（都是踩过坑的）

### ① `scopes` 必填 —— 否则会归档他人的数据

**真实 bug**（已修）：

```python
# 修复前
hits = await self._store.search(document_id, top_k=100)   # 无 scope 过滤！
# alice 归档自己的 "contract" → 连带归档了 bob 的同名文档
```

**修复**：`scopes` 必填 + 用 `document_id=` 走 SQL WHERE。

### ② `document_id=` 精确过滤，不用向量检索

```python
# ❌ 修复前：拿 document_id 当 query 做向量检索
hits = await self._store.search(document_id, top_k=100)
for h in hits:
    if h.metadata.get("document_id") == document_id:   # 手工过滤
        ...

# ✅ 修复后：SQL WHERE document_id = ?
hits = await self._store.search(
    document_id, top_k=10_000, document_id=document_id, scopes=scopes
)
```

| 方案 | 问题 |
| --- | --- |
| 向量检索 + 手工过滤 | 长文档的 chunk > 100 时**漏归档**；语义无关（`document_id` 不是查询意图） |
| **SQL WHERE** | ✅ 精确、全量 |

`top_k=10_000` 只是为了让 `search` 的 LIMIT 不截断（实际按 WHERE 过滤后数量可控）。

### ③ 软删除（`expires_at`），不物理删除

```python
await store.update(hit.id, expires_at=now)
```

| 方案 | 问题 |
| --- | --- |
| `DELETE` | 无法审计「v1 说了什么」 |
| **`expires_at = now`** | ✅ 检索自动过滤（`WHERE expires_at IS NULL OR > now`）；历史可查 |

## 语义澄清：`new_version` 参数没用

```python
注意：version() 是 Knowledge 的方法，定义在 api.py（不在本模块）
# 本模块只有 archive_document()
class Knowledge:
    async def version(self, document_id: str, new_version: str, *, scopes) -> None:
        await archive_document(self._store, document_id, scopes=scopes)
        del new_version     # 仅为调用方语义清晰保留
```

**`version("handbook", "v2")` 的实际行为**：让 handbook 的**当前所有 chunk 下线**。

**不含**：v2 的内容。要发布 v2 必须**另外 ingest**：

```python
await kb.ingest(Document(document_id="handbook", text="v2 内容", version="v2"))
await kb.version("handbook", "v2", scopes=("public",))   # 归档旧的
```

**顺序很重要**：

| 顺序 | 结果 |
| --- | --- |
| 先 ingest v2 再 version | ❌ 把 v2 也归档了 |
| **先 version 再 ingest v2** | ✅ 旧的归档，新的插入 |

**这是一个易错点**，所以 `new_version` 参数保留（让调用方表达意图），但文档要写清楚。

## 未实现（明确记录）

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| `PublishRequest` / `PublishReceipt` | ❌ | 目标设计里的原子发布（内容 + 索引一起切） |
| `revoke()`（撤销发布） | ❌ | 当前只有归档，无「撤销」语义 |
| 版本链（v1 → v2 → v3 关系） | ❌ | 当前 `version` 只是字符串标签 |
| 发布时校验索引完整性 | ❌ | 当前逐 chunk 写，无「全部成功才可见」 |

**`ReleaseManifest`（原子发布）什么时候需要**：当「半成品不可检索」成为硬要求时
（如法规文档不能出现「只索引了一半」的状态）。当前逐 chunk 写入，`ingest` 失败
会留下部分 chunk——但因为是幂等追加，重试即可补齐。

## 参考分析

| 项目 | 版本管理 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **sleuth** | ETag / LastModified + 原子 catalog swap | 原子切换 | 它管技能，我们管知识 |
| **sec-main** | `ResourceManager.reload()` 原子换 snapshot | 快照换 | 同上 |
| **pi** | 无版本概念（技能直接改文件） | —— | 更简单 |

**共识**：原子发布（`ReleaseManifest`）是「有法规/审计要求时」才需要的复杂度。
当前用「软删除 + 幂等追加」已能满足「不丢历史 + 可重试」。

## 对应实现

> `src/sec/cognition/knowledge/publication.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 12 | `async def archive_document` | 把该文档现存 chunk 标记过期；返回归档条数。 |

## 相关

- [[cognition/knowledge/api]]（`Knowledge.version` 调本模块）
- [[cognition/knowledge/models]]（`valid_until` 字段）
- [[cognition/knowledge/ingestion]]（录入的幂等语义）
- [[storage/vector_store]]（`update(expires_at=)`）
