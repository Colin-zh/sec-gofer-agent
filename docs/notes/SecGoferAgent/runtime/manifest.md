---
tags: [runtime, design, manifest, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# RunManifest（目标契约）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标接口，尚未实现。** Agent 声明和解析输入见 [[agent/definition]]、[[runtime/resolver]]。
>
> 以下代码片段仅用于解释目标类型边界；不可直接运行，也不代表当前 SDK 导出。

## 职责 / 不负责

RunManifest 是持久 run identity 实际采用资源和配置的可审计、可序列化清单：Agent definition revision、模型选择/参数版本、工具/技能/知识资源精确 revision/digest，以及适用访问约束的摘要。它跨 execution attempts 保持稳定；attempt 观测和执行结果另行记录。它不是定义本身，不包含客户端、连接、函数、凭据、工具运行时对象或完整授权票据。

## 类型契约

```python
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class PinnedResource:
    kind: str
    logical_id: str
    revision: str
    digest: str
    access_scope: str

@dataclass(frozen=True, slots=True)
class RunManifest:
    run_id: str
    manifest_version: int
    definition_revision: str
    resources: tuple[PinnedResource, ...]
    runtime_config_digest: str
```

仅记录可复现/审计所需的非秘密标识。敏感凭据只能由宿主重新提供，不能进入 manifest。对同一 manifest hash 的资源集合和配置应稳定。

## 形成与恢复

Resolver 读取资源并校验权限 → runner 在第一次模型/工具副作用前持久化 manifest → assembly 只能使用清单中的解析对象。恢复时重新获取当前授权并比较 revision/digest/约束：完全满足则重建 live dependencies；不满足则停在明确的 compatibility/authorization error，不能切到新版本继续原 run。

## 错误与一致性

缺少 revision/digest、同逻辑资源多 revision 冲突、配置 digest 不匹配均拒绝持久化/恢复。Manifest 更新不可原地覆盖：资源集合改变要创建明确的 manifest revision，并按产品恢复策略决定继续还是要求新 run。权限变化不会被旧 manifest 冻结。

## 可测验收

- JSON roundtrip 与 canonical hash 在字段排序变化时稳定。
- 对技能/tool 任一 revision 或 digest 改动，manifest hash 变化。
- manifest 序列化扫描中不含 provider、连接、函数地址、secret/token。
- 资源已升级时恢复返回 mismatch，不解析 latest 并继续。
- manifest 写入故障发生在首次模型调用前，且没有副作用 action。

## 相关

- [[runtime/resolver]]
- [[runtime/assembly]]
- [[runtime/state]]
- [[runtime/checkpoint]]
- [[runtime/运行总览]]
