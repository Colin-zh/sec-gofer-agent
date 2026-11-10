---
tags: [cognition, memory, design, conflict]
所属模块: src/sec/cognition/memory/conflict.py
status: implemented
---

# 冲突管理（conflict）

> 对应源码：`src/sec/cognition/memory/conflict.py`（52 行）

## 职责

判定「新记忆和旧记忆是否冲突」，并决定怎么解决。

```python
resolver = ConflictResolver()
if resolver.detect(new_entry, existing_entry):
    resolution = resolver.resolve(new_entry, existing_id, existing_entry)
    # resolution.action ∈ {upgrade, supersede, mark_conflict}
```

## 两个方法

### `detect` —— 结构化判定

```python
def detect(self, new: MemoryEntry, existing: MemoryEntry) -> bool:
    """冲突 = 同 subject + 同 type，但 content 不同。"""
    if new.subject is None or existing.subject is None:
        return False                    # ① 无 subject → 不判冲突
    if new.subject != existing.subject or new.type != existing.type:
        return False                    # ② 不同主体或类型 → 无关
    return new.content.strip() != existing.content.strip()   # ③ 内容不同 → 可能冲突
```

**为什么这么保守**：

| 条件 | 理由 |
| --- | --- |
| `subject` 必须都有 | 没有主体就无法判断「说的是不是同一件事」 |
| `subject` + `type` 都要相同 | 「用户喜欢 Python」和「用户在学 Python」是不同事实 |
| 内容不同（而非「相反」） | **不做语义矛盾判断**（见下） |

**已知的粗粒度**：`detect` 认为「同主体同类型但内容不同」就可能冲突——

```python
MemoryEntry("喜欢 Python",  type="preference", subject="用户")
MemoryEntry("喜欢 Python3", type="preference", subject="用户")
# detect → True（其实不冲突，只是更精确）
```

这是**故意的简化**：误判为冲突的代价是 `supersede`（旧的失效），
漏判的代价是两条矛盾的记忆都在。前者可通过 `upgrade` 缓解，后者会污染回答。

### `resolve` —— 三种解决

```python
def resolve(self, new, existing_id, existing) -> ConflictResolution:
    if existing.source == "assistant" and new.source == "user":
        return ConflictResolution(action="upgrade", reason="用户纠正 agent 推断")
    return ConflictResolution(
        action="supersede",
        superseded_id=existing_id,
        reason="新信息取代旧记忆",
    )
```

| action | 条件 | 结果 |
| --- | --- | --- |
| **`upgrade`** | 旧是 `assistant` 推断 + 新是 `user` 明确表达 | 两者**都保留**（用户纠正模型猜测） |
| **`supersede`** | 其他情况 | 旧的失效（`valid_until`），新的记录取代关系 |
| `mark_conflict` | 无法判定 | ❌ **未实现**（需要人工确认流程） |

### `upgrade` 的设计意图

```python
# 模型推断
MemoryEntry("用户可能喜欢 Python", source="assistant", subject="用户")
# 用户明确说
MemoryEntry("我确实喜欢 Python", source="user", subject="用户")

# → upgrade：不 supersede 旧的
```

**为什么**：模型猜对时，旧的推断不该「消失」——它证明了模型判断的准确性。
审计时能看到「推断 → 证实」的链条。

**反例**（会 supersede）：

```python
# 用户改口
MemoryEntry("喜欢 Python", source="user", subject="用户")
MemoryEntry("不喜欢 Python 了", source="user", subject="用户")
# → supersede：旧的失效
```

## 冲突解决在写入闭环中的位置

```
MemoryConsolidator._apply()
  for candidate in candidates:
      related = await self._find_related(candidate)     # 同 subject + type
      decision = self._gate.evaluate(candidate, related)  # 要不要写
      if decision.action == "skip": continue
      if related and self._conflict.detect(candidate, related[0].entry):
          resolution = self._conflict.resolve(...)
          if resolution.action == "supersede":
              await self._semantic.supersede(resolution.superseded_id)
      await self._semantic.add(candidate)
```

**顺序**：找相关 → 门控 → 冲突判定 → supersede 旧的 → 写新的。

**同一事务**：`supersede` 和 `add` 必须在同一事务，否则「旧的失效了但新的没写进去」= 丢数据。

## 关键决策

### 决策 1：不做语义矛盾判断（P3-3 范围）

```python
"""语义矛盾判断后置（LLM/否定词）；P3-3 先结构化：content 不同即可能冲突。"""
```

| 方案 | 成本 | 准确度 |
| --- | --- | --- |
| A. 每次冲突判定调 LLM | 每写一条记忆一次调用 | 高 |
| **B. 结构化（同主体+同类型+内容不同）** | 零成本 | 粗（可能误判） |

**为什么选 B**：写入发生在维护时（批量），每条都调 LLM 会让维护成本翻倍。
误判的代价（旧的被 supersede）可以通过 `upgrade` 和「用户改口是常态」接受。

**什么时候需要 A**：当「误 supersede」造成实际问题时（如专业术语的细微差别）。

### 决策 2：`mark_conflict` 预留但不实现

```python
Literal["supersede", "upgrade", "mark_conflict"]
```

**未实现的原因**：「标记待确认」需要**人工确认流程**（UI / 审批队列）。
在没有这个流程时，标记的记录无法被处理 → 等于死数据。

## 未实现

| 能力 | 状态 | 触发条件 |
| --- | --- | --- |
| 语义矛盾判断（LLM） | ❌ | 误 supersede 造成实际问题 |
| `mark_conflict` 的确认流程 | ❌ | 有 UI/审批队列 |
| 传递性冲突（A→B→C） | ❌ | 当前只比较直接相关 |
| 冲突历史（谁改了什么） | ❌ | 只有 `superseded_id` 单链 |

## 对应实现

> `src/sec/cognition/memory/conflict.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 12 | `class ConflictResolution` | 冲突解决结果。 |
| 20 | `class ConflictResolver` | 冲突检测与解决（独立模块，写入闭环时调用）。 |

## 相关

- [[cognition/memory/semantic]]（`MemoryEntry`）
- [[cognition/memory/consolidation]]（谁调冲突解决）
- [[cognition/memory/api]]（`Memory` 门面）
