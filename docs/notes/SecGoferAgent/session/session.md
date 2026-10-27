---
tags: [session, design]
所属模块: src/sec/session/session.py
---

# 会话设计

> 对应源码：`src/sec/session/session.py`（P2 实现）
> 精华版：只记决策与关键机制。

## 职责

会话 = 一次 Agent 运行的生命周期单元，承载消息历史、状态、持久化。

## 关键决策

### 决策：会话历史用树形结构，而非线性列表

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 线性列表 | 消息按时间 append | 简单 | 无法从历史某点重新生成 / 分支 | 低 |
| B. 树（branch） | 每条 entry 有 id + parentId | 支持分支、fork、clone | 树结构 + active branch 管理复杂 | 高 |

**选择 B**。代价：树结构 + active branch 管理；收益：从历史某点继续（新分支）、fork、clone、压缩摘要。

## 参考分析：pi session tree

- **意图**：会话历史组织
- **优势**：树形结构支持分支 / 继续 / fork；active branch 提供下一次请求的历史
- **劣势**：树管理复杂（P1 用不上）
- **适配性**：P2 复用「树形结构 + active branch」；P1 暂用线性列表

## 实现关键机制

- 消息 / 事件组成树，entry 有 id + parentId
- active branch = 当前节点到根的路径，提供下一次请求的历史
- 从历史某点继续 → 新分支；fork / clone → 复制历史到新会话
- compaction 插入 summary entry（替换后续请求的旧消息，原始保留在树中）

## P 阶段

- **P2 实现**（有状态 / 会话持久化时）

## 相关

- [[state]]
- [[session_store]]
- [[runner]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
