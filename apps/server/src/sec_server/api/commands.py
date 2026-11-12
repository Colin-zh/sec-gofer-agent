"""斜杠命令清单（**静态**）。

为什么是静态：这些命令是前端行为（`/new` 切草稿、`/stop` 发 cancel 帧），
server 端没有对应的执行器。做成端点只是让 `/commands` 页有数据源、
且文案不用在两个前端各写一遍。

**不发到模型上下文**：它们是 UI 指令，不是给模型读的规则
（那个是 `ExecutionRules`，另一回事）。
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["commands"])


class CommandOut(BaseModel):
    name: str
    title: str
    description: str
    shortcut: str = ""
    """在 web 上的等价操作（空 = 只能通过本页点）。"""


COMMANDS: tuple[CommandOut, ...] = (
    CommandOut(
        name="/new",
        title="新对话",
        description="开一个空会话。草稿态，第一条消息发出时才落库。",
        shortcut="⌘/Ctrl+N",
    ),
    CommandOut(
        name="/stop",
        title="停止",
        description="取消当前 run。已执行的工具不回滚。",
        shortcut="输入框清空后点「停止」",
    ),
    CommandOut(
        name="/steer",
        title="引导",
        description="插一句进当前 turn，模型下一次迭代就能看到（最多等一个工具步骤）。",
        shortcut="⌘/Ctrl+Shift+Enter",
    ),
    CommandOut(
        name="/followup",
        title="追加",
        description="排队：当前 turn 结束后开新 turn。",
        shortcut="⌘/Ctrl+Alt+Enter",
    ),
    CommandOut(
        name="/retry",
        title="重新生成",
        description="从某条回复的提问重新生成，不重复追加提问。旧回复仍在树里。",
        shortcut="操作栏的「重新生成」",
    ),
    CommandOut(
        name="/fork",
        title="分支",
        description="从某条消息分叉出新会话（entry id 全部重分配，互不影响）。",
        shortcut="操作栏的「分支」",
    ),
    CommandOut(
        name="/help",
        title="帮助",
        description="打开这份清单。",
        shortcut="侧栏「快捷指令」",
    ),
)


@router.get("/commands")
async def list_commands() -> dict[str, object]:
    return {"items": [item.model_dump() for item in COMMANDS]}


__all__ = ["COMMANDS", "router"]
