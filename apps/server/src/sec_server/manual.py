"""能力手册：把 `docs/notes/` 里的设计文档变成产品内可浏览的手册（**只读**）。

## 为什么读文件、不进 DB

文档是**同一个 Obsidian vault**（`docs/notes`，上百篇 md，带 front-matter 与双链）。
它本来就随仓库走（git / diff / 双链校验 `scripts/check_docs.py`），再抄一份进 DB
只会产生两份真相。所以这里只做「扫目录 → 解析 → 渲染前处理」。

## 三条链路

| 端点 | 做什么 |
| --- | --- |
| `tree` | 扫目录 → 分组（vault 子库 → 二级目录）+ 每篇的 front-matter 元信息 |
| `page` | 读单篇：剥 front-matter、抽标题/大纲、**把 `[[双链]]` 换成普通 markdown 链接** |
| `search` | 全量扫（167 篇 ≈ 2MB，10ms 级）：标题/路径命中优先，其次正文，带命中片段 |

## 关键取舍

- **缓存按目录签名失效**（每个 `.md` 的 mtime）：和 `AgentRegistry` 同一套思路 ——
  在宿主上直接改文档，前端刷新就能看到，不用重启 server。
- **双链解析照抄 `check_docs.py`**：`[[a/b]]` 精确命中 `a/b.md`，也允许省略子库前缀
  （`[[runtime/runner]]` → `SecGoferAgent/runtime/runner.md`）。
- **只读且不出根目录**：路径必须落在 `docs_root` 内、后缀 `.md`，防穿越。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sec.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["ManualDocs"]

#: 左侧目录的**固定顺序**。显式写死而不是靠字母序：根目录那篇 `应用总览` 的 key 是
#: 中文，字母序会把它排到最后。想换顺序改这里就行。
_GROUP_ORDER = ("应用总览", "SecGoferAgent", "SecGoferServer", "SecGoferWeb")

#: 分组 → 展示名（根目录的 `应用总览` 对外叫「Sec-Gofer-Agent总览」）
_GROUP_LABELS = {
    "应用总览": "Sec-Gofer-Agent总览",
    "SecGoferAgent": "SDK 能力",
    "SecGoferServer": "服务端",
    "SecGoferWeb": "前端",
}

#: 二级目录 → 展示名（没登记的用目录名本身）
_SECTION_LABELS = {
    "evaluation": "评估",
    "runtime": "运行时",
    "orchestration": "编排",
    "tools": "工具",
    "cognition": "认知",
    "guardrails": "护栏",
    "observability": "观测",
    "session": "会话",
    "storage": "存储",
    "llm": "模型",
    "prompt": "提示词",
    "retrieval": "检索",
    "agent": "Agent",
    "messages": "消息",
    "config": "配置",
    "exceptions": "异常",
    "utils": "工具函数",
    "harness": "Harness",
}

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
_WIKI = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
#: 代码块 / 行内代码：这些区域里的 `[[...]]` 是语法本身（Python 嵌套下标、JS 数组），
#: 不能当双链改写。先试围栏再试行内，整段跳过。
_CODE = re.compile(r"(```.*?```|~~~.*?~~~|`[^`\n]*`)", re.S)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.M)


@dataclass(frozen=True, slots=True)
class _Doc:
    path: str  # vault 相对路径，不含 `.md`
    title: str
    tags: tuple[str, ...]
    status: str
    module: str
    group: str
    section: str


def _parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """剥掉 front-matter，返回 (meta, 正文)。解析失败当没有 front-matter。"""
    match = _FRONT_MATTER.match(text)
    if match is None:
        return {}, text
    try:
        import yaml

        meta = yaml.safe_load(match.group(1)) or {}
    except Exception:  # noqa: BLE001 — 坏 yaml 不该让整页挂
        return {}, text[match.end() :]
    if not isinstance(meta, dict):
        return {}, text[match.end() :]
    return meta, text[match.end() :]


def _title_of(body: str, fallback: str) -> str:
    for level, text in _HEADING.findall(body):
        if level == "#":
            return text.strip()
    return fallback


def _rewrite_wiki(body: str, replace: Any) -> str:
    """把正文里（**代码之外**的）`[[双链]]` 交给 `replace` 改写。

    代码块和行内代码原样保留：文档里很多片段是 Python 的 `list[list[X]]`、
    JS 的 `[[a, b], ...]`，它们看起来也是 `[[`，但不是双链。
    """
    parts = _CODE.split(body)
    # split 带捕获组 → 偶数下标是普通文本，奇数下标是代码片段
    return "".join(
        part if index % 2 else _WIKI.sub(replace, part) for index, part in enumerate(parts)
    )


class ManualDocs:
    """`docs/notes` 的只读视图（带目录签名缓存）。"""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._cache: tuple[tuple[tuple[str, float], ...], tuple[_Doc, ...]] | None = None

    # ── 扫描 ──

    def _signature(self) -> tuple[tuple[str, float], ...]:
        if not self._root.is_dir():
            return ()
        items: list[tuple[str, float]] = []
        try:
            for path in sorted(self._root.rglob("*.md")):
                if ".obsidian" in path.parts:
                    continue
                try:
                    items.append((str(path.relative_to(self._root)), path.stat().st_mtime))
                except OSError:
                    continue
        except OSError:
            return ()
        return tuple(items)

    def _docs(self) -> tuple[_Doc, ...]:
        signature = self._signature()
        if self._cache is not None and self._cache[0] == signature:
            return self._cache[1]
        docs: list[_Doc] = []
        for rel, _mtime in signature:
            path = self._root / rel
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            meta, _body = _parse_front_matter(text)
            parts = rel[:-3].split("/")  # 去掉 .md
            group = parts[0] if parts else ""
            section = parts[1] if len(parts) > 2 else ""
            docs.append(
                _Doc(
                    path=rel[:-3],
                    title=_title_of(_body, parts[-1] if parts else rel),
                    tags=tuple(str(t) for t in (meta.get("tags") or ())),
                    status=str(meta.get("status") or ""),
                    module=str(meta.get("所属模块") or ""),
                    group=group,
                    section=section,
                )
            )
        self._cache = (signature, tuple(docs))
        return self._cache[1]

    # ── 查询 ──

    def tree(self) -> dict[str, Any]:
        groups: dict[str, dict[str, dict[str, Any]]] = {}
        for doc in self._docs():
            section = groups.setdefault(doc.group, {}).setdefault(
                doc.section,
                {
                    "key": doc.section,
                    "label": _SECTION_LABELS.get(doc.section, doc.section or "总览"),
                    "docs": [],
                },
            )
            section["docs"].append(
                {
                    "path": doc.path,
                    "title": doc.title,
                    "tags": list(doc.tags),
                    "status": doc.status,
                    "module": doc.module,
                }
            )

        def _rank(key: str) -> tuple[int, str]:
            # 登记过的分组按 `_GROUP_ORDER` 排；没登记的排最后，内部按字母序
            if key in _GROUP_ORDER:
                return (_GROUP_ORDER.index(key), key)
            return (len(_GROUP_ORDER), key)

        return {
            "groups": [
                {
                    "key": key,
                    "label": _GROUP_LABELS.get(key, key),
                    "sections": sorted(sections.values(), key=lambda s: (s["key"] != "", s["key"])),
                }
                for key, sections in sorted(groups.items(), key=lambda kv: _rank(kv[0]))
            ]
        }

    def _resolve(self, path: str) -> Path | None:
        """vault 相对路径 → 真实文件（必须在根目录内、后缀 .md）。"""
        if not path or path.startswith("/") or ".." in path.split("/"):
            return None
        target = (self._root / f"{path}.md").resolve()
        try:
            target.relative_to(self._root.resolve())
        except ValueError:
            return None
        return target if target.is_file() else None

    def _link_map(self) -> dict[str, str]:
        """`[[双链]]` 的目标 → 真实 path。

        规则照抄 `check_docs.py`：带 `/` 的按 vault 相对路径匹配（也允许省略子库前缀
        `[[runtime/runner]]`）；**不带 `/` 的按文件名匹配**（`[[消息总览]]` →
        `SecGoferAgent/messages/消息总览`）。重名时先到先得，和 check_docs 一致 ——
        宁可指到其中一篇，也别让整篇的链接全是死文字。
        """
        mapping: dict[str, str] = {}
        for doc in self._docs():
            mapping[doc.path] = doc.path
            parts = doc.path.split("/", 1)
            if len(parts) == 2:
                mapping.setdefault(parts[1], doc.path)
            mapping.setdefault(doc.path.rsplit("/", 1)[-1], doc.path)
        return mapping

    def page(self, path: str) -> dict[str, Any] | None:
        target = self._resolve(path)
        if target is None:
            return None
        text = target.read_text(encoding="utf-8")
        meta, body = _parse_front_matter(text)
        title = _title_of(body, path.split("/")[-1])
        links = self._link_map()

        def _replace(match: re.Match[str]) -> str:
            # 表格里的双链要写成 `[[doc\|label]]`（Obsidian 的管道转义）→ 去掉尾部反斜杠
            raw = match.group(1).strip().rstrip("\\").strip()
            label = match.group(2)
            anchor = ""
            if "#" in raw:  # [[文档#小节]]：锚点拼回 URL，查表时只看文档名
                raw, _, fragment = raw.partition("#")
                raw = raw.strip()
                if fragment.strip():
                    anchor = f"#{fragment.strip()}"
            resolved = links.get(raw)
            if resolved is None:
                return match.group(0)  # 解析不到就原样保留（前端会灰掉）
            return f"[{label or raw}](/manual/{resolved}{anchor})"

        return {
            "path": path,
            # 页面顶部显示「这是哪个文件」，正文的 H1 显示「这篇文档讲什么」
            "filename": path.rsplit("/", 1)[-1] + ".md",
            "title": title,
            "tags": [str(t) for t in (meta.get("tags") or ())],
            "status": str(meta.get("status") or ""),
            "module": str(meta.get("所属模块") or ""),
            "markdown": _rewrite_wiki(body, _replace),
            "outline": [
                {"level": len(level), "text": text_.strip()}
                for level, text_ in _HEADING.findall(body)
                if 2 <= len(level) <= 3
            ],
        }

    def search(self, query: str, *, limit: int = 30) -> dict[str, Any]:
        needle = query.strip().lower()
        if not needle:
            return {"items": []}
        hits: list[tuple[int, dict[str, Any]]] = []
        for doc in self._docs():
            title_hit = needle in doc.title.lower() or needle in doc.path.lower()
            target = self._resolve(doc.path)
            if target is None:
                continue
            try:
                text = target.read_text(encoding="utf-8")
            except OSError:
                continue
            _meta, body = _parse_front_matter(text)
            body_hit = needle in body.lower()
            if not title_hit and not body_hit:
                continue
            snippet = ""
            if body_hit:
                index = body.lower().find(needle)
                start = max(0, index - 40)
                snippet = body[start : index + 80].replace("\n", " ").strip()
            hits.append(
                (
                    0 if title_hit else 1,
                    {
                        "path": doc.path,
                        "title": doc.title,
                        "status": doc.status,
                        "snippet": snippet,
                    },
                )
            )
        hits.sort(key=lambda item: (item[0], item[1]["title"]))
        return {"items": [item for _rank, item in hits[:limit]]}
