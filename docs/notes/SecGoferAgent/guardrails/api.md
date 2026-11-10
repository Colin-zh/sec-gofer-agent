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

## 现状与改动点

| 改动点 | 现状 | 目标 |
| --- | --- | --- |
| `Validator` | 四维 tags（use_cases/risk_categories/infra/content_types） | 加 `on` 字段（挂载点，tuple 多值） |
| `on_fail` | validate 返回 `result.on_fail`（失败动作） | 作为类属性声明（像 use_cases 那样）+ 加 `ask`（挂起审批） |
| Guard 门面 | `validate(text)` 短路 | 加 `Guardrails` 门面（路由 + register） |
| policy | 独立 `ApprovalPolicy` | 封装为 `ToolCallApproval` validator |
| 配置层 | 无（`use()` 链式代码拼装） | `ValidatorConfig` + `from_config(map)` + `from_preset` 模板 |
| 审批挂起 | `WAITING_INPUT` 状态已预留 | 接入状态迁移 + 审批队列 + approve/deny |

## 核心抽象（重点代码 + 说明）

### 1. `Validator.on`：挂载点（tuple 多值，直接复用 `Event` 门面）

```python
# validator.py
from sec.runtime.hooks import Event  # 复用 runtime/hooks.py 的 Event 门面（无环，见决策 2）

OnFailAction = Literal["reject", "fix", "refrain", "noop", "ask"]  # 加 ask


class Validator:
    use_cases: tuple[UseCase, ...] = ()
    risk_categories: tuple[RiskCategory, ...] = ()
    infra: tuple[InfraRequirement, ...] = ()
    content_types: tuple[ContentType, ...] = ()
    on: tuple[str, ...] = (Event.MESSAGE_END,)  # 挂载点，默认输出校验
    on_fail: OnFailAction = "reject"           # 默认失败动作（类属性声明，_fail 自动取）
```

32 个 validator 的 `on` 声明：

| on 声明                              | validator                                                                                                                                             |
| ---------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| `(Event.MESSAGE_END,)`（默认）         | ValidJSON / ValidSQL / ValidHTML / ValidLength / ValidRange / ValidChoices / ValidURL / ValidFormatting 类 / 事实性类（LogicCheck/LLMCritic/ProvenanceLLM）… |
| `(Event.INPUT,)`                   | PromptInjectionDetector / DetectJailbreak / UnusualPrompt / BanList / ProfanityFree                                                                   |
| `(Event.INPUT, Event.MESSAGE_END)` | DetectPII / SecretsPresent（输入输出都查）                                                                                                                    |
| `(Event.TOOL_CALL,)`               | ToolCallApproval                                                                                                                                      |

### 3. 配置层 + `Guardrails` 门面：`from_config` / `from_preset` + 路由 + register

```python
@dataclass
class ValidatorConfig:
    """单个 validator 的声明式配置（用户接口）。"""
    validator: str                          # 类名，如 "ContainsString"
    on: tuple[str, ...] | None = None       # 覆盖类默认挂载点
    on_fail: OnFailAction | None = None     # 覆盖类默认失败动作
    params: dict[str, Any] = field(default_factory=dict)  # 外部参数（substring/min/max/banned_words/...）


# 内置配置模板（preset）：命名的配置列表，用户套用 + overrides 覆盖
PRESETS: dict[str, list[dict]] = {
    "input_safety": [
        {"validator": "PromptInjectionDetector", "on": ["input", "before_provider_request"]},
        {"validator": "DetectJailbreak", "on": ["input", "before_provider_request"]},
        {"validator": "DetectPII", "on": ["input", "message_end", "tool_result"]},
        {"validator": "BanList", "params": {"banned_words": []}},
    ],
    "output_json": [
        {"validator": "ValidJSON"},
        {"validator": "ValidLength", "params": {"max": 1000}},
    ],
    "sql_guard": [
        {"validator": "ValidSQL"},
        {"validator": "ExcludeSQLPredicates"},
    ],
}

# 用户声明式配置（不再 use() 拼装）
guardrails = Guardrails.from_config(
    [
        {"validator": "ContainsString", "params": {"substring": "hello"}},
        {"validator": "ValidLength", "on": ["message_end"], "params": {"min": 10, "max": 100}},
    ],
    provider=llm,   # LLM 式 validator 统一注入
)

# 套用模板 + 覆盖参数（"preset.validator.param" 路径）
guardrails = Guardrails.from_preset(
    "input_safety", "output_json",
    overrides={"BanList.banned_words": ["实际禁词"], "output_json.ValidLength.max": 2000},
    provider=llm,
)
```

```python
# guardrails/api.py
class Guardrails:
    def __init__(self, provider: ModelProvider | None = None, policy: ApprovalPolicy | None = None):
        self.provider = provider
        self._validators: list[tuple[Validator, OnFailAction | None, dict]] = []
        if not self._validators_for(Event.TOOL_CALL):
            self.use(ToolCallApproval(policy))

    @classmethod
    def from_config(cls, config, provider=None, policy=None) -> Guardrails:
        g = cls(provider=provider, policy=policy)
        for item in config:
            cfg = item if isinstance(item, ValidatorConfig) else ValidatorConfig(**item)
            g.use(cfg.validator, on=cfg.on, on_fail=cfg.on_fail, **cfg.params)
        return g

    @classmethod
    def from_preset(cls, *presets, overrides=None, provider=None, policy=None) -> Guardrails:
        merged: list[dict] = []
        for name in presets:
            merged.extend(PRESETS[name])
        # overrides 按 "preset.validator.param" 路径覆盖 merged
        return cls.from_config(merged, provider=provider, policy=policy)

    def use(self, validator, on=None, on_fail=None, **config) -> Guardrails:
        """底层添加；str 名查类，LLM 式注入 self.provider，on 实例级覆盖类默认。"""
        if isinstance(validator, str):
            validator = _lookup(validator)          # 类名 → 类
        if isinstance(validator, type):
            validator = (
                validator(provider=self.provider)
                if issubclass(validator, LLMValidator)
                else validator()
            )
        if on is not None:
            validator.on = tuple(on)                # 实例级覆盖
        self._validators.append((validator, on_fail, config))
        return self

    def register(self, bus: EventBus) -> None:
        """按 on 路由：每个事件名挂一个 handler，内部跑 on 含该事件的 validator。"""
        for event_name in self._event_names():
            bus.on(event_name, self._make_handler(event_name))

    def _validators_for(self, event_name: str):
        return [(v, of, cfg) for v, of, cfg in self._validators if event_name in v.on]
```

### 4. handler 的 on_fail 映射

| on_fail | input（INPUT） | output（MESSAGE_END） | tool（TOOL_CALL） |
| --- | --- | --- | --- |
| `reject` | `Block`（拦截输入，结束） | `Block`（反馈失败原因，**重试**） | `Block`（写 denied 结果，继续） |
| `fix` | 返回 `InputEvent(fixed)` | 返回 `MessageEndEvent(替换 message)` | 替换 arguments |
| `refrain` | `Block(refrain=True)` | `Block(refrain=True)`（**停止整个 run**） | `Block(refrain=True)` |
| `noop` | 放行（记录） | 放行（记录） | 放行（记录） |
| `ask` | —（不适用） | —（不适用） | **挂起**（见下） |

```python
async def _run(self, event_name: str, text: str, **payload):
    """跑 on 含 event_name 的 validator，返回 (hook结果, 是否需要挂起)。"""
    for validator, on_fail, cfg in self._validators_for(event_name):
        result = await validator.validate(text, **cfg, **payload)
        if result.passed:
            continue
        action = on_fail or result.on_fail
        if action == "reject":
            return Block(reason=result.reason), False
        if action == "fix":
            return self._fix(event_name, result), False
        if action == "refrain":
            return Block(reason=result.reason), False
        if action == "ask":
            return Block(reason=result.reason), True  # 需要挂起
        # noop：放行
    return None, False
```

### 5. `ToolCallApproval` + state 迁移

```python
# guardrails/builtins/tool_call_approval.py
class ToolCallApproval(Validator):
    """危险工具审批（HITL），建模为 on=(tool_call,) 的 validator。"""

    on = (Event.TOOL_CALL,)
    on_fail = "ask"  # 默认挂起等审批（类属性）
    risk_categories = ("data_leakage",)
    infra = ("na",)

    def __init__(self, policy: ApprovalPolicy | None = None):
        self.policy = policy or ReadOnlyApprovalPolicy()

    async def validate(self, text, *, arguments=None, annotations=None, **config):
        decision = self.policy.evaluate(text, arguments or {}, annotations)
        if decision.action == "allow":
            return self._pass()
        if decision.action == "deny":
            return self._fail(reason=decision.reason, on_fail="reject")  # deny 显式覆盖为 reject
        return self._fail(reason=decision.reason)  # 取类属性 on_fail="ask" → 挂起
```

## 关键决策（含方案对比）

### 决策 1：`on` 直接对应 hook 事件类型（`on = (Event.INPUT,)`）

- 方案 A：`on` 抽象为 input/output/tool 三层语义，再做映射 → 多一层间接。
- 方案 B：`on = (Event.INPUT,)`，值就是事件名，路由即 `on` 本身 → 零映射，扩展新挂载点只需加事件常量。
- **选 B**：对齐 hook 事件系统，避免维护「语义层 ↔ 事件层」映射表。

### 决策 2：validator 直接复用 `runtime/hooks.py` 的 `Event`（不抽常量文件）

- 方案 A：抽 `sec/events.py`（零依赖常量）→ 多一个文件，为「解环」而设。
- 方案 B：`validator.py` 直接 `from sec.runtime.hooks import Event` → **无环**，因为 Guardrails 走「用户侧 bus 注入」，runner 不 import guardrails，依赖单向（`guardrails → runtime.hooks`）。
- **选 B**：`on = (Event.INPUT,)` 类型安全保留；代价是「runner 不默认开启 guardrails」（对齐 OpenAI Agents SDK 的 guardrails 参数由用户传）。未来若 runner 默认开启，再改为「runner 延迟 import」或抽常量。

### 决策 3：policy 建模为 `ToolCallApproval`（on=tool_call 的 validator）

- 方案 A：policy 独立于 validator，Guardrails 门面单开 policy 分支 → 路由不统一（validator 一套、policy 一套）。
- 方案 B：policy 封装为 `on = (Event.TOOL_CALL,)` 的 validator，`validate(text=tool_name, arguments=..., annotations=...)` → 与其余 validator 走同一 `on` 路由。
- **选 B**：`allow/deny` 复用 `_pass/_fail`，`ask` 用 `on_fail="ask"` 表达，门面只有一条路由逻辑。

### 决策 4：`ask` 走 `SessionStatus` 状态迁移（挂起式，非转述式）

- v1 转述式：ask → `Block`，模型向用户转述「需审批」→ 审批不精确、不可恢复。
- v2 挂起式：ask → `RUNNING → WAITING_INPUT` + 审批队列落盘 + `approve()/deny()` 恢复（`WAITING_INPUT → RUNNING`）。
- **选 v2**：`state.py` 已预留 `RUNNING↔WAITING_INPUT` 合法迁移；审批是框架级确定性行为，不依赖模型转述。

### 决策 5：`on_fail` 作为 validator 类属性（含 `ask`）

- `on_fail` 与 `use_cases`/`risk_categories`/`on` 一样是声明式类属性，默认 `"reject"`；`_fail()` 自动取 `self.on_fail`（可显式覆盖）。
- 优先级：`use(on_fail=...)` 指定 > validator 类属性 `on_fail` > 默认 `reject`。
- `ask` 语义 = 「挂起等审批」，与 `reject`/`fix`/`refrain`/`noop` 都不同，新增 `Literal` 值 `"ask"`（对齐 Guardrails AI 的 on_fail reask 语义）。
- `reject` vs `refrain`：`reject` 拦截单条（输出校验失败→反馈原因让模型重试）；`refrain` 禁止继续（注入/毒性→停止整个 run）。两者在 `Block` 上用 `refrain` 布尔区分，loop 据此决定「重试」还是「停止」。

### 决策 6：审批队列存 session 元数据（`sec.pending_approval`）

- 方案 A：独立审批表 → 多一张表 + 单独生命周期。
- 方案 B：session 级 metadata（`sec.pending_approval`，随 SessionStore 落盘）→ 复用会话持久化，恢复时从 metadata 读队列重放。
- **选 B**：审批队列与 session 同生命周期，断点续跑机制可复用。

### 决策 7：配置驱动（配置层是用户接口，运行时 API 是实现细节）

- 方案 A：代码 API（`use()` 链式）→ 参数散落在 kwargs，用户写代码拼装。
- 方案 B：配置层（`ValidatorConfig` + map + `PRESETS` 模板）→ 声明式描述，参数进 `params`，模板复用。
- **选 B**：`from_config()/from_preset()` 是唯一用户入口，`use()` 降级为底层实现。

### 决策 8：provider 统一注入（params 不承载 provider）

- LLM 式 validator 的 provider 由 `from_config(..., provider=)` 统一注入，`params` 里不单独指定，避免「配置里塞运行时对象」。

## 数据流

### 输入校验

```
runner.run():
  decision = await bus.dispatch(Event.input(text=task))
    → Guardrails handler 跑 on 含 "input" 的 validator
      reject → Block → 直接返回空 RunResult
      fix    → InputEvent(fixed) → task 替换为修复后文本
      noop   → 放行
```

### 输出校验

```
loop.run_loop():
  decision = await bus.dispatch(Event.message_end(message=assistant))
    → Guardrails handler 跑 on 含 "message_end" 的 validator
      reject  → Block（反馈失败原因 + continue 重试，max_steps 限次）
      fix     → MessageEndEvent(替换 message) → assistant 替换
      refrain → Block(refrain=True) → end_reason="refrained"，停止 run
      noop    → 放行
```

### 工具审批 + 挂起恢复

```
loop._dispatch_tools():
  decision = await bus.dispatch(Event.tool_call(tool_use_id, name, arguments))
    → ToolCallApproval.validate(name, arguments=..., annotations=...)
      allow → None（放行）
      deny  → Block(reason)（工具结果写 [denied]）
      ask   → ctx.session.transition(WAITING_INPUT)   # RUNNING → WAITING_INPUT
            → store 写入审批队列（sec.pending_approval）
            → Block(reason)
  Block → end_reason="blocked" → turn_end → break

runner 收尾:
  if session.status == WAITING_INPUT:
    不 transition DONE，返回 RunResult(approval_pending=True)

approve(session_id, tool_use_id, arguments=None):
  校验审批队列 → session.transition(RUNNING) → 执行工具（arguments 非空时按修改后参数执行，采纳建议）→ 落盘结果
deny(session_id, tool_use_id):
  session.transition(RUNNING) → 工具结果写 [denied] → 继续 run
```

### 采纳建议（approve with changes）

审批不只 approve/deny 二元，还支持「采纳修改后的参数」：

```python
# PendingApproval 携带模型建议的替代参数
@dataclass(frozen=True, slots=True)
class PendingApproval:
    tool_use_id: str
    name: str
    arguments: dict[str, Any]
    suggestion: dict[str, Any] | None = None  # 模型建议的替代参数

# 用户/上层采纳建议：按 suggestion 执行
await approve(store, registry, session_id, tool_use_id, arguments=suggestion)
```

`PendingApproval`（见 [[state]]）随审批队列一起落盘/恢复，`suggestion` 可由上层填充，或由框架**自动生成**：

```python
# 开启自动建议（suggest_alternatives=True）：挂起时额外调 provider 生成更安全的替代参数
guardrails = Guardrails.from_config(config, provider=llm, suggest_alternatives=True)

# ask 挂起时：provider 被调用「请给危险操作一个更安全的替代参数（JSON）」，
# 解析成功写入 PendingApproval.suggestion；失败/无 provider 则 suggestion=None（不阻断挂起）。
```

`approve(..., arguments=suggestion)` 非空时覆盖原参数执行。默认 `suggest_alternatives=False`（额外模型调用有成本，需显式开启）。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **Guardrails AI** | validator 的 `on` 字段（input/output 挂载）、on_fail 的 reask 语义 |
| **OpenAI Agents SDK** | input/output guardrails 分流、HITL 人工确认 |
| **pi** | hook 事件系统（EventBus/Block）、policy 工具审批、危险操作拦截 |

## 相关

- [[validator]]（Validator 基类 + on 字段 + OnFailAction）
- [[builtins]]（32 个 validator 的 on 声明）
- [[policy]]（ApprovalPolicy + ReadOnlyApprovalPolicy）
- [[guard]]（Guard 门面，被 Guardrails 门面复用）
- [[loop]]（三个 hook 挂载点）
- [[state]]（WAITING_INPUT 状态机）
- [[护栏总览]]（导航）
