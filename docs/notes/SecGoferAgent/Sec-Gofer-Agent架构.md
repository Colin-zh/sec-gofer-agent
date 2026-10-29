---
tags: [architecture, moc, glossary]
---

# Sec-Gofer-Agent 架构

> 一个通用 Agent SDK，把「LLM + 工具 + 状态 + 编排」做成可复用基础设施。
> 本文是项目总架构（顶层 MOC）：分层架构 + 模块导航 + 核心机制 + 术语。内部双链只链接各模块 MOC。

## 一、分层架构

```mermaid
flowchart TB
    subgraph App["应用层"]
        UI["Web / CLI / 服务端"]
    end
    subgraph Orch["编排层"]
        WF["工作流"]
        MA["多 Agent / Subagent"]
        HITL["Human-in-the-loop"]
    end
    subgraph Core["核心层"]
        Loop["Agent Loop 主循环"]
        LLM["LLM 抽象层"]
        Ctx["上下文管理"]
    end
    subgraph Cap["能力层"]
        Tools["工具"]
        Skills["技能"]
    end
    subgraph Mem["记忆层 & 状态"]
        SM["短期记忆"]
        LM["长期记忆"]
        State["状态机"]
    end
    subgraph Infra["基础设施"]
        Obs["可观测性"]
        Sec["安全护栏"]
        Conf["配置"]
    end
    App --> Orch --> Core --> Cap
    Core --> Mem
    Infra -.贯穿.-> Orch
    Infra -.贯穿.-> Core
```

## 二、模块导航（一级子文件夹 → MOC）

| 模块 | 目录 | MOC | 职责 |
| --- | --- | --- | --- |
| 运行时 | `agent/` | [[运行总览]] | Agent 基类、主循环、事件、上下文、编排 |
| 模型层 | `llm/` | [[模型总览]] | chat 模型协议 + 厂商实现 + 向量化 |
| 消息 | `messages/` | [[消息总览]] | 内容块、消息角色、用量 |
| 会话 | `session/` | [[会话总览]] | 会话树 + 状态机 |
| 存储 | `storage/` | [[存储总览]] | 关系型 + 向量两种存储 |
| 检索 | `retrieval/` | [[检索总览]] | 重排 / 关键词 / 混合检索 |
| 工具 | `tools/` | [[工具总览]] | 工具定义、注册、MCP |
| 记忆 | `memory/` | [[记忆总览]] | 长期记忆（L2-L4）+ 知识库 |
| 护栏 | `guardrails/` | [[护栏总览]] | 输入输出过滤 + 审批 |
| 观测 | `observability/` | [[观测总览]] | 日志、指标、追踪 |
| 编排 | `orchestration/` | [[编排总览]] | 交接、子代理、工作流 |
| 配置 | `config/` | [[settings]] | 集中配置 |
| 异常 | `exceptions/` | [[errors]] | 统一异常 |
| 工具函数 | `utils/` | [[utils]] | 通用函数 |

## 三、核心机制

### 1. 主循环（plan → act → observe → reflect）

```mermaid
flowchart LR
    A["接收任务"] --> B["推理"]
    B --> C["选择/调用工具"]
    C --> D["执行"]
    D --> E["观察结果"]
    E --> F{"完成？"}
    F -- 否 --> B
    F -- 是 --> G["产出结果"]
```

双层循环：外层 turn（用户消息→完整响应），内层 step（模型↔工具）。详见 [[运行总览]]。

### 2. 断点续跑（树 = checkpoint）

会话树实时建树（每条消息 append 落盘 = 增量存档），失败不丢；恢复 = 检测 FAILED + 重新调模型。详见 [[会话总览]] 核心机制。

### 3. 记忆分层（L1-L4）

```
L1 Working（窗口内）→ session 树 + 上下文压缩
L2 Episodic / L3 Semantic / L4 Procedural（窗口外）→ 长期记忆
```

详见 [[记忆总览]]。

## 四、术语（执行粒度 + 观测概念）

### 执行粒度（纵向层级，包含关系）

```
session（会话）→ run（运行）→ turn（轮次）→ step（步骤）→ tool call（工具调用）
```

| 粒度 | 定义 | 生命周期 |
| --- | --- | --- |
| session | 跨多次 run 的会话树 | 跨 run |
| run | 一次 `run()` 调用 | 单次 |
| turn | 一次「用户消息→完整响应」 | 外层循环 |
| step | 一次「模型调用→工具执行」 | 内层循环 |
| tool call | 一次工具执行 | step 内 |

### 观测概念（横切维度，与执行层级正交）

| 术语 | 定义 | 视角 |
| --- | --- | --- |
| trajectory | agent 的执行轨迹（思考→行动→观察） | 「干了什么」内容 |
| trace | 一次操作的追踪记录（耗时、调用关系） | 「花了多久」性能 |
| span | trace 内的一个操作单元 | 性能最小单元 |

## 五、主流 SDK 参考

| SDK | 核心概念 | 特点 |
| --- | --- | --- |
| LangChain / LangGraph | Chain / Graph | 组件化 + 图编排 |
| OpenAI Agents SDK | Agent / Handoff / Guardrail / Session | 轻量、强 handoff |
| Anthropic Claude Agent SDK | Agent / Tools / Subagents / MCP | MCP 原生 |
| Google ADK | Agent / Tool / Session / Memory | 多语言、生产级 |
| Microsoft AutoGen | 多 Agent 对话 / Kernel | 多智能体协作 |

## 相关

- [[运行总览]] [[模型总览]] [[消息总览]] [[会话总览]] [[存储总览]]
- [[检索总览]] [[工具总览]] [[记忆总览]] [[护栏总览]] [[观测总览]] [[编排总览]]

<!-- 注：sec_agent_harness / pi_agent_loop / rag 对应 docs/diagrams 下的 excalidraw 图表，可视需要建立文字笔记 -->
