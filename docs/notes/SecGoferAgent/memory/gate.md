---
tags: [memory, design, rag]
所属模块: src/sec/memory/gate.py
---

# 记忆门控设计

> 对应源码：`src/sec/memory/gate.py`（P3 实现）

## 职责（先看这个）

**MemoryGate = 检索门控**：用 LLM 判断「这个输入需不需要检索记忆」+ 提炼检索 query。**不是每次都检索**，省 token 和检索成本。

```python
gate = MemoryGate(provider)
decision = await gate.decide("查一下我的订单")   # → (retrieve=True, query="订单状态")
decision = await gate.decide("你好")             # → (retrieve=False, query="")
```

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True)
class MemoryGateDecision:
    retrieve: bool       # 要不要检索
    query: str           # 提炼后的检索 query（不需要时为空）

class MemoryGate:
    def __init__(self, provider: ModelProvider, *, enabled: bool = True): ...
    async def decide(self, user_text: str) -> MemoryGateDecision:
        # LLM 判断：这个输入需要记忆吗？需要的话检索什么？
        # 返回 JSON {retrieve: bool, query: str}
```

## 关键决策

### 决策：gate 门控（LLM 判断），而非每次都检索

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 每次都检索 | 每次模型调用前都检索 | 不漏 | 简单问候也检索，浪费 |
| B. gate 门控（sec-main） | LLM 判断要不要检索 + 提炼 query | 省成本、query 精准 | 多一次 LLM 调用 |

**选择 B**。用轻量 prompt 判断「需不需要记忆」，不需要则跳过整个检索流程。

## 参考分析

| 框架 | 门控 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | MemoryGate（LLM 判断 + 提炼 query） | 门控 |

## 相关

- [[retriever]]（gate 通过后调检索）
- [[api]]（门面内部组装 gate）
- [[记忆总览]]（组件导航）
- [[项目目录结构]]
