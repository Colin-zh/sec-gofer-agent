---
tags: [cognition, memory, design, gate]
所属模块: src/sec/cognition/memory/gate.py
status: implemented
---

# 记忆门控（gate）

> 对应源码：`src/sec/cognition/memory/gate.py`（106 行）

## 职责

用 LLM 判断**要不要检索记忆**，并顺带提炼检索词。

```python
gate = MemoryGate(provider)
decision = await gate.decide("我刚才说我喜欢什么？")
# MemoryGateDecision(retrieve=True, query="用户偏好")
# → 才去检索；retrieve=False 就跳过（省一次向量检索）
```

## 为什么需要门控

不是每句话都需要查记忆：

| 用户输入 | 该检索吗 |
| --- | --- |
| 「我刚才说我喜欢什么？」 | ✅ 需要 |
| 「你好」 | ❌ 不需要 |
| 「1+1 等于几」 | ❌ 不需要 |

**收益**：省掉无意义的向量检索（每次 ~10–50ms）+ 避免无关记忆干扰回答。

**成本**：每 turn 一次 LLM 调用（约 200 token）。**这是一次「用钱换准确」的取舍**。

## 两个决策类型

```python
@dataclass(frozen=True, slots=True)
class MemoryGateDecision:
    """读方向门控决策。"""
    retrieve: bool
    query: str        # 提炼后的检索词（不是原句）

@dataclass(frozen=True, slots=True)
class WriteGateDecision:
    """写方向门控决策（新颖性评估）。"""
    action: Literal["write", "skip", "update", "conflict"]
    reason: str = ""
    related_id: str | None = None   # update/conflict 时的旧记忆
```

### 为什么读方向要「提炼 query」

```python
# 用户原句
"我刚才说我喜欢什么来着？"
# 提炼后
"用户偏好"
```

**为什么**：原句里有大量对话噪声（「刚才」「来着」「？」），向量检索会被干扰。
提炼后的 query 更接近记忆的表述方式。

### 写方向的 4 种 action

| action | 含义 | 触发 |
| --- | --- | --- |
| `write` | 新事实 | 无相关旧记忆 |
| `skip` | 不写 | 重复 / 无价值（问候、闲聊） |
| `update` | 更新旧记忆 | 同 subject + 同 type，内容演进 |
| `conflict` | 冲突 | 同 subject + 同 type，内容矛盾 |

**当前实现**：写方向主要由 [[cognition/memory/conflict]] 的 `ConflictResolver` 决定，
`WriteGateDecision` 是契约预留。

## 关键决策

### 决策 1：门控失败时**降级为检索**，不漏

```python
async def decide(self, query: str) -> MemoryGateDecision:
    try:
        ...llm...
    except Exception:
        return MemoryGateDecision(retrieve=True, query=query)   # 降级：照常检索
```

| 方案 | 风险 |
| --- | --- |
| A. 失败时 `retrieve=False`（不检索） | 漏掉相关记忆 → 回答质量下降，且**无感知** |
| **B. 失败时 `retrieve=True`（照常检索）** | ✅ 多花一次检索，但不漏 |

**判据**：门控是优化，不是正确性。优化失效时应该退回「不做优化」。

### 决策 2：门控可以关闭

```python
MemoryGate(provider, enabled=False)
# 或 MemoryGate(provider=None) → 始终检索
```

**场景**：

| 场景 | 配置 |
| --- | --- |
| 成本敏感（每 turn 省一次调用） | `enabled=False` |
| 测试（不想 mock 门控） | `provider=None` |
| 记忆很少（检索便宜） | `enabled=False` |

### 决策 3：JSON 用正则提取，不用 `json.loads` 整个响应

```python
_JSON_RE = re.compile(r"\{[^{}]*\}")
match = _JSON_RE.search(text)
data = json.loads(match.group(0))
```

**为什么**：模型有时会输出 `好的，判断如下：{"retrieve": true, ...}`——
整体 `json.loads` 会失败。正则提取第一个 JSON 对象更鲁棒。

**代价**：不处理嵌套 JSON（该正则不支持）。门控只需要扁平对象，够用。

### 决策 4：`call_kind` 标记，成本可归因

```python
with call_kind(CallKind.MEMORY_GATE):
    response = await self._provider.complete(...)
```

**用途**：`result.aux_usage` 里能看到「门控花了多少 token」——
这是「一次 run 的钱一半花在判断要不要检索」这类分析的依据。

## 与 `Memory` 的关系

```python
# Memory.retrieve
decision = await self._gate.decide(query)
if not decision.retrieve:
    return EvidenceBundle(status="empty")     # 跳过检索
hits = await self._retriever.retrieve(decision.query, ...)
```

**门控在检索之前**——它是「要不要查」的第一道闸。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `ReadDecision` / `WriteDecision`（目标名） | ❌ 当前是 `MemoryGateDecision` / `WriteGateDecision` |
| 写方向门控独立成 `WriteGate` 类 | ❌ 当前由 `ConflictResolver` 承担 |
| 门控结果缓存 | ❌ 每 turn 都调 |

## 相关

- [[cognition/memory/api]]（`Memory.retrieve` 调门控）
- [[cognition/memory/conflict]]（写方向的冲突判定）
- [[llm/calls]]（`CallKind.MEMORY_GATE`）
