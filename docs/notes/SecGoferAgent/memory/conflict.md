---
tags: [memory, design, conflict]
所属模块: src/sec/memory/conflict.py
---

# 冲突管理设计

> 对应源码：`src/sec/memory/conflict.py`（P3 实现）

## 职责（先看这个）

**ConflictResolver = 记忆冲突的检测与解决**：写入新记忆时，检测是否与已有记忆矛盾（同 subject + 同 type），按策略解决。主要服务 [[semantic]]（事实/偏好会变）；[[episodic]] append-only 无冲突。

```python
conflict = ConflictResolver()
if conflict.detect(new_entry, existing_entry):
    resolution = conflict.resolve(new_entry, existing_entry)
    # → 新覆盖旧 / 置信度升级 / 标记待确认
```

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True)
class ConflictResolution:
    action: Literal["overwrite", "upgrade", "mark_conflict"]
    winner: MemoryEntry | None     # 胜出的记忆
    reason: str

class ConflictResolver:
    def detect(self, new: MemoryEntry, existing: MemoryEntry) -> bool:
        # 冲突 = 同 subject + 同 type，但 content 语义矛盾

    def resolve(self, new: MemoryEntry, existing: MemoryEntry) -> ConflictResolution:
        # 按策略解决，返回「谁胜出」
```

## 关键决策

### 决策 1：冲突定义 = 同 subject + 同 type 但 content 矛盾

| 组合 | 是否冲突 |
| --- | --- |
| preference「喜欢长篇」vs preference「喜欢简短」（同 subject+type） | ✅ 冲突 |
| fact「是 VIP」vs preference「喜欢简短」（不同 type） | ❌ 不冲突 |

**关键**：type 字段是冲突检测的「前提条件」——不同 type 的记忆不会冲突。

### 决策 2：解决策略（三层递进）

| 策略 | 思路 | 适用 |
| --- | --- | --- |
| A. 新覆盖旧 | 后说的为准，刷新 updated_at | 默认（用户改口） |
| B. 置信度升级 | 用户纠正 agent 推断 → origin 升级 + confidence 提升 | 纠正场景 |
| C. 标记冲突待确认 | 都保留，标记「冲突」，等用户确认 | 不确定（后置） |

优先级：A（默认）→ B（用户纠正时）→ C（后置，不确定时）。

### 决策 3：独立模块，而非埋进 SemanticStore

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 埋进 SemanticStore | add 里内联冲突逻辑 | 少一个文件 | 冲突逻辑与存储耦合 |
| B. 独立 ConflictResolver | 单独模块，add 时调用 | 职责清晰、可测、可复用 | 多一个模块 |

**选择 B**。冲突是「独立能力」（检测 + 解决），未来 procedural 层也可能复用。

## 参考分析

| 框架 | 冲突管理 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | dedup_key 幂等（同键覆盖） | 幂等覆盖 |
| 记忆领域通用 | 新覆盖旧 / 置信度 | 解决策略 |

## 相关

- [[semantic]]（主要消费方，写入时调 detect）
- [[记忆总览]]（组件导航 + type 分类）
- [[项目目录结构]]
