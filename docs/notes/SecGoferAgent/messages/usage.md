---
tags: [messages, design, usage]
所属模块: src/sec/messages/usage.py
---

# 用量类型设计

> 对应源码：`src/sec/messages/usage.py`

## 职责（先看这个）

**Usage = 一次模型调用的「账单」**：用了多少 input/output token、缓存了多少、花了多少钱。

```python
usage = Usage(input_tokens=100, output_tokens=50)
usage.total_tokens  # 150
```

它挂在 `AssistantMessage.usage` 上，被 provider 构造、metrics 统计、loop 累计。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0    # 缓存命中
    cache_write_tokens: int = 0   # 缓存写入
    reasoning_tokens: int = 0     # 思维链 token
    cost_usd: float | None = None # 成本（分项后置）

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens
```

- `frozen + slots`：不可变 + 省内存（每轮模型调用都产生一个 Usage）
- 缓存/推理字段默认 0，成本分项后置

## 关键决策

### 决策：Usage 独立成叶子模块

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 放 message.py | 与消息同处 | 少一个文件 | message 承担用量职责 | 低 |
| B. 放 llm 层 | 用量来自模型调用 | 语义接近 | message → llm 循环 import | 低 |
| C. 独立 usage.py | 叶子模块 | 无循环，职责清晰 | 多一个文件 | 高 |

**选择 C**。Usage 被 provider 构造、metrics 读取、loop 累计，独立成叶子无循环依赖。

> `StopReason` 是 `Literal` 别名（运行时即字符串），主要作消息字段标注，留在 [[message]] 而非拆到这里。

## 诚实质量原则（`None` = 未报告）

| 值 | 语义 |
| --- | --- |
| `None` | provider **未报告**该字段（不推测为 0） |
| `0` | provider **明确报告**为 0（如「没有缓存」） |

- `Usage.reported`：任一 token 字段非 None → provider 确实报了用量；
- `Usage.total_tokens`：input/output 都未报告时返回 `None`（而不是 0）；
- `Usage.attempts`：实际 provider 请求次数（`1` = 一次成功，`>1` = 重试过）；`retries = attempts - 1`；
- session 级 totals **只汇总已报告字段**（`(x or 0)`），是「已报告部分之和」，不是「全部真实消耗」。

> 对齐 sec-main 的 `TraceMetricsAccumulator`：不推测未返回的账单数据。

## 对应实现

> `src/sec/messages/usage.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 15 | `class Usage` | 模型调用产生的 token 用量与成本。 |
| 59 | `class SessionTotals` | 会话累计用量（跨 run 持久化，只汇总 provider 已报告字段）。 |

## 相关

- [[message]]（AssistantMessage.usage 字段）
- [[base]]（complete 返回的 AssistantMessage 自带 Usage）
- [[metrics]]（累计 token / 成本）
- [[消息总览]]
- [[消息总览]]
