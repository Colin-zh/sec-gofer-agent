---
tags: [evaluation, cost]
所属模块: src/sec/evaluation/cost.py
status: implemented
---

# 成本与不变性（cost）

> 对应源码：`src/sec/evaluation/cost.py`
> 上游：[[evaluation/runner]]（`RunResult.model_calls`）
> 下游：[[evaluation/bounds]]（放开 `model` / `temperature` 的前置条件）

## 职责

两个**元指标**：不评价答案质量，而评价「跑得贵不贵」和「结果稳不稳」。

## `CostProfile`：六维，不合并成单一分数

```python
CostProfile(tokens_in=..., tokens_out=..., cost_usd=...,
            steps=..., wall_clock_ms=..., llm_calls=...)
```

支持 `+` 聚合（跨 case 求和）。

**为什么不给 0~1 的 `score`**：成本没有「绝对好坏」。归一化成单一分数需要定权重，
而被测对象会往权重薄弱侧优化。

## Pareto 前沿

```python
dominates(a, b)      # a 所有维度不差 + 至少一维严格更好
pareto_front(items)  # 保留互不支配的候选
```

| 方案 | 问题 |
| --- | --- |
| 加权平均（各维 0.5 归一化） | 权重是人定的 → 可被钻空子；「便宜 10 倍换 5% 质量」可能被判负 |
| **Pareto 前沿** | 没有权重可钻空子；保留多个候选让用户按场景选 |

代价：`diff` 输出的不是一个「最好」的版本，而是前沿集合。

具体取舍见 [[evaluation/bounds]] 的决策 6。

## `Invariance`：跨扰动稳定性

```python
invariance("exact_match", [0.72, 0.48, 0.70]).spread   # 0.24
```

`spread = max - min`：波动越大，说明结果越依赖**非语义**因素（选项位置、
字段顺序、措辞）。

**为什么重要**：固定选项顺序会让「答案总在 B」变成混杂变量——模型可能靠位置
拿到 60% 的分，而你以为它有 60% 的能力。

**注意**：扰动配置（`Perturbation`）归 `EvalConfig`（人定、一次评估内锁定），
**不能**被 RSI 优化，否则最优策略就是「关掉打乱」。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `CostProfile` 自动从 `RunResult` 提取 | ⏸ 现在由调用方构造（`session_totals` 已有数据） |
| 置信区间（`EvalConfig.samples > 1`） | ⏸ 需要多次采样，见 [[evaluation/bounds]] 决策 3 |

## 对应实现

> `src/sec/evaluation/cost.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 18 | `class CostProfile` | 一次 run 的成本画像（六维，不合并成单一分数）。 |
| 39 | `def dominates` | `a` 支配 `b`：所有维度都不差，且至少一维严格更好（越小越好）。 |
| 49 | `def pareto_front` | 返回不被任何其他项支配的标签（`a` 支配 `b` 时保留 `a`）。 |
| 59 | `class InvarianceResult` | 跨扰动的分数稳定性。 |
| 77 | `def invariance` | 从同一 case 在 N 种扰动下的分数算稳定性。 |

## 相关

- [[evaluation/bounds]]（`cost_class` / 阶段门）
- [[evaluation/metric]]（`Metric` 协议；`CostProfile` 不是 `Metric`）
- [[evaluation/report]]（Pareto 多候选渲染）
- [[observability/metering]]（`Usage` 数据来源）
