---
tags: [exceptions, design]
所属模块: src/sec/exceptions/errors.py
---

# 异常体系设计

> 对应源码：`src/sec/exceptions/errors.py`

## 职责

定义 SDK 统一异常层级，便于调用方精确捕获与错误分类。

## 核心抽象（已实现）

| 异常 | 基类 | 职责 |
| --- | --- | --- |
| SecError | Exception | SDK 异常基类，当前不定义统一错误码 |
| RetryableProviderError | SecError | 连接、限流等可重试模型错误，可带 retry_after_seconds / status_code |
| ProviderProtocolError | SecError | 模型响应协议错误，不作为普通连接重试 |
| EmbedderError | SecError | embedding 调用失败 |
| VersionConflictError | SecError | 会话乐观锁版本不匹配 |
| ProceduralError | SecError | 文件行为资源读取、技能选择或独立上下文预算失败 |
| KeywordSyncError | SecError | 关键词索引写入失败，事务整体回滚 |

### 当前实现代码讲解

```python
class SecError(Exception):
    """SDK 基础异常。"""

class RetryableProviderError(SecError):
    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: float | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.status_code = status_code
```

此段摘自当前源码，区分可重试连接/限流错误与不可重试协议错误。可重试属性不是“所有动作都能重试”的授权：工具的外部副作用恢复仍由 [[runtime/actions]] 决定。

### 目标错误契约

新增资源解析、运行恢复和权限失败应采用精确的错误类型或稳定错误码；最终类型归属在各同名详设中定义，实现时统一导出。恢复冲突不能变成普通模型工具文本，结果未知不能自动归类为未执行。平台将错误映射为 API 响应，SDK 不依赖 HTTP 状态码。

调用方可预期的工具输入错误可转换为明确错误结果；存储损坏、租约失效及取消必须按运行契约传播。包装错误保留异常链，但向无权限用户报告时不泄露私有资源名称、凭据或完整连接地址。

验收异常链保留、错误码稳定、取消传播、重试分类、索引失败回滚及无权资源信息脱敏。目标错误尚未实现，不把下游设计示例中的错误名称当成当前公共 API。

`sec.exceptions` 包导出 SecError、RetryableProviderError、ProviderProtocolError、EmbedderError 和 ProceduralError；VersionConflictError 当前从本模块导入。

## ProceduralError 的错误边界

| 场景 | 行为 |
| --- | --- |
| 适用且已配置的文件缺失、权限错误、编码错误 | 包装为 ProceduralError，保留路径和异常链 |
| 工作区规则需要运行 workspace，但调用方未提供 | ProceduralError，不静默忽略执行约定 |
| 未知技能、选中技能正文为空 | ProceduralError，不以空结果伪装为加载成功 |
| 选择了技能却未配置 SkillSource | ProceduralError |
| 完整呈现文本的估算 token 超过独立预算 | ProceduralError，包含估算值与预算，不截断规则 |
| 非正预算、重复技能名、无效路径范围等配置错误 | ValueError，在配置阶段明确拒绝 |
| 未配置来源、来源不适用、空规则文件 | 合法空结果，不是读取失败 |

在当前 runner 的运行阶段，ProceduralError 从 loop 传播，runner 将会话标记 FAILED 后重新抛出。资源加载失败不调用模型；修复配置/文件后可续跑，并重新加载快照。错误日志持久化和统一错误码后置。

## 关键决策

- 领域错误带可读上下文并保留原始异常链，调用方可精确捕获。
- 可重试模型错误与协议错误分开，资源配置/文件错误不伪装为可重试模型错误。
- 所有导入放模块头部；异常模块保持低层依赖，不导入上层运行模块，避免循环依赖。
- 工具、护栏等更多领域异常及统一错误码尚未在本模块定义，不标记为已完成。

## 依赖与关系

- 被依赖：所有模块（统一错误出口）

## 对应实现

> `src/sec/exceptions/errors.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 9 | `class SecError` | SDK 基础异常。 |
| 13 | `class RetryableProviderError` | 可重试的 Provider 错误（连接错误、429、5xx）。 |
| 28 | `class ProviderProtocolError` | Provider 协议格式错误（不可重试）。 |
| 32 | `class EmbedderError` | Embedding 调用失败。 |
| 36 | `class ProceduralError` | 行为资源加载、技能选择或上下文预算失败。 |
| 40 | `class KeywordSyncError` | BM25 关键词索引同步失败（向量已写入事务，整体回滚）。 |
| 44 | `class VersionConflictError` | 乐观锁冲突：版本不匹配，并发写被拒。 |
| 48 | `class StorageError` | 存储层前置条件未满足（如缺表、schema 未就绪）。 |

## 相关

- [[Sec-Gofer-Agent架构]]
- [[cognition/procedural/程序记忆总览]]（行为资源错误）
- [[runner]]（运行失败与状态收尾）
