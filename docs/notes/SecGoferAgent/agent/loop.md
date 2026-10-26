---
tags: [agent, design, loop]
所属模块: src/sec/agent/loop.py
---

# Agent 主循环设计

> 对应源码：`src/sec/agent/loop.py`

## 职责

实现 `plan → act → observe → reflect` 的 ReAct 执行循环，
驱动模型推理、选择工具、执行工具并回填结果。

## 核心设计要点

- **循环结构**：推理 → 工具调用 → 观察 → 反思，直到命中停止条件
- **中间结果产出**：支持流式产出中间步骤，便于 [[tracing]] 追踪
- **停止条件**：任务完成标记 / 步数上限 / token 预算 / 护栏中断
- **工具回填**：工具结果以标准 [[message]] 回填上下文，供下一步推理

## 依赖与关系

- 依赖：[[base]]（推理）、[[tool]]（工具调用）、[[message]]（消息）
- 被调用：[[agent]]、[[runner]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
