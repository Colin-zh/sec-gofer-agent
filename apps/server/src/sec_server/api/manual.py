"""能力手册（`docs/notes` 的只读浏览）：目录树 / 单篇 / 搜索。

逻辑在 `sec_server.manual`（扫目录 + front-matter + 双链解析），这里只做路由与缓存。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status

from sec_server.deps import SettingsDep
from sec_server.manual import ManualDocs

router = APIRouter(tags=["manual"])

#: 一个进程一份（内部按目录签名失效，改文档不用重启）
_instances: dict[str, ManualDocs] = {}


def _docs(settings: Any) -> ManualDocs:
    root = str(getattr(settings, "docs_root", "") or "")
    key = root or "(unset)"
    if key not in _instances:
        _instances[key] = ManualDocs(settings.docs_root)
    return _instances[key]


@router.get("/manual/tree")
async def manual_tree(settings: SettingsDep) -> dict[str, Any]:
    """vault 目录树：子库 → 二级目录 → 文档（带 front-matter 元信息）。"""
    return _docs(settings).tree()


@router.get("/manual/page")
async def manual_page(settings: SettingsDep, path: str = Query(min_length=1)) -> dict[str, Any]:
    """单篇：剥掉 front-matter、把 `[[双链]]` 换成内部链接、抽大纲。"""
    body = _docs(settings).page(path)
    if body is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"doc not found: {path}")
    return body


@router.get("/manual/search")
async def manual_search(
    settings: SettingsDep,
    q: str = Query(min_length=1),
    limit: int = Query(default=30, ge=1, le=200),
) -> dict[str, Any]:
    """全量扫：标题/路径命中优先，其次正文命中（带片段）。"""
    return _docs(settings).search(q, limit=limit)


__all__ = ["router"]
