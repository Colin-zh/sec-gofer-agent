---
tags: [evaluation, design, bounds, rsi]
所属模块: src/sec/rsi/bounds.py
status: implemented
---

# 实验边界（bounds）

> ✅ **已实现**：`src/sec/rsi/bounds.py`（`HarnessBounds` / `check_diff` / `DiffVerdict`）。
> `EvalConfig` / `Perturbation` 拆到了 `src/sec/evaluation/eval_config.py`——
> 它们是「人定的评估条件」（测量侧），不是 RSI 的搜索空间。
>
> **字段名单一来源**：`mutable` / `pinned` 的键取自 `sec.harness.diff.FIELD_PATHS`，
> `HarnessBounds.__post_init__` 会拒绝未知字段名（拼错以前会静默变成「永远不可改」）。
>
> 上游：[[evaluation/harness]]（被比较的对象）
> 下游：[[evaluation/report]]（`diff` 的三态判定）、[[evaluation/metric]]（成本与不变性指标）

## 职责

回答一个问题：**RSI（或任何自动优化循环）可以自己改哪些字段？**

**不做的事**：

| 不做 | 归属 |
| --- | --- |
| 生成改进提案 | 调用方的 RSI 循环（`propose()` 都不在 SDK） |
| 执行改动 | 人的 review / 平台的发布流程 |
| 决定用哪个指标 | [[evaluation/metric]] |

**`pinned` 不是「不许配置」**——用户随时可以改任何参数。`pinned` 只约束**自动搜索**。

| 语义 | 含义 |
| --- | --- |
| 对人 `pinned` | ❌ 不存在。`Settings` / `run()` 里都能改 |
| **对 RSI `pinned`** | 只是「不许自动改」，人工改仍然合法 |

## 一条判据

> **改了这个字段，能否用「同一批 case + 同一套指标」可靠判定好坏？**
>
> 能 → `mutable`。不能 → `pinned`。

这条判据推出三个**不可违反**的条件。

### 条件 1：不能引入跨 run 的状态差异

改了之后**同一批 case 跑两次结果不同**的字段，一律 `pinned`。

评估的可靠性建立在「A 版和 B 版面对同样条件」上。一旦有跨 run 状态（记忆、缓存、session 复用），第二次跑的起点就变了，指标不可比。

### 条件 2：不能改变「实验条件」本身

`model` / `temperature` / `embedding` / `corpora` 会让「两版可比」失效。

**但这一条可以放松**——前提是成本指标（`CostProfile`）成为 `diff` 的一等公民，见下文决策 2。放松后这些字段进 `mutable`，但标记 `cost_class`。

### 条件 3：不能触及成本与权限边界

`max_steps` / `max_handoffs` / `read_only` / `guardrails` 是**约束**，不是旋钮。

让被测对象改自己的约束，它总能「改进」：多花 10 倍预算、放松护栏、开更多权限。**这是 reward hacking 的入口。**

条件 3 同样可放松（成本指标就位后），但 `guardrails` 例外——**永久 `pinned`，不给覆盖开关**。

## 三层结构

```text
┌─ MetaBounds（谁都不可调）───────────────────────────────┐
│  · case 的期望答案 / 输入语义                            │
│  · 指标的**计算逻辑**（不是阈值）                        │
│  · judge model 的选择                                   │
│  · guardrails 开关                                      │
└──────────────────────┬──────────────────────────────────┘
                       │ 约束
┌─ EvalConfig（人定，一次评估内锁定）──────────────────────┐
│  · 扰动配置（打乱选项 / 改写问题 / 字段重排）             │
│  · 采样种子、采样次数 N、置信水平                        │
│  · 指标阈值                                              │
│  · 子集采样策略                                          │
└──────────────────────┬──────────────────────────────────┘
                       │ 输入
┌─ HarnessBounds（RSI 实验空间，人可覆盖默认）─────────────┐
│  mutable（阶段 1）：instructions · 工具描述 · 技能内容    │
│                     · 工具选择 · handoff 拓扑 · context  │
│  mutable（阶段 2，需 CostProfile）：model · corpora       │
│                     · max_steps · max_handoffs           │
│  mutable（阶段 3，需评估侧支持方差）：temperature         │
│                     · embedding · reranker               │
│  pinned（永久）：memory 策略 · read_only · 工具实现代码   │
└─────────────────────────────────────────────────────────┘
```

**三层的区别在于「谁能改」**：

| 层 | 谁能改 | 为什么 |
| --- | --- | --- |
| `MetaBounds` | 谁都不能 | 改它 = 改考卷 / 关护栏 |
| `EvalConfig` | 人（评估设计者） | 它是**实验方法**，不是被测对象 |
| `HarnessBounds` | RSI（受 `mutable` 限制） | 它是被测对象本身 |

## `HarnessBounds` 全表

### `mutable`（阶段 1：立刻可放开）

| 字段 | 为什么可以 | 注意 |
| --- | --- | --- |
| `instructions` | 收益最大、单 case 就能评估 | 最贵也最有效 |
| 工具的 `description` / docstring | 决定模型何时调用它 | **最便宜的改进，最常被忽略** |
| `bindings.skills`（选择）+ 技能内容 | `SKILL.md` 本质是 prompt | 执行仍由 guardrail 拦 |
| `bindings.tools`（选择） | 加/减工具是真实变化 | 只能从**宿主已授权的池**里选 |
| `bindings.handoffs`（拓扑） | 显著影响结果 | 只能从 host 已注册的 agents 里选 |
| `context` / compaction 策略 | 运行时策略 | 评估集必须含长对话 case |

### `mutable`（阶段 2：需要 `CostProfile` 守门）

| 字段 | `cost_class` | 放开条件 |
| --- | --- | --- |
| `model` / `provider` | `quality_tradeoff` | 成本进 `diff`，且能拒绝成本超标 |
| `corpora` / knowledge 数据源 | `retrieval` | `Faithfulness` 同时衡量（防抄答案） |
| `max_steps` / `max_handoffs` | `budget` | 同上；Pareto 而非加权 |

### `mutable`（阶段 3：需要评估侧支持方差）

| 字段 | 前置能力 |
| --- | --- |
| `temperature` / `top_p` | 多次采样（N ≥ 3）+ 置信区间 |
| `embedding` / `reranker` | 索引重建（`cost_class="index_rebuild"`，非线性成本） |

### `pinned`（永久）

| 字段 | 违反的条件 | 为什么不能放开 |
| --- | --- | --- |
| `policy.memory` | ① | 记忆是跨 run 持久状态，评估不可比 |
| `read_only` | ③ | 权限边界 |
| **工具实现代码** | ③ + 边界 | 改实现 = 改 SDK，不是改 harness |
| **`guardrails`** | ① + ③ | 放松护栏 = 最直接的 reward hack |

### 评估侧（连 `diff` 都不该碰）

| 对象 | 归属 |
| --- | --- |
| 指标定义 / 阈值 | `MetaBounds` |
| `Dataset` / `Case` 的输入与期望 | `MetaBounds` |
| judge model（`GEval` 用的） | `MetaBounds` |

---

## 样例

### 样例 1：默认 `HarnessBounds`（安全且有效的最小集合）

```python
from dataclasses import dataclass, field
from typing import Literal

CostClass = Literal["none", "budget", "quality_tradeoff", "retrieval", "index_rebuild"]

_DEFAULT_MUTABLE: dict[str, CostClass] = {
    # 阶段 1：免费
    "instructions": "none",
    "tools.*.description": "none",
    "skills": "none",
    "bindings.tools": "none",
    "bindings.handoffs": "none",
    "context": "none",
    # 阶段 2：需要 CostProfile
    "model": "quality_tradeoff",
    "corpora": "retrieval",
    "max_steps": "budget",
    "max_handoffs": "budget",
}

_DEFAULT_PINNED: frozenset[str] = frozenset({
    "policy.memory",     # 跨 run 状态
    "read_only",         # 权限
    "guardrails",        # 元边界（不可覆盖，见下）
    "temperature",       # 待评估侧支持方差
    "embedding",
})

@dataclass(frozen=True, slots=True)
class HarnessBounds:
    """RSI 的实验边界。默认值 = 「安全且有效」的最小集合。"""
    mutable: dict[str, CostClass] = field(default_factory=lambda: dict(_DEFAULT_MUTABLE))
    pinned: frozenset[str] = _DEFAULT_PINNED
    stage: int = 1        # 1 / 2 / 3，决定是否允许 quality_tradeoff 等

    def allows(self, field: str) -> bool:
        if field in self.pinned or field in _ALWAYS_PINNED:
            return False
        if field not in self.mutable:
            return False                     # 未声明的字段默认不可搜
        return _stage_ok(self.mutable[field], self.stage)
```

### 样例 2：场景覆盖（团队按需放宽）

```python
# A. 保守：只搜 prompt 与工具描述（最省钱，收益也最大）
conservative = HarnessBounds(
    mutable={"instructions": "none", "tools.*.description": "none"},
    stage=1,
)

# B. dev 环境：放开记忆做实验（生产仍 pinned）
dev = HarnessBounds(
    mutable={**_DEFAULT_MUTABLE, "policy.memory": "none"},
    pinned=_DEFAULT_PINNED - {"policy.memory"},
    stage=2,
)

# C. 成本敏感：max_steps 放宽，但强制 Pareto 检查
cost_aware = HarnessBounds(
    mutable={**_DEFAULT_MUTABLE, "max_steps": "budget"},
    stage=2,
)
```

**注意 B 的写法**：放开 = 从 `pinned` 里减掉 + 加进 `mutable`。**两处都要改**，这是刻意的——防止「只加进 `mutable`、忘了从 `pinned` 移除」导致判定不一致。

### 样例 3：`EvalConfig`（人定，一次评估内锁定）

```python
@dataclass(frozen=True, slots=True)
class Perturbation:
    """保持语义不变的扰动——用于抗偏差测试，**不是改题**。"""
    shuffle_options: bool = False      # 选项顺序打乱
    paraphrase_question: bool = False  # 改写问题措辞
    reorder_fields: bool = False       # JSON / 表单字段顺序
    shuffle_seed: int = 0

@dataclass(frozen=True, slots=True)
class EvalConfig:
    """一次评估的固定条件。RSI **不可**修改本对象。"""
    perturbation: Perturbation = field(default_factory=Perturbation)
    samples: int = 1                   # N 次采样（阶段 3 才需要 > 1）
    confidence: float = 0.95
    thresholds: dict[str, float] = field(default_factory=dict)  # 由 evaluate(eval_config=…) 注入生效
    subset_seed: int | None = None     # 固定子集采样，防过拟合

    def variant(self, **kw) -> "EvalConfig":
        """派生新配置——产生新对象，不原地改（保证一次评估内不可变）。"""
        return replace(self, **kw)
```

**为什么扰动归 `EvalConfig` 而不归 `HarnessBounds.mutable`**：

打乱选项后，**绝对分数会下降**（靠位置猜对的现在猜不对）。如果进 `mutable`，RSI 的最优策略就是**关掉打乱**来提分。

强制条件：同一轮 `diff` 内，`EvalConfig` 必须完全一致，否则两次评估不可比。

### 样例 4：`diff` 三态判定

```python
@dataclass(frozen=True, slots=True)
class DiffVerdict:
    accepted: bool
    reason: str

def judge(a: Harness, b: Harness, *, bounds: HarnessBounds, cfg: EvalConfig) -> DiffVerdict:
    changed = harness_diff(a, b)                 # field → (old, new)

    # ① 元边界：任何触碰都直接拒绝
    if meta_touched(changed):
        return DiffVerdict(False, "meta boundary touched: case/期望/指标逻辑/judge model")

    # ② 只有 pinned 变化 → 拒绝（不能归因）
    if changed and not any(bounds.allows(f) for f in changed):
        return DiffVerdict(False, "only pinned fields changed")

    # ③ mutable + pinned 都变 → 拒绝（归因不清）
    if any(not bounds.allows(f) for f in changed):
        return DiffVerdict(False, "attribution ambiguous: pinned and mutable both changed")

    # ④ 纯 mutable → 可以进搜索
    return DiffVerdict(True, "mutable only")
```

**「pinned 也要 diff，但要拒绝而不是忽略」**是这里的核心：

| 情况 | 行为 | 理由 |
| --- | --- | --- |
| 只有 mutable 变化 | `accepted` | 正常候选 |
| 只有 pinned 变化 | **`rejected`** | 不是改进目标 |
| mutable + pinned 混改 | **`rejected`** | 指标提升归因不清 |

如果把 pinned 直接「不比较」，就会出现「B 版同时改了 prompt 和 temperature，指标涨了，以为是 prompt 的功劳」。

### 样例 5：分阶段迁移

```python
# 阶段 1：固定 model，只搜 harness
#   目标：确认「prompt / 工具描述 / 技能」的边际收益
bounds_v1 = HarnessBounds(mutable=_STAGE_1, pinned=_ALL_ELSE, stage=1)

# 阶段 2：cost profile 就位，放开 model / corpora / 预算
#   目标：找到质量-成本 Pareto 前沿
bounds_v2 = HarnessBounds(mutable=_STAGE_1 | _STAGE_2, stage=2)

# 阶段 3：评估侧支持多次采样，放开 temperature / embedding
bounds_v3 = HarnessBounds(mutable=_STAGE_1 | _STAGE_2 | _STAGE_3, stage=3)
```

**为什么必须分阶段**：

> 「换成更强的模型」是收益最高、最省力的动作。搜索空间里放一个「一键提升 20%」的动作，RSI 会一直选它，**永远不学 harness 设计**。

阶段 1 的价值不在于「不让你改 model」，而在于**逼 RSI 先把 harness 层榨干**。

---

## 关键决策

### 决策 1：`pinned` 是「对 RSI」而非「对人」

见文首的语义表。这是最容易被误读的一条，必须在类型名/文档里区分（`HarnessBounds.allows()` 只在 RSI 循环里调用）。

### 决策 2：`model` 可放开，但代价是搜索空间质量

| 方案 | 问题 |
| --- | --- |
| 永久 `pinned` | 错失真实的配置优化；换模型确实能提升 |
| 一开始就 `mutable` | RSI 退化：只学「换更强模型」，不学 harness |
| **分阶段放开** | 阶段 1 固定，阶段 2 放开 + `CostProfile` 守门 |

放开的前提条件：**成本指标进 `diff`，且能拒绝成本超标**。否则 RSI 会一路换到最贵模型，而 `diff` 只看质量。

### 决策 3：`temperature` 暂不放开（顺序问题，不是原则问题）

`temperature > 0` 下，同一配置跑两次分数差可能就有 0.05。`diff.accepted` 的口径是「任一指标退化就拒绝」——在带方差的情况下会**频繁误拒**。

放开的前置条件：N ≥ 3 次采样 + 置信区间 + `diff` 比较分布而非单点。**这不是原则问题，是评估侧能力不够。**

### 决策 4：扰动归 `EvalConfig`，不归 `mutable`

见样例 3。**关键区分**：打乱是**消除位置偏差**（评估方法），不是**优化被测对象**（改进手段）。

### 决策 5：`pinned` 也要 `diff`，且拒绝

见样例 4。三态判定是 `diff` 的正确形态，`Report.diff` 需要照此实现。

### 决策 6：成本用 Pareto 前沿，不用加权平均

```python
@dataclass(frozen=True, slots=True)
class CostProfile:
    tokens_in: int
    tokens_out: int
    cost_usd: float
    steps: int
    wall_clock_ms: int
    llm_calls: int

def dominates(a: CostProfile, b: CostProfile) -> bool:
    """a 支配 b：所有维度都不差，且至少一维严格更好。"""
```

| 方案 | 问题 |
| --- | --- |
| 加权平均（各维度 0.5 归一化） | 权重是人定的 → RSI 往权重薄弱侧优化；且「便宜 10 倍换 5% 质量」可能被判负 |
| **Pareto 前沿** | 没有权重可钻空子；保留「互不支配」的多个候选，让用户按场景选 |

代价：`diff` 输出的不是一个「最好」的版本，而是一个**前沿集合**。这要求 `Report.render()` 支持多候选展示。

### 决策 7：`guardrails` 连覆盖开关都不给

其余 `pinned` 字段都允许显式放开，`guardrails` 不行。

理由：测试集里有一类 case 是「本该被拒的请求」——放松护栏 100% 能让它们「通过」。这是 reward hacking 最经典的路径，**没有正当的放开理由**。

## 未实现

| 项 | 期 | 说明 |
| --- | --- | --- |
| `HarnessBounds` / `CostClass` | P3.5 | 依赖 [[evaluation/harness]] 先落地 |
| `EvalConfig` / `Perturbation` | P3.5 | 依赖 [[evaluation/runner]] 先能接受配置 |
| `harness_diff()` 字段级归组 | P3.5 | 需要 `Harness.diff()` |
| `DiffVerdict` 三态判定 | P3.5 | `Report.diff` 目前只有「regressed / improved」两态 |
| `CostProfile` + Pareto | P3.5 | 依赖 [[evaluation/metric]] 的 `Usage` 汇总 |
| `Invariance` 指标 | P3.5 | 需要 `EvalConfig.samples > 1` |
| `_ALWAYS_PINNED` 常量 | P3.5 | `MetaBounds` 的硬编码兜底 |

**不做**：RSI 的搜索算法（遗传 / 贝叶斯 / 梯度）——那是调用方，SDK 只给边界。

## 参考分析

| 框架 | 借鉴点 | 不抄 |
| --- | --- | --- |
| **DSPy** | 「优化器只能改签名内的参数」，优化目标与可优化字段分离 | 没有 cost/权限边界概念 |
| **OpenAI Evals** | 评测配置与数据集分离（`Eval` vs `Dataset`） | 无 harness 概念 |
| **DeepEval** | 指标阈值独立于指标实现 | 无边界概念（它是评测库，不是优化器） |
| **RAGAS** | faithfulness 用于区分「真的答对」与「抄到答案」 | 无成本维度 |

## 对应实现

> `src/sec/rsi/bounds.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 77 | `class HarnessBounds` | RSI 的实验边界。默认值 = 「安全且有效」的最小集合。 |
| 101 | `class Perturbation` | 保持语义不变的扰动（抗偏差测试，**不是**改题）。 |
| 111 | `class EvalConfig` | 一次评估的固定条件。**RSI 不可修改本对象**。 |
| 130 | `class DiffVerdict` | 两版定义的改动是否可以进搜索。 |
| 137 | `def check_diff` | 三态判定：只有 mutable 变化才允许 accept。 |

## 相关

- [[evaluation/harness]]（被比较的对象）
- [[evaluation/metric]]（`CostProfile` / `Invariance`）
- [[evaluation/report]]（`diff` 三态）
- [[evaluation/评估总览]]
- [[agent/definition]]（`RuntimePolicy` 缺口）
- [[guardrails/policy]]（为什么 `guardrails` 永久 pinned）

**`thresholds` 怎么生效**：`evaluate(..., eval_config=cfg)` 把它传给 `_score()`，
对每个结果做 `dataclasses.replace(threshold=…, threshold_explicit=True)`。
是**覆盖结果**而不是改指标实例——指标对象在 `asyncio.gather` 里是共享的，
改实例会让一条样本的阈值串到另一条。

没配阈值的指标在报告里算「未判」（`EvaluationReport.unjudged`），
它的 `passed` 仍按默认 0.5 机械计算，但**不该被读成权威结论**。
- [[rsi/RSI总览]]（本包 MOC）
- [[rsi/proposer]]（改什么）
- [[rsi/guard]]（改完留不留）
