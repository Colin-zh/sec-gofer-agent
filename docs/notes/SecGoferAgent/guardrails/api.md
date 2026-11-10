---
tags: [guardrails, design, api, loop]
所属模块: src/sec/guardrails/api.py
---

# Guardrails API 设计

> 把 32 个 validator + policy（HITL）接入 agent 循环，复用 hook 事件系统。对应源码（规划）：
> `src/sec/guardrails/api.py`（门面）、`src/sec/guardrails/builtins/tool_call_approval.py`（工具审批 validator）。

## 职责（先看这个）

**Guardrails 门面 = 配置驱动的护栏开关 + 路由**：

1. 用户用「配置层」（`ValidatorConfig` / map / `PRESETS` 模板）声明式描述护栏：哪些 validator + 挂载点（on）+ 失败动作（on_fail）+ 外部参数（params）。
2. validator 用类属性 `on` 声明默认挂载点，配置可覆盖；一个 validator 可挂多个事件。
3. `Guardrails.from_config()/from_preset()` 把配置实例化（provider 统一注入 LLM 式），`register(bus)` 按 `on` 路由到 handler。
4. policy（工具审批）建模为 `on = (Event.TOOL_CALL,)` 的 validator，`ask` 决策触发 `SessionStatus` 状态迁移（`RUNNING → WAITING_INPUT`）。

## 能力清单

| 能力 | 实现 |
| --- | --- |
| `Validator` 四维 tags + `on` 挂载点 | `validator.py`（`use_cases` / `risk_categories` / `infra` / `content_types` / `on`） |
| `on_fail` 作为类属性 | `validator.py`：`reject` / `fix` / `refrain` / `noop` / `ask` |
| `Guardrails` 门面（路由 + register） | `api.py` |
| `ToolCallApproval`（工具审批策略） | `builtins/tool_call_approval.py` |
| `ValidatorConfig` + `from_config` / `from_preset` | `api.py` + `PRESETS` |
| 审批挂起（`WAITING_INPUT` + 队列 + `approve`/`deny`） | `runner.py` 的 `approve()` / `deny()` |

