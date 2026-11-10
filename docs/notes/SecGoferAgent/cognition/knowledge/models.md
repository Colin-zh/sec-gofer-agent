---
tags: [cognition, knowledge, design, models]
所属模块: src/sec/cognition/knowledge/models.py
status: implemented
---

# 知识库数据模型（models）

> 对应源码：`src/sec/cognition/knowledge/models.py`（57 行）

## 三个纯数据类

```python
@dataclass(frozen=True, slots=True)
class Document:
    """ingest 的输入文档。"""
    document_id: str
    text: str
    version: str = "v1"
    corpus: str = "default"          # 语料库（多值检索用 corpora）
    scope: str = "default"           # 归属（public / user_id）
    authority: str = "project_policy"  # 权威等级

@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    """知识块（检索单位）。"""
    text: str
    document_id: str
    document_version: str = "v1"
    corpus: str = "default"
    scope: str = "default"
    locator: str = ""                # 块在文档内的位置（chunk-0）
    authority: str = "project_policy"
    content_hash: str = ""           # 幂等去重
    valid_until: float | None = None # 过期时间（version() 归档后设值）

@dataclass(frozen=True, slots=True)
class KnowledgeHit:
    """检索命中的知识块。"""
    id: str
    chunk: KnowledgeChunk
    score: float

    def to_ref(self) -> EvidenceRef: ...   # 转统一证据引用
```

## 字段设计

### `Document.scope` 与 `corpus` 的区别

| 字段 | 回答 | 例子 |
| --- | --- | --- |
| `scope` | **谁能看** | `public`（所有人）/ `alice`（只有她） |
| `corpus` | **属于哪个语料库** | `handbook` / `legal` / `finance` |

**两者正交**：

```python
Document(document_id="d1", scope="alice",  corpus="contract")   # alice 的合同
Document(document_id="d2", scope="public", corpus="handbook")   # 公司手册
```

检索时：

```python
# alice 查自己的合同 + 公司手册
memory.retrieve(q, scopes=("alice",), corpora=("contract", "handbook"))
# → WHERE scope IN ('public','alice') AND corpus IN ('contract','handbook')
```

`Knowledge._with_public` 自动把 `public` 并入 `scopes`（制度对所有人可见是产品前提）。

### `authority` —— 权威等级

| 值 | 含义 | 例子 |
| --- | --- | --- |
| `project_policy`（默认） | 公司/项目制度 | 编码规范 |
| `user_document` | 用户上传的资料 | 个人合同 |

**当前用途**：只记录，不参与排序。**预留**给「制度优先于个人资料」的重排。

### `locator` —— 块在文档内的位置

`"chunk-0"` / `"chunk-1"`……

**用途**：证据引用要能指回原文（「见 handbook.md 第 3 段」）。当前只记 chunk 序号，
不含行号/页码——文档切分是纯文本切块（`split_text`），没有原始结构。

### `content_hash` —— 幂等去重的键

```python
content_hash = hashlib.sha256(text.encode()).hexdigest()
```

**作用**：同一个 chunk 重复 ingest 时跳过（`content_hash_exists` 查库）。

**为什么按 chunk 而非按文档**：文档可能只改了一段；按 chunk 去重能只插入新增部分。

### `valid_until` —— 软删除

```python
await kb.version("handbook", "v2", scopes=("public",))
# → 旧 chunk 的 valid_until = now()，检索时过滤掉
```

**为什么不用 `DELETE`**：

| 方案 | 问题 |
| --- | --- |
| 物理删除 | 无法审计「v1 说了什么」 |
| **软删除（`valid_until`）** | ✅ 保留历史；检索自动过滤（`WHERE valid_until IS NULL OR > now`） |

## `KnowledgeHit.to_ref()`

```python
def to_ref(self) -> EvidenceRef:
    return EvidenceRef(
        source_kind="knowledge",
        source_id=self.id,
        content=self.chunk.text,
        score=self.score,
        source_version=self.chunk.document_version,
        locator=self.chunk.locator,
    )
```

**为什么需要**：`Memory.retrieve` 返回 `EvidenceBundle`，里面统一用 `EvidenceRef`
（不管是 semantic / episodic / knowledge）。这个方法是 adaptor。

**关键**：`source_version` + `locator` 让证据可追溯——模型引用时能说「据 v1 第 3 段」。

## 与 `store` 的关系

```
Document（输入）→ Knowledge.ingest() 切分成多个 chunk
                       ↓
              KnowledgeRow（ORM，storage/models）
                       ↓
              VectorStore.add(..., document_id=, corpus=, scope=, content_hash=, ...)
                       ↓
              检索时读回 → VectorHit → KnowledgeHit
```

**`KnowledgeChunk` 与 `KnowledgeRow` 的区别**：

| | `KnowledgeChunk` | `KnowledgeRow` |
| --- | --- | --- |
| 层 | 领域模型（cognition） | ORM（storage） |
| 用途 | 业务逻辑 | 持久化 |
| 转换 | `Knowledge._to_chunk(hit)` 从 `VectorHit` 构造 | —— |

## 未实现（明确记录）

| 能力 | 状态 |
| --- | --- |
| `Corpus`（语料库作为一等实体） | ❌ 当前只是字符串标签 |
| `DocumentVersion`（版本链 + 差异） | ❌ 当前只有 `version: str` 字段 |
| `ReleaseManifest`（内容 + 索引原子发布） | ❌ 当前是逐 chunk 写 |
| ACL（文档级权限） | ❌ 当前只靠 `scope` 过滤 |

**为什么不预留**：这些都是「有新需求才做」的能力，预先建类型会变成空壳
（见 [[Sec-Gofer-Agent架构]] §2.7 的不迁移判据）。

## 对应实现

> `src/sec/cognition/knowledge/models.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 14 | `class Document` | ingest 的输入文档。 |
| 26 | `class KnowledgeChunk` | 知识块（检索单位）。 |
| 41 | `class KnowledgeHit` | 检索命中的知识块。 |

## 相关

- [[cognition/knowledge/ingestion]]（`content_hash` 怎么用）
- [[cognition/knowledge/publication]]（`valid_until` 怎么设）
- [[cognition/knowledge/api]]（`Knowledge` 门面）
- [[runtime/context]]（`EvidenceRef` 的定义）
