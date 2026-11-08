---
tags: [orchestration, design, handoff]
所属模块: src/sec/orchestration/handoff.py
---

# 交接（Handoff）

> 对应源码：`src/sec/orchestration/handoff.py`（🔨 P4 待实现）。

## 目标接口与代码讲解

以下为目标契约示例，尚非当前可导入 API：

```python
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True, slots=True)
class HandoffRequest:
    binding_id: str
    reason: str
    context_mode: Literal["summary", "selected", "full"]

@dataclass(frozen=True, slots=True)
class HandoffTransition:
    run_id: str
    source_agent_revision: str
    target_agent_revision: str
    action_id: str
    expected_run_version: int
```

`binding_id` 指向已解析的绑定，不是任意模型提供的 Agent ID。转移记录保存源/目标精确版本及动作身份，`expected_run_version` 防止旧状态覆盖新状态。上下文策略受绑定和权限约束；`full` 不等于允许读取目标无权访问的全部历史。

Runtime 先解析目标、校验权限、预算和上下文，再提交活动 Agent 与转移记录。若转移由模型工具调用触发，消息适配必须给该工具调用合法的协议确认结果；“不返回专家业务结果”不等于“不闭合 tool_call/tool_result”。随后目标用自己的 instructions、工具和 Cognition 绑定继续执行，源 Agent 不恢复主导权。

### 恢复与验证边界

- 目标解析失败：保留源 Agent，明确报告失败，不提交半次转移。
- 结果提交与检查点必须遵守 [[runtime/checkpoint]]；观测事件不能成为唯一转移记录。
- 允许合法循环，但绑定 `max_handoffs` 与总预算，不依赖模型自行退出。
- 验证审批等待后恢复、目标权限撤销、同名绑定冲突、转移提交前后崩溃、工具消息协议闭合、源工具不泄漏至目标。

下列原始设计说明保留语义比较；其中“直接改 prompt 后 continue”的草图由上述持久转移契约替代。

## 职责（先看这个）

**控制权转移**：当前 agent 把后续处理交给另一个 agent，**同一 session、对话延续**。

```python
refund = Agent(name="refund", instructions="你是退款专员……")
reception = Agent(
    name="reception",
    instructions="接待用户；涉及退款时移交给退款专员",
    handoffs=(refund,),
)
```

模型调用 `transfer_to_refund` → `reception` 不再继续，`refund` 接手绑定允许的上下文；完整历史不是默认授权。

## 与 Subagent 的区别（核心）

| | Subagent | **Handoff** |
| --- | --- | --- |
| 控制权 | 主 agent 保留 | **转移给目标 agent** |
| 工具结果 | 返回内容给主 agent | **不返回**（换 agent 继续） |
| session | 独立 | **同一个** |
| 模型视角 | 「我调了个工具」 | 「我现在是另一个 agent 了」 |
| 实现 | 包装成 Tool | **改 loop 的 instructions/tools** |

> **反模式**：把 handoff 实现成「返回一段文本的普通工具」——模型仍以为自己是 reception，交接等于没发生。

## 核心机制

### 1. handoffs 暴露为工具

```python
# Agent.handoffs=(refund,)  →  模型可见工具：
ToolSpec(
    name="transfer_to_refund",
    description="移交给退款专员：处理退款申请、退款进度查询",
    parameters={"type": "object", "properties": {...}}
)
```

### 2. loop 检测交接调用

```python
# loop.py 内（改动约 60 行）
if tool_use.name.startswith("transfer_to_"):
    target = handoff_map[tool_use.name]
    current_prompt = target.instructions
    current_registry = registry_of(target.tools)
    current_agent = target.name
    await bus.dispatch(Event.handoff(from_agent=..., to_agent=...))
    continue          # 旧草图；目标须先闭合工具消息协议并提交转移
```

### 3. 事件

| 事件 | 字段 |
| --- | --- |
| `handoff` | `from_agent` / `to_agent` / `reason`（可选） |

供 [[progress]] / [[tracing]] / [[logging]] 消费。

## 关键决策（含方案对比）

### 决策 1：不返回工具结果，而是换 agent 继续

| 方案 | 结果 |
| --- | --- |
| 返回文本（当普通工具） | ❌ 模型仍以为自己是原 agent，交接形同虚设 |
| **提交控制转移后换 instructions/tools** | ✅ 目标使用授权历史继续推理，协议确认不等于业务结果返回 |

### 决策 2：同一 session，不新建

交接是「同一对话换人」，历史必须连续（客服转接场景）。新建 session 会丢上下文。

### 决策 3：允许多次交接，但记录链路

A → B → C 可以；每次都 dispatch `handoff` 事件，形成审计链。

**防循环**：需要 `max_handoffs` 上限（默认 5），超限则返回错误给模型。

### 决策 4：交接后原 agent 的 tools 被替换

不是「叠加」——新 agent 用它自己的能力集。否则会出现「退款专员能调用接待 agent 的工具」这种越权。

## loop 需要的改动

| 改动 | 说明 |
| --- | --- |
| `system_prompt` / `registry` 变为可变 | 交接时替换 |
| 检测 `transfer_to_*` 工具 | 不进正常工具执行路径 |
| `HookContext.agent` 记录当前 agent | 进度 / 日志 / trace 能标注「谁在跑」 |
| `max_handoffs` 计数 | 防无限交接 |

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OpenAI Agents SDK** | `handoffs=[agent]` → 自动暴露 `transfer_to_<name>`；交接后新 agent 接管 |
| **LangGraph** | 条件边（conditional edge）实现路由；本质是节点切换 |
| **Microsoft Agent Framework** | Agent 间移交（handoff）与 Workflow 路由区分 |

## 相关

- [[agent]]（`handoffs` 字段）
- [[subagent]]（语义对照）
- [[loop]]（需要改动的执行循环）
- [[progress]]（交接后进度里的 agent 名）
- [[编排总览]]（四种模式对照）
