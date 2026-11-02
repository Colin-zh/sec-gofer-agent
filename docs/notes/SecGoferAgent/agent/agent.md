---
tags: [agent, design, core]
所属模块: src/sec/agent/agent.py
---

# Agent 基类设计

> 对应源码：`src/sec/agent/agent.py`

## 职责

定义所有 Agent 的统一抽象基类，约定「输入 → 执行 → 输出」的契约，
支持单 Agent、ReAct、Planner 等多种策略的扩展。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class AgentContext:
    session: Any = None          # 会话（子 agent 可隔离）
    trace_id: str | None = None

@dataclass(frozen=True, slots=True)
class Agent:
    """Agent = 模型 + 能力配置（对齐 OpenAI Agents SDK / LangChain 的「模型 + 配置」）。

    一个 Agent 持有「它能做什么」的全部配置；run 是执行接口。
    """
    name: str                                # 可读名（交接目标 / 工具暴露用）
    instructions: str                        # 系统指令（system prompt）
    model: ModelProvider                     # 模型
    tools: tuple[ToolSpec, ...] = ()         # 工具（函数 / MCP / handoff，统一 ToolSpec）
    handoffs: tuple[Agent, ...] = ()         # 可交接的其他 Agent（运行时作为 tool 暴露）
    skills: tuple[Skill, ...] = ()           # 技能（可发现、渐进加载，复用 [[procedural]] 的 SkillSource）
    memory: Memory | None = None             # 记忆门面（[[记忆总览]]）
    guardrails: tuple[Guardrail, ...] = ()   # 护栏（[[护栏总览]]，P4 预留）
    output_type: type | None = None          # 结构化输出（可选）

    async def run(self, task: str, context: AgentContext) -> AgentResult: ...
```

> **能力列表**：tools（函数/MCP）、handoffs（其他 Agent）、skills（可发现指令）都是 Agent 的「能力」；run 时模型基于 instructions + 这些能力决定「做什么」。

## 关键决策

### 决策 1：Agent 是「配置对象」，非纯 Protocol

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 纯 Protocol | 只约定 run 接口 | 任意实现 | 能力（tools/handoffs/skills）无处体现 |
| B. 配置对象 + run | dataclass 持有能力列表 + run 接口 | 能力显式、可组合 | 类更具体 |

**选择 B**。对齐 OpenAI Agents SDK（Agent = 配置对象）与 LangChain（Model + Harness）：Agent 持有「能做什么」，run 是接口。

### 决策 2：handoffs 作为 tool 暴露（对齐 OpenAI）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. handoffs 独立通道 | 交接走独立机制 | 明确 | 与工具机制重复 |
| B. handoffs = tool | 交接目标暴露为 `transfer_to_<name>` 工具 | 模型自主选择、统一机制 | 需工具转换 |

**选择 B**。模型把「交接」当「调用工具」处理（`transfer_to_refund_agent`），交接目标 Agent 用 `handoff_description`（名称/能力描述）暴露给模型。

### 决策 3：tools 统一 ToolSpec（函数 / MCP / handoff）

函数、MCP 工具、交接目标都收敛为 [[tool]] 的 ToolSpec，run 时统一注入；MCP 是「工具来源」之一，不是 Agent 的独立能力。

### 决策 4：skills 复用 procedural（渐进加载）

Agent 的「技能」复用 [[procedural]] 的 SkillSource：发现名称/描述、按需加载正文，不默认全部常驻注入（对齐 Microsoft Agent Skills 与 [[记忆总览]] 的技能加载策略）。

## 参考分析

| 框架 | Agent 设计 | 借鉴点 |
| --- | --- | --- |
| **OpenAI Agents SDK** | Agent = name + instructions + model + tools + handoffs + guardrails + output | 配置对象、handoffs 作为 tool |
| **LangChain** | Agent = Model + Harness（prompt + tools + middleware） | 模型 + 配置的组合 |
| **Microsoft Agent Framework** | 模型 + 能力（tools/skills/MCP/context） | skills 渐进加载、MCP 工具 |

## 依赖与关系

- 依赖：[[loop]]（执行循环）、[[planner]]（规划）、[[base]]（模型）、[[session]]（会话）
- 被调用：[[runner]]（编排）、[[subagent]]（委派）

## 相关

- [[运行总览]]
- [[运行总览]]
