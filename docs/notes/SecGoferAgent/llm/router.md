---
tags: [llm, design, router]
所属模块: src/sec/llm/router.py
---

# 模型路由设计

> 对应源码：`src/sec/llm/router.py`
> 参考 sec-main `providers/router.py` 的双 tier 设计，**仅作思路参考**。

## 职责

在 main / small 两个模型 tier 之间路由。main 负责核心推理，small 处理低复杂度辅助场景（如摘要、标题生成）。

## 核心抽象

```python
type ModelTier = Literal["main", "small"]

class ModelRouter:
    def __init__(
        self,
        main: ModelProvider,
        small: ModelProvider | None = None,
    ) -> None: ...

    @property
    def main(self) -> ModelProvider: ...

    @property
    def small(self) -> ModelProvider | None: ...

    def provider(self, tier: ModelTier = "main") -> ModelProvider: ...

    async def aclose(self) -> None: ...
```

## 关键设计

### tier 回退

```python
def provider(self, tier: ModelTier = "main") -> ModelProvider:
    if tier == "small" and self._small is not None:
        return self._small
    return self._main   # small 未配置时透明回退 main
```

`small` 未配置时，所有 `small` 请求透明降级到 `main`——保证辅助场景在无小模型时可用。

### 生命周期

`aclose()` 关闭 main 与 small；同一实例（`id()` 去重）只关闭一次，避免 main/small 指向同一 provider 时重复关闭。

## 设计决策表

| 决策 | 理由 |
| --- | --- |
| 双 tier（main/small） | 核心推理与辅助场景分开，辅助场景用便宜小模型降本 |
| small 缺失回退 main | 无小模型时透明降级，调用方无需判断 |
| id 去重关闭 | 防止同一 provider 被关两次 |

## 演进 roadmap

| 特性 | 时机 |
| --- | --- |
| 按规则/成本/可用性动态路由 | P3 |
| 失败时跨 tier fallback | P4 |

## 相关

- [[base]]
- [[openai_provider]]
- [[anthropic_provider]]
- [[settings]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
