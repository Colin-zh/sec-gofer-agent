---
tags: [evaluation, calibration, judge]
所属模块: src/sec/evaluation/calibration.py
status: implemented
---

# Judge 校准（calibration）

> ✅ **已实现**：`src/sec/evaluation/calibration.py`。
>
> 上游：[[evaluation/dataset]]（样本列）、[[evaluation/metric]]
> 下游：[[rsi/guard]]（`noise_floor` 的依据）、[[evaluation/report]]（结论的可信度）

## 解决什么

指标只会「出分」，从不回答「这个分可不可信」。LLM judge 不是事实真值：
不知道它和人工标签的一致度，`pass_rate` 就只是个数字。

校准 = 拿一批**人工标注**跑同一个指标，算一致度。

## 符号

- `class CalibrationSample` —— 一条标注：`sample` + `gold_value` + `gold_reason` + `annotator`。
- `class CalibrationReport` —— `metric` / `n` / `kind` / `correlation` / `agreement_rate` / `confusion` / `passed` / `skipped`，带 `render()` 与 `strength`。
- `async def calibrate` —— 跑指标出一致度报告。
- `def cohen_kappa` —— 二值用 κ。
- `def pearson` —— 连续用 r。
- `def landis_koch` —— <0.4 差 / 0.4–0.6 中 / 0.6–0.8 好 / >0.8 优。

## 为什么二值用 κ、不用一致率

90% 样本都是 1 时，「全猜 1」也能拿到 90% 一致率，但 κ ≈ 0。

κ 用边缘分布算出「瞎猜也能一致」的基线 `pe`，再扣掉它：

```text
κ = (po - pe) / (1 - pe)
```

一致率会给你假信心；κ 不会。

## 用法

```python
from sec.evaluation import CalibrationSample, calibrate

gold = [
    CalibrationSample(SingleTurnSample(user_input="…", response="…", reference="…"), 1.0),
    ...
]
report = await calibrate(Faithfulness(provider), gold, kappa_threshold=0.6)
print(report.render())    # faithfulness: kappa=0.71（好）· 一致率 0.85 · n=20
```

## 校准集必须与回归集分离

既当考卷又当答案，κ 会虚高。正确顺序是先拆再标注：

```python
train, test = dataset.split(0.2, seed=42)   # ⑧
# → 在 train 上调；在 test 上人工标注 → calibrate(metric, gold)
```

`calibrate()` 自己**不做拆分**——拆分该发生在标注之前。

## 它为什么是 RSI 的关键输入

[[rsi/guard]] 的 `noise_floor` 需要知道「多大的 delta 才可信」：

```text
required_delta = base + scale * (1 - correlation)
```

大多数 harness 只能靠重复采样估噪声；sec 有校准，可以直接把「judge 有多准」
换算成「门槛该多高」。这是 `calibration` 除了报告之外的第二个用途。

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/metric]]（被校准的指标）
- [[evaluation/dataset]]（`split` / `from_rows`）
- [[rsi/guard]]（`noise_floor` 消费 `correlation`）
- [[ragas借鉴规划]]（① 的设计来源）
