"""门禁 ⑧：指标文档的「可验证完整性」（notebook 反例 + 上游差异记录）。

```bash
uv run python scripts/check_metric_docs.py
```

两条规则，都只查「有没有」，不判断质量：

| 规则 | 查什么 | 为什么 |
| --- | --- | --- |
| **N1** notebook 每个 `### <指标>` 段要有正例（code 格）+ 反例/对照（`#### 反例`/`#### 对照`） |
| **D1** `指标详解.md` 每个 `### <指标>` 小节要提到上游/差异/偏离之一 |

设计文档：docs/notes/SecGoferAgent/工程质量门禁.md
"""

from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOTEBOOK = ROOT / "tests" / "sec-evaluation-metrics-and-classifiers.ipynb"
DETAIL = ROOT / "docs/notes/SecGoferAgent/evaluation/指标详解.md"

_SECTION = re.compile(r"^###\s+(\S+)")
_SUBSECTION = re.compile(r"^####")
_COUNTER_HEAD = re.compile(r"^####\s*(反例|对照)")
_DIFF_WORDS = ("上游", "差异", "偏离")


def _sections(cells: list[dict]) -> dict[str, dict[str, list[str]]]:
    """按 `### <名字>` 切段：返回 {名字: {"md": [...], "code": [...], "counters": [...]}}。"""
    out: dict[str, dict[str, list[str]]] = {}
    current: str | None = None
    for cell in cells:
        src = "".join(cell["source"])
        head = _SECTION.match(src.strip())
        if head:
            current = head.group(1)
            out.setdefault(current, {"md": [], "code": [], "counters": []})
            continue
        if src.strip().startswith("## "):
            current = None
            continue
        if current is None:
            continue
        if cell["cell_type"] == "code":
            out[current]["code"].append(src)
        else:
            out[current]["md"].append(src)
            if _COUNTER_HEAD.match(src.strip()):
                out[current]["counters"].append(src.strip().splitlines()[0])
    return out


def check_notebook() -> list[str]:
    cells = json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
    problems: list[str] = []
    for name, parts in _sections(cells).items():
        if not parts["md"]:
            # 不是指标说明格（例如 `### threshold` 这类概念小节）
            continue
        if not parts["code"]:
            problems.append(f"N1 `{name}`：没有正例 code 格")
        if not parts["counters"]:
            problems.append(f"N1 `{name}`：缺反例/对照（加一个 `#### 反例` 或 `#### 对照`）")
    return problems


def check_detail() -> list[str]:
    text = DETAIL.read_text(encoding="utf-8")
    problems: list[str] = []
    blocks = re.split(r"\n(?=### )", text)
    for block in blocks:
        head = _SECTION.match(block.strip())
        if not head:
            continue
        name = head.group(1)
        if not any(word in block for word in _DIFF_WORDS):
            problems.append(f"D1 `{name}`：没写与上游的关系（上游/差异/偏离）")
    return problems


def main() -> int:
    hard = check_notebook()
    soft = check_detail()
    for item in soft:
        print(f"   ⚠️  {item}")
    if hard:
        print(f"❌ 指标文档门禁失败（{len(hard)} 处）：")
        for item in hard:
            print(f"   {item}")
        return 1
    print(f"✅ 指标文档门禁通过（notebook 正例/反例；上游差异 {len(soft)} 处待补，仅提示）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
