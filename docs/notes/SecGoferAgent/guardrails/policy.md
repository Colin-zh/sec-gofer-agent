---
tags: [guardrails, design, safety, hitl]
所属模块: src/sec/guardrails/policy.py
---

# 审批与安全策略设计

> 对应源码：`src/sec/guardrails/policy.py`

## 职责

定义危险操作的人工审批（HITL）规则与放行策略。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class PolicyDecision:
    action: Literal["allow", "ask", "deny"]
    reason: str = ""

class ApprovalPolicy(Protocol):
    def evaluate(self, tool_name: str, arguments: dict, annotations: ToolAnnotations) -> PolicyDecision: ...
```

## 关键决策

### 决策 1：危险操作分级（按权限等级）

| 等级 | 说明 | 策略 |
| --- | --- | --- |
| 安全 | 只读、无副作用 | 直接放行 |
| 危险 | 写文件、执行命令、网络请求 | **审批挂起（ask）** |
| 禁用 | 明确禁止 | 直接拒绝（deny） |

**审批触发**：危险工具（如 bash/文件写入）在 tool_call 事件被拦截，置 [[state]] 为 `waiting_input`，等人工确认。

### 决策 2：放行策略（白名单 / 一次 / 会话级）

| 策略 | 说明 |
| --- | --- |
| 白名单 | 指定工具永不放行审批 |
| 一次授权 | 本次调用放行，下次再问 |
| 会话级授权 | 本次会话内放行 |

### 决策 3：超时默认拒绝

审批挂起超时，默认拒绝（deny），防止无限挂起。

## 参考分析

| 框架 | 审批 | 借鉴点 |
| --- | --- | --- |
| **pi** | policy（tool_call 审批，Block 决策） | 危险工具审批、Block 返回 |
| **OpenAI Agents SDK** | guardrails + HITL | 人工确认（HITL） |

## 依赖与关系

- 依赖：[[tool]]、[[state]]、[[errors]]
- 被调用：[[guard]]（input/output 两个实例）、[[loop]]

## 对应实现

> `src/sec/guardrails/policy.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 12 | `class PolicyDecision` | 审批决策。 |
| 19 | `class ApprovalPolicy` | 危险操作审批策略。 |
| 27 | `class ReadOnlyApprovalPolicy` | 默认策略：read_only 工具放行，非 read_only 工具审批（ask）。 |

## 相关

- [[护栏总览]]
- [[护栏总览]]
