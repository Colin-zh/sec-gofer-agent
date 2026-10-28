"""检查点存储。

保存任务执行状态快照（JSON），支持失败后从中间状态恢复。
"""

from __future__ import annotations

import json
import time
from typing import Any

from sqlalchemy import delete

from sec.storage.engine import Database
from sec.storage.models import CheckpointRow


class CheckpointStore:
    """任务存档点：save / load / clear。"""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def save(self, session_id: str, state: dict[str, Any]) -> None:
        """保存状态快照（一个 session 一个快照，覆盖更新）。"""
        async with self._db.session() as s:
            existing = await s.get(CheckpointRow, session_id)
            if existing is None:
                s.add(
                    CheckpointRow(
                        id=session_id,
                        session_id=session_id,
                        state=json.dumps(state, ensure_ascii=False),
                        timestamp=time.time(),
                    )
                )
            else:
                existing.state = json.dumps(state, ensure_ascii=False)
                existing.timestamp = time.time()
            await s.commit()

    async def load(self, session_id: str) -> dict[str, Any] | None:
        """加载状态快照；无则返回 None。"""
        async with self._db.session() as s:
            row = await s.get(CheckpointRow, session_id)
        if row is None:
            return None
        return json.loads(row.state)

    async def clear(self, session_id: str) -> None:
        """清理快照（任务完成/过期后）。"""
        async with self._db.session() as s:
            await s.execute(delete(CheckpointRow).where(CheckpointRow.session_id == session_id))
            await s.commit()
