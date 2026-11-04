---
tags: [evaluation, design]
所属模块: src/sec/evaluation/scorer.py
---

# 评分器

> 对应源码：`src/sec/evaluation/scorer.py`（占位，未实现）。

## 职责（先看这个）

把「一次运行结果」判定成 `Score`。

## 设计要点

| 评分器 | 判定方式 | 适用 |
| --- | --- | --- |
| `ExactMatch` | 与 `expected` 完全相等 | 结构化输出、固定答案 |
| `Contains` | 包含关键片段 | 自然语言回答 |
| `Regex` | 正则匹配 | 格式约束 |
| `ToolCallScorer` | 是否调用了指定工具（可校验参数） | 行为约束（不需要精确文本） |
| `LLMJudge` | 模型按 rubric 打分 | 主观质量（语气、完整性） |

```python
@dataclass(frozen=True, slots=True)
class Score:
    case_id: str
    passed: bool
    value: float = 0.0        # 0~1，规则式可用比例
    reason: str = ""
```

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 统一 `Score` | ✅ | 报告层无需区分评分器类型 |
| LLM 评分用 `CallKind` 标记 | 建议加 `evaluation.judge` | 与主对话成本分离（复用 [[calls]] 机制） |
| 不做指标聚合（忠实度/相关性） | ⏸ | RAGAS 式指标依赖检索上下文，等 retrieval 评估成熟再加 |

## 相关

- [[评估总览]]
- [[report]]
- [[calls]]（LLM 评分记账）
