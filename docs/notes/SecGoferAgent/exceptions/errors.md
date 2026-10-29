---
tags: [exceptions, design]
所属模块: src/sec/exceptions/errors.py
---

# 异常体系设计

> 对应源码：`src/sec/exceptions/errors.py`

## 职责

定义 SDK 统一异常层级，便于调用方精确捕获与错误分类。

## 核心设计要点

- **基类**：`SecError`，统一错误码与消息格式
- **领域异常**：
  - 模型错误（[[base]] 调用失败、限流、超时）
  - 工具错误（[[tool]] 执行失败、schema 不符）
  - 存储错误（[[engine]] 连接、读写失败）
  - 护栏拦截（[[input_filter]] / [[output_filter]] 阻断）
- **重试语义**：区分可重试（限流/超时）与不可重试（参数错误）
- **友好提示**：错误信息面向开发者可读，附错误码

## 依赖与关系

- 被依赖：所有模块（统一错误出口）

## 相关

- [[Sec-Gofer-Agent架构]]
- [[Sec-Gofer-Agent架构]]
