---
tags: [tools, design, builtin]
所属模块: src/sec/tools/builtin/__init__.py
---

# 内置工具集设计

> 对应源码：`src/sec/tools/builtin/__init__.py`（P2 补齐）

## 职责（先看这个）

**builtin = 开箱即用的内置工具**，作为 SDK 的默认能力底座。全部遵循 [[tool]] 抽象（`@tool` 装饰器 + 类型注解生成 schema）。

## 候选工具

| 工具 | 用途 | 注解 |
| --- | --- | --- |
| `read` | 读文件 | read_only |
| `ls` | 列目录 | read_only |
| `write` | 写文件 | destructive |
| `edit` | 编辑文件 | destructive |
| `grep` | 内容搜索 | read_only |
| `find` | 查找文件 | read_only |
| `bash` | 执行命令 | destructive |

## 关键设计

- **懒加载**：按需导入，避免一次性加载所有依赖
- **可裁剪**：默认注册最小集，其余按需启用
- **注解明确**：`read_only`（可并行、免审批）vs `destructive`（需审批），供 [[hooks]] 的 tool_call 事件判断

## P 阶段

- **P1**：先做 `read` / `ls`（read 类，闭环 demo 够用）
- **P2+**：补齐 write / edit / grep / bash

## 参考分析（开源框架）

| 框架 | 参考点 |
| --- | --- |
| **pi**（开源） | 内置工具集（read/write/edit/bash 等文件与命令工具） |

## 相关

- [[tool]]
- [[registry]]
- [[hooks]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
