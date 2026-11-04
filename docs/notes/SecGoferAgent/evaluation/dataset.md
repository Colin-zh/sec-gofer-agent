---
tags: [evaluation, design]
所属模块: src/sec/evaluation/dataset.py
---

# 评估数据集

> 对应源码：`src/sec/evaluation/dataset.py`。

## 职责（先看这个）

定义用例与其组织方式。

```python
Case(id="aml-001", task="查客户 A123 的风险等级", expected="中风险")
Dataset(name="aml-smoke", cases=(...))
```

## 核心抽象

```python
@dataclass(frozen=True, slots=True)
class Case:
    id: str
    task: str
    expected: str | None = None        # 可空 = 只检查行为约束（如「必须调用工具」）
    metadata: dict[str, Any] = ()      # 评分器需要的额外信息

@dataclass(frozen=True, slots=True)
class Dataset:
    name: str
    cases: tuple[Case, ...] = ()
```

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| `expected` 允许为空 | ✅ | 很多用例只关心「是否调用了工具 / 是否触发护栏」，不需要精确文本 |
| `metadata` 用 dict | ✅ | 评分器各不相同，避免为每种评分器加字段 |
| 不在 SDK 内置数据集加载 | ⏸ | YAML/JSON 加载属应用层；SDK 只给类型 |

## 相关

- [[评估总览]]
- [[scorer]]
