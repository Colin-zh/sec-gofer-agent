"""生成 `tests/sec-evaluation-tutorial.ipynb`（内容 = 指标速查 §二 快速开始）。

```bash
uv run python scripts/gen_tutorial_notebook.py           # 重新生成
uv run python scripts/gen_tutorial_notebook.py --check   # CI：与 notebook 不一致就失败
```

**为什么用生成而不是手写 notebook**：手抄两份必然漂移（这轮文档已漂过 12 处）。
改内容只改 `指标速查.md` §二，然后重跑本脚本。

notebook 的 `await` 与文档不同：notebook 单元格里只要出现 `await` 就整格进事件循环，
所以那时 `evaluate(...)` 必须写成 `await aevaluate(...)`——脚本生成时保持文档里的写法，
并在首格写清这条规则。
"""

import json
import pathlib
import re
import subprocess
import sys
import tempfile

DOC = pathlib.Path("docs/notes/SecGoferAgent/evaluation/指标速查.md")
OUT = pathlib.Path("tests/sec-evaluation-tutorial.ipynb")

text = DOC.read_text()
sec = text[text.index("## 二、快速开始") : text.index("## 三、归类逻辑")]

cells: list[dict] = []


def md(src: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": src.strip().splitlines(True)}


def code(src: str) -> dict:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": src.strip().splitlines(True),
    }


# 标题 + 使用说明
cells.append(
    md(
        """# sec 评估快速开始

> 由 `docs/notes/SecGoferAgent/evaluation/指标速查.md` §二 生成。
> 改动请改文档，再重跑 `scripts/gen_tutorial_notebook.py`（避免两边漂移）。

**notebook 里的 await 规则**（与文档不同，务必注意）：

| 场景 | 写法 |
| --- | --- |
| 单元格里有任何 `await` | 整格跑在事件循环里 → `evaluate(...)` 必须写成 `await aevaluate(...)` |
| 纯同步单元格（没有任何 await） | `report = evaluate(...)` 直接可用 |
| 异步 API | `aevaluate` / `run_eval` / `dataset.map` / `run_sample` 都要 `await` |

**环境**：内核必须是项目 venv（`.venv`），否则 `import sec` 会失败。
`uv sync` 之后 notebook 会被剪掉，用 `uv sync --inexact` 保留。
"""
    )
)

# 环境准备
cells.append(
    md(
        """## 0. 环境自检

跑完这一格再往下。它只检查「解释器对不对 + 能不能 import sec」，不花钱。"""
    )
)
cells.append(
    code(
        """import sys
import sec

print("python:", sys.executable)
print("sec:", sec.__file__)
assert "/.venv/" in sys.executable, "内核不是项目 .venv —— 换内核或 .venv/bin/jupyter notebook"
"""
    )
)

# 把 §二 的 markdown / python / bash / text 块拆成 cell
parts = re.split(r"```(python|bash|text)\n(.*?)```", sec, flags=re.S)
for index in range(0, len(parts), 3):
    prose = parts[index]
    if prose.strip():
        # 去掉 §二 的大标题（notebook 已有标题）；其余导览保留
        body = prose.replace("## 二、快速开始", "").strip()
        # **每个标题起新的一格**：否则标题会被粘在上一格尾部，
        # notebook 的目录/大纲抓不到它，跳转也只能跳到整段。
        for chunk in re.split(r"(?m)^(?=#{1,4} )", body):
            if chunk.strip():
                cells.append(md(chunk))
    if index + 2 >= len(parts):
        break
    lang, body = parts[index + 1], parts[index + 2]
    if lang == "python":
        if "assert_test(" in body:
            # notebook 内核始终跑在事件循环上，assert_test（同步入口）会拒绝执行。
            # 改成 markdown 展示（看得见、点不跑），文档紧跟着给了 aevaluate 版本。
            cells.append(md("```python\n" + body.strip() + "\n```"))
            continue
        cells.append(code(body))
    elif lang == "bash":
        cells.append(md("```bash\n" + body.strip() + "\n```"))
    else:  # text（输出示例）
        cells.append(md("```text\n" + body.strip() + "\n```"))


def validate(nb: dict) -> None:
    """轻量校验：每格 source 是列表；code 格可编译（顶层 await 允许）。"""

    for index, cell in enumerate(nb["cells"]):
        assert isinstance(cell["source"], list), f"cell {index}: source 必须是行列表"
        if cell["cell_type"] != "code":
            continue
        code_text = "".join(cell["source"])
        try:
            compile(code_text, f"<cell {index}>", "exec")
        except SyntaxError:
            # 顶层 await：包进 async def 再编译
            compile(
                "async def __cell__():\n"
                + "\n".join("    " + line for line in code_text.splitlines()),
                f"<cell {index}>",
                "exec",
            )


nb = {
    "cells": cells,
    "metadata": {
        "kernelspec": {
            "display_name": "sec (.venv)",
            "language": "python",
            "name": "python3",
        },
        "language_info": {"name": "python", "version": "3.12"},
    },
    "nbformat": 4,
    "nbformat_minor": 5,
}
# 每格补 id（nbformat ≥5.1 要求；手写 JSON 不带会被警告）
for _i, _cell in enumerate(nb["cells"]):
    _cell.setdefault("id", f"cell-{_i}")

validate(nb)


def render(target: pathlib.Path) -> str:
    """写出后交给 `ruff format`（它也会格式化 .ipynb 里的代码格）。"""
    target.write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n")
    subprocess.run(["ruff", "format", "-q", str(target)], check=True)
    return target.read_text()


with tempfile.TemporaryDirectory() as tmp:
    serialized = render(pathlib.Path(tmp) / "nb.ipynb")

if "--check" in sys.argv:
    existing = OUT.read_text() if OUT.exists() else ""
    if existing != serialized:
        print("❌ notebook 与文档 §二 不一致：请重跑 scripts/gen_tutorial_notebook.py")
        sys.exit(1)
    print("✅ notebook 与文档一致")
    sys.exit(0)

OUT.write_text(serialized)
print(
    f"✅ {OUT}: {len(cells)} cells "
    f"（code {sum(1 for c in cells if c['cell_type'] == 'code')} / "
    f"md {sum(1 for c in cells if c['cell_type'] == 'markdown')}）"
)
