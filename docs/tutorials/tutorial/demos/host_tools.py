"""宿主自定义工具模块（`python:` namespace 的接线演示）。

真实产品里，这个模块由**宿主（平台）**提供——server / app 自己写 `@tool`，
然后在 agent 的 harness.yaml 里用 `python:host_tools:calculator` 引用。

`tutorial/demos/` 不是包，所以 `tutorial/demos/12_custom_tool.py` 先把本目录加进
`sys.path`，让 `import host_tools` 能找到。别把它放进 `src/sec/` ——
那是 SDK 框架代码，宿主的工具不属于 SDK（见 docs/notes/SecGoferAgent/harness/builtin_agents.md）。
"""

from __future__ import annotations

import ast
import operator
from typing import Any

from sec import tool

#: 支持的双目 / 单目运算符（白名单，其余一律拒绝）
_BINOPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARYOPS: dict[type[ast.unaryop], Any] = {
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _eval(node: ast.AST) -> int | float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARYOPS:
        return _UNARYOPS[type(node.op)](_eval(node.operand))
    raise ValueError(f"unsupported node: {type(node).__name__}")


@tool(name="calculator", read_only=True, destructive=False, idempotent=True, open_world=False)
def calculator(expression: str) -> str:
    """安全计算算术表达式。

    只支持数字和 `+ - * / // % ** ()`，不接受函数调用、变量、下标。
    示例：`calculator("2 + 3 * 4")` → `"14"`。
    """
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        return f"表达式语法错误: {exc}"
    try:
        return str(_eval(tree.body))
    except (ValueError, ZeroDivisionError) as exc:
        return f"计算失败: {exc}"


__all__ = ["calculator"]
