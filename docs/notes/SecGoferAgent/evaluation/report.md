---
tags: [evaluation, design]
所属模块: src/sec/evaluation/report.py
---

# 评估报告

> 对应源码：`src/sec/evaluation/report.py`（占位，未实现）。

## 职责（先看这个）

把一批 `Score` + 运行产物汇总成报告。

## 设计要点

```python
@dataclass(frozen=True, slots=True)
class Report:
    dataset: str
    total: int
    passed: int
    failed_cases: tuple[str, ...]      # 失败 case id
    total_tokens: int
    total_cost_usd: float
    duration_ms: float
    scores: tuple[Score, ...]
```

输出两种形态：

- `render_text()`：人读（CI 日志）
- `to_dict()`：结构化（前端 / 趋势对比）

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 是否做基线对比 | ⏸ | 需要存储历史报告；先做单次报告 |
| 是否阻塞 CI | ✅ 提供 `passed == total` 判定 | 最直接的回归门禁 |

## 相关

- [[评估总览]]
- [[scorer]]
