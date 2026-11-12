---
tags: [apps, server, design, guardrails]
所属模块: apps/server/src/sec_server/approvals.py
status: implemented
---

# 审批规则（「批准并记住」）

> 对应源码：`apps/server/src/sec_server/approvals.py` +
> `apps/server/src/sec_server/api/approval_rules.py`

## 职责

用户点「批准并记住」后，**同一工具**（或同一组参数）不再逐次审批。

这是 **web 比 desktop 强的地方**——desktop 每次都要弹窗。

## 为什么不用 SDK 的 `ExecutionRules`

| 能力 | 是机读的吗 | 用途 |
| --- | --- | --- |
| `ExecutionRules`（`rules/*.md`） | ❌ | **给模型读**的行为规则 |
| `ApprovalPolicy.evaluate()` | ✅ | **给框架读**的放行决策 |

`ExecutionRules` 是 Markdown，方便人/模型理解「这个工作区允许做什么」；
但它不能回答「`write(/tmp/x)` 该不该放行」。所以规则要落在 `ApprovalPolicy` 上。

## 设计

```
RememberedApprovalPolicy   ← 装饰器，包住 ReadOnlyApprovalPolicy
        │
        ├─ 命中已记住的规则 → PolicyDecision(action="allow")
        └─ 否则 → 交回 ReadOnlyApprovalPolicy（read_only 放行，其余 ask）
```

### 关键约束：`evaluate()` 是同步的

```python
class ApprovalPolicy(Protocol):
    def evaluate(self, tool_name, arguments, annotations) -> PolicyDecision: ...
```

**不能在里面 await 数据库**。所以：

| 时机 | 动作 |
| --- | --- |
| 启动 | `ApprovalRuleStore.load()` 全量读进内存 |
| 记住 | **先写内存**（立即生效）+ 再落库 |
| `evaluate` | 只查内存（微秒级） |

「先写内存再落库」的顺序是刻意的：用户点完「记住」，**这一次 run 的后续同类调用**
就该放行；如果先落库（网络/磁盘 IO）再更新内存，中间可能又弹一次审批。

### 两种粒度

| `scope` | 匹配 | 风险 |
| --- | --- | --- |
| `tool` | 只看工具名 | **整个工具放行**（任意参数）——对 `bash` 很危险 |
| `exact` | 工具名 + 参数指纹（排序 JSON） | 只放行那一次的参数，改一个字符就失效 |

前端两个按钮：「批准并记住」（tool，带二次确认）和「只记住这次」（exact）。

**默认不提供「永久放行 `bash`」的快捷路径**——`tool` 级要用户确认一次「所有调用都不再询问」。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/sessions/{sid}/approvals/{tid}/approve` | body 加 `remember: "tool" \| "exact" \| null` |
| `GET` | `/approval-rules` | 列出当前用户已放行的工具 |
| `POST` | `/approval-rules` | 手动加一条（脚本/运维用） |
| `DELETE` | `/approval-rules/{id}` | 撤销 |

**撤销是必需的**：没有撤销，规则只能越积越多，「安全阀」就不存在了。
前端 `/rules` 页列出所有规则，`tool` 级的标黄。

## 表结构

```sql
CREATE TABLE approval_rules (
    id         TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    agent_id   TEXT,              -- NULL = 所有 agent
    tool_name  TEXT NOT NULL,
    args_key   TEXT DEFAULT '',   -- 空 = 整个工具；非空 = 参数指纹
    created_at REAL
);
```

`args_key` 用「按键排序的 JSON」做指纹：稳定、可读（出问题时能直接看出是哪个参数）、
不需要额外哈希。

## 未实现

| 能力 | 状态 |
| --- | --- |
| 写进 `ExecutionRules` 的 markdown（让模型也知道「已授权」） | ⏸ P2 |
| 「记住路径前缀」（`write` 只在 `/tmp/**` 放行） | ⏸ 需要参数模式匹配，P2 再评估 |
| 团队级规则（跨用户共享） | ❌ 规则带 `user_id`，共享是平台的事 |
| 规则过期（N 天后失效） | ⏸ 需要调度，P5 |

## 相关

- [[SecGoferServer/api]]（路由总表）
- [[SecGoferAgent/guardrails/api]]（`ApprovalPolicy` 协议 + `ask` 挂起）
- [[SecGoferWeb/chat]]（审批卡片的三个按钮）
- [[SecGoferAgent/guardrails/policy]]（`ToolCallApproval`）
