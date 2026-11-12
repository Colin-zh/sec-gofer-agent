"""sec-server：`sec` Agent SDK 的 HTTP/WebSocket 门面。

只依赖 `sec` 包（不修改 SDK）；补齐三个 SDK 没有的东西：
后台 run 管理（`runs`）、trace 持久化（`trace_store`）、定时任务（`scheduler`）。

设计文档：`docs/notes/SecGoferServer/服务总览.md`
"""

__all__ = ["__version__"]
__version__ = "0.1.0"
