---
tags: [memory, design, rag]
所属模块: src/sec/memory/long_term.py
---

# 长期记忆设计

> 对应源码：`src/sec/memory/long_term.py`

## 职责

基于向量库/RAG 的持久化记忆，负责知识写入、相似检索与跨会话复用。

## 核心设计要点

- **写入**：将知识/结论向量化后持久化，带元信息（来源、时间、会话）
- **检索**：按语义相似度召回，配合过滤与重排
- **跨会话复用**：不同 [[session]] 共享，形成知识沉淀
- **可选后端**：向量库可插拔（本地向量/远程服务），与 [[engine]] 解耦

## 依赖与关系

- 依赖：[[base]]（生成 embedding）、[[engine]]（持久化）
- 被调用：[[agent]]、[[planner]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
