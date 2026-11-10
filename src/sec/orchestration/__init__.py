"""orchestration 包 —— 多 Agent 编排。

两种控制权模型，本质相反：

| 机制 | 控制权 | 实现位置 | 文档 |
| --- | --- | --- | --- |
| `as_tool` | 留在父 Agent（委托 + 回收结果） | 本包 | [[orchestration/subagent]] |
| `handoff` | 转移给子 Agent（父退出） | **`runtime/`**（执行机制） | [[runtime/handoff]] |

**为什么 handoff 的实现不在本包**：交接要求 `run_loop` 能中断并换 agent，
所以信号、工具生成、记录类型都必须在 runtime（下层）。本包只保留
`as_tool` 这个**用户侧组合原语**。

    from sec.orchestration import as_tool

    researcher = Agent(name="researcher", instructions="查资料。", read_only=True)
    writer = Agent(
        name="writer",
        instructions="需要资料时调 researcher。",
        tools=(as_tool(researcher, settings=settings),),
    )
"""

from sec.orchestration.subagent import OutputExtractor, as_tool
from sec.runtime.handoff_tools import handoff_tool, handoff_tool_name, handoff_tools
from sec.runtime.signals import HandoffRecord, HandoffRequest, HandoffSignal

__all__ = [
    "as_tool",
    "OutputExtractor",
    "HandoffRecord",
    "HandoffRequest",
    "HandoffSignal",
    "handoff_tool",
    "handoff_tool_name",
    "handoff_tools",
]
