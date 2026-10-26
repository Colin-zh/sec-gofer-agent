---
tags: [agent, design, planner]
所属模块: src/sec/agent/planner.py
---

# 规划策略设计

> 对应源码：`src/sec/agent/planner.py`

## 职责

定义任务规划接口，提供多种规划策略，供主循环决定「下一步做什么」。

## 核心设计要点

- **策略接口**：`plan(state, history) -> next_action`
- **单步策略**：直接由模型决定下一步（原生 ReAct）
- **多步拆解**：先拆子任务再逐步执行
- **反思式规划**：失败后基于反馈重规划
- **可插拔**：通过注册表/工厂切换策略

## 依赖与关系

- 依赖：[[base]]（推理）、[[message]]（上下文）
- 被调用：[[loop]]、[[agent]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
