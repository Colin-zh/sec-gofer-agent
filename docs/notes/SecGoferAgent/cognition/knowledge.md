---
tags: [memory, design, rag]
所属模块: src/sec/cognition/knowledge.py
---

# 知识库设计（Knowledge）

> 对应源码：`src/sec/cognition/knowledge.py`（P3-3 实现）

## 职责（先看这个）

**Knowledge = 静态知识库（Semantic 的世界知识部分）**：存「资料里写了什么」（文档/手册），预灌入、只读、版本化。

> 与 [[semantic]]（个人记忆）同为 Semantic：**检索统一、录入分路径**（见 [[记忆总览]] 决策 2）。检索复用 [[vector_store]]，录入走独立 ingestion 管道。
>
> **检索方式：显式调用**（不自动注入）。知识库体量通常很大，由知识库系统管理文档；后续通过「@某知识库」触发显式查询（后置）。与 [[api]] 的 Memory（动态记忆）不同——记忆每 turn 自动检索注入，知识按需显式查询。

```python
kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)
n = await kb.ingest(
    Document(document_id="handbook", text="发布前需验收。", version="v1"),
    chunk_size=20,
)                                   # 切分 + content_hash 幂等
hits = await kb.retrieve("发布前要检查什么？", top_k=3)   # 检索
await kb.version("handbook", "v2", scopes=("public",))   # 旧版本归档
```

## 核心抽象（P3-3 实现）

```python
@dataclass(frozen=True)
class Document:          # ingest 的输入文档
    document_id: str
    text: str
    version: str = "v1"
    corpus: str = "default"
    scope: str = "default"
    authority: str = "project_policy"

@dataclass(frozen=True)
class KnowledgeChunk:    # 知识块（检索单位；chunk_id = 存储主键，见 KnowledgeHit.id）
    text: str
    document_id: str
    document_version: str = "v1"
    corpus: str = "default"
    scope: str = "default"
    locator: str = ""
    authority: str = "project_policy"
    content_hash: str = ""
    valid_until: float | None = None

class Knowledge:
    PUBLIC_SCOPE = "public"   # 公司制度等公共文档的归属

    def __init__(self, vector_store: VectorStore, db: Database, keyword_index: KeywordIndex | None = None): ...
    async def ingest(self, document: Document, *, chunk_size=800) -> int: ...  # 切分 + 嵌入 + 索引（content_hash 列精确去重 + keyword 同步）
    async def vector_search(self, query, top_k, filters) -> list[SearchHit]: ...  # 读（Source 协议，corpus 过滤进 SQL WHERE）
    async def version(
        self, document_id: str, new_version: str, *, scopes: tuple[str, ...]
    ) -> None: ...
    # 把该文档现存 chunk 标记过期（document_id + scopes 精确过滤，不发布新版本）
    # new_version 只表达调用方语义；新版本内容要重新 ingest(Document(version="v2"))
    # scopes 必填：归档是破坏性管理操作，漏传会连带归档他人的同名文档
```

> **读写分离**：`retrieve` 已删除——读检索走 `vector_search`（Source 协议，corpus 过滤进召回，不再「先全库 top_k 再后置过滤」）；知识作为第三路 source 可显式接入 [[api]]（retrieval）的 Retriever。

## 关键决策

### 公共文档自动并入检索（F1）

`Knowledge` 覆盖三个 `*_search`：把 `public` 并入 `filters.scopes`（已含则原样返回）。

```python
scopes=("alice",)          → WHERE scope IN ('public', 'alice')
scopes=("public", "alice") → 不重复添加（幂等）
scopes=None                → 保持不过滤（内部/单租户）
```

**为什么不是选项**：制度对所有人可见是产品前提。若让调用方每次记得加 `public`，
必然有人漏掉 → 用户查不到公司制度，却以为是「知识库坏了」。

私有文档（用户上传的合同等）则相反：必须显式出现在 `scopes` 里才可见。


### 决策 1：检索统一（复用 VectorStore），录入分路径（ingestion）

| 维度 | 个人记忆 [[semantic]] | 世界知识 Knowledge |
| --- | --- | --- |
| 录入方式 | 动态提取（LLM consolidation） | 静态导入（切分 chunk + 嵌入） |
| 写入门控 | gate 新颖性评估 | 无（批量导入） |
| 冲突/更新 | supersedes（偏好变化） | 版本管理（文档 v1→v2） |
| 幂等 | 向量相似度去重 | content_hash 去重 |
| 权限 | owner/scope | ACL（后置） |

**检索复用 [[vector_store]]**（向量化 + 余弦检索）；录入走独立 ingestion 管道（切分 + 嵌入 + 索引 + 版本）。

### 决策 2：版本管理（而非 supersedes）

目标文档更新是「版本替换」，不是「冲突」：

```
文档 v1（旧版本）→ version(doc_42, "v2", scopes=(...)) → 旧 chunk 过期（下线）；v2 内容需另行 ingest 发布
```

- 当前检索只查「当前版本」；旧版本按保留策略可审计/回溯
- 版本不可变（v1 内容不再改），用 `document_version` 区分

**当前差距**：version 用 document_id 做向量 query，仅扫描 top-100 的命中后标过期，new_version 没有被使用；没有完整文档元数据查询、active_version 指针或原子发布。上图是目标，不能据当前接口认为 v2 已发布。

### 决策 3：content_hash 幂等（而非向量相似度）

| 方案 | 匹配 | 适用 |
| --- | --- | --- |
| 向量相似度（记忆） | 语义重复 | 动态记忆（同义改写也去重） |
| content_hash（知识） | 逐字重复 | 静态知识（同一文档不重复导入） |

目标去重针对同 scope/corpus/document/version 的相同来源块，不进行语义去重。已改为查询 `content_hash` 列精确去重（持久化，不依赖实例内集合），跨不同文档/版本的同文本仍会被跳过（哈希相等即视为重复）；并发与失败重试下的完整幂等仍后置。

### 决策：段落 + 句子级切分（已实现）

切分用「段落 + 句子 + 聚合」三层，不只用固定长度和换行符：

- **段落切分**：按 `\n\n` 边界（有意义单位）
- **句子切分**：段落内按句尾符号（。．. ！! ？? ；; …）切句子，保留语义完整
- **聚合**：句子聚合到 chunk_size（不碎片化，也不切断句子）
- **兑底**：超长单句（无句号的代码/日志）按字符硬切

对齐「分段向量化原则」（见 [[记忆总览]]）：按有意义单位切分，句尾符号是比固定字符更自然的语义边界。

### 决策 4：权威性 + 定位（区别于记忆）

| 字段 | 含义 | 用途 |
| --- | --- | --- |
| authority | 权威性（project_policy / external_doc） | 检索排序（权威优先） |
| locator | 定位（section/page/offset） | 引用溯源（回答可定位到原文） |

返回证据保留 `source_kind="knowledge"`，**不将知识伪装成个人记忆**（反之亦然）。

### 决策 5：持久幂等与原子版本发布（待确认）

**背景**：进程内 hash 无法保证重启/失败重试；向量 top-100 不能作为完整文档目录，新版本不完整时也不能先归档旧版。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 进程内 hash + 向量查旧块 | 接口少 | 跨来源误去重，版本覆盖不完整 |
| 来源唯一约束 + SQL 精确目录 + 原子发布 | 幂等可恢复，失败保留旧版本 | 需确认版本元数据和事务接口 |
| 独立文档任务/版本服务 | 支持异步大批量管理 | 增加服务和任务状态 |

**倾向（待确认）**：在本模块与既有存储扩展，不新增 MemoryStore/任务系统。去重限定 scope/corpus/document/version/locator，用数据库约束；新版本 chunks 准备完整后，在一个 Database 事务发布并归档旧版，失败旧版仍可用。版本管理用 SQL 精确查询，不拿向量 top-100 当目录。

scope/corpus/version 先过滤再召回，返回真实 offset/行/页定位。具体版本表/API、active_version 的存放及旧版保留策略必须确认。验证重复导入、部分失败、跨文档同文本、完整版本发布与查询过滤。

## 证据引用与检索融合（部分实现）

| 问题类型 | 证据优先级 |
| --- | --- |
| 规范/事实问题 | knowledge 优先，memory 补充个性化 |
| 偏好/历史问题 | memory 优先，knowledge 不适用 |

[[evidence]] 已定义统一 EvidenceRef；KnowledgeHit.to_ref() 使用 source_kind="knowledge"，携带块 ID、文本、分数、document_version 和 locator。引用转换已实现，但 [[api]] / [[loop]] 尚未统一查询和注入 Knowledge，下表优先级融合仍是后续设计，不是当前排序行为。

[[procedural]] 的文件规则/技能不进入本知识检索路径，也不因为知识资料包含步骤就自动成为已采纳的行为指令。

## 相关

- [[vector_store]]（底层，检索复用）
- [[semantic]]（同为 Semantic，检索统一/录入分路径）
- [[记忆总览]]（Semantic 定位 + 决策 2）
- [[检索总览]]（混合检索：keyword/reranker 后置）
