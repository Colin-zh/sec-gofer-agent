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
3. **复用运行时**：内部直接调 [[runtime/runner|Runner]]，不重写执行循环
4. **失败不中断**：单个 case 异常记为 `status="error"`，继续跑
5. **产物收集**：`result.messages` / `result.model_calls` / `result.session_totals`

## 关键决策

### 目标接口与代码讲解

```python
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True, slots=True)
class CaseOutcome:
    case_id: str
    run_id: str
    manifest_id: str
    status: Literal["succeeded", "error", "cancelled"]
    error_code: str | None
```

这是目标契约，不是当前实现。每个 case 使用独立 run 和 session，但可共享 store 连接池；`manifest_id` 固定被测 Agent、工具、技能和知识版本，避免评估期间后台更新影响比较。评估默认不将测试输入写入生产用户记忆，启用学习时使用隔离 scope 和独立维护策略。

可预期单例执行失败保存为 error，仍保留具体异常分类；全局取消、数据集格式错误和基础设施初始化失败应向调用方传播，不用“所有 case 失败”掩盖配置错误。验收固定版本重跑、并发上限、取消传播、评估记忆隔离、成功率分母及错误 case 的用量保留。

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
