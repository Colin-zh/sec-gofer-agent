"""`PromptDoc`：一个提示词 = 一个 `.md`（frontmatter 三行 + 整篇正文）。

写法与 ``harness/*/instructions.md``、``harness/*/skills/*/SKILL.md`` 同构：

.. code-block:: markdown

   ---
   name: get_accuracy_score
   language: zh
   version: 1
   ---
   你是一名严格的评估专家……

   （规则、示例、输入模板全在正文里，占位符写 ``{{ task }}``）

三条设计约束：

1. **frontmatter 只允许 `name` / `language` / `version`**：多一个键就报错。
   结构化输出（JSON Schema）由代码里的 dataclass 生成，**不手抄到文件**——
   手抄必然与 dataclass 漂移。
2. **正文不再分节**：整篇就是提示词。示例是给模型看的文本，不作为结构化数据被读写。
3. **继承 `Prompt`**：这样 ``Metric.prompts()`` 能内省到它，指标不用改内省代码。

```python
doc = PromptDoc.load("infer_goal_outcome", base=Path(__file__).parent / "prompts")
doc.render(input_data=WorkflowInput(workflow=text), output=WorkflowOutput)
```
"""

from __future__ import annotations

import json
import re
import typing as t
from pathlib import Path

from sec.prompt.base import Prompt, _jsonable
from sec.prompt.fewshot import ExampleStore
from sec.prompt.schema import schema_of, to_dict

__all__ = ["PROMPT_ROOT", "PromptDoc"]

#: 内置提示词根目录（`src/sec/prompt/`）
PROMPT_ROOT = Path(__file__).resolve().parent

_ALLOWED_KEYS = frozenset({"name", "language", "version"})
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")


def _split_frontmatter(text: str, path: Path) -> tuple[dict[str, t.Any], str]:
    """切成 `(frontmatter, 正文)`；格式不对就报错并指出期望的写法。"""
    if not text.startswith("---"):
        raise ValueError(
            f"{path} 缺少 frontmatter：文件必须以 `---` 开头，例如\n"
            "---\nname: my_prompt\nlanguage: zh\nversion: 1\n---\n（正文）"
        )
    lines = text.split("\n")
    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        raise ValueError(f"{path} 的 frontmatter 没有闭合：缺少单独一行的 `---`") from None

    import yaml

    try:
        meta = yaml.safe_load("\n".join(lines[1:end])) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} 的 frontmatter 不是合法 YAML：{exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError(f"{path} 的 frontmatter 必须是键值对，收到 {type(meta).__name__}")

    unknown = sorted(set(meta) - _ALLOWED_KEYS)
    if unknown:
        raise ValueError(
            f"{path} 的 frontmatter 有不允许的键 {unknown}；只允许 {sorted(_ALLOWED_KEYS)}"
            "（结构化输出由代码里的 dataclass 生成，不写进文件）"
        )
    body = "\n".join(lines[end + 1 :]).strip()
    if not body:
        raise ValueError(f"{path} 的正文是空的")
    if "{%" in body:
        raise ValueError(f"{path} 的正文含 `{{%`（Jinja 残留）；占位符只支持 `{{{{ var }}}}`")
    return meta, body


def _resolve(name: str | Path, base: str | Path | None) -> Path:
    """找文件：`base` → 调用方 `prompts/` 目录 → `sec/prompt/` → 当前目录。"""
    wanted = Path(name)
    candidates: list[Path] = []
    if wanted.suffix != ".md":
        wanted = wanted.with_suffix(".md")

    def _add(root: Path) -> None:
        candidates.append(root / wanted)
        candidates.append(root / wanted.name)

    if wanted.is_absolute():
        candidates.append(wanted)
    else:
        if base is not None:
            _add(Path(base))
        for frame in _caller_frames():
            _add(frame / "prompts")
        candidates.append(PROMPT_ROOT / wanted)
        candidates.append(Path.cwd() / wanted)

    found = next((c for c in candidates if c.is_file()), None)
    if found is None:
        tried = "\n  ".join(str(c) for c in candidates)
        raise FileNotFoundError(f"提示词不存在：{wanted}\n试过：\n  {tried}")
    return found


def _caller_frames() -> list[Path]:
    """调用方模块所在目录（从近到远，去重）。"""
    import inspect

    dirs: list[Path] = []
    for frame in inspect.stack()[3:]:
        filename = frame.filename
        if "/sec/" not in filename or filename.endswith("doc.py"):
            continue
        directory = Path(filename).resolve().parent
        if directory not in dirs:
            dirs.append(directory)
    return dirs


def _as_dict(value: t.Any) -> dict[str, t.Any]:
    """`input_data` 既接受 dataclass 也接受现成的 dict。"""
    return dict(value) if isinstance(value, dict) else to_dict(value)


def _fill(text: str, values: dict[str, t.Any], name: str) -> str:
    """替换 `{{ var }}`；**缺值就报错**（不允许静默留下占位符）。"""

    def sub(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(values[key]) if key in values else match.group(0)

    filled = _PLACEHOLDER.sub(sub, text)
    missing = sorted({m.group(1) for m in _PLACEHOLDER.finditer(filled)})
    if missing:
        raise ValueError(f"提示词 {name} 缺少占位符值：{missing}")
    return filled


class PromptDoc(Prompt):
    """一个 `.md` 提示词：正文 + 可选的代码侧组装（schema / 输入 / 动态示例）。

    - `render()`：同步，只做 `{{ }}` 替换 + 追加 schema / 输入
    - `arender()`：异步，额外支持 `store=` 动态 few-shot 检索
    """

    def __init__(
        self,
        name: str,
        *,
        body: str,
        language: str = "zh",
        version: int = 1,
        path: Path | None = None,
    ) -> None:
        super().__init__(name)
        self.instruction = body
        self.language = language
        self.version = version
        self.path = path

    # ── 加载 ───────────────────────────────────────────────
    @classmethod
    def load(cls, name: str | Path, *, base: str | Path | None = None) -> PromptDoc:
        """读一个 `.md`。`base` 通常传指标自己的 `prompts/` 目录。"""
        path = _resolve(name, base)
        meta, body = _split_frontmatter(path.read_text(encoding="utf-8"), path)

        declared = meta.get("name")
        if declared is None:
            raise ValueError(f"{path} 的 frontmatter 缺 `name`")
        if str(declared) != path.stem:
            raise ValueError(
                f"{path} 的 `name: {declared}` 与文件名 {path.stem!r} 不一致（改名时两处要一起改）"
            )
        version = meta.get("version", 1)
        if not isinstance(version, int) or version < 1:
            raise ValueError(f"{path} 的 `version` 必须是 >=1 的整数，收到 {version!r}")
        return cls(
            str(declared),
            body=body,
            language=str(meta.get("language", "zh")),
            version=version,
            path=path,
        )

    # ── 读取 ───────────────────────────────────────────────
    @property
    def body(self) -> str:
        """整篇正文（= `instruction`）。"""
        return self.instruction

    def with_body(self, body: str) -> PromptDoc:
        """返回换了正文的副本（不改原文件、不改原对象）。"""
        return PromptDoc(
            self.name,
            body=body,
            language=self.language,
            version=self.version,
            path=self.path,
        )

    # ── 渲染 ───────────────────────────────────────────────
    def format(self, **values: t.Any) -> str:  # 兼容 `Prompt.format` 的名字
        """同 `render()`（老调用点写 `.format(...)` 也能用）。"""
        return self.render(**values)

    def render(
        self,
        *,
        output: type[t.Any] | None = None,
        input_data: t.Any = None,
        store: ExampleStore | None = None,
        k: int = 3,
        threshold: float = 0.7,
        **values: t.Any,
    ) -> str:
        """组装成最终提示词。

        Args:
            output: 输出 dataclass；给了就追加 JSON Schema 与结尾的「输出：」。
            input_data: 输入 dataclass；给了就追加序列化后的 JSON。
            store: 动态示例库——**同步渲染不支持**，请用 `arender()`。
            k / threshold: 动态示例的条数与相似度下限。
            **values: 正文里 `{{ name }}` 的取值。

        Raises:
            ValueError: 缺占位符值，或同步渲染传了 `store`。
        """
        if store is not None:
            raise ValueError(
                "动态示例需要 await doc.arender(...)：render() 是同步的，不能等示例检索"
            )
        return self._assemble(output=output, input_data=input_data, examples=(), values=values)

    async def arender(
        self,
        *,
        output: type[t.Any] | None = None,
        input_data: t.Any = None,
        store: ExampleStore | None = None,
        k: int = 3,
        threshold: float = 0.7,
        **values: t.Any,
    ) -> str:
        """同 `render()`，支持 `store=` 动态示例（相似度低于 `threshold` 的不注入）。"""
        examples: tuple[tuple[t.Any, t.Any], ...] = ()
        if store is not None:
            if input_data is None:
                raise ValueError("传了 store 就必须给 input_data：检索动态示例需要当前输入")
            found = await store.nearest(_as_dict(input_data), k=k, threshold=threshold)
            examples = tuple(found)
        return self._assemble(
            output=output, input_data=input_data, examples=examples, values=values
        )

    def _assemble(
        self,
        *,
        output: type[t.Any] | None,
        input_data: t.Any,
        examples: tuple[tuple[t.Any, t.Any], ...],
        values: dict[str, t.Any],
    ) -> str:
        blocks = [_fill(self.instruction, values, self.name)]
        if output is not None:
            blocks.append(
                "请只输出符合以下 JSON Schema 的 JSON（不要用单引号、不要加解释）：\n"
                + json.dumps(schema_of(output), ensure_ascii=False)
            )
        if examples:
            lines = ["示例："]
            for i, (inp, out) in enumerate(examples, 1):
                lines.append(f"输入 {i}: {json.dumps(_jsonable(inp), ensure_ascii=False)}")
                lines.append(f"输出 {i}: {json.dumps(_jsonable(out), ensure_ascii=False)}")
            blocks.append("\n".join(lines))
        if input_data is not None:
            blocks.append(
                "现在处理以下输入：\n" + json.dumps(_as_dict(input_data), ensure_ascii=False)
            )
        if output is not None:
            blocks.append("输出：")
        return "\n\n".join(blocks)

    def __repr__(self) -> str:
        where = f", path={self.path.name!r}" if self.path else ""
        return f"PromptDoc(name={self.name!r}, version={self.version}{where})"
