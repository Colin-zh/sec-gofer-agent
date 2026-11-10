---
tags: [agent, design, moc]
所属模块: 目标 src/sec/agent/
status: partial; definition/bindings 已实现
---

# Agent 领域总览（目标 MOC）

> **目标接口，尚未实现。** 当前 Agent 对象与执行路径见 [[runtime/运行总览]] 和 [[agent/agent]]。本文只导航目标 Agent 领域。
>
> 以下代码片段仅用于解释目标类型边界；不可直接运行，也不代表当前 SDK 导出。

## 边界

`agent/` 描述“谁在执行、声明了哪些能力、选择哪些资源”。纯声明不持有运行对象；编程式 Agent 可以持有宿主提供的 Tool 等能力绑定，但不负责资源服务生命周期。Agent.run 是委托入口，注册表装配、执行循环和平台资源解析属于 Runtime。

| 文档 | 目标职责 | 不负责 |
| --- | --- | --- |
| [[agent/definition]] | 不可变、可序列化的 `AgentDefinition` | 运行对象、资源解析、执行 |
| [[agent/bindings]] | 工具/技能/知识/handoff 的 typed 引用和约束 | 访问平台 CRUD、创建客户端、解析具体版本 |
| [[agent/agent]] | 编程式 Agent、直接对象绑定和便捷执行入口 | 自动序列化任意函数、独立执行循环 |

`src/sec/agent/agent.py` 的当前 `Agent` 同时保存 `Tool` 对象并提供 `run()`，不会因目标拆分描述而改变。迁移对照和目标依赖方向见 [[runtime/运行总览]]。

## 目标调用链

```text
RuntimeRunner 接收 AgentDefinition 或代码 Agent，以及宿主服务与身份
    → RuntimeResolver（读取唯一声明，校验引用、权限和精确版本）
    → RuntimeAssembly（每次 run 构造隔离 registry / 认知视图）
    → RuntimeLoop
```

领域对象只声明期望；实际解析结果进入该 run 的 manifest。未知引用、权限不足、冲突绑定均应在执行前显式失败，不得用空资源或默认权限继续。

## 类型边界与已确认策略

[[agent/definition]] 是 AgentDefinition 与记忆使用策略的单一来源，[[agent/bindings]] 是分类绑定的单一来源；不在此复制另一套字段不完整的定义。Resolver 类型属于 [[runtime/resolver]]，不放在 Agent 包中。

知识库是 Agent 的业务资料选择，Memory 服务经 Cognition 注入运行时，用户记忆范围按本次身份确定。记忆读取与维护分别默认 inherit；宿主未明确开启则关闭，显式 enabled 仍受宿主限制。Bindings 不再包含笼统 access_mode。

代码对象路径不必先生成可发布定义：闭包 Tool 可以在宿主进程直接运行，但自动转成持久资源引用必须拒绝。只有已部署且可解析的实现才可发布；两条入口共享装配与执行规则。

## 领域不变量与验收

1. 对定义和 bindings 做 JSON 往返后，字段和值相等；编码内容不得包含函数、连接或 provider 实例。
2. 改变部署侧授权后，同一声明可以解析为拒绝；定义本身不携带可绕过授权的 capability。
3. 同名工具/绑定冲突在构造或解析时失败，不能由注册顺序决定覆盖。
4. Agent ID、绑定 ID、模型 alias、格式版本、资源发布版本分别校验，不用一个 name 表示全部身份。
5. 配置可序列化是必要条件而非字段归属的充分条件：max_steps 可序列化，但其权威配置仍在运行设置。

## 包边界

目标包可从 `agent/__init__.py` 导出稳定领域类型；`py.typed` 只标记类型包，不另设组件文档。导出集合及依赖方向以本 MOC 和 [[runtime/运行总览]] 为准。

## 本轮尚需确认的设计点

- 目标是否继续默认给代码 Agent 全部内置工具；现有行为保留，但声明式平台入口不自动继承该默认。
- 工具能力限制、审批要求、记忆读取与维护不能共用一个开关，目标工具策略的字段与兼容规则需单独确认。
- Handoff selected 上下文模式的投影配置，以及具体版本化来源如何提供本地发布快照，须在对应模块实现前审阅。

这些未决项不通过示例默认值自动定案。它们不阻止第一步实现纯声明校验，但在运行装配前必须有明确契约。

## 对应实现

> `src/sec/agent/` 下每个模块的公开符号（按定义顺序）。

**`src/sec/agent/agent.py`** —— Agent 名片：我是谁、我能做什么、我能转给谁。不含任何运行时配置。
- `class Agent`（L69） —— Agent 名片：我是谁、我能做什么、我能转给谁。不含任何运行时配置。

**`src/sec/agent/bindings.py`** —— 版本选择：固定版本（exact）或最新已发布（latest_published）。
- `class RevisionSelector`（L38） —— 版本选择：固定版本（exact）或最新已发布（latest_published）。
- `class ResourceRef`（L57） —— 稳定资源引用：`namespace + resource_id`。
- `class ToolBinding`（L89） —— 绑定一个工具；`alias` 是模型可见名字（可重命名资源）。
- `class SkillBinding`（L102） —— 绑定一个技能。
- `class KnowledgeBinding`（L123） —— 绑定一个知识库语料库（→ 检索时的 `corpora`）。
- `class HandoffBinding`（L137） —— 绑定一个交接目标（按 `alias` 引用另一个 AgentDefinition）。
- `class AgentBindings`（L151） —— 一个 Agent 的全部资源选择。

**`src/sec/agent/definition.py`** —— 记忆使用策略：能力请求（enabled）与收窄（disabled），都不授予权限。
- `class MemoryUsePolicy`（L61） —— 记忆使用策略：能力请求（enabled）与收窄（disabled），都不授予权限。
- `class CompactionPolicy`（L76） —— 上下文压缩策略（`None` = 继承宿主默认）。
- `class RuntimePolicy`（L84） —— 运行预算与策略 —— **属于 agent 的属性**，不是每次调用的参数。
- `class AgentPolicy`（L103） —— Agent 的能力策略：记忆使用 + 工具面收窄。
- `class AgentDefinition`（L112） —— Agent 的可序列化定义：稳定身份 + 指令 + 资源绑定 + 策略。

## 相关

- [[runtime/运行总览]]（当前源码路径）
- [[agent/definition]]
- [[agent/bindings]]
- [[runtime/运行总览]]
- [[Sec-Gofer-Agent架构]]
