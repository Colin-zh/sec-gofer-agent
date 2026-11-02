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

在 [[runner]] 的运行阶段，ProceduralError 从 [[loop]] 传播，runner 将会话标记 FAILED 后重新抛出。资源加载失败不调用模型；修复配置/文件后可续跑，并重新加载快照。错误日志持久化和统一错误码后置。

## 关键决策

- 领域错误带可读上下文并保留原始异常链，调用方可精确捕获。
- 可重试模型错误与协议错误分开，资源配置/文件错误不伪装为可重试模型错误。
- 所有导入放模块头部；异常模块保持低层依赖，不导入上层运行模块，避免循环依赖。
- 工具、护栏等更多领域异常及统一错误码尚未在本模块定义，不标记为已完成。

## 依赖与关系

- 被依赖：所有模块（统一错误出口）

## 相关

- [[Sec-Gofer-Agent架构]]
- [[procedural]]（行为资源错误）
- [[runner]]（运行失败与状态收尾）
