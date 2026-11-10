---
tags: [runtime, design, assembly]
所属模块: 目标 src/sec/runtime/assembly.py
status: implemented; RunManifest 已决策不做（见 runtime/manifest）
---

# RuntimeAssembly（目标契约）

> 🟡 **部分实现**：`assemble()` + `HostResources` + `AssembledRun` 已可用；
> `RunManifest` / `ResolvedDependencies` **已决策不实现**（见 [[runtime/manifest]]）；当前 manifest 语义由 [[session/session]] 的 entry 树承担。 当前工具注册表的职责见 [[tools/registry]]；当前 Agent 的 builtin 装配见 [[agent/agent]]。
>
> 以下代码片段仅用于解释目标类型边界；不可直接运行，也不代表当前 SDK 导出。

## `bindings.handoffs` → 交接工具

```python
HostResources(agents={"billing": billing_agent})   # key = ResourceRef.resource_id
```

`assemble()` 为每个 `HandoffBinding` 生成 `transfer_to_<alias>` 工具（复用
[[runtime/handoff]] 的 `handoff_tool`）。

| 情况 | 行为 |
| 宿主没给 `agents` | `AssemblyError`（带提示 `HostResources(agents={...})`），不静默跳过 |
| `alias` 带 `transfer_to_` 前缀 | `AssemblyError`（会双重前缀） |
| `binding.description` 有值 | 覆盖默认描述（模型靠它决定转不转） |

**为什么给运行时 `Agent` 而不是 `AgentDefinition`**：交接目标的工具集/技能是权限边界，
由宿主决定——目标可能本身是另一个 definition，宿主自己 `assemble` 过。

## 职责 / 不负责

Assembly 把一份已经授权并固定版本的 `ResolvedDependencies` 组装成**每次 run 独有**的 registry、context providers、hook binding 和技能入口。它不解析身份或重做权限决策，不共享可变 registry，也不拥有宿主提供的 provider/数据库连接。

## 类型契约

```python
from typing import Protocol

class assemble(Protocol):
    async def assemble(
        self, *, resolved: "ResolvedDependencies", manifest: "RunManifest",
        host: "HostResources",
    ) -> "AssembledRun": ...
```

`AssembledRun` 持有进程内对象和明确的 cleanup callback，不可序列化。对同一 `resolved` 结果，工具定义和 loader 都必须读同一套 pinned references，避免 registry 与技能加载器看到不同版本。

HostResources 通过 Cognition 提供 Memory、Knowledge 与 Procedural 服务。Assembly 按 [[agent/definition]] 已解析的使用策略构造本次认知视图：Knowledge 仅查询 Agent 绑定且获授权的来源，Memory 用本次身份的范围；不修改共享 Cognition 的当前用户或来源列表。仅传 Memory 对象不自动开启读取或维护，缺依赖的启用策略须在模型调用前明确失败。

## 技能工具装配

每个 run 的 registry 可包含只读 `load_skill(name)` 适配器。它只从 resolver 已授权且 manifest 已钉住的技能 catalog 查询；catalog 元数据与 loader 的正文读取必须基于相同 revision/digest。拒绝未知/越权名称，重复加载按版本去重，并执行明确的上下文预算校验。正文进入当前模型视图，不写入 manifest 或 Session 原始消息，除非用户交互本身确实记录了相应内容。

## 资源所有权与错误

HostResources 中标记为 borrowed 的 provider/store 等由宿主关闭；assembly 创建的 registry、订阅、loader wrapper 和子任务归 run cleanup。部分装配失败时清理已创建的 run-local 资源，并保留原始失败原因。资源版本不匹配或重复工具名立即失败，不能使用后注册覆盖前注册。

## 可测验收

1. 并发装配两个 run 得到不同 registry；在一个 registry 注册工具不影响另一个。
2. `load_skill` 读取版本和 manifest 中的技能 revision/digest 完全相同；目录版本发生变化后不能悄悄加载新版。
3. 无权技能名、未知名、预算超限都显式失败，不回传空正文。
4. 注入第 N 个依赖装配失败，确认前 N-1 个临时资源已清理，而 borrowed client 未关闭。

## 对应实现

> `src/sec/runtime/assembly.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 40 | `class SkillProvider` | 技能来源的最小契约（与 `tools.builtins.skill.SkillProvider` 同形）。 |
| 49 | `class HostResources` | 宿主提供的共享资源（不属于本次 run，由宿主关闭）。 |
| 65 | `class AssembledRun` | 一次 run 独有的运行时对象（**不可序列化**）。 |
| 90 | `class AssemblyError` | 装配失败（资源解析错误、工具重名、技能缺失等）。 |
| 94 | `def assemble` | 把定义装配成一次 run 的可执行对象。 |

## 相关

- [[runtime/resolver]]
- [[runtime/manifest]]
- [[runtime/context]]
- [[runtime/runner]]
- [[tools/registry]]
- [[cognition/procedural/程序记忆总览]]
