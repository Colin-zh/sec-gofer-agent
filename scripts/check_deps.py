"""导包检查（CI 用）：模块级循环 + 包级层级倒挂。

**为什么用模块级环而不是包级**：包级聚合会把「A 包的 x 模块 import B 包的 y」
和「B 包的 z 模块 import A 包的 w」凑成一个假环。真正会炸（或需要延迟 import）
的是**模块级**环。

**为什么不追求零倒挂**：一部分「倒挂」是数据契约住在上层包导致的
（`ToolSpec` / `AgentDefinition` / `Event` 常量），下沉它们的成本大于收益。
这些在 `KNOWN_LAYER_EXCEPTIONS` 里显式登记，其余必须为 0。

用法：`uv run python scripts/check_deps.py`
"""

from __future__ import annotations

import ast
import pathlib
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src/sec"

# 分层（数字大 = 上层，只能向下依赖）
LAYER: dict[str, int] = {
    "utils": 0,
    "exceptions": 0,
    "config": 0,
    "messages": 1,
    "llm": 1,
    "storage": 2,
    "tools": 2,
    "retrieval": 2,
    "session": 3,
    "cognition": 4,
    "guardrails": 4,
    "runtime": 5,
    "agent": 6,
    "harness": 7,
    "orchestration": 7,
    "observability": 8,
    "evaluation": 8,
}

# 已知取舍：(下层包, 上层包) → 理由
KNOWN_LAYER_EXCEPTIONS: dict[tuple[str, str], str] = {
    ("cognition", "runtime"): "TokenEstimator 的实现住在 runtime（函数内延迟 import）",
    (
        "guardrails",
        "runtime",
    ): "只用 Event 常量（25 个常量和 32 个工厂方法在同一个类，拆开会破坏 API）",
    ("tools", "runtime"): "isolated executor 发 tool_execution 事件",
    ("tools", "observability"): "isolated executor 用 span() 记录子进程",
    ("llm", "tools"): "ToolSpec 是「模型看到的工具描述」，住在 tools",
    ("runtime", "agent"): "AgentDefinition / ResourceRef 是数据契约，被 assembly/resolver 消费",
    (
        "runtime",
        "observability",
    ): "runner 用 metering/tracing；observability 混了基础工具和上层装配",
    ("storage", "session"): "SessionStatus 枚举住在 session",
    (
        "storage",
        "observability",
    ): "vector_store 给 embedding 调用打 `span()` —— 不打点的话记忆写入在 trace 里是纯空白",
    (
        "cognition",
        "observability",
    ): "procedural maintenance 给 git 操作打 `span()` —— git 子进程是主要耗时但原本无事件",
    (
        "orchestration",
        "observability",
    ): (
        "as_tool 给委托打 `span('agent:<name>')` —— 子 run 是独立 trace 树，"
        "父树只靠这个 span 知道「委托过」"
    ),
}


def _module_of(path: pathlib.Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return "sec." + ".".join(parts)


def _imports(path: pathlib.Path, self_mod: str) -> list[str]:
    """**只取模块顶层**的 import。

    `if TYPE_CHECKING:` 和函数内的 `from ... import ...` 都**不算**：
    前者是类型依赖（运行时无环），后者是刻意的延迟 import（正是解环/解倒挂的手段）。
    只有顶层 import 才会在模块加载时真的炸。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    # `_module_of` 已经去掉了 `__init__`，所以这里必须靠 path 判断：
    # `__init__.py` 里 `from .x import y` 的 base 是**它自己**；普通模块是**父包**。
    pkg = self_mod if path.name == "__init__.py" else self_mod.rpartition(".")[0]
    for node in tree.body:  # ← 顶层，不 walk
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            continue
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".")
                base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                mod = ".".join([*base, *([node.module] if node.module else [])])
            else:
                mod = node.module or ""
            if mod.startswith("sec"):
                out.append(mod)
                out.extend(f"{mod}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            out.extend(alias.name for alias in node.names if alias.name.startswith("sec"))
    return out


def _pkg(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[0] == "sec" else parts[0]


def _build_graph() -> tuple[dict[str, pathlib.Path], dict[str, set[str]]]:
    modules = {_module_of(p): p for p in SRC.rglob("*.py")}
    graph: dict[str, set[str]] = defaultdict(set)
    for module, path in modules.items():
        for target in _imports(path, module):
            candidate = target
            while candidate and candidate not in modules:
                candidate = candidate.rsplit(".", 1)[0] if "." in candidate else ""
            if candidate and candidate != module:
                graph[module].add(candidate)
    return modules, graph


def check_cycles(graph: dict[str, set[str]]) -> list[str]:
    """模块级环（只算顶层 import）。"""
    found: list[list[str]] = []
    seen: set[frozenset[str]] = set()

    def walk(node: str, stack: frozenset[str], path: list[str]) -> None:
        if node in stack:
            cycle = path[path.index(node) :] + [node]
            key = frozenset(cycle)
            if key not in seen:
                seen.add(key)
                found.append(cycle)
            return
        if len(path) > 14:
            return
        for nxt in graph.get(node, ()):
            walk(nxt, stack | {node}, [*path, node])

    for start in list(graph):
        walk(start, frozenset(), [])
    return [" → ".join(x.replace("sec.", "") for x in cycle) for cycle in found]


def check_layers(graph: dict[str, set[str]]) -> list[str]:
    """包级倒挂（已登记的取舍跳过）。"""
    errors: list[str] = []
    reported: set[tuple[str, str]] = set()
    for source, targets in sorted(graph.items()):
        for target in sorted(targets):
            src_pkg, dst_pkg = _pkg(source), _pkg(target)
            if src_pkg == dst_pkg:
                continue
            src_layer, dst_layer = LAYER.get(src_pkg), LAYER.get(dst_pkg)
            if src_layer is None or dst_layer is None or src_layer >= dst_layer:
                continue
            if (src_pkg, dst_pkg) in KNOWN_LAYER_EXCEPTIONS:
                continue
            if (src_pkg, dst_pkg) in reported:
                continue
            reported.add((src_pkg, dst_pkg))
            errors.append(f"{src_pkg}(L{src_layer}) → {dst_pkg}(L{dst_layer})  例: {source}")
    return errors


def main() -> int:
    _, graph = _build_graph()
    cycles = check_cycles(graph)
    layers = check_layers(graph)
    failed = False
    if cycles:
        failed = True
        print(f"❌ 模块级循环 {len(cycles)} 个：")
        for cycle in cycles:
            print(f"   {cycle}")
    if layers:
        failed = True
        print(f"❌ 未登记的分层倒挂 {len(layers)} 处：")
        for error in layers:
            print(f"   {error}")
    if failed:
        return 1
    print(f"✅ 依赖检查通过（模块级环 0；{len(KNOWN_LAYER_EXCEPTIONS)} 类分层取舍已登记）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
