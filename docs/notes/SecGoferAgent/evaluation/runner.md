---
tags: [evaluation, design]
所属模块: src/sec/evaluation/runner.py
---

# 评估执行器

> 对应源码：`src/sec/evaluation/runner.py`（占位，未实现）。

## 职责（先看这个）

批量跑 `Dataset.cases`，产出每个用例的运行结果（消息、usage、trace）供评分。

## 设计要点

1. **会话隔离**：每个 case 用独立 `session_id` + 独立 `store`（避免历史污染）
2. **并发控制**：`asyncio.Semaphore(max_concurrency)`，默认 4
3. **复用运行时**：内部直接调 [[runner|Runner]]，不重写执行循环
4. **失败不中断**：单个 case 异常记为 `status="error"`，继续跑
5. **产物收集**：`result.messages` / `result.model_calls` / `result.session_totals`

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 并发 vs 串行 | 并发（有上限） | 评估动辄几十上百 case；但需避免限流 |
| 是否复用 observability | ✅ | usage/latency 直接来自 `RunResult`，不重复打点 |
| 是否记 trace | 可选 | 失败 case 保留 trace 便于排查 |

## 相关

- [[评估总览]]
- [[dataset]]
- [[scorer]]
- [[runner]]（被测运行时）
