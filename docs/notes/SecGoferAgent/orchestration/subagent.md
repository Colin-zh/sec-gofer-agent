---
tags: [orchestration, design]
所属模块: src/sec/orchestration/subagent.py
---

# 子 Agent 委托设计

> 对应源码：`src/sec/orchestration/subagent.py`

## 职责

将子任务委派给独立 [[agent]] 执行并回收结果，支持并行与隔离上下文。

## 核心设计要点

- **委派**：把子任务连同最小上下文交给子 Agent
- **隔离上下文**：子 Agent 拥有独立 [[session]]，避免污染主会话
- **并行**：多个子任务并发执行，汇总结果
- **结果回收**：标准化子 Agent 返回，回填主流程
- **预算控制**：限制子 Agent 的步数/token，防止失控

## 依赖与关系

- 依赖：[[agent]]、[[runner]]、[[session]]
- 被调用：[[workflow]]、[[handoff]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
