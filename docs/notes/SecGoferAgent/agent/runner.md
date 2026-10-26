---
tags: [agent, design, runner]
所属模块: src/sec/agent/runner.py
---

# 单次运行编排器设计

> 对应源码：`src/sec/agent/runner.py`

## 职责

将 Agent、模型、工具、会话组装起来，管理一次完整运行的生命周期。

## 核心设计要点

- **组装职责**：注入 [[base]]、工具集、[[session]]、[[settings]] 到 [[agent]]
- **生命周期**：初始化 → 执行 [[loop]] → 收尾 → 错误处理 → 返回结果
- **错误处理**：统一捕获并转换为 [[errors]] 中的领域异常
- **观测挂钩**：在关键阶段发出 [[tracing]] 事件与 [[metrics]] 指标

## 依赖与关系

- 依赖：[[agent]]、[[loop]]、[[session]]、[[settings]]、[[errors]]
- 被调用：SDK 顶层入口 `sec/__init__.py`

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
