---
tags: [memory, design]
所属模块: src/sec/memory/procedural.py
---

# 程序性记忆设计（Procedural）

> 对应源码：`src/sec/memory/procedural.py`（P3-3 后置实现）

## 职责（先看这个）

**Procedural = 如何做（Procedural 程序记忆）**，分两部分：

| 部分 | 内容 | 存储 |
| --- | --- | --- |
| 隐式 | 模型权重中的技能（reasoning/语言能力） | ❌ 不存储（模型本身） |
| 显式 | runbook / workflow / prompt 模板 / 工具调用序列 | ✅ 存储 + 检索 |

本 store 管「显式」部分（任务流程/策略的配方），type 是 procedure / skill（见 [[记忆总览]]）。

```python
profile = UserProfile(path="USER.md")
blocks = await profile.load(query="客户 A 的偏好")   # → 加载用户画像/规则
```

## 核心抽象（待实现，P3-3）

```python
@dataclass(frozen=True)
class ProceduralBlock:
    content: str          # 流程/策略内容
    type: Literal["procedure", "skill"]  # 内容标签
    scope: str = "default"

class ProceduralStore:
    async def add(self, block: ProceduralBlock) -> str: ...
    async def search(self, query, *, top_k) -> tuple[ProceduralHit, ...]: ...
```

> 显式 Procedural 的载体：runbook（操作手册）、workflow（工作流）、prompt 模板、工具调用序列——统一以 `ProceduralBlock`（text + type）存储，复用 [[vector_store]] 检索。

## 关键决策（预留）

- **显式 + 隐式分离**：隐式（模型权重技能）不存储；显式（流程/策略）存储 + 检索
- **存储载体**：显式流程统一 `ProceduralBlock`（text + type），复用 [[vector_store]]（不是单独文件存储）
- **与 semantic 的区别**：semantic 是「事实」（是什么，可判对/错），procedural 是「流程」（怎么做，可执行）

## 相关

- [[记忆总览]]（Procedural 定位）
