"""异常定义。

定义 SDK 基础异常及 Provider 相关异常（可重试 vs 协议错误）。
"""

from __future__ import annotations


class SecError(Exception):
    """SDK 基础异常。"""


class RetryableProviderError(SecError):
    """可重试的 Provider 错误（连接错误、429、5xx）。"""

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


class ProviderProtocolError(SecError):
    """Provider 协议格式错误（不可重试）。"""


class EmbedderError(SecError):
    """Embedding 调用失败。"""


class JevError(SecError):
    """Jev 兼容决策服务调用失败或响应不符合协议。"""


class ProceduralError(SecError):
    """行为资源加载、技能选择或上下文预算失败。"""


class KeywordSyncError(SecError):
    """BM25 关键词索引同步失败（向量已写入事务，整体回滚）。"""


class VersionConflictError(SecError):
    """乐观锁冲突：版本不匹配，并发写被拒。"""


class StorageError(SecError):
    """存储层前置条件未满足（如缺表、schema 未就绪）。

    和原始 SQLAlchemy 错误的区别：带「怎么修」的指引。
    典型场景：`SessionStore("database", ensure_schema=False)` 但没跑迁移。
    """
