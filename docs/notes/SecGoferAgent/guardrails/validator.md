---
tags: [guardrails, design, validator]
所属模块: src/sec/guardrails/validator.py
---

# Validator 协议设计

> 对应源码：`src/sec/guardrails/validator.py`

## 职责（先看这个）

**Validator = 单一风险的检查器**（对齐 Guardrails AI 的 validator）。每个 validator 检查「一种风险」，被 [[guard]] 组合。

```python
validator = SecretsPresent()
result = await validator.validate("api_key=sk-1234567890abcdef")
# → ValidationResult(passed=False, reason="检测到密钥")
```

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class ValidationResult:
    passed: bool                # 是否通过
    reason: str = ""            # 失败原因
    fixed: str | None = None    # OnFailAction.FIX 时的修复后文本
    on_fail: OnFailAction = "reject"  # 失败时的建议动作

OnFailAction = Literal["reject", "fix", "refrain", "noop"]

class Validator:
    """validator 基类（对齐 Guardrails AI 的 validator_base.Validator）。"""
    async def validate(self, text: str, **config) -> ValidationResult:
        raise NotImplementedError   # 子类实现

    @staticmethod
    def _pass() -> ValidationResult: ...     # 便捷构造：通过
    @staticmethod
    def _fail(reason, fixed=None, on_fail="reject") -> ValidationResult: ...  # 便捷构造：失败
```

## 关键决策

### 决策 1：OnFailAction 四种失败动作

| 动作 | 含义 | hook 映射 |
| --- | --- | --- |
| `reject` | 阻断（拒绝） | `Block(reason)` |
| `fix` | 修复（脱敏/清洗后放行） | 返回修复后文本（替换） |
| `refrain` | 克制（模型克制不输出） | 替换为「无法回答」 |
| `noop` | 忽略（记录但不干预） | `None`（放行） |

### 决策 3：Validator 用基类（继承），非 Protocol

对齐 Guardrails AI 的 `validator_base.Validator`：validator 通过「继承」实现，`_pass` / `_fail` 提供便捷结果构造；「可复用通用逻辑」比「纯接口约定」更实用。

## 四维 tags（validator 元数据，供按维度选择）

每个 validator 声明四维 tags（对齐 Guardrails Hub 的 validator 分类）：

| 维度 | 枚举 | 含义 |
| --- | --- | --- |
| `use_cases` | chatbots / customer_support / structured_data / rag / codegen / summarization / text2sql | 适用用例 |
| `risk_categories` | formatting / etiquette / jailbreaking / data_leakage / code_exploits / invalid_code / factuality | 缓解风险 |
| `infra` | ml / na / llm / rules | 基础设施 |
| `content_types` | string / list / sql / code / integer / object / float | 内容类型 |

> 空 `use_cases` = 通用（不限定用例）；按维度选择 validator 的查询能力后置。

## 对应实现

> `src/sec/guardrails/validator.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 35 | `class ValidationResult` | 校验结果（失败时带建议动作 on_fail）。 |
| 44 | `class Validator` | validator 基类（对齐 Guardrails AI 的 validator_base.Validator）。 |

## 相关

- [[guard]]（组合 validator）
- [[builtins]]（内置 validator 实现）
- [[护栏总览]]（导航）
