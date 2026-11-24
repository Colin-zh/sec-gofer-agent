"""只执行 notebook 里指定的若干 cell（按索引），不跑整本。

为什么需要它：开发完一个指标后要同步 notebook，但**全量重跑**既费 API、又会把
别人的输出刷掉（同一个 kernel 里模型的抖动会让每个格子重新洗一遍）。
约定是「只跑准备格 + 新加的那一格（+ 末尾汇总格）」。

```bash
# 先看索引（--list），再按索引跑
uv run python scripts/run_notebook_cells.py tests/xxx.ipynb --list
uv run python scripts/run_notebook_cells.py tests/xxx.ipynb 2 13 47
```

三个注意点：

1. **按索引顺序执行**，共用一个 kernel（前一个 cell 的变量对后面可见）。
2. 只写回被执行的 cell 的 `outputs` / `execution_count`，其余保持原样。
3. 任一 cell 抛异常就**不写回**（避免半截 notebook 覆盖掉可用的版本）。

设计文档：docs/notes/SecGoferAgent/工程质量门禁.md
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import nbformat
from nbclient import NotebookClient

__all__ = ["main", "run_cells"]


def run_cells(path: pathlib.Path, targets: list[int]) -> None:
    """依次执行 `targets` 指定的 cell，成功后写回 `path`。"""
    notebook = nbformat.read(path, as_version=4)
    total = len(notebook.cells)
    bad = [index for index in targets if not 0 <= index < total]
    if bad:
        raise SystemExit(
            f"cell 索引越界：{bad}（本 notebook 共 {total} 个 cell，索引 0~{total - 1}）"
        )

    client = NotebookClient(notebook, timeout=-1, kernel_name="python3")
    with client.setup_kernel():
        for index in targets:
            cell = notebook.cells[index]
            if cell.cell_type != "code":
                print(f"⏭  cell {index} 是 {cell.cell_type}，跳过")
                continue
            preview = " ".join("".join(cell.source).split())[:70]
            print(f"▶ cell {index}: {preview}")
            client.execute_cell(cell, index)

    nbformat.write(notebook, path)
    print(f"✅ 已执行 {len(targets)} 个 cell 并写回 {path}")


def list_cells(path: pathlib.Path) -> None:
    """打印索引 + 首行，便于挑出要跑的格。"""
    notebook = nbformat.read(path, as_version=4)
    for index, cell in enumerate(notebook.cells):
        head = " ".join("".join(cell.source).split())[:80] or "(空)"
        print(f"[{index:02d}] {cell.cell_type:8s} {head}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只执行 notebook 指定 cell")
    parser.add_argument("notebook", type=pathlib.Path)
    parser.add_argument("cells", nargs="*", type=int, help="要执行的 cell 索引（按顺序）")
    parser.add_argument("--list", action="store_true", help="只列出 cell 索引，不执行")
    args = parser.parse_args(argv)

    if not args.notebook.is_file():
        print(f"❌ 找不到 {args.notebook}", file=sys.stderr)
        return 1
    if args.list or not args.cells:
        list_cells(args.notebook)
        return 0

    run_cells(args.notebook, args.cells)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
