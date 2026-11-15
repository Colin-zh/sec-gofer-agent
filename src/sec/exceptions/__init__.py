"""exceptions 包 —— 异常体系。

对外导出：SDK 异常层级（基础异常 + Provider 相关异常 + Embedding/存储异常）。
"""

from sec.exceptions.errors import (
    EmbedderError,
    JevError,
    ProceduralError,
    ProviderProtocolError,
    RetryableProviderError,
    SecError,
    StorageError,
    VersionConflictError,
)

__all__ = [
    "SecError",
    "RetryableProviderError",
    "ProviderProtocolError",
    "EmbedderError",
    "JevError",
    "ProceduralError",
    "VersionConflictError",
    "StorageError",
]
