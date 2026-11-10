---
tags: [agent, design, definition]
所属模块: 目标 src/sec/agent/definition.py
status: implemented
---

# AgentDefinition（目标契约）

> ✅ **已实现**。 这是 Agent 的可序列化领域定义，不是当前 `sec.agent.Agent` 的描述。当前对象的可执行 `Tool`、`run()` 门面等行为仍见 [[agent/agent]]。
>
> 代码片段与 `src/sec/agent/` 下实现一致，可直接运行。

## 职责与排除项

定义表达稳定身份、指令、描述和绑定声明，供应用保存、审查、比较并交给 runtime 解析。它不包含本次运行状态、实际 provider/model client、连接池、回调、函数闭包、已加载技能正文或解析后工具实例。部署选择和权限事实由 resolver 根据明确输入校验，不能靠定义自我授权。

## 类型契约

```python
from dataclasses import dataclass, field
from typing import Literal, NewType

from sec.agent.bindings import AgentBindings

AgentId = NewType("AgentId", str)

@dataclass(frozen=True, slots=True)
class MemoryUsePolicy:
    read: Literal["inherit", "enabled", "disabled"] = "inherit"
    maintenance: Literal["inherit", "enabled", "disabled"] = "inherit"

@dataclass(frozen=True, slots=True)
class AgentPolicy:
    memory: MemoryUsePolicy = field(default_factory=MemoryUsePolicy)

@dataclass(frozen=True, slots=True)
class AgentDefinition:
    id: AgentId
    name: str
    instructions: str
    description: str = ""
    bindings: AgentBindings = field(default_factory=AgentBindings)
    policy: AgentPolicy = field(default_factory=AgentPolicy)
    schema_version: int = 1
```

导入是未来类型位置的示意，目前没有对应脚本。`frozen` 只限制字段赋值，不自动实现深度不可变、字段校验或序列化；声明嵌套采用 frozen 数据和 tuple，编解码仍需要显式实现。不得把可变 dict、凭据或任意对象塞入 policy 和 bindings。

`id` 是稳定资源身份，`name` 是 Agent 标识名，中文显示名称可由平台另行维护；绑定 alias 不从 name 自动推导。name 按当前 ASCII 标识约束校验，id 则按宿主资源身份契约处理，二者不等于数据库自增主键。

`schema_version` 是序列化格式版本，不是 Agent 内容发布版本，也不是并发写版本。平台发布记录或本地版本化来源提供内容 revision，resolver 将其与定义摘要写入 manifest。代码构造的定义不要求先由平台分配发布版本。

### 已确认：记忆使用策略与服务注入

**默认继承宿主，宿主未显式配置时关闭。** read 和 maintenance 分别处理：提供 Memory 实例本身不等于开启读取，更不等于自动学习。enabled 是 Agent 的能力请求，disabled 是 Agent 的收窄限制，均不授予用户或资源权限。

| Agent 值 | 解析行为 |
| --- | --- |
| inherit | 采用宿主明确的默认值；没有默认值则关闭 |
| disabled | 本 Agent 禁用该行为 |
| enabled | 请求启用，宿主必须允许并提供必要依赖，否则明确失败 |

宿主可以设置硬性禁止和每次运行限制，不能由 Agent 或本次请求绕过。inherit 继承的 enabled 同样要求服务、作用域和维护触发配置完整，配置错误不能降级为空结果。读取范围和写入 scope 由本次身份及宿主策略确定，Agent 声明不指定任意 user_id。维护开启还需要宿主明确的触发策略；阈值不在本声明重复定义。

Memory 服务由宿主构造并通过 Cognition 注入 Runtime，生命周期归宿主。Agent policy 只描述使用意图，bindings 只描述业务资源选择，运行时保存最终策略和范围依据。Skill/Knowledge-only 不因 Memory 默认关闭而失去独立能力。

工具能力限制与行为资源维护各自使用独立策略，不共用 `access_mode`。本轮不新增未确认的全局工具策略字段，旧 read_only 的兼容和目标完整工具限制见 [[agent/agent]]。

## `RuntimePolicy`（已落地）

### 现状

运行时策略目前是 `run()` 的参数，不是 agent 的属性：

```python
# 现在
run(..., max_steps=10, max_handoffs=3)
```

**问题**：同一个 `AgentDefinition` 在不同调用点可以传不同的 `max_steps`——那它就不是同一个 agent。定义不完整，版本化就没有意义（同一份定义对应多个可执行形态）。

### 目标契约

```python
@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    threshold: int | None = None        # None = 继承宿主

@dataclass(frozen=True, slots=True)
class RuntimePolicy:
    """运行时策略——**属于 agent 的属性**，不是本次调用参数。"""
    max_steps: int | None = None        # None = 继承宿主
    max_handoffs: int | None = None
    compaction: CompactionPolicy = field(default_factory=CompactionPolicy)

@dataclass(frozen=True, slots=True)
class AgentDefinition:
    ...
    runtime: RuntimePolicy = field(default_factory=RuntimePolicy)
```

`None` = 继承宿主默认，与 `MemoryUsePolicy` 的 `inherit` 同构：

| 值 | 解析行为 |
| --- | --- |
| `None` | 采用宿主默认；宿主也没配则用 SDK 默认 |
| 整数 | 本 Agent 的硬上限 |

### 与调用的关系

`run(max_steps=)` **不应被删除**——它是「本次调用临时覆盖」，用于调试。优先级：

```
run(max_steps=)  >  AgentDefinition.runtime.max_steps  >  宿主默认  >  SDK 默认
```

但要注意：**临时覆盖会破坏版本化对比**（同一个 harness 跑出不同结果）。所以 [[evaluation/bounds]] 把 `max_steps` 列为 `cost_class="budget"`，评估时必须锁定。

### 状态

✅ **已实现**：`AgentDefinition.runtime` / `Agent.runtime` / `AgentPolicy.read_only`。
`Agent.run()` 与 `run_definition()` 自动读取，优先级 `显式参数 > policy > 宿主默认 > SDK 默认`。

## 依赖与调用流

应用加载/校验定义 → runtime 接收 definition 与 invocation scope → [[runtime/resolver]] 将 bindings 解析为精确的授权资源 → [[runtime/assembly]] 创建本次运行对象。定义不反向依赖 `runtime`、`storage`、平台 API 或 provider。

Runner 先校验调用身份和宿主配置，Resolver 只接收 definition，不再另传可与 definition.bindings 矛盾的 bindings。身份未验证时拒绝运行；定义修改产生新的不可变值，已启动 run 的 manifest 不随之变化。

## 错误与一致性

空白或非法身份、未知 schema 版本、无法编码的绑定值应报告结构化定义错误。NewType、Literal 与 dataclass 不代替运行时校验；JSON 解码拒绝未知字段、错类型和非法枚举。若实现旧 schema 迁移，须有明确版本映射，并由宿主决定是否保存迁移结果，不在读取过程中擅自写回。

## 可测验收

1. 一个合法定义可序列化、反序列化，字段逐一相等。
2. 序列化结果中没有 `Tool` callable、provider/client、数据库连接或技能正文。
3. 非法 name、缺失必需字段和未知 `schema_version` 均被拒绝，错误指出字段/版本。
4. 修改 bindings 不会改变已有对象；需要新定义版本，而不是在运行期间原地更新。
5. 宿主未配置且 Agent inherit 时记忆关闭；仅注入服务不自动开启。
6. read enabled、maintenance disabled 时只检索不学习；宿主禁止时请求 enabled 明确失败。
7. enabled 但缺服务/作用域/维护触发配置时模型调用数为零且报告配置错误。
8. 同一 Agent 并发服务两个用户，读取和维护的 scope 不串用。

## 对应实现

> `src/sec/agent/definition.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 61 | `class MemoryUsePolicy` | 记忆使用策略：能力请求（enabled）与收窄（disabled），都不授予权限。 |
| 76 | `class CompactionPolicy` | 上下文压缩策略（`None` = 继承宿主默认）。 |
| 84 | `class RuntimePolicy` | 运行预算与策略 —— **属于 agent 的属性**，不是每次调用的参数。 |
| 103 | `class AgentPolicy` | Agent 的能力策略：记忆使用 + 工具面收窄。 |
| 112 | `class AgentDefinition` | Agent 的可序列化定义：稳定身份 + 指令 + 资源绑定 + 策略。 |

## 相关

- [[agent/Agent总览]]
- [[agent/bindings]]
- [[evaluation/harness]]（定义的磁盘形态）
- [[evaluation/bounds]]（`runtime` 的哪些字段可被自动搜索）
- [[runtime/resolver]]
- [[runtime/manifest]]
- [[agent/agent]]（当前实现）
