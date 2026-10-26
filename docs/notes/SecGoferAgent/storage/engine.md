---
tags: [storage, design, core]
所属模块: src/sec/storage/engine.py
---

# 异步数据库引擎设计

> 对应源码：`src/sec/storage/engine.py`

## 职责

负责 SQLAlchemy 异步引擎与连接池的创建、配置与生命周期管理。

## 核心设计要点

- **异步引擎**：`create_async_engine`，默认 aiosqlite，可换 PostgreSQL 等
- **连接池**：并发、超时、回收配置
- **生命周期**：启动建表、关闭释放，与 [[runner]] 生命周期绑定
- **配置来源**：数据库 URL 等从 [[settings]] 读取

## 依赖与关系

- 依赖：[[settings]]、SQLAlchemy
- 被依赖：[[models]]、[[session_store]]、[[checkpoint_store]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
