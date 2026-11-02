"""执行命令工具：bash(command, timeout)。"""

from __future__ import annotations

import subprocess

from sec.tools.tool import tool


@tool(read_only=False, destructive=True, idempotent=False, open_world=True)
def bash(command: str, timeout: int = 120) -> str:
    """执行 shell 命令，返回合并的 stdout + stderr（可能截断）。"""
    result = subprocess.run(
        command,
        shell=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return (result.stdout or "") + (result.stderr or "")
