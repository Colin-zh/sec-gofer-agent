---
tags: [memory, design, evidence]
所属模块: src/sec/cognition/evidence.py
target: docs/notes/SecGoferAgent/cognition/evidence.md
status: shared current evidence contract; remains outside Memory/Knowledge subpackages
---

# 证据引用设计（EvidenceRef）

> 对应源码：`src/sec/cognition/evidence.py`。当前已定义语义记忆、情景记忆和知识的统一引用结构；不表示所有来源已进入统一检索或持久化审计。

## 职责

**EvidenceRef = 检索结果的来源引用与证据文本**：在不同事实来源之间保留来源种类、记录标识、相似度，以及可选的内容版本和定位。

不承担检索、访问授权、原文回查或行为规则加载；[[cognition/procedural/程序记忆总览]] 的规则与技能使用独立快照交给 [[runtime/context]]，不是事实证据。

## 核心抽象（已实现）

```python
@dataclass(frozen=True, slots=True)
class EvidenceRef:
    source_kind: Literal["semantic", "episodic", "knowledge"]
    source_id: str
    content: str
    score: float
    source_version: str | None = None
    locator: str | None = None
```

| 字段 | 含义与当前边界 |
| --- | --- |
| source_kind | 来源所属存储，不把个人记忆伪装成知识资料 |
| source_id | 对应存储记录 ID；不是 session 树节点 ID |
| content | 本次命中的证据文本；结构不保证已生成摘要或限制长度 |
| score | 检索相似度，不是来源置信度 |
| source_version | Knowledge 使用 document_version；当前记忆引用不填写 |
| locator | Knowledge 的块定位；当前为 chunk-N，不保证是原文行号或页码 |

## 生产与消费路径

- [[cognition/api]] 将 MemoryHit / EpisodicHit 转为引用，放进 EvidenceBundle.refs；content 当前直接使用命中内容，没有额外摘要步骤。
- [[cognition/knowledge/知识总览]] 的 KnowledgeHit.to_ref() 单独生成 knowledge 引用，携带版本与定位。
- [[runtime/loop]] 当前仍从 EvidenceBundle 的分层命中组装 EvidenceMessage 和检索事件，不从 refs 统一渲染所有来源。
- 本对象不自行落盘，也不负责按引用获取原文。完整来源保留在原存储中。

## 关键决策与边界

- 用 source_kind 明确区分事实来源，不将规则/技能正文自动提升为事实证据或系统指令。
- 引用 ID 本身不保证事后复现：来源可能过期、删除；精确快照和审计事件持久化另行设计。
- 不在数据类中引入检索或权限逻辑；原文访问需要由对应来源管理。
- 当前字段类型由类型注解表达，不新增运行时校验或错误降级。

## 目标组合中的位置

`EvidenceRef` 继续位于共享的 `cognition/evidence.py`，不迁入 Memory 或 Knowledge 子包：它是跨事实来源的引用契约，不是任何子系统的存储实现。目标 Cognition 可以组合 `semantic`、`episodic` 与 `knowledge` 引用，但 Skills/Procedural 的行为资源快照仍使用自己的类型，不混入事实证据。

引用不是授权凭证。Knowledge 必须在 ACL/active-release 过滤后才能生成 hit/ref；`source_version` 与 `locator` 用于说明被引用的不可变版本和块位置，不能替代请求时授权检查。撤权后不得因为旧 `EvidenceRef`、缓存或旧索引 ID 继续提供受限正文。目标 ACL/版本边界见 [[cognition/knowledge/api]] 和 [[cognition/knowledge/publication]]。

### 决策：证据来源定位与评分语义（待确认）

**背景**：索引记录 ID 不等于原始消息 ID，近期 SQL 查询也没有向量相似度；统一引用不能抹掉来源差异。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 仅记录 store ID/content | 字段少 | 原文定位与不同召回评分难表达 |
| 扩展 EvidenceRef 定位/时间/可空 score | 保持统一结构且语义准确 | 需同步生产与消费端 |
| 独立 EvidenceResolver | 回查入口集中 | 新增模块和权限依赖 |

**倾向（待确认）**：保留 EvidenceRef，拟补 session/entry/block、事件时间及来源置信度；SQL recent 的 score 可空，不伪造相似度。存储记录 ID 与原始消息 ID 分开，字段与 [[cognition/memory/episodic]] 粒度一起确认。

context 从 refs 统一渲染并去除已可见历史，长文本裁剪保留来源/截断标记。原文由已有 store 按 ID 和 scope 回查，不新增 EvidenceResolver。

事实整理的 source_entry_ids 在输入范围校验；文件规则/技能仍是独立 ProceduralSnapshot，不作为事实证据。实际注入审计见 [[observability/tracing]]，不预建 InjectionDecision 持久表。

## 对应实现

> `src/sec/cognition/evidence.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 17 | `class EvidenceRef` | 统一证据引用（source_kind 区分来源：semantic/episodic/knowledge）。 |
| 32 | `class EvidenceBundle` | 检索聚合出的证据分组。 |
| 48 | `def rerank_by_source` | 按来源加权重排：`score × weight`，降序。 |
| 59 | `def entry_from_hit` | SearchHit → MemoryEntry（semantic 源的元数据反序列化）。 |
| 77 | `def record_from_hit` | SearchHit → EpisodicRecord（episodic 源的元数据反序列化）。 |
| 94 | `def to_bundle` | 把跨源融合的 SearchHit 转成分组证据（knowledge 单独一组，不混进记忆）。 |

## 相关

- [[cognition/api]]（引用聚合）
- [[cognition/knowledge/知识总览]]（版本和块定位）
- [[cognition/procedural/程序记忆总览]]（行为快照与证据的边界）
- [[cognition/记忆总览]]（导航）
