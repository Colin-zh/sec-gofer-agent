---
tags: [memory, design, rag]
所属模块: src/sec/memory/semantic.py
---

# 语义记忆设计（L3）

> 对应源码：`src/sec/memory/semantic.py`（P3 实现）

## 职责（先看这个）

**SemanticStore = 稳定事实的存储（L3 语义记忆）**：存「是什么」（客户偏好、事实），带来源区分与幂等去重。

```python
store = SemanticStore(vector_store)
await store.add(MemoryEntry(content="客户偏好简短回复", origin="user", subject="客户A"))
hits = await store.search("客户喜欢什么？", top_k=3)
```

## 核心抽象（重点代码 + 说明）

```python
MemoryOrigin = Literal["user", "assistant"]
Confidence = Literal["high", "medium", "low"]
SemanticType = Literal[
    "preference", "profile", "fact", "constraint", "goal",
    "decision", "relationship",
]  # semantic 层的 7 种 type（episode→episodic，procedure/skill→procedural）

@dataclass(frozen=True)
class MemoryEntry:
    id: str
    content: str              # 内容
    type: SemanticType        # ★ 内容类型（semantic 子集，7 种）
    subject: str | None       # 主语（冲突检测用）
    scope: str = "default"    # 作用域（多租户）
    origin: MemoryOrigin      # 来源：user=事实 / assistant=推断
    confidence: Confidence    # 置信度（公共元数据）
    created_at: float         # 创建时间（公共元数据）
    updated_at: float         # 更新时间（公共元数据）
    expires_at: float | None = None  # 过期时间（公共元数据）
    dedup_key: str            # 幂等去重键

class SemanticStore:
    async def add(self, entry: MemoryEntry) -> str: ...        # 幂等 + 冲突覆盖
    async def search(self, query, *, top_k, scope=None, type=None) -> tuple[MemoryEntry, ...]: ...
    async def delete(self, memory_id: str) -> bool: ...
```

> **meta 是公共元数据**（见 [[记忆总览]] 的公共元数据节），三层共用，非 semantic 独有。

## 关键决策

### 决策 1：来源区分（origin），事实与推断分开存

| origin | 含义 | 可信度 | 检索 |
| --- | --- | --- | --- |
| `user` | 用户明确陈述 = 事实 | 高 | 优先 |
| `assistant` | agent 推理 = 推断 | 低（可能错） | 参考，可纠正 |

两者都存但区分；推断被用户纠正后，origin 从 `assistant` 升级为 `user`。

### 决策 2：幂等去重（dedup_key）

subject+content 的 hash；重复写入返回既有 id，不重复存。

### 决策 3：作用域隔离（scope）

多租户场景按 scope 隔离检索。

### 决策 4：类型标签（type）的三种价值

| 价值 | 说明 |
| --- | --- |
| 检索过滤 | `search(..., type="procedure")` 定向检索某类 |
| 冲突检测 | 只有「同 type + 同 subject」才可能冲突 |
| 优先级 | constraint > preference；user 明确 > agent 推断 |

### 决策 5：冲突交给独立的 ConflictResolver（见 [[conflict]]）

写入时调 `conflict.detect` 检测冲突（同 subject + 同 type 矛盾），有则按策略解决（新覆盖旧/置信度升级）。冲突逻辑独立成模块，不埋进 SemanticStore。

### 决策 6：有效性管理（过期 + 维护）

| 机制 | 触发 | 动作 |
| --- | --- | --- |
| 过期 | expires_at 到期 | 检索时过滤 / 定期清理 |
| 降级 | 长期未确认的推断 | confidence 降低（low → 淘汰） |
| 维护 | 定期任务 | 清理过期 + 淘汰低置信度 + 冲突标记 |

P3 先做过期过滤；降级/维护后置。

## 参考分析

| 框架 | 语义记忆 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | MemoryEntry（origin/dedup/scope/source） | 来源区分、幂等、作用域 |

## 相关

- [[vector_store]]（底层，本 store 基于它）
- [[记忆总览]]（L3 定位）
- [[项目目录结构]]
