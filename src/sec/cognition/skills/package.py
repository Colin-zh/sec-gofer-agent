"""技能包解析：frontmatter 严格子集 + 路径校验。

**全部是无状态函数**（原 `SkillSource` 的 `@staticmethod`），不依赖实例状态。
在这里而不是 `source.py`：`SkillSource` 已有 400+ 行，解析与存储/缓存无关。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from sec.cognition.skills.models import Skill
from sec.exceptions.errors import ProceduralError


def read_metadata(skill_file: Path) -> tuple[str, str, str]:
    try:
        content = skill_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ProceduralError(f"could not read skill package metadata {skill_file}: {exc}") from exc
    return parse_metadata(content, skill_file)


def parse_metadata(content: str, skill_file: Path) -> tuple[str, str, str]:
    lines = content.splitlines()
    if not lines or lines[0] != "---":
        raise ProceduralError(f"invalid skill frontmatter in {skill_file}: expected opening ---")
    try:
        closing = lines.index("---", 1)
    except ValueError as exc:
        raise ProceduralError(
            f"invalid skill frontmatter in {skill_file}: missing closing ---"
        ) from exc

    values: dict[str, str] = {}
    index = 1
    while index < closing:
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if line.startswith((" ", "\t")) or ":" not in line:
            raise ProceduralError(
                f"unsupported skill frontmatter syntax in {skill_file} at line {index + 1}"
            )
        key, raw_value = line.split(":", 1)
        if not re.fullmatch(r"[a-z][a-z0-9_]*", key):
            raise ProceduralError(
                f"unsupported skill frontmatter key in {skill_file} at line {index + 1}"
            )
        if key in values:
            raise ProceduralError(f"duplicate skill frontmatter field {key!r} in {skill_file}")
        raw_value = raw_value.strip()
        if raw_value in {"|", ">"}:
            block_lines: list[str] = []
            index += 1
            while index < closing and (
                not lines[index].strip() or lines[index].startswith((" ", "\t"))
            ):
                block_line = lines[index]
                if "\t" in block_line:
                    raise ProceduralError(
                        f"tabs are unsupported in skill frontmatter blocks in {skill_file}"
                    )
                block_lines.append(block_line)
                index += 1
            nonblank = [line for line in block_lines if line.strip()]
            if not nonblank or any(not line.startswith(" ") for line in nonblank):
                raise ProceduralError(f"invalid indented block scalar for {key!r} in {skill_file}")
            indentation = min(len(line) - len(line.lstrip(" ")) for line in nonblank)
            stripped = [line[indentation:] if line.strip() else "" for line in block_lines]
            if raw_value == "|":
                value = "\n".join(stripped).strip()
            else:
                paragraphs: list[str] = []
                paragraph: list[str] = []
                for block_line in stripped:
                    if block_line:
                        paragraph.append(block_line.strip())
                    elif paragraph:
                        paragraphs.append(" ".join(paragraph))
                        paragraph = []
                if paragraph:
                    paragraphs.append(" ".join(paragraph))
                value = "\n\n".join(paragraphs)
            values[key] = value
            continue
        if not raw_value:
            raise ProceduralError(
                f"unsupported empty or nested skill frontmatter value for {key!r} in {skill_file}"
            )
        if raw_value.startswith('"'):
            try:
                value = json.loads(raw_value)
            except json.JSONDecodeError as exc:
                raise ProceduralError(
                    f"invalid quoted skill frontmatter value for {key!r} in {skill_file}"
                ) from exc
            if not isinstance(value, str):
                raise ProceduralError(f"skill frontmatter values must be strings in {skill_file}")
        elif raw_value.startswith("'"):
            if not re.fullmatch(r"'(?:[^']|'')*'", raw_value):
                raise ProceduralError(
                    f"invalid quoted skill frontmatter value for {key!r} in {skill_file}"
                )
            value = raw_value[1:-1].replace("''", "'")
        else:
            if raw_value[0] in "&*![]{}|>@`'\"%":
                raise ProceduralError(
                    f"unsupported skill frontmatter value syntax for {key!r} in {skill_file}"
                )
            value = raw_value
        values[key] = value
        index += 1

    for required in ("name", "description"):
        if not values.get(required, "").strip():
            raise ProceduralError(
                f"skill frontmatter in {skill_file} requires non-empty {required!r}"
            )
    return values["name"], values["description"], values.get("when_to_use", "")


def checked_path(path: Path, root: Path, *, label: str) -> Path:
    try:
        resolved_root = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ProceduralError(f"could not resolve {label} {path}: {exc}") from exc
    if not resolved.is_relative_to(resolved_root):
        raise ProceduralError(f"{label} escapes registered skill package root: {path}")
    return resolved


def package_skill(package_root: Path, catalog_root: Path | None = None) -> Skill:
    try:
        root = package_root.resolve(strict=True)
    except OSError as exc:
        raise ProceduralError(
            f"could not resolve skill package directory {package_root}: {exc}"
        ) from exc
    if not root.is_dir():
        raise ProceduralError(f"skill package root is not a directory: {package_root}")
    if catalog_root is not None:
        catalog = catalog_root.resolve(strict=True)
        if not root.is_relative_to(catalog):
            raise ProceduralError(
                f"skill package directory escapes registered directory: {package_root}"
            )
    skill_file = checked_path(root / "SKILL.md", root, label="skill metadata file")
    if not skill_file.is_file():
        raise ProceduralError(f"skill package has no SKILL.md file: {root}")
    name, description, when_to_use = read_metadata(skill_file)
    return Skill(name, description, skill_file, when_to_use, root)
