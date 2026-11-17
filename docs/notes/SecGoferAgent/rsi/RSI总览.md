---
tags: [rsi, moc]
所属模块: src/sec/rsi/
---

# RSI 总览

递归自我改进（Recursive Self-Improvement）的 outer loop：**改什么 → 能不能改 → 改完留不留**。

它**不测量**。测量在 [[evaluation/评估总览]]；它只负责把「一个 agent 优化另一个 agent」这件事做对。

## 三个旋钮

| 旋钮 | 模块 | 答的问题 | 状态 |
| --- | --- | --- | --- |
| 改什么 | [[rsi/proposer]] | 候选从哪来（反思 / 历史 / 归纳 / 轨迹） | default 已实现，其余 9 个登记 |
| 能不能改 | [[rsi/bounds]] | 这个字段允许动吗（stage / pinned / meta） | ✅ |
| 改完留不留 | [[rsi/guard]] | 这点提升是真的吗（噪声 / 泄漏 / 一致性 / **HDA 三段分解**） | ⬜ 接口已定 |

## 标准循环

```text
① 冻结考卷（benchmark / judge / 指标逻辑，ALWAYS_PINNED）
② 快照基线（harness/loader.py::save）
③ 提案（proposer：一轮一处改动）
④ 闸门（bounds.check_diff 字段级 + guard 内容级）
⑤ 评估（evaluation.evaluate，冻态重跑）
⑥ 选择（report.diff + guard.noise_floor）
⑦ 写回 + 下一轮
```

## 四条不变量（做不到就不是 RSI，是自欺）

1. **考卷不可改** —— `ALWAYS_PINNED = {guardrails, judge_model, dataset, metric_logic}`。
2. **评估要冻态** —— 候选在干净 session 里跑，不吃上一版记忆。
3. **可回滚** —— 每次改动前有快照。
4. **可归因** —— 一轮只改一处，否则分数涨了也不知道是谁的功劳。

失败案例里 90% 是这四条没守住，不是算法不够聪明。

## 代码

```text
src/sec/rsi/
├── bounds.py      HarnessBounds（mutable/pinned/stage）+ check_diff 三态
├── optimize.py    Loss（方向显式）+ GeneticOptimizer（受 bounds 约束的搜索）
├── proposer.py    Proposer 协议 + TOOLKITS 登记（10 个工具包）
└── guard.py       noise_floor / check_leakage / check_consistency（预留）
```

依赖方向单向：`rsi → evaluation` + `rsi → harness`；`evaluation` 不认识 `rsi`。

## 相关

- [[rsi/bounds]]（实验边界与三态判定）
- [[rsi/proposer]]（10 个工具包与提案器协议）
- [[rsi/guard]]（三道判定闸 + HDA 增益三段分解）
- [[evaluation/评估总览]]（测量侧）
- [[evaluation/calibration]]（judge 可信度 → 噪声下限的依据）
- [[ragas借鉴规划]]（③ 指标 prompt 的优化器）
- [[harness]]（`AgentDefinition` / `FIELD_PATHS`）
- [[Sec-Gofer-Agent架构]]
