---
tags: [llm, design, router]
所属模块: —（规划中，代码未建）
status: planned
---

# 模型路由设计

> **⏸ 规划中，代码未建。** 为避免空占位文件（只有 docstring 的 `.py`），源码位置暂不建文件；实现时按本文契约落地。

> 对应源码：`src/sec/llm/router.py`（**未建**）

## 职责（先看这个）

**router = 在「主模型」和「小模型」之间选择**。核心推理用主模型，低复杂度辅助场景（摘要、标题）用小模型降本。

```python
router = ModelRouter(main=big_model, small=cheap_model)
router.provider("main")    # 核心推理 → 大模型
router.provider("small")   # 辅助场景 → 小模型（未配置则回退 main）
```

## 核心抽象（重点代码 + 说明）

```python
type ModelTier = Literal["main", "small"]

class ModelRouter:
    def __init__(self, main, small=None): ...
    def provider(self, tier="main"): ...   # small 缺失回退 main
    async def aclose(self): ...            # 关闭两者，id 去重
```

## 关键决策

### 决策 1：双 tier（main / small）

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 单模型 | 所有场景一个模型 | 简单 | 辅助场景也花大模型成本 | 低 |
| B. 双 tier | main + small | 辅助场景降本 | 多一个 provider | 高 |

**选择 B**。

### 决策 2：small 缺失回退 main

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 报错 | small 未配置抛错 | 显式 | 无小模型时辅助场景不可用 | 低 |
| B. 回退 main | 透明降级 | 调用方无需判断 | 降级可能超预期 | 高 |

**选择 B**。

## 参考分析（开源框架）

| 框架 | 参考点 |
| --- | --- |
| **OpenAI Agents SDK** | 多模型路由（Router） |
| **LangChain** | LLM 路由与 fallback |

## 相关

- [[base]]
- [[openai_provider]]
- [[anthropic_provider]]
- [[settings]]
- [[模型总览]]
- [[模型总览]]
