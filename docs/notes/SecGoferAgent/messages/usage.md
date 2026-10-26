---
tags: [usage, design, core]
所属模块: src/sec/messages/usage.py
---

# 用量类型设计

> 对应源码：`src/sec/messages/usage.py`

## 职责

定义模型调用产生的 token 用量与成本（`Usage`），被 message、llm、observability 等多模块引用，本身不依赖任何业务模块（**叶子模块**）。

## 为什么独立

- `Usage` 是**运行时类**，被 provider 构造、metrics 读取、loop 累计，跨多个模块
- 若放 `llm/base.py`，会导致 `message.py → llm/base.py` 循环 import
- 「用量/计费」是独立领域，独立成叶子模块消除循环依赖

> 注：原 `StopReason` 与 `Usage` 曾共处 `types.py`，后拆分——`StopReason` 是 `Literal` 类型别名（运行时即字符串），主要作 `AssistantMessage` 字段标注，已归回 [[message]]。

## 核心类型

### 用量 `Usage`

```python
@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float | None = None   # 成本分项后置

    @property
    def total_tokens(self) -> int: ...
```

## 引用关系

被以下模块引用：

| 模块 | 用途 |
| --- | --- |
| [[message]] | `AssistantMessage.usage` 字段类型 |
| [[base]] | `complete()` 返回类型的组成部分 |
| [[openai_provider]] / [[anthropic_provider]] | 解析 provider 响应，构造 `Usage` |
| [[metrics]] | 累计 token、统计成本 |
| [[loop]] | token 预算判断、会话累计 |

不依赖任何业务模块。

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
- [[message]]
