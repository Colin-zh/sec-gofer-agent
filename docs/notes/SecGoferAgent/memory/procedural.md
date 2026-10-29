---
tags: [memory, design]
所属模块: src/sec/memory/procedural.py
---

# 程序性记忆设计（L4）

> 对应源码：`src/sec/memory/procedural.py`（P3-3 后置实现）

## 职责（先看这个）

**Procedural = 技能/流程/规则（L4 程序性记忆）**：存「怎么做」（用户画像、SOP、操作流程），生命周期最长（模型生命周期）。type 是 procedure / skill（见 [[记忆总览]]）。

```python
profile = UserProfile(path="USER.md")
blocks = await profile.load(query="客户 A 的偏好")   # → 加载用户画像/规则
```

## 核心抽象（待实现，P3-3）

```python
class UserProfile:
    """用户画像（USER.md）：用户偏好、规则，文件存储。"""
    async def load(self, query: str = "") -> tuple[ProceduralBlock, ...]: ...
```

## 关键决策（预留）

- **文件存储**（USER.md），非向量库——画像/规则是「结构化流程」，不是「语义事实」
- **与 semantic 的区别**：semantic 是「事实」（是什么），procedural 是「规则/流程」（怎么做）

## 相关

- [[记忆总览]]（L4 定位）
- [[项目目录结构]]
