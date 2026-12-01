"""示例 12：自定义工具（`python:` namespace）—— 宿主用自己的 `@tool` 模块。

演示 harness.yaml 里用 `python:<module>:<qualname>` 接线宿主自定义工具：

  ① 宿主写一个 `@tool` 模块（`tutorial/demos/host_tools.py`）
  ② agent 的 harness.yaml 声明 `python:host_tools:calculator`
  ③ `load_all` 时 resolver `import host_tools` + `getattr(..., "calculator")` 拿到 Tool

**为什么不在 builtin agent 里演示**：`python:` 是宿主扩展点，builtin 是 SDK 内容，
SDK 不该替宿主准备「假宿主工具」（见 docs/notes/SecGoferAgent/harness/builtin_agents.md）。

运行（不需要 API key）：uv run python tutorial/demos/12_custom_tool.py
"""

import sys
from pathlib import Path

# `import host_tools` 要能找到（tutorial/demos/ 不是包，手动加 sys.path）
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sec.harness.loader import load_all  # noqa: E402


def main() -> None:
    agents = load_all(Path(__file__).resolve().parent / "custom_tool_agents")
    analyst = agents["analyst"]
    names = sorted(t.spec.name for t in analyst.agent.registry().tools)
    print(f"从 harness 加载的 analyst 工具: {names}")

    # calculator 是 python: 接线进来的，不在 builtin 七件套（read/ls/grep/find/bash/write/edit）
    assert "calculator" in names, "calculator 应该通过 python: namespace 接线成功"
    print("OK：calculator 通过 python: namespace 接线成功")


if __name__ == "__main__":
    main()
