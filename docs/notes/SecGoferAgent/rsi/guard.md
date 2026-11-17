---
tags: [rsi, design, guard]
所属模块: src/sec/rsi/guard.py
status: 预留（接口已定，实现显式 raise）
---

# 判定闸（guard）

> ⬜ **预留**：`src/sec/rsi/guard.py`（`GuardVerdict` / `Leakage` / `Consistency` / `noise_floor` / `check_leakage` / `check_consistency`）。
>
> 上游：[[evaluation/report]]（`ReportDiff.accepted`）、[[evaluation/calibration]]（噪声下限的依据）
> 下游：[[rsi/proposer]]（产出候选）、[[rsi/bounds]]（`check_diff` 管字段级合法性）

## 为什么需要它

`ReportDiff.accepted` 现在的口径是：

```python
return bool(self.improved) and not self.regressed   # 贪心：拿浮点比大小
```

这有三个漏口，对应三道闸：

| 漏洞 | 现象 | 闸 |
| --- | --- | --- |
| 噪声当信号 | 同一配置重跑差 ±0.03，`+0.01` 也被采纳 | `noise_floor` |
| 内容级泄漏 | 生成的指令里写了回归集答案，分数确实涨了 | `check_leakage` |
| 靠个别样本拉均值 | 均值 +0.03，但只有 30% 样本变好 | `check_consistency` |

## noise_floor

**这是 sec 的独有优势**：RRSI 也要求「选择只看噪声下限」，但大多数 harness
只能靠重复采样估噪声；sec 有 [[evaluation/calibration]]，可以直接从 judge 与人工
标签的一致度推出「多大的 delta 才可信」。

```text
required_delta = base + scale * (1 - clamp(correlation, 0, 1))
```

| `correlation`（κ/Pearson） | `base=0.02, scale=0.10` 时的门槛 | 含义 |
| --- | --- | --- |
| 0.9 | 0.03 | judge 很准，小幅改进可信 |
| 0.7 | 0.05 | 中等 |
| 0.5 | 0.07 | 弱，需要更大改动才算数 |
| ≤0 | 0.12 | 不可信，基本等于测不到 |

没有校准数据时**不该猜**：要么先跑 `calibrate()`，要么显式传 `base`。

## check_leakage

把候选改动（通常是 `instructions` 全文）与回归集的 `reference` 都做字符 n-gram，
重叠比例超阈值就拒绝。

```text
overlap = |ngrams(candidate) ∩ ngrams(references)| / |ngrams(candidate)|
```

默认 `ngram=5`、`threshold=0.3`。纯字符串，不调 LLM，一次评估跑一遍就够。

**为什么 `check_diff` 挡不住**：它只看**字段名**（有没有碰 `dataset` / `metric_logic`），
不看**内容**。把答案写进 `instructions` 不改变任何字段名，但会让分数真的上升。

## check_consistency

```text
improved_ratio = count(candidate_i > baseline_i + epsilon) / n
```

低于 `min_ratio`（默认 0.6）就拒绝——即使均值涨了。

意义：均值是个很脆弱的统计量。48 条不变、2 条暴涨，均值也能涨 0.03。
一致性检查把这批「假改进」挡在门外，同时它也是 TRACE 那套「consistency measurement」
的最小可用版本。

## HDA：增益三段分解

> [Harness-Delta Attribution: Dissecting Gains From Harness Evolution](https://arxiv.org/abs/2610.22466)
> （Ding et al.，Amazon / NYU）——它不提出提案器，而是提出一个**评估协议**：
> 一次 harness 演化带来的分数变化，到底该算谁的。

### 恒等式

```text
T = S(B_cc) − S(B)           # Test-Time Scaling：同一个 harness，只是多给了算力
O = S(E)    − S(E_neutral)   # Overfitting：把「捷径」拆掉后就消失的部分
G = S(E_neutral) − S(B_cc)   # Generalizable：剩下来的

O + T + G = S(E) − S(B)      # 按构造恒等
```

四个对象：

| 符号 | 是什么 |
| --- | --- |
| `B` | baseline harness |
| `E` | 演化后的 harness |
| `B_cc` | **compute-matched** baseline：给 `B` 同样多的推理算力 |
| `E_neutral` | **de-overfit** 变体：把检测到的捷径从 `E` 里去掉 |

### 流程

1. **双侧配对 bootstrap**（逐样本配对，不是比均值）——**不显著就停止归因**。
2. 显著之上，构造 `B_cc` 与 `E_neutral`（两者都需要任务级人工复核）。
3. 报告 `O` / `T` / `G` 三个数，而不是一个 delta。

### 它查出来的「捷径」

- 利用数据集痕迹（string-match 反复出现的答案）
- 从 proposer 那里蒸馏出任务特化知识
- 在合成任务上直接写死代码，**根本不调用 executor LLM**

### 主要结论（4 个 benchmark × 4 个模型 = 16 个设置）

- 多数 search-set 增益落在 **O 或 T**，`G` 常常很小；
- 16 个里有 4 个：训练集选出来的 harness 在 held-out 上**比 baseline 还差**；
- **held-out 也可能共享同样的捷径**——所以「拿留出集验证」本身不足以防过拟合。

### 对本模块的改造

| 原来的打算 | 按 HDA 应该改成 |
| --- | --- |
| `noise_floor` = 一个阈值公式 | **两层**：先做配对显著性检验（不过就停），再用噪声下限卡幅度 |
| 没有「算力对齐」概念 | 新增 compute-matched baseline：`runtime.max_steps` / token 用量必须对齐 |
| `check_leakage` 只查「答案重叠」 | 扩成捷径检测：答案重叠 **+ 没调模型也答对** |

第三条特别值得做，因为信号我们**已经有**：

```python
run.model_calls == ()      # 一次模型调用都没有
report.score_by_metric     # 分数却很高
```

`SampleRun.model_calls` 为空而指标分很高 = 「没调模型也答对了」——这正是论文点名的
「写死代码代替执行器」那种捷径，用现有字段就能查出来，不必先做 LLM 审查。

## 为什么不先实现

三项都要先定「从哪拿数据」：

| 闸 | 依赖 | 现状 |
| --- | --- | --- |
| `noise_floor` | `CalibrationReport.correlation` | ✅ 已有（`evaluation/calibration.py`） |
| `check_leakage` | `EvaluationDataset` 的 `reference` 列 | ✅ 已有 |
| `check_consistency` | 两份 `EvaluationReport` 的逐样本分数 | ✅ 已有（`results[i].metrics`） |

数据处理能力都齐了，缺的只是**口径确认**（阈值定多少、`epsilon` 取什么、
泄漏检查看不看 `user_input`）。所以先定接口、显式 `NotImplementedError`，
避免「看起来检查过了」——静默放行正是本模块要防的东西。

## 相关

- [[evaluation/report]]（`ReportDiff.accepted` 的三个漏口）
- [[evaluation/calibration]]（`noise_floor` 的输入）
- [[rsi/proposer]]（产出候选）
- [[rsi/bounds]]（字段级合法性）
- [[rsi/RSI总览]]（本包 MOC）
