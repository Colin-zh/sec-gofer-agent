"""文本模板：从 `templates/*.txt` 读，`{{ var }}` 替换（**不用 Jinja**）。

为什么需要它：deepeval 的指标 prompt 是「独立 .txt 模板 + Jinja 片段」，好处是
**模板可单独阅读、可被优化器改写**；sec 原来的 `SchemaPrompt` 把 instruction 写死在
Python 类里，结构化输出方便，但长模板（如 goal/plan 评分）读起来很挤。

两条设计约束：

1. **继承 `Prompt`**：这样 `Metric.prompts()` 能内省到它 → 自动进入
   `GeneticOptimizer` / `calibration.align()` 的可优化面（改模板不用改代码）。
2. **只做 `{{ name }}` 替换，不用 `str.format`**：模板正文里有 JSON 示例
   （`{"score": 0.0}`），用 `{}` 会要求把每个花括号都写成 `{{`，可读性崩掉。

```python
tpl = TextTemplate("my_metric/templates/score.txt")
tpl.format(task="订座", steps_taken="1. 查政策")
```

**过渡层**：新提示词用 `sec.prompt.PromptDoc`（`.md` + frontmatter，见
`docs/notes/SecGoferAgent/prompt/提示词统一方案.md`）。这个类只服务尚未迁移的 `.txt`，
全量迁移完成后删除。
"""

from __future__ import annotations

import re
from pathlib import Path

from sec.prompt.base import Prompt

__all__ = ["TextTemplate"]


def _caller_dir() -> Path | None:
    """找调用方的模块目录（用于定位「指标自带的 templates/」）。"""
    import inspect

    for frame in inspect.stack()[2:]:
        filename = frame.filename
        if "/sec/evaluation/metrics/collections/" in filename:
            return Path(filename).resolve().parent
    return None


_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")

#: 模板根目录（`src/sec/evaluation/metrics/templates/`）
TEMPLATE_ROOT = Path(__file__).resolve().parent / "templates"


class TextTemplate(Prompt):
    """一个 `.txt` 模板 = 一个 `Prompt`（可内省、可优化）。

    `path` 可以是绝对路径，也可以是相对 `TEMPLATE_ROOT` / 指标自己的 `templates/` 目录。
    """

    def __init__(
        self,
        path: str | Path,
        *,
        name: str | None = None,
        base: str | Path | None = None,
    ) -> None:
        """`base` 是调用方的模板目录（指标里通常传 `Path(__file__).parent / "templates"`）。

        相对路径的查找顺序：`base` → 调用方模块的 `templates/` → 本包 `metrics/templates/`
        → 当前目录。找不到时把**试过的路径**都打出来，别只说一句「不存在」。
        """
        wanted = Path(path)
        if wanted.is_absolute():
            self.path = wanted
        else:
            candidates: list[Path] = []
            if base is not None:
                candidates.append(Path(base) / wanted)
            caller = _caller_dir()
            if caller is not None:
                candidates.append(caller / "templates" / wanted)
            candidates += [TEMPLATE_ROOT / wanted, wanted]
            found = next((c for c in candidates if c.is_file()), None)
            if found is None:
                tried = "\n  ".join(str(c) for c in candidates)
                raise FileNotFoundError(f"模板不存在：{wanted}\n试过：\n  {tried}")
            self.path = found
        self.instruction = self.path.read_text(encoding="utf-8")
        super().__init__(name or self.path.stem)

    def format(self, **values: object) -> str:
        """替换 `{{ name }}`；**缺占位符值就报错**（不允许静默留下 `{{ x }}`）。"""
        text = _PLACEHOLDER.sub(
            lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0),
            self.instruction,
        )
        missing = sorted({m.group(1) for m in _PLACEHOLDER.finditer(text)})
        if missing:
            raise ValueError(f"模板 {self.path.name} 缺少占位符值：{missing}")
        return text

    def __repr__(self) -> str:
        return f"TextTemplate(name={self.name!r}, path={self.path.name!r})"
