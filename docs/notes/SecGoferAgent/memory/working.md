---
tags: [memory, design]
所属模块: src/sec/memory/working.py
---

# 工作记忆设计

> 对应源码：`src/sec/memory/working.py`

## 职责

保存任务执行过程中的中间状态（草稿、计划、临时结论），供单次任务内各步骤共享。

## 核心设计要点

- **草稿区**：暂存尚未定稿的产出
- **计划区**：存放 [[planner]] 的任务拆解与进度
- **结论区**：记录已确认的中间结论，避免重复推理
- **作用域**：仅单次运行内有效，随 [[session]] 结束而释放

## 依赖与关系

- 被调用：[[loop]]、[[planner]]、[[agent]]
- 关联：[[short_term]]（长期对话）、[[checkpoint_store]]（可选持久化）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
