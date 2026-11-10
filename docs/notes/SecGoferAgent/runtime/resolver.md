---
tags: [runtime, design, resolver]
所属模块: 目标 src/sec/runtime/resolver.py
status: implemented; 版本选择显式拒绝（未实现索引，不静默忽略）
---

# RuntimeResolver（目标契约）

> 🟡 **部分实现**：`DefaultToolResolver`（4 个 namespace）已可用；
> `ResourceRef.version` **不是死字段**：非默认值会被 `ResolveError` 拒绝（见正文）。目标契约里的版本索引尚未实现。 Agent 领域声明和绑定格式见 [[agent/definition]]、[[agent/bindings]]。
>
> 以下代码片段仅用于解释目标类型边界；不可直接运行，也不代表当前 SDK 导出。

## 职责 / 不负责

Resolver 把声明式引用解析为本次 run 可使用的、精确版本化的资源，并按调用身份、tenant/scope、资源 ACL 和 operation 校验访问约束。它是读取/解析接口，不实现平台资源创建、删除、更新或 HTTP/API 路由；也不能把“找到资源”当作“获准使用”。

## 类型契约

```python
from typing import Protocol

class ToolResolver(Protocol):
    async def resolve(
        self, *, definition: "AgentDefinition",
        identity: "RunIdentity",
    ) -> "ResolvedDependencies": ...
```

`ResolvedDependencies` 包含已解析资源引用、exact revision/digest 和访问约束，不含任意平台模型。Bindings 只从 definition.bindings 读取，避免两个输入互相矛盾。版本选择使用 [[agent/bindings]] 的 exact/latest_published 契约，返回前必须固定结果，不把浮动 latest 留给执行期。

宿主 Memory 服务经 Cognition 提供，普通用户记忆不作为知识库式引用解析；本次身份及宿主策略确定其范围。记忆读取与维护的 inherit/enabled/disabled 语义以 [[agent/definition]] 为准，实际策略与依赖必须在模型调用前校验。

## 调用/权限流

Runner 提供验证过的 identity → resolver 批量解析 bindings → 每类资源分别检查 read/execute 等最小权限 → 生成 `ResolvedDependencies` → runner 持久化 [[runtime/manifest]] → [[runtime/assembly]] 使用同一结果装配。执行期间的动态 `load_skill` 只能从这份授权 pinned catalog 中读取。

## 错误 / 一致性

区分 not-found、revision mismatch、permission denied、ambiguous reference、provider unavailable；其中权限错误不得降级为空资源。本轮绑定均为必需项，部分 resolve 出错整体失败，不引入尚未定义的 optional 或遗漏成功语义。授权撤销后的恢复由 resolver 重新验证；已持久 manifest 不是永久授权票据。

## 可测验收

- 将用户 A 的身份换为用户 B，不能解析 A 私有的资源或技能。
- 要求 revision `r7` 而目录只返回 `r8` 时失败，验证没有隐式替代。
- 伪造 Resolver 返回无授权条目时，装配边界仍拒绝不符合约束的资源。
- 返回同名歧义候选时得到确定错误，不依据列表顺序选择。
- resolver 无写操作：测试其依赖协议只暴露 resolve/read 元数据，不暴露平台 CRUD。

## 对应实现

> `src/sec/runtime/resolver.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 25 | `class ResolveError` | 资源无法解析（未知 namespace / 资源不存在 / 导入失败）。 |
| 30 | `class ToolResolver` | 把 `ResourceRef` 解析成 `Tool` 的协议（平台可自行实现）。 |
| 68 | `class DefaultToolResolver` | 内置 + Python 模块 + MCP + HTTP 四种 namespace 的解析器。 |

## 相关

- [[agent/bindings]]
- [[runtime/manifest]]
- [[runtime/assembly]]
- [[runtime/runner]]
- [[runtime/运行总览]]
