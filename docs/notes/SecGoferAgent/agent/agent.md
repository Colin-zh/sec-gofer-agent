---
tags: [agent, design, core]
所属模块: src/sec/agent/agent.py
---

# Agent 基类设计

> 对应源码：`src/sec/agent/agent.py`

## 职责

定义所有 Agent 的统一抽象基类，约定「输入 → 执行 → 输出」的契约，
支持单 Agent、ReAct、Planner 等多种策略的扩展。

## 核心设计要点

- **统一接口**：`run(task, tools, context) -> result`，屏蔽策略差异
- **生命周期钩子**：`prepare / run / stop`，供 [[runner]] 与中间件注入逻辑
- **组合优于继承**：Agent 持有 [[base]] 模型、工具集与记忆，而非硬编码
- **可配置策略**：通过注入 [[planner]] 切换不同规划方式

## 依赖与关系

- 依赖：[[loop]]（执行循环）、[[planner]]（规划）、[[base]]（模型）、[[session]]（会话）
- 被调用：[[runner]]（编排）、[[subagent]]（委派）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
