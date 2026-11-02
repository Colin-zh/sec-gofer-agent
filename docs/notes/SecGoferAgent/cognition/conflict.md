---
tags: [memory, design, conflict]
所属模块: src/sec/cognition/conflict.py
---

# 冲突管理设计

> 对应源码：`src/sec/cognition/conflict.py`（P3 实现）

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
    action: Literal["supersede", "upgrade", "mark_conflict"]
    superseded_id: str | None = None  # 被取代的旧记忆 ID（supersede 时）
    reason: str = ""

class ConflictResolver:
    def detect(self, new: MemoryEntry, existing: MemoryEntry) -> bool:
        # 冲突 = 同 subject + 同 type，但 content 语义矛盾

    def resolve(self, new: MemoryEntry, existing_id: str, existing: MemoryEntry) -> ConflictResolution:
        # 按策略解决：用户纠正推断 → upgrade；否则 supersede 旧记忆
```

## 关键决策

### 决策 1：冲突定义 = 同 subject + 同 type 但 content 矛盾

| 组合 | 是否冲突 |
| --- | --- |
| preference「喜欢长篇」vs preference「喜欢简短」（同 subject+type） | ✅ 冲突 |
| fact「是 VIP」vs preference「喜欢简短」（不同 type） | ❌ 不冲突 |

**当前候选查找**以同 subject/type 为条件，但这不是普适矛盾定义。完整目标按事实语义键及有效时间判断；不同 type 的标注也可能描述相互矛盾的同一事实。

> **语义矛盾判断（后置）**：同 subject+type 只是「候选」，真正的「矛盾」（「喜欢」vs「不喜欢」）需要语义判断（LLM 或否定词规则），不是简单的 content 不同。

### 决策 2：解决策略（三层递进）

| 策略 | 思路 | 适用 |
| --- | --- | --- |
| A. 失效 + 新增 | 旧记忆标记 expires_at=现在（保留历史），新记忆正常写入 | 默认（用户改口） |
| B. 置信度升级 | 用户纠正 agent 推断 → source 升级 + confidence 提升 | 纠正场景 |
| C. 标记冲突待确认 | 都保留，标记「冲突」，等用户确认 | 不确定（后置） |

优先级：A（默认）→ B（用户纠正时）→ C（后置，不确定时）。

### 决策 3：独立模块，而非埋进 SemanticStore

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 埋进 SemanticStore | add 里内联冲突逻辑 | 少一个文件 | 冲突逻辑与存储耦合 |
| B. 独立 ConflictResolver | 单独模块，add 时调用 | 职责清晰、可测、可复用 | 多一个模块 |

**选择 B**。冲突是「独立能力」（检测 + 解决），未来 procedural 层也可能复用。

### 决策 4：失效方式 = 标记 expires_at + supersedes 记录取代（不删除、不覆盖）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 删除旧记忆 | 冲突时删旧 | 简单 | 历史丢失，不可追溯 |
| B. 覆盖旧记忆 | 旧 content 改成新的 | 无冗余 | 历史丢失 |
| C. 标记 expires_at + supersedes | 旧记忆 expires_at=现在，新记忆写 supersedes 记录取代 | **保留历史可追溯** | 多一条失效记录 |

**选择 C**。保留「用户曾经喜欢小狗，后来改口」的历史（审计/回溯）；旧记忆标记过期后检索时不返回（[[vector_store]] 的过期过滤），新记忆的 `supersedes` 字段记录取代关系。

```
t1: add("喜欢小狗", type="preference", source="user")     # expires_at=None
    ↓ 后续用户改口
t2: 冲突检测（同 subject+type，语义矛盾）
    → 旧记忆 expires_at = 现在（失效）
    → add("不喜欢小狗", type="preference", source="user", supersedes=("旧记忆_id",))  # 新记忆记录取代关系
```

### 决策 5：关系判断不以相似度代替矛盾（待确认）

**背景**：同 subject/type 或高相似度只能帮助发现候选，不能证明应覆盖旧事实；None subject 不等于同一实体。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 只比较同 subject/type 首条 | 简单 | 容易误覆盖或漏掉其他相关事实 |
| 检查同 scope 全部候选并判断关系 | 能区分重复、互补与更正 | 增加判断成本与协议校验 |
| 完整谓词/时间本体 | 关系表达明确 | 建模复杂 |

**倾向（待确认）**：保留 ConflictResolver，先逐字/来源检查，必要时用受约束的整理模型判断关系，不建立完整本体。拟采用以下处理：

| 情况 | 处理 |
| --- | --- |
| 同一事实重复/被确认 | 合并来源或确认升级 |
| 同用户的独立事实 | 新增共存，不因相似度高覆盖 |
| 用户明确更正自己的原事实/偏好 | 更新，保留 supersedes |
| 疑似矛盾但不确定 | 标待确认，不失效旧事实 |

同 subject/type 只是候选查找条件，不是矛盾定义；None subject 不等于同一实体。看全部相关候选，不只 related[0]；跨 scope 不比较。

无法确定不自动覆盖，用户陈述不能无条件取代权威世界资料；候选待确认状态与确认入口需确认。

倾向扩展既有 resolution 而非创建通用 CommitPlan；SemanticStore 共享事务方案见 [[semantic]] 决策 7。验证重复、互补、明确更正、未知、来源确认及回滚。

## 参考分析

| 框架 | 冲突管理 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | dedup_key 幂等（同键覆盖） | 幂等覆盖 |
| 记忆领域通用 | 新覆盖旧 / 置信度 | 解决策略 |

## 相关

- [[semantic]]（主要消费方，写入时调 detect）
- [[记忆总览]]（组件导航 + type 分类）
