"""门禁 ⑦：提示词文件（`.md`）的四条契约。

```bash
uv run python scripts/check_prompts.py
```

为什么要有它：提示词从 Python 类搬进 Markdown 文件后，出错不再有类型检查兜底——

| 静默失效 | 门禁 |
| --- | --- |
| G1 死文件：改了代码，旧 `.md` 留在仓库 | 每个 `.md` 必须被 `PromptDoc.load("<stem>")` 引用 |
| G1 反向：代码引用了不存在的文件 | 每个 `PromptDoc.load(...)` 的字面量必须存在 |
| G2 frontmatter 拼错键（`outupt:`）被忽略 | 只允许 `name` / `language` / `version` |
| G3 占位符漏值 → 模型看到 `{{ task }}` | 用 dummy 值渲染一次；正文里的占位符必须能被满足 |
| G4 写了两套语法（`{task}` / `{% %}`） | 正文不许有 `{%`；单花括号占位符（`{name}`）报错 |

设计文档：docs/notes/SecGoferAgent/prompt/提示词统一方案.md
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from sec.prompt import PromptDoc  # noqa: E402

SRC = ROOT / "src/sec"
PROMPT_GLOB = "**/prompts/*.md"

_LOAD_CALL = re.compile(r"""PromptDoc\.load\(\s*["']([^"']+)["']""")
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")
#: 单花括号占位符（`{task}`）。JSON 示例里的 `{"score": 0}` 不算——后面跟冒号或引号。
_SINGLE_BRACE = re.compile(r"\{([A-Za-z_]\w*)\}")


def prompt_files() -> list[pathlib.Path]:
    return sorted(SRC.glob(PROMPT_GLOB))


def referenced_names() -> set[str]:
    """源码里 `PromptDoc.load("名字")` 出现的名字。"""
    names: set[str] = set()
    for path in SRC.rglob("*.py"):
        names.update(_LOAD_CALL.findall(path.read_text(encoding="utf-8")))
    return names


def check() -> list[str]:
    problems: list[str] = []
    files = prompt_files()
    stems = {path.stem for path in files}
    referenced = referenced_names()

    for name in sorted(referenced - stems):
        problems.append(f"G1 代码引用了不存在的提示词：{name!r}")

    for path in files:
        rel = path.relative_to(ROOT)
        try:
            doc = PromptDoc.load(path)
        except (ValueError, FileNotFoundError) as exc:
            problems.append(f"G2 {rel}: {exc}")
            continue

        if path.stem not in referenced:
            problems.append(f"G1 死文件（没有 PromptDoc.load 引用）：{rel}")

        single = sorted(set(_SINGLE_BRACE.findall(doc.body)))
        if single:
            problems.append(f"G4 {rel}: 疑似单花括号占位符 {single}；占位符只支持 `{{{{ var }}}}`")

        dummy = {name: "x" for name in _PLACEHOLDER.findall(doc.body)}
        try:
            doc.render(**dummy)
        except ValueError as exc:
            problems.append(f"G3 {rel}: 渲染失败：{exc}")

    return problems


def main() -> int:
    problems = check()
    if problems:
        print(f"❌ 提示词门禁失败（{len(problems)} 处）：")
        for item in problems:
            print(f"   {item}")
        return 1
    print(f"✅ 提示词门禁通过（{len(prompt_files())} 个文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
