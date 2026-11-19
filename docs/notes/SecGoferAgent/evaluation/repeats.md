---
tags: [evaluation, runner, reliability]
所属模块: src/sec/evaluation/runner.py
status: 设计（契约已定，实现随 M-重复采样）
---

# 重复采样：`pass@k` 与 `pass^k`

> 「跑一次过没过」和「跑十次会不会崩」是两件事。这份文档定契约：
> 怎么产生 n 次采样、报告怎么算、哪些组合不允许。

## 1. 两个统计量

| | 回答的问题 | 公式（无偏估计） | 随 k |
| --- | --- | --- | --- |
| **`pass@k`** | 给 k 次机会，**至少一次**成功？ | $1 - \binom{n-c}{k} / \binom{n}{k}$ | k↑ 变宽松 |
| **`pass^k`** | 连续 k 次**每一次**都成功？ | $\binom{c}{k} / \binom{n}{k}$ | k↑ 变严格 |

- `n` = 同一输入的采样次数，`c` = 其中通过次数，`k ≤ n`。
- 用组合数而不是「重跑 k 次看有没有过」，是为了**无偏**（Codex 2021 / τ-bench 2024 的做法）。
- 两者都**不是** `pass_rate`：`pass_rate` 是「一次评估里通过的比例」，这俩是「同一输入的重复采样统计量」。

**必须同时报 `n`**：只写 `pass@10 = 0.8` 而不说 `n=10` 的数字不可比（很多论文就漏了这个）。

## 2. 契约

| # | 规则 | 为什么 |
| --- | --- | --- |
| C1 | `n` 存在样本里（`LLMTestCase.multi_responses`），不是全局参数 | 「同一条样本 n 次」是数据属性；不同样本可以有不同的 n |
| C2 | `evaluate` **只消费** `multi_responses`，自己不跑应用 | 与「evaluate 只评已有产出」的边界一致（见 [[evaluation/runner]]） |
| C3 | 产生 n 次采样由 **`run_eval(..., repeats=n)`** 负责 | 跑应用是驱动层；且每次 repeat 必须**独立 session**，否则第二次开始是「续聊」不是独立尝试 |
| C4 | **`repeats` 与 `cache` 互斥** | 缓存会让 n 次拿到同一结果：`pass^k` 假性 100%，`pass@k` 恒等于 `pass@1` |
| C5 | `k > n` → **报错**，不夹取 | 夹取会给出看似合法、实则无意义的数字 |
| C6 | `n = 1` → 两个统计量都退化为 `pass_rate` | 只有一个样本时，没有「重复」可言 |
| C7 | 逐 case 算 `c/n`，再**按 case 平均** | 直接合并所有 case 的 c 和 n 会被样本数多的 case 带偏 |
| C8 | 报告必须打印 `n` | 见 §1 最后一句 |

## 3. 数据流

```text
goldens（一条输入）
   │  run_eval(agent=..., repeats=3)   ← 独立 session × 3
   ▼
LLMTestCase(user_input=..., multi_responses=(r1, r2, r3))
   │  evaluate(...)                    ← 每条 response 各评一遍
   ▼
CaseEvaluation(repeats=3, repeat_passes=c, metrics=各 repeat 的均值)
   │  report.pass_at_k(3) / report.pass_hat_k(3)
   ▼
pass@3 = 0.83（n=3, 12 样本）· pass^3 = 0.42
```

**`metrics` 怎么表示 n 次的结果**：取各 repeat 的**均值**（`value` 平均），
`passed` 用「本 repeat 内全部 scored 指标都过」判定；`repeat_passes` 是这个 case
在 n 次里通过的次数。

**所以 `passed_cases` 永远是「样本数」，不是「次数」。** 1 条 golden × `repeats=3`
→ `passed 1/1 cases`，跟 3 无关。报告在 `repeats > 1` 时会写 `cases`，
并在统计行里给 `runs c/n`（整次通过数 / 总采样数）。

⚠️ 一个必须知道的细节：**`passed` 是按均值判的**。3 次里 2 过 1 崩、阈值 0.6 时，
均值 0.67 ≥ 0.6 → `passed 1/1 cases`，但 `pass^3 = 0`。这种「过但不可靠」的情况，
报告会额外提示：

```text
pass@3 1.00 · pass^3 0.00  （n=3；pass@1 = 0.67；runs 2/3，有 repeat 未过 → 上面的 passed 是**按 case 均值**算的）
```

要看**可靠性**就用 `pass^k`；要看**能力**用 `pass@k`；`passed_cases` 只回答「有几个样本过了」。

## 4. API

```python
# 产生：跑 3 次（每次独立 session）
filled = await run_eval(goldens, agent=agent, settings=settings, repeats=3)
print(filled.samples[0].multi_responses)      # 3 个 response

# 评分：每条 response 各评一遍
report = await aevaluate(filled, metrics=[AnswerAccuracy(threshold=0.8)])

report.pass_at_k(1)      # = pass_rate（退化）
report.pass_at_k(3)      # 至少一次成功
report.pass_hat_k(3)     # 连续三次都成功（可靠性）
report.repeats           # 实际采样次数（报告必须显示）
```

`render()` 在有重复采样时多一行：

```text
dataset: refund   passed 9/12   ...   repeats 3
pass@1 0.75 · pass@3 0.92 · pass^3 0.58      ← 括号里带 n=3
```

## 5. 什么时候值得花钱

| 场景 | 用哪个 |
| --- | --- |
| 上线前的质量闸门 | `pass_rate`（n=1 足够） |
| 判断「多试几次能不能做出来」 | `pass@k`（k≥3，Agent/代码生成） |
| 判断「生产上会不会偶发翻车」 | `pass^k`（k=3~5，工具型 agent） |
| RSI 里判断改动是否真的提升 | **两者一起看**：`pass@k` 涨而 `pass^k` 跌 = 更爱钻空子 |

成本：**线性 × n**。n=5 + 10 个样本 × 3 个 LLM 指标 = 150 次调用。

## 6. 不做的事

- 不做「自动重试直到通过」（那是 `Remedy` 的活，语义不同：它是纠错，不是采样）。
- 不做 `k` 的自动选择（`k` 是你要回答的问题，不是库能替你定的）。
- 不把 `pass@k` 塞进 `Metric`（它不是指标：不按单样本打分，而是对一组采样做统计）。

## 相关

- [[evaluation/runner]]（`evaluate` / `run_eval` 的分工）
- [[evaluation/report]]（报告字段与配置摘要行）
- [[evaluation/dataset]]（`multi_responses` 列）
- [[evaluation/calibration]]（判官可信度——`pass@k` 的前提是判定本身稳定）
- [[rsi/RSI总览]]（改动的收益要区分「能力」与「可靠性」）
