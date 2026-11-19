"""门禁 ④：`__init__` 接受了参数却从不使用 —— 「配置被静默吞掉」的静态形态。

```bash
uv run python scripts/check_knobs.py
```

为什么要有它：调用方以为设置了某个开关，代码里根本没接线。运行时不报错，
只是结果和预期不一样（本轮踩到的 `judge=` / `threshold=` 都是这个家族）。

判定：参数必须在函数体内被引用（作为 `Name` 读取，或赋给属性）。
豁免：参数名以 `_` 开头（占位），或在 `ALLOW` 里显式登记并写理由。

设计文档：docs/notes/SecGoferAgent/工程质量门禁.md
"""

from __future__ import annotations

import ast
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src/sec"

#: 明确豁免：`(相对路径, 函数名, 参数名)` → 理由。
#: **不做「整个文件忽略」**——那等于把门禁关掉。
ALLOW: dict[tuple[str, str, str], str] = {}


def _used_names(node: ast.AST) -> set[str]:
    """函数体里被读到的名字（含属性、f-string 里的名字）。"""
    used: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
            used.add(child.id)
        elif isinstance(child, ast.Attribute):
            used.add(child.attr)
        elif isinstance(child, ast.arg):
            used.add(child.arg)
    return used


def _params(node: ast.FunctionDef) -> list[str]:
    args = node.args
    names = [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    return [n for n in names if n not in {"self", "cls"}]


def _owner(node: ast.FunctionDef) -> str:
    """报错里带上级类名（`Guard.__init__`），否则一行里看不出是哪个类。"""
    return f"{node.name}()"


def check_file(path: pathlib.Path) -> list[str]:
    rel = path.relative_to(ROOT).as_posix()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError as exc:  # 语法错交给 ruff，这里不重复报
        return [f"{rel}: 无法解析（{exc.msg}）"]

    errors: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != "__init__":
            continue
        # 函数体：跳过装饰器与签名本身
        body = ast.Module(body=node.body, type_ignores=[])
        used = _used_names(body)
        for name in _params(node):
            if name.startswith("_"):
                continue
            if name in used:
                continue
            if (rel, node.name, name) in ALLOW:
                continue
            errors.append(f"❌ {rel}:{node.lineno} {_owner(node)} 未使用参数 {name!r}")
    return errors


def main() -> int:
    errors: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        errors.extend(check_file(path))

    if errors:
        print(f"❌ {len(errors)} 处「参数被接受但从未使用」：\n")
        for line in errors:
            print("  " + line)
        print("\n修法：把参数接进函数体；确实是占位的改名加 `_` 前缀，或在 ALLOW 里登记理由。")
        return 1

    print("✅ 参数门禁通过（所有 `__init__` 参数都被用到）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
