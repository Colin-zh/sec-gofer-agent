"""config 包 —— 配置管理 + **统一 settings 入口**。

| API | 作用 |
| --- | --- |
| `Settings` / `Settings.from_env()` | 配置模型与加载 |
| `configure(settings)` | 设进程/上下文默认（`None` = 从 env 重建） |
| `current_settings()` | 读当前默认（没 configure 过就惰性从 env 建一份） |

优先级（高低）：**显式参数 > `configure()` 设过的 > 环境变量 > 字段默认值**。

```python
sec.configure(settings)          # 一次
report = evaluate([case], metrics=[...])   # 之后各处不必再传 settings
```

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（D5）
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING

from sec.config.settings import Settings

if TYPE_CHECKING:
    pass

__all__ = ["Settings", "configure", "current_settings"]

_DEFAULT: ContextVar[Settings | None] = ContextVar("sec_settings", default=None)


def configure(settings: Settings | None = None) -> Settings:
    """设当前上下文的默认 settings，并返回生效的那份。

    `None` = 从环境变量重建（`Settings.from_env()`）。
    """
    resolved = settings if settings is not None else Settings.from_env()
    _DEFAULT.set(resolved)
    return resolved


def current_settings() -> Settings:
    """读当前默认 settings；没配置过就惰性从环境变量建一份（并记住）。"""
    existing = _DEFAULT.get()
    if existing is not None:
        return existing
    resolved = Settings.from_env()
    _DEFAULT.set(resolved)
    return resolved
