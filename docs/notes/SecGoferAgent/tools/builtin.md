---
tags: [tools, design, builtin]
所属模块: src/sec/tools/builtin/__init__.py
---

# 内置工具集设计

> 对应源码：`src/sec/tools/builtin/__init__.py`

## 职责

提供开箱即用的内置工具，作为 SDK 默认能力底座。

## 核心设计要点

- **候选工具**：网络搜索、代码执行、文件读写、数据库查询等
- **懒加载**：按需导入，避免一次性加载所有依赖
- **可裁剪**：默认注册最小集，其余按需启用
- **统一遵循** [[tool]] 抽象，可被 [[registry]] 装配

## 依赖与关系

- 依赖：[[tool]]
- 被调用：[[registry]]（装配）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
