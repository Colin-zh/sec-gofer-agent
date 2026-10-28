---
tags:
  - agent
  - sdk
  - architecture
  - ai
created: 2026-10-26
---

# 通用 Agent SDK 架构

> 一个通用的 Agent SDK 本质上是把 **「LLM + 工具 + 状态 + 编排」** 这四件事做成可复用的基础设施。

## 总览

从内到外，一个通用 Agent SDK 通常呈现为**分层架构**：

```mermaid
flowchart TB
    subgraph App["应用层 Application"]
        UI["Web / CLI / 桌面 / 服务端"]
    end

    subgraph Orch["编排层 Orchestration"]
        WF["工作流 Workflow"]
        MA["多 Agent / Subagent"]
        HITL["Human-in-the-loop"]
    end

    subgraph Core["核心层 Core"]
        Loop["Agent Loop 主循环"]
        LLM["LLM 抽象层"]
        Ctx["上下文管理"]
    end

    subgraph Cap["能力层 Capability"]
        Tools["工具 Tools"]
        Skills["技能 Skills"]
        SO["结构化输出"]
    end

    subgraph Mem["记忆层 Memory & State"]
        SM["短期记忆"]
        LM["长期记忆"]
        State["状态机"]
    end

    subgraph Infra["基础设施 Cross-cutting"]
        Obs["可观测性"]
        Sec["安全与护栏"]
        Conf["配置系统"]
        Runtime["运行时"]
    end

    App --> Orch --> Core --> Cap
    Core --> Mem
    Infra -.贯穿.-> Orch
    Infra -.贯穿.-> Core
    Infra -.贯穿.-> Cap
```

## 核心主循环（Agent Loop）

Agent 运行的核心是一个循环：

```mermaid
flowchart LR
    A["接收任务"] --> B["推理 Reasoning"]
    B --> C["选择/调用工具"]
    C --> D["执行 Execute"]
    D --> E["观察结果 Observe"]
    E --> F{"完成？"}
    F -- 否 --> B
    F -- 是 --> G["产出结果"]
```

即 `plan → act → observe → reflect` 的循环，支持中间结果产出，直到任务完成或命中停止条件。

---

## 1. 核心抽象（Core Abstractions）

- **Agent 抽象**：统一的 Agent 接口/基类，支持单 Agent、ReAct 循环、Planner 等不同策略
- **模型抽象层（Model Abstraction）**：屏蔽底层差异，一套接口对接 OpenAI / Anthropic / Gemini / 本地模型，支持模型切换、fallback、路由
- **工具抽象（Tool）**：标准化的工具定义（名称、描述、JSON Schema 参数、执行函数）、函数调用（function calling）协议
- **消息/上下文管理**：统一的消息类型（system / user / assistant / tool），token 计算与上下文窗口裁剪、压缩

## 2. 执行与编排（Execution & Orchestration）

- **执行循环**：`plan → act → observe → reflect` 的主循环，支持中间结果产出
- **多 Agent 编排**：子 Agent 委托（Subagent）、handoff、并行/流水线、投票/评审模式
- **工作流/图编排**：用 DAG / 状态机定义复杂流程，支持条件分支与循环
- **异步与并行**：并发执行、后台任务、超时与取消

## 3. 工具生态（Tool Ecosystem）

- **内置工具**：网络搜索、代码执行、文件读写、浏览器操作、数据库等
- **MCP 支持**：接入 Model Context Protocol，复用外部工具服务
- **自定义工具注册**：简单易用的注册 API + 自动 schema 生成
- **权限与沙箱**：工具白名单、危险操作审批、隔离执行环境

## 4. 状态与持久化（State & Persistence）

- **会话管理**：会话的创建、存储、恢复
- **记忆系统**：
  - 短期记忆：当前会话的对话历史
  - 长期记忆：向量库 / RAG、用户画像
  - 工作记忆：任务执行过程中的中间状态
- **断点续跑**：会话树实时落盘（每条消息即增量存档）+ FAILED 状态检测，失败后从树恢复，见 [[session]] 核心机制

## 5. 可观测性与安全（Observability & Safety）

- **追踪与日志**：完整的调用链追踪（trace/span）、OpenTelemetry 集成
- **监控**：token 用量、成本统计、延迟、成功率
- **护栏（Guardrails）**：输入输出过滤、敏感信息检测、内容安全
- **人机协作（HITL）**：关键操作前的人工审批/确认机制

## 6. 集成与扩展（Integration & Extensibility）

- **中间件/生命周期钩子**：before/after 每个阶段的 hook，方便注入逻辑
- **插件机制**：可插拔的能力扩展
- **配置管理**：集中式配置 + 环境变量 + 运行时覆盖

## 7. 运行时能力（Runtime Capabilities）

- **流式输出（Streaming）**：SSE / WebSocket，token 级实时返回
- **结构化输出**：约束 JSON / Pydantic / 类型安全的响应解析
- **错误处理与重试**：限流、退避重试、超时、降级
- **代码执行沙箱**：安全的远程/本地代码执行环境

## 8. 跨平台与交付（Cross-platform & Delivery）

- **多语言 SDK**：至少 Python / TypeScript，理想情况共享协议
- **多运行时**：服务端、CLI、浏览器/边缘
- **部署目标**：可嵌入到 Web 服务、无服务器函数、桌面应用

---

## 主流 SDK 参考

| SDK | 核心概念 | 特点 |
| --- | --- | --- |
| LangChain / LangGraph | Chain / Graph | 组件化 + 图编排 |
| OpenAI Agents SDK | Agent / Handoff / Guardrail / Session | 轻量、强 handoff |
| Anthropic Claude Agent SDK | Agent / Tools / Subagents / MCP | MCP 原生 |
| Google ADK | Agent / Tool / Session / Memory | 多语言、生产级 |
| Microsoft AutoGen / Semantic Kernel | 多 Agent 对话 / Kernel | 多智能体协作 |

## 相关笔记

- [[术语表]] —— 粒度/观测术语统一基准
- [[项目目录结构]] —— 源码结构与设计文档导航（MOC）

<!-- 注：sec_agent_harness / pi_agent_loop / rag 对应 docs/diagrams 下的 excalidraw 图表，可视需要建立文字笔记 -->
