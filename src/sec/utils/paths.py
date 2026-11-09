"""路径安全：把访问限制在已注册的根目录内。"""

from __future__ import annotations

from pathlib import Path

from sec.exceptions.errors import SecError


class PathEscapeError(SecError):
    """请求的路径逃出了允许的根目录。"""


def checked_path(path: Path, root: Path, *, label: str) -> Path:
    """解析并校验 `path` 落在 `root` 内，返回解析后的绝对路径。

    为什么要它：模型给的参数（技能名、资源相对路径）**不可信**——
    `../../etc/passwd`、符号链接指向外部，都必须在这里挡住。
    """
    try:
        resolved_root = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise PathEscapeError(f"could not resolve {label} {path}: {exc}") from exc
    if not resolved.is_relative_to(resolved_root):
        raise PathEscapeError(f"{label} escapes registered root: {path}")
    return resolved
