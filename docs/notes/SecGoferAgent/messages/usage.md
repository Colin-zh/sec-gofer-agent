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

## 相关

- [[message]]（AssistantMessage.usage 字段）
- [[base]]（complete 返回的 AssistantMessage 自带 Usage）
- [[metrics]]（累计 token / 成本）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
