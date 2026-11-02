---
tags: [memory, design, rag]
所属模块: src/sec/cognition/gate.py
---

# 记忆门控设计

> 对应源码：`src/sec/cognition/gate.py`（P3 实现）

## 职责（先看这个）

**MemoryGate = 双向门控**：

- **读方向（检索门控）**：用 LLM 判断「这个输入需不需要检索记忆」+ 提炼检索 query。**不是每次都检索**，省 token 和检索成本。
- **写方向（新颖性评估）**：写入候选记忆时，判断「是否新颖、值得写」，区分 write/skip/update/conflict，避免重复写入。

```python
gate = MemoryGate(provider)
# 读方向（已有）
decision = await gate.decide("查一下我的订单")   # → (retrieve=True, query="订单状态")
decision = await gate.decide("你好")             # → (retrieve=False, query="")
# 写方向（新增）
result = gate.evaluate(candidate, related)  # 同步结构化判断
```

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True)
class MemoryGateDecision:   # 读方向
    retrieve: bool       # 要不要检索
    query: str           # 提炼后的检索 query（不需要时为空）

@dataclass(frozen=True)
class WriteGateDecision:   # 写方向
    action: Literal["write", "skip", "update", "conflict"]
    reason: str                       # 判断理由
    related_id: str | None = None     # 相关旧记忆 ID（update/conflict 时）

class MemoryGate:
    def __init__(self, provider: ModelProvider, *, enabled: bool = True): ...

    async def decide(self, user_text: str) -> MemoryGateDecision:
        # 读方向：LLM 判断这个输入需要记忆吗？检索什么？

    def evaluate(
        self, candidate: MemoryEntry,
        related: tuple[tuple[str, MemoryEntry], ...] = (),
    ) -> WriteGateDecision:
        # 写方向：比较首条相关记忆的内容与来源；语义矛盾判断后置
```

## 关键决策

### 决策 1：gate 门控（LLM 判断），而非每次都检索

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 每次都检索 | 每次模型调用前都检索 | 不漏 | 简单问候也检索，浪费 |
| B. gate 门控（sec-main） | LLM 判断要不要检索 + 提炼 query | 省成本、query 精准 | 多一次 LLM 调用 |

**选择 B**。用轻量 prompt 判断「需不需要记忆」，不需要则跳过整个检索流程。

### 决策 2：双向门控（读 + 写），而非只做检索门控

| 方向 | 门控 | 作用 | 时机 |
| --- | --- | --- | --- |
| 读 | 检索门控（decide） | 判断要不要检索 + 提炼 query | 每次 turn 前 |
| 写 | 新颖性评估（evaluate） | 判断候选值不值得写 | consolidation 提取候选后 |

**一个 gate 两个方向**：读方向省检索成本，写方向防重复写入。写方向在 [[consolidation]] 提取候选后、写入前调用。

常驻 [[procedural]] 文件规则和显式选中技能的加载是独立路径，不受 retrieve 决策控制，也不经本 gate 自动更新。

### 决策 3：新颖性四分类（write / skip / update / conflict）

| action | 含义 | 处理 |
| --- | --- | --- |
| `write` | 全新信息，值得写 | 正常写入 |
| `skip` | 与已有记忆重复 | 跳过（幂等去重） |
| `update` | 旧记忆的新版本（偏好变化） | supersede 旧记忆，写新（[[conflict]]） |
| `conflict` | 与旧记忆矛盾 | 冲突处理（[[conflict]]） |

**新颖性评估 = 判断候选与已有记忆的关系**，不只判断「重复」：

```
candidate vs existing：
  - 同 subject+type 且内容逐字相同 → skip（不写）
  - 内容相同但旧来源是 assistant、新来源是 user → update（确认升级）
  - 同 subject+type 但内容变化   → update（supersede 旧）
  - 语义矛盾独立判定 → conflict（目标，当前不产生）
  - 全新                        → write（写入）
```

向量相似度 > 0.95 的去重由 [[semantic]] 的 add 承担，不在 gate.evaluate 内计算。当前 evaluate 仅比较 related 首条；完整语义关系识别及多条冲突处理后置。

### 决策 4：门控、维护准入与注入预算分工（待确认）

**背景**：是否检索、是否写入、何时整理、哪些证据进入上下文是不同判断，集中进 Gate 会扩大职责。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| Gate 统一四种判断 | 一个入口 | 混合业务计数、模型判断与 prompt 预算 |
| 各模块承担已有职责 | 控制流清楚，避免额外模型调用 | 需明确模块边界 |
| 四套 Gate 类 | 分工独立 | 增加抽象与阅读成本 |

**倾向（待确认）**：沿用读 decide / 写 evaluate：

- 整理准入是 Memory 的触发条件，不调用 LLM；[[记忆总览#决策 4：整理按什么单位触发]] 已确认按完整用户 turn，具体阈值仍待确认。
- 「上下文注入筛选」由 ContextManager 做去重和预算，不在这里组装 prompt。
- 写 gate 看全部同 scope 相关候选；同 subject/type 或高相似度不是覆盖理由，不确定交 [[conflict]] 待确认。
- 读 gate 的非法响应要显式错误；scope 来自宿主，不能由模型扩大；关闭读 gate 不影响 Procedural。

层选择/自然语言时间规划需独立确认；倾向宿主明确传 scope/session/time_range/recent_limit，不先建设 RetrievalPlan。

## 参考分析

| 框架 | 门控 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | MemoryGate（LLM 判断 + 提炼 query） | 读方向门控 |
| **pi-memory** | 选择性注入（每 turn 检索相关记忆） | 读方向：相关性评估 |
| 记忆领域通用 | 写入前去重/新颖性判断 | 写方向：新颖性四分类 |

## 相关

- [[retriever]]（读方向：gate 通过后调检索）
- [[consolidation]]（写方向：提取候选后调 evaluate）
- [[conflict]]（update/conflict 时触发）
- [[api]]（门面内部组装 gate）
- [[记忆总览]]（组件导航）
