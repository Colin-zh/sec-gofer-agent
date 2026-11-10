---
tags: [cognition, design, shared]
所属模块: src/sec/cognition/block.py
---

# block（行为正文原语）

> 对应源码：`src/sec/cognition/block.py`（135 行）

## 职责

放**被 procedural 与 skills 共用**的正文加载原语，避免两个子包互相 import。

| 对象 | 用途 |
| --- | --- |
| `ProceduralCategory` | `"user_preference"` / `"execution_rule"` / `"skill"` |
| `ProceduralBlock` | 一份正文快照（名称 / 正文 / 分类 / 来源 / content_hash） |
| `PLATFORM_SCOPE` | 平台级仓库 scope（`"platform"`），所有用户共享只读 |
| `HasUserId` | 只要求 `user_id` 的上下文协议（`ProceduralContext` 结构性满足） |
| `validate_repository_scope()` | 平台级放行；用户级仓库必须与运行身份匹配 |
| `_file_stamp` / `_strip_frontmatter` / `_block` / `_read_text` / `_read_block` / `_repository_path` / `_read_repository_block` | 正文读取的私有无状态函数 |

## 关键决策：为什么单独一个模块

`ProceduralBlock` 同时被两条路径产出：

```
cognition/procedural/   → UserProfile / ExecutionRules 产出 execution_rule / user_preference 块
cognition/procedural/skills/       → SkillSource 产出 skill 块
```

放在任一边都会形成循环：`procedural → skills → procedural`。

`HasUserId` 同理：`SkillSource.validate_context` 需要校验仓库归属，但又不能导入
`ProceduralContext`（在 `procedural/contract.py`）。

## 与其他模块的关系

```
block（本文）
  ↑                    ↑
skills/            procedural/
（产出 skill 块）    （产出 rule / preference 块）
```

## 对应实现

> `src/sec/cognition/block.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 29 | `class HasUserId` | 只要求 `user_id` 的上下文协议（`ProceduralContext` 结构性满足）。 |
| 39 | `def validate_repository_scope` | 平台级放行；用户级仓库必须与运行身份匹配。 |
| 48 | `class ProceduralBlock` | 一次加载的完整正文快照，不复制辅助脚本或执行它们。 |

## 相关

- [[cognition/procedural/skills/技能总览]]
- [[cognition/procedural/程序记忆总览]]
- [[cognition/记忆总览]]
