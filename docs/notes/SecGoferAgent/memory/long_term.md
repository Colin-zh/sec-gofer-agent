---
tags: [memory, design, rag]
所属模块: src/sec/memory/long_term.py
---

# 长期记忆设计（三层，RAG）

> 对应源码：`src/sec/memory/long_term.py`（P3 实现）
> 借鉴 sec-main 的三层记忆 + gate 门控 + 整合器，用 SQLite + 暴力余弦实现（后置可插拔向量库）。

## 职责（先看这个）

**long_term = 跨会话的知识沉淀**，分三层：语义（事实）、情景（事件）、程序性（画像）。检索时用 **gate 门控**（LLM 判断要不要检索）+ **并行检索三层**，喂给模型。

> **记忆 vs 知识库（共用底层）**：
> - **记忆（动态）**：agent 运行时学到的知识（随对话更新，consolidator 写入）
> - **知识库（静态）**：预先准备好的知识（FAQ/产品文档，只读检索）
> - 两者**共用底层向量检索组件（VectorStore）**，只是写入方式不同（记忆动态写，知识库预灌入）。

```python
memory = LongTermMemory(embedder, db)
await memory.consolidate(messages)                 # 从对话提取事实写入语义层
result = await memory.retrieve("客户偏好？")        # 并行检索三层（gate 门控后）
# → MemoryRetrievalResult(status="ok", memories=[...], episodes=[...])
```

## 边界：long_term 三层 vs session vs context

| | [[session]] 树 | [[context]] 压缩 | **long_term** |
| --- | --- | --- | --- |
| 范围 | 当前会话 | 当前会话 | **跨会话** |
| 生命周期 | 随会话 | 随会话 | 长期（全局） |

## 三层定义

| 层 | 存什么 | 关键字段 | 写入时机 |
| --- | --- | --- | --- |
| **semantic（语义）** | 稳定事实（「客户偏好简短回复」） | subject + dedup_key + source + scope | consolidator 从用户陈述提取 |
| **episodic（情景）** | 消息索引（「上次对话聊了什么」） | session_id + entry_id + kind | 消息产生时索引 |
| **procedural（程序性）** | 用户画像（USER.md） | 文件 | 手动 / 后置 |

**关键区分**：episodic 的**原始消息仍由 [[session]] 树保存**，episodic 只是「检索索引」（不复制消息，只建向量索引）。

## 核心抽象（重点代码 + 说明）

### 1. 领域数据

```python
@dataclass(frozen=True)
class MemoryEntry:            # 语义记忆（事实）
    id: str
    content: str              # 事实内容
    subject: str | None       # 主语（「客户 A」）
    scope: str = "default"    # 作用域（多租户隔离）
    source: MemorySource      # 出处（session_id + entry_id，可追溯）
    dedup_key: str            # 幂等去重键（subject+content 的 hash）

@dataclass(frozen=True)
class EpisodicRecord:         # 情景记忆（消息索引）
    id: str
    session_id: str           # 来源会话
    entry_id: str             # 来源树节点
    text: str                 # 可检索文本
    kind: Literal["message", "tool_call", "tool_result"]
```

### 2. 组件

```python
class MemoryGate:
    """门控：LLM 判断「要不要检索」+ 提炼 query（不是每次都检索，省 token）。"""
    async def decide(self, user_text: str) -> MemoryGateDecision:
        # 返回 (retrieve: bool, query: str)

class MemoryRetriever:
    """并行检索三层，截断 + 聚合（status: ok / empty / failed）。"""
    async def retrieve(self, query: str, top_k=5) -> MemoryRetrievalResult

class MemoryConsolidator:
    """从「用户明确陈述」提取稳定事实，写入语义层。"""
    async def consolidate(self, messages) -> MemoryConsolidationResult

class LongTermMemory:
    """门面：统一入口（gate → retrieve → 注入）。"""
    def __init__(self, embedder, db): ...
```

### 3. 底层 VectorStore（记忆与知识库共用）

```python
class VectorStore:
    """底层向量检索：向量化 + 余弦相似度 + top_k。记忆和知识库都基于它。"""
    def __init__(self, embedder: Embedder, db: Database, table: str): ...
    async def add(self, content: str, metadata: dict | None = None) -> str: ...
    async def search(self, query: str, top_k: int = 5) -> list[VectorHit]: ...
    async def delete(self, id: str) -> None: ...
```

上层基于 VectorStore：

```
VectorStore（共用底层：向量化 + 余弦检索）
  ├─ SemanticStore    （记忆-语义，动态写：dedup/scope/source）
  ├─ EpisodicStore    （记忆-情景，动态写：session_id/kind）
  └─ KnowledgeBase    （知识库，静态只读：预灌入 FAQ/文档）
```

### 4. 存储协议

```python
class SemanticStoreProtocol(Protocol):
    async def add(self, entry: MemoryEntry) -> str: ...        # 幂等（dedup_key 冲突返回既有 id）
    async def search(self, query, *, top_k, scope=None) -> tuple[MemoryEntry, ...]: ...
    async def delete(self, memory_id: str) -> bool: ...

class EpisodicStoreProtocol(Protocol):
    async def add(self, record: EpisodicRecord) -> str: ...
    async def search(self, query, *, top_k, session_id=None) -> tuple[EpisodicRecord, ...]: ...
```

## 关键决策

### 决策 1：三层分离（语义/情景/程序性），而非单一大杂烩

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 单一向量库 | 所有知识一个 store | 简单 | 事实/事件/画像混在一起，检索不精准 |
| B. 三层分离（sec-main） | 语义/情景/程序性各一个 store | 检索精准、职责清晰 | 多两个 store |

**选择 B**。事实（「客户偏好 X」）、事件（「上次聊了 Y」）、画像（「用户是 Z」）性质不同，分离后各检索各的。

### 决策 2：gate 门控（LLM 判断要不要检索），而非每次都检索

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 每次都检索 | 每次模型调用前检索 | 不漏 | 省 token 的检索反而耗 token/成本 |
| B. gate 门控（sec-main） | LLM 判断「要不要检索」+ 提炼 query | 省检索成本、query 更精准 | 多一次 LLM 调用 |

**选择 B**。gate 本身是小模型调用（或同模型小 prompt），判断「这个输入需不需要记忆」，不需要则跳过检索。

### 决策 3：幂等去重（dedup_key），而非重复写入

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 无去重 | 每次写入都新增 | 简单 | 同一条事实重复存，检索冗余 |
| B. dedup_key（sec-main） | subject+content 的 hash，冲突返回既有 id | 不重复写 | 多一个字段 |

**选择 B**。consolidator 多次从对话提取到「同一事实」时，不重复写入。

### 决策 4：检索结果 status（ok/empty/failed），区分「没命中」vs「失败」

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 空列表 | 没命中返回 [] | 简单 | 检索失败也返回 []，把失败伪装成「没记忆」 |
| B. status 三元（sec-main） | ok/empty/failed | 区分命中/没命中/失败 | 多一个字段 |

**选择 B**。失败要暴露（观测/降级），不能伪装成「没有记忆」。

### 决策 5：向量存储 SQLite + 暴力余弦（P3），后置可插拔

同 [[long_term]] 前版：数据量小暴力够用，接口不变后置换向量库。

### 决策 6：记忆（动态）与知识库（静态）共用底层 VectorStore

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 记忆/知识库各自实现 | 两套向量检索 | 独立 | 重复代码、检索逻辑两份 |
| B. 共用 VectorStore | 抽象底层向量检索，上层叠加语义 | 复用、一致 | 多一层抽象 |

**选择 B**。记忆（动态写）和知识库（静态读）本质都是「向量化 + 相似检索」，抽象出 `VectorStore` 底层，上层差异只在「写入方式」（consolidator 动态写 vs 管理员预灌入）。对齐 sleuth 的 `memory_search`（动态）+ `kb_lookup`（静态）分工。

## 参考分析（开源框架）

| 框架 | 长期记忆 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | 三层（语义/情景/程序性）+ gate 门控 + 整合器 + dedup/scope/source | 三层分离、gate、幂等去重、出处追溯 |
| **sleuth** | 工具化（memory_write/search/forget） | 记忆做成工具（后置可选） |
| **pi**（开源） | 无内置，外部存储 | 最小化提醒（长期记忆可留给调用方） |

本设计以 **sec-main 的三层 + gate** 为蓝本，存储用 SQLite + 暴力余弦（不照搬其多后端），procedural 层 P3 后置。

## P 阶段

- P3-1：semantic + episodic 存储 + MemoryGate + MemoryRetriever（核心闭环）
- P3-2：assemble 注入（gate → retrieve → 注入给模型）
- P3-3：MemoryConsolidator（从对话提取事实）+ procedural（用户画像）

## 相关

- [[embedding]]（向量化，已有 Embedder Protocol）
- [[engine]] / [[models]]（存储）
- [[context]]（assemble 注入检索知识）
- [[session]]（当前会话，episodic 索引的原始消息仍存于树）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
