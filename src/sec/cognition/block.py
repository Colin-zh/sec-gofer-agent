"""行为正文的加载原语（被 procedural 与 skills 共用）。

**为什么单独一个模块**：`ProceduralBlock` 同时被「用户偏好 / 执行规则」（procedural）
和「技能正文」（skills）产出。放在任一包里都会造成循环 import。
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Literal, Protocol

from sec.exceptions.errors import ProceduralError
from sec.storage.repo_store import RepoStore

ProceduralCategory = Literal["user_preference", "execution_rule", "skill"]

PLATFORM_SCOPE = "platform"

# 知识库的「所有人可见」scope。`Cognition.retrieve` 会把它并入每次检索的
# scopes（BM25 是跨源共享分支，不走 Knowledge 的包装）。
# **保留字**：`Memory` 拒绝把它当作用户身份用，否则该用户的事实记忆会变成公共。
PUBLIC_SCOPE = "public"
"""平台级仓库 scope：技能市场 / 公司制度规则，所有用户共享只读。"""


class HasUserId(Protocol):
    """只要求 `user_id` 的上下文协议（`ProceduralContext` 结构性满足）。

    放协议而不是导入 `ProceduralContext`：`skills` 不能反向依赖 `procedural`。
    """

    @property
    def user_id(self) -> str | None: ...


def validate_repository_scope(repository: RepoStore | None, context: HasUserId) -> None:
    """平台级放行；用户级仓库必须与运行身份匹配。"""
    if repository is None or repository.scope == PLATFORM_SCOPE:
        return
    if context.user_id != repository.scope:
        raise ProceduralError("procedural repository scope does not match the run user")


@dataclass(frozen=True, slots=True)
class ProceduralBlock:
    """一次加载的完整正文快照，不复制辅助脚本或执行它们。"""

    name: str
    content: str
    category: ProceduralCategory
    source: Path
    content_hash: str


def _file_stamp(path: Path) -> tuple[int, int] | None:
    """(mtime_ns, size)：文件不存在或不可读时返回 None（指纹仍可比较）。"""
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _strip_frontmatter(content: str) -> str:
    """剥掉 YAML frontmatter（首行 `---` 到闭合 `---`），返回正文。

    元数据（name / description / when_to_use）已单独解析并渲染，
    正文里再带一遍 frontmatter 就是重复信息 + token 浪费。
    对齐 pi（`stripFrontmatter`）/ sleuth（`parse_file`）/ sec-main（`_frontmatter`）。
    """
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return content
    try:
        closing = lines.index("---", 1)
    except ValueError:
        return content  # 无闭合 → 不是 frontmatter，原样返回
    body = "\n".join(lines[closing + 1 :]).strip()
    return body or content  # 只有 frontmatter、没有正文时保留原文（避免空块）


def _block(
    content: str, path: Path, name: str, category: ProceduralCategory
) -> tuple[ProceduralBlock, ...]:
    if not content.strip():
        return ()
    return (
        ProceduralBlock(
            name=name,
            content=content if category != "skill" else _strip_frontmatter(content),
            category=category,
            source=path,
            # 版本标识用全文（含 frontmatter）：改元数据也算版本变化
            content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        ),
    )


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ProceduralError(f"could not read procedural resource {path}: {exc}") from exc


async def _read_block(
    path: Path, name: str, category: ProceduralCategory
) -> tuple[ProceduralBlock, ...]:
    return _block(await asyncio.to_thread(_read_text, path), path, name, category)


def _repository_path(path: str | Path, *, label: str) -> str:
    text = path.as_posix() if isinstance(path, Path) else path
    if (
        not isinstance(text, str)
        or not text
        or text.startswith("/")
        or "\\" in text
        or PureWindowsPath(text).drive
        or any(part in ("", ".", "..") for part in text.split("/"))
    ):
        raise ValueError(f"{label} must be a safe relative repository path: {path!r}")
    return text


async def _read_repository_block(
    repository: RepoStore,
    relative: str,
    name: str,
    category: ProceduralCategory,
    *,
    revision: str,
) -> tuple[ProceduralBlock, ...]:
    content = await asyncio.to_thread(repository.read, relative, revision=revision)
    if content is None:
        return ()
    return _block(content, Path(repository.path) / relative, name, category)
