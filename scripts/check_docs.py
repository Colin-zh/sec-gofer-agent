"""文档一致性检查（CI 用）。

三项：

0. **Obsidian `graph.json`**：`colorGroups` 必须是 `{"query":…, "color":{"a","rgb"}}` 形状
1. **架构文档目录树**：§2.1.1 里标 `✅` 的文件必须真实存在
2. **严格双链**：`[[a/b]]` 必须精确命中 `a/b.md`
   （宽松的「按文件名匹配」会给出假绿——路径写错但 stem 撞上时检查不出来）
3. **`所属模块` 路径存在**
4. **示例代码里的 `from sec.* import` 符号真实存在**
   （跳过反面教材：前文含「曾经 / 迁移前 / 症状 / 倒挂 / ❌」的代码块）

用法：`uv run python scripts/check_docs.py`
"""

from __future__ import annotations

import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOTES = ROOT / "docs/notes"  # Obsidian vault 根（三个子库共享）
DOCS = NOTES / "SecGoferAgent"  # SDK 文档（架构目录树的基准）
SRC = ROOT / "src"

# 反面教材标记：这些代码块是「不要这样做」的示例，不检查可导入性
NEGATIVE = ("曾经", "迁移前", "症状", "旧写法", "倒挂", "❌", "不该")


def _md_files() -> list[pathlib.Path]:
    """vault 里所有文档（三个子库：Agent / Server / Web + 根级总览）。"""
    return sorted(path for path in NOTES.rglob("*.md") if ".obsidian" not in path.parts)


def _strip_blocks(text: str) -> str:
    return re.sub(r"```.*?```", "", text, flags=re.S)


def check_links() -> list[str]:
    """`[[a/b]]` 必须命中任意子库下的精确路径；裸 `[[name]]` 命中任意 stem。

    三个子库共享一个 vault，所以 `[[runtime/runner]]` 从 `SecGoferServer` 里
    引用 `SecGoferAgent/runtime/runner.md` 是合法的。
    """
    exact = {p.relative_to(NOTES).with_suffix("").as_posix() for p in _md_files()}
    # 也允许省略子库前缀（`[[runtime/runner]]` → 匹配 `SecGoferAgent/runtime/runner`）
    stripped = {"/".join(part.split("/")[1:]) for part in exact if "/" in part}
    exact |= stripped
    stems = {p.stem for p in _md_files()}
    errors: list[str] = []
    for md in _md_files():
        text = _strip_blocks(md.read_text(encoding="utf-8"))
        for match in re.finditer(r"\[\[([^\]]+)\]\]", text):
            raw = match.group(1).split("|")[0].split("#")[0].strip().rstrip("\\").strip()
            if not raw:
                continue
            ok = raw in exact if "/" in raw else raw in stems
            if not ok:
                errors.append(f"断链 {md.relative_to(NOTES)} → [[{raw}]]")
    return errors


_MOD_PREFIX = re.compile(r"^(目标|待新增|待建)\s*")
_PAREN = re.compile(r"[（(].*?[)）]")


def check_modules() -> list[str]:
    """每个文档的 `所属模块` 指向真实路径（`—` 开头的例外）。"""
    errors: list[str] = []
    for md in _md_files():
        text = md.read_text(encoding="utf-8")
        found = re.search(r"^所属模块:\s*(.+)$", text, re.M)
        if not found:
            continue
        for raw in re.split(r"[,、]\s*", found.group(1).strip()):
            path = _PAREN.sub("", _MOD_PREFIX.sub("", raw.strip())).strip()
            if not path or path in {"—", "-"} or path.startswith("—"):
                continue
            if not (ROOT / path).exists():
                errors.append(f"所属模块不存在 {md.relative_to(NOTES)} → {path}")
    return errors


def _public_names(module: pathlib.Path) -> set[str]:
    """模块公开的名字（含 `if TYPE_CHECKING` 里的 import 和 `__all__` 字符串）。"""
    try:
        tree = ast.parse(module.read_text(encoding="utf-8"))
    except SyntaxError:
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    if module.name == "__init__.py":
        names |= set(re.findall(r'"([A-Za-z_]\w*)"', module.read_text(encoding="utf-8")))
    return names


def check_examples() -> list[str]:
    """文档代码块里的 `from sec.* import X`：模块和符号都必须存在。"""
    errors: list[str] = []
    for md in _md_files():
        text = md.read_text(encoding="utf-8")
        for block_match in re.finditer(r"```python\n(.*?)```", text, re.S):
            block = block_match.group(1)
            # 前文 160 字符也算上下文（「迁移前的症状：」在块外）
            context = text[max(0, block_match.start() - 160) : block_match.start()] + block
            if any(token in context for token in NEGATIVE):
                continue
            for line in block.splitlines():
                code = line.split("#", 1)[0].rstrip()
                match = re.match(r"\s*from (sec(?:\.\w+)*) import (.+)", code)
                if not match:
                    continue
                module_name, raw_names = match.group(1), match.group(2)
                rel = SRC / module_name.replace(".", "/")
                target = next(
                    (
                        candidate
                        for candidate in (rel / "__init__.py", rel.with_suffix(".py"))
                        if candidate.is_file()
                    ),
                    None,
                )
                if target is None:
                    errors.append(f"示例模块不存在 {md.relative_to(NOTES)} → {module_name}")
                    continue
                available = _public_names(target)
                for raw in raw_names.strip("()").split(","):
                    name = raw.strip().split(" as ")[0].strip()
                    if not name or name == "*" or name.startswith("#"):
                        continue
                    if name not in available:
                        errors.append(
                            f"示例符号不存在 {md.relative_to(NOTES)} → {module_name}.{name}"
                        )
    return errors


ARCH_DOC = DOCS / "Sec-Gofer-Agent架构.md"


def check_arch_tree() -> list[str]:
    """架构文档 §2.1.1 的目录树：标 ✅ 的文件必须真实存在。

    这是「文档不及时更新」的机器防线——目录树最容易腐烂，
    因为没人会在加文件时想起去改它。
    """
    if not ARCH_DOC.is_file():
        return []
    text = ARCH_DOC.read_text(encoding="utf-8")
    try:
        start = text.index("### 2.1.1")
        end = text.index("#### 已知分层取舍", start)
    except ValueError:
        return ["架构文档缺少 §2.1.1 目录树或 §「已知分层取舍」标记"]

    stack: dict[int, str] = {}
    errors: list[str] = []
    for line in text[start:end].splitlines():
        match = re.match(r"^([│ ]*)[├└]──\s+([\w.-]+\.py|[\w-]+/)", line)
        if not match:
            continue
        depth = len(match.group(1)) // 4
        name = match.group(2)
        if name.endswith("/"):
            stack[depth] = name.rstrip("/")
            for deeper in [key for key in stack if key > depth]:
                del stack[deeper]
            continue
        if "✅" not in line:
            continue
        parts = [stack[key] for key in sorted(stack) if key < depth]
        path = ROOT / "src/sec" / pathlib.Path(*parts) / name
        if not path.exists():
            errors.append(f"架构文档目录树标 ✅ 但不存在: {path.relative_to(ROOT)}")
    return errors


OBSIDIAN_GRAPH = NOTES / ".obsidian/graph.json"


def check_obsidian_graph() -> list[str]:
    """`graph.json` 的 `colorGroups` 必须是 Obsidian 认的形状。

    正确形状：`{"query": "...", "color": {"a": 1, "rgb": <int>}}`
    写错（如把 `rgb` 放外层）Obsidian 会静默忽略整组——不报错，但颜色不生效。
    """
    import json

    if not OBSIDIAN_GRAPH.is_file():
        return []
    try:
        data = json.loads(OBSIDIAN_GRAPH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f".obsidian/graph.json 不是合法 JSON: {exc}"]

    errors: list[str] = []
    for index, group in enumerate(data.get("colorGroups", [])):
        if "query" not in group:
            errors.append(f"graph.json colorGroups[{index}] 缺 query")
            continue
        color = group.get("color")
        if not isinstance(color, dict) or "rgb" not in color:
            errors.append(
                f"graph.json colorGroups[{index}] ({group['query']!r}) "
                f"缺 color.rgb（Obsidian 会静默忽略整组）"
            )
    return errors


def main() -> int:
    errors = (
        check_links()
        + check_modules()
        + check_examples()
        + check_arch_tree()
        + check_obsidian_graph()
    )
    if errors:
        print(f"❌ {len(errors)} 处文档不一致：")
        for error in errors:
            print(f"   {error}")
        return 1
    print(f"✅ 文档一致性通过（{len(_md_files())} 篇）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
