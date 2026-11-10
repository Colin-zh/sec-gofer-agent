---
tags: [guardrails, design]
所属模块: src/sec/guardrails/guard.py
---

# Guard 门面设计

> 对应源码：`src/sec/guardrails/guard.py`

## 职责（先看这个）

**Guard = 护栏门面**（对齐 Guardrails AI 的 `Guard().use(...)`）：组合多个 [[validator]]，`validate(text)` 依次执行。

```python
input_guard = Guard().use(SecretsPresent, on_fail="reject").use(ValidLength, max=8000)
result = await input_guard.validate(user_text)
```

## 核心抽象（重点代码 + 说明）

```python
class Guard:
    def __init__(self, validators: Sequence[Validator] = ()) -> None: ...
    def use(self, validator: Validator, on_fail: OnFailAction = "reject", **config) -> "Guard": ...
    async def validate(self, text: str) -> ValidationResult:
        # 依次执行 validator，任一失败按 on_fail 处理（返回首个失败结果）
```

## 关键决策

### 决策 1：Input Guard / Output Guard 是两个实例（非两个类）

Guard 类型是「中性」的，不区分输入/输出；`input_guard` / `output_guard` 是两个实例，差别在「validator 组合 + on_fail 动作 + 接入点」。

| | input_guard | output_guard |
| --- | --- | --- |
| validator | 注入/格式/超长 | 密钥/PII/有害内容 |
| on_fail | 偏 reject | 偏 fix/refrain |
| 接入点 | `Event.INPUT` | `Event.MESSAGE_END` |

### 决策 2：任一失败即返回（短路）

`validate` 依次执行 validator，第一个失败的 validator 决定结果（短路），不继续后续检查。

## 对应实现

> `src/sec/guardrails/guard.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 10 | `class Guard` | 护栏门面（对齐 Guardrails AI 的 Guard().use(...)）。 |

## 相关

- [[validator]]（被组合的 validator）
- [[builtins]]（内置 validator）
- [[护栏总览]]（导航 + hook 接入）
