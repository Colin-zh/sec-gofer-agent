---
tags: [guardrails, design, safety, hitl]
所属模块: src/sec/guardrails/policy.py
---

# 审批与安全策略设计

> 对应源码：`src/sec/guardrails/policy.py`

## 职责

定义危险操作的人工审批（HITL）规则与放行策略。

## 核心设计要点

- **危险操作分级**：按 [[tool]] 的权限等级划分风险
- **审批触发**：高危操作前挂起，置 [[state]] 为 `waiting_input`
- **放行策略**：白名单、一次授权、会话级授权
- **审计**：审批记录留存，供合规回溯
- **超时**：审批挂起超时的默认拒绝策略

## 依赖与关系

- 依赖：[[tool]]、[[state]]、[[errors]]
- 被调用：[[input_filter]]、[[output_filter]]、[[loop]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
