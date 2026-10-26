---
tags: [tools, design, core]
所属模块: src/sec/tools/tool.py
---

# 工具抽象设计

> 对应源码：`src/sec/tools/tool.py`

## 职责

定义工具的标准化结构，支持从函数签名自动生成 schema。

## 核心设计要点

- **标准结构**：名称、描述、JSON Schema 参数、执行函数
- **schema 自动生成**：从 Python 类型注解生成 JSON Schema（借助 jsonschema）
- **执行协议**：同步/异步执行，返回结构化结果
- **元信息**：工具分类、权限等级（供 [[policy]] 审批判断）

## 依赖与关系

- 被依赖：[[registry]]、[[loop]]、[[base]]（函数调用）
- 关联：[[policy]]（审批）、[[builtin]]、[[mcp]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
