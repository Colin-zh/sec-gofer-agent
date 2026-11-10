---
tags: [agent, design, bindings]
所属模块: 目标 src/sec/agent/bindings.py
status: implemented
---

# AgentBindings（目标契约）

> ✅ **已实现**。 当前 `Agent.tools` 持有可执行对象；本契约改为声明式资源引用，不改变现行行为。见 [[agent/agent]]。
>
> 代码片段与 `src/sec/agent/` 下实现一致，可直接运行。

## 职责与排除项

Bindings 描述 Agent 选择哪些工具、技能、知识库与交接目标，以及如何在这个 Agent 中使用它们。资源选择、用途配置与用户授权不是一回事：绑定不执行平台 CRUD、不创建客户端、不包含用户 scope 或密钥，也不证明调用者已获授权。

Knowledge 是业务资料选择，因此属于绑定；普通用户 Memory 由宿主注入 Cognition，再按本次身份确定范围，不重复保存 `memory_id`。是否读取/维护记忆属于 [[agent/definition]] 的使用策略。工具访问、记忆维护、规则维护不是同一个“写入”，不再设置全局 `access_mode`。

## 类型契约

```python
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True, slots=True)
class RevisionSelector:
    mode: Literal["exact", "latest_published"] = "latest_published"
    revision: str | None = None

@dataclass(frozen=True, slots=True)
class ResourceRef:
    namespace: str
    resource_id: str
    version: RevisionSelector = RevisionSelector()

@dataclass(frozen=True, slots=True)
class ToolBinding:
    binding_id: str
    ref: ResourceRef
    alias: str

@dataclass(frozen=True, slots=True)
class SkillBinding:
    binding_id: str
    ref: ResourceRef
    alias: str
    load_mode: Literal["on_demand", "preload"] = "on_demand"

@dataclass(frozen=True, slots=True)
class KnowledgeBinding:
    binding_id: str
    ref: ResourceRef
    top_k: int = 5

@dataclass(frozen=True, slots=True)
class HandoffBinding:
    binding_id: str
    ref: ResourceRef
    alias: str
    description: str

@dataclass(frozen=True, slots=True)
class AgentBindings:
    tools: tuple[ToolBinding, ...] = ()
    skills: tuple[SkillBinding, ...] = ()
    knowledge: tuple[KnowledgeBinding, ...] = ()
    handoffs: tuple[HandoffBinding, ...] = ()
```

以上是本轮细化的目标类型形状，不是实现代码。dataclass 本身不会校验字符串、Literal 或 JSON，构造与解码必须执行下述不变量。

### 身份、名称与版本的代码讲解

- `namespace + resource_id` 定位稳定资源；namespace 是宿主解析器的资源目录命名空间，不是自动授予访问权的租户身份。
- `binding_id` 标识 Agent 内的一项绑定，供审批、解析结果和审计引用；Agent 内全局唯一，不因修改 alias 而变化。
- `alias` 是模型可见名称，不是资源 ID。工具 alias 与 handoff alias 共享工具命名空间；Skill alias 在技能目录内唯一。自动 `load_skill` 名称在装配时参与同一冲突检查。
- `exact` 必须有非空 revision；`latest_published` 必须没有 revision。禁止以 `None` 混合表示“最新”“未指定”“未解析”。
- 浮动选择只在新运行解析时选定已发布版本，结果写 manifest；同次运行与 resume 不重新选 latest。平台发布可把工具、技能及 handoff 的浮动引用锁成 exact；Knowledge 可保留最新已发布内容策略。没有发布能力的本地来源必须显式提供受支持的不可变快照，不把文件 HEAD 自动伪装成发布版。

`load_mode` 仅控制技能使用方式，不赋予其工具依赖权限。`top_k` 是知识检索输出数量，必须是正整数且受宿主上限约束；重排、阈值等高级策略归知识检索配置，不在第一步随意加入未定义字段。

Handoff 的 `description` 说明何时转交，不是业务条件执行器或授权依据。

**已移除 `context_mode`**（原 `summary` / `selected` / `full`）：声明了但没有任何读取方——`_assemble_handoffs()` 创建交接工具时完全忽略它。当前交接**总是传全量历史**（session 是同一条链）。需要「交接带多少上下文」时再实现，而不是留一个无效字段。

### 结构校验与资源校验分离

定义层检查字段、枚举、ID、alias、版本选择与重复项。Resolver 校验实际类型、资源存在性、版本可用性和访问权；引用位于 tools 中不意味着它实际就是工具。

同一资源通过多个绑定使用并不天然错误，例如同一工具的两个别名；只要绑定 ID、模型名称不冲突，且配置语义允许即可。未知或错类型引用不能静默跳过。同次运行同一资源不得混入不同版本，除非对应能力明确支持多版本并存；当前目标默认拒绝。

## 依赖与调用流

定义校验结构 → [[runtime/resolver]] 从 definition 的唯一 bindings 读取引用，结合宿主身份与能力解析 → 固定版本及访问约束 → [[runtime/manifest]] 保存结果 → [[runtime/assembly]] 构造本次工具注册表与认知视图。Knowledge 的绑定限制可查询资料，Cognition 的宿主服务提供实际访问能力；普通 Memory 范围从本次身份解析。

Handoff 用引用表达有向边，不能无限递归展开对象图。解析器使用已访问集合处理合法环，执行层用转交次数与总预算限制循环。模型、连接配置和凭据属于宿主依赖，不加进本绑定集合。

## 错误与一致性

重复 binding_id、非法或冲突 alias、非法版本组合、错类型资源、未知 namespace、不可用版本、权限不足均明确失败。失败报告指向绑定位置，但不向无权限调用者泄漏私有资源信息。

本轮所有绑定都是必需依赖，不引入尚未设计恢复语义的 optional 字段。解析失败整体中止，不以空集合或改用 latest 伪装成功。JSON 编解码使用显式类型判别和严格校验，不接受未知字段、函数、连接或非 JSON 值。

## 可测验收

- 重复 binding_id 拒绝；同一资源不同合法 alias 可绑定；工具与 handoff alias 冲突拒绝。
- `exact` 缺 revision、latest 带 revision、top_k 为 bool/零/负数均拒绝。
- Skill preload/on_demand 可往返且不自动扩大依赖工具权限。
- 绑定私有 Knowledge 不授予文档读取权；宿主只读工具限制不等于禁止独立授权的记忆维护。
- 请求固定 revision 时解析结果必须完全匹配，否则失败，不得退回 latest。
- 发布新版本后新 run 可解析新版，旧 run 与 resume 仍使用原 manifest。
- Handoff 图有环时解析可终止，转交超预算时明确失败。
- 不含任何平台对象的 bindings 可 JSON 往返；解析结果独立放在 manifest/runtime 实例中。

## 对应实现

> `src/sec/agent/bindings.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 38 | `class RevisionSelector` | 版本选择：固定版本（exact）或最新已发布（latest_published）。 |
| 57 | `class ResourceRef` | 稳定资源引用：`namespace + resource_id`。 |
| 89 | `class ToolBinding` | 绑定一个工具；`alias` 是模型可见名字（可重命名资源）。 |
| 102 | `class SkillBinding` | 绑定一个技能。 |
| 123 | `class KnowledgeBinding` | 绑定一个知识库语料库（→ 检索时的 `corpora`）。 |
| 137 | `class HandoffBinding` | 绑定一个交接目标（按 `alias` 引用另一个 AgentDefinition）。 |
| 151 | `class AgentBindings` | 一个 Agent 的全部资源选择。 |

## 相关

- [[agent/Agent总览]]
- [[agent/definition]]
- [[runtime/resolver]]
- [[runtime/assembly]]
- [[runtime/manifest]]
- [[guardrails/护栏总览]]
