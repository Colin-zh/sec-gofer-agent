"""示例 10：Harness —— 把 Agent 作为可版本化的目录加载。

演示：
  ① 一个 agent 一个目录（yaml 声明 + instructions.md + runtime.yaml + skills/）
  ② `load_all()` 一次加载整棵目录树，handoff 目标自动连线
  ③ `definition`（可序列化/可 diff）与 `agent`（可执行）是同一份配置的两副面孔
  ④ `run_kwargs()` 把 runtime 配置直接喂给 `run()`

运行（不需要 API key）：uv run python tutorial/demos/10_harness.py
真实跑一轮（需要 .env 配好模型）：uv run python tutorial/demos/10_harness.py --run

目录规范见 docs/notes/SecGoferAgent/evaluation/harness.md
"""

import asyncio
import sys
from pathlib import Path

from sec.harness.loader import load_all

# 内置示例目录：src/sec/harness/{code-reviewer,fixer}
HARNESS_ROOT = Path(__file__).resolve().parent.parent.parent / "src" / "sec" / "harness"


def show_structure() -> None:
    """① 加载并打印目录 → 对象 的映射。"""
    agents = load_all(HARNESS_ROOT)
    print(f"从 {HARNESS_ROOT.name}/ 加载: {sorted(agents)}\n")

    for name, loaded in agents.items():
        d = loaded.definition
        print(f"── {name} ──")
        print(f"  目录            {loaded.root.relative_to(HARNESS_ROOT.parent)}")
        print(f"  read_only       {loaded.definition.policy.read_only}")
        print(f"  run_kwargs()    {loaded.run_kwargs()}")
        print(f"  bindings.tools  {[b.ref.resource_id for b in d.bindings.tools]}")
        print(f"  bindings.skills {[b.alias for b in d.bindings.skills]}")
        print(f"  bindings.handoffs {[(b.alias, b.ref.resource_id) for b in d.bindings.handoffs]}")
        # agent 是执行载体：registry 里才是模型真正看到的工具
        registry_names = sorted(t.spec.name for t in loaded.agent.registry().tools)
        print(f"  registry        {registry_names}")
        print()


def show_handoff() -> None:
    """② handoff 是「目录里写 target，加载时自动连线」。"""
    agents = load_all(HARNESS_ROOT)
    reviewer = agents["code-reviewer"]
    print("── handoff 连线 ──")
    print(f"  code-reviewer.handoffs = {[a.name for a in reviewer.agent.handoffs]}")
    registry = reviewer.agent.registry()
    transfer = registry.get("transfer_to_fixer")
    print(f"  registry 里有 transfer_to_fixer: {transfer is not None}")
    if transfer is not None:
        print(f"  模型看到的描述: {transfer.spec.description}")
    print()


async def run_for_real() -> None:
    """③ 真实跑一轮：模型会先 grep 审查，需要改代码时调用 transfer_to_fixer。"""
    from sec import SessionStore, Settings, run

    settings = Settings.from_env()
    agents = load_all(HARNESS_ROOT)
    reviewer = agents["code-reviewer"]

    result = await run(
        settings,
        reviewer.agent.registry(),
        reviewer.definition.instructions,
        "审查 src/sec/utils/paths.py 里的路径穿越防护是否充分。只报告，不要改代码。",
        store=SessionStore.from_settings(settings),
        **reviewer.run_kwargs(),  # max_steps / max_handoffs 来自 runtime.yaml
    )
    print("── 真实运行 ──")
    print(f"  最终回答（前 300 字）:\n{(result.final.text if result.final else '')[:300]}")
    print(f"  交接链: {[(h.from_agent, '→', h.to_agent) for h in result.handoffs]}")
    print(f"  模型调用: {len(result.model_calls)} 次")
    if result.session_totals is not None:
        print(f"  会话累计: {result.session_totals}")


def main() -> None:
    show_structure()
    show_handoff()

    if "--run" in sys.argv:
        asyncio.run(run_for_real())
    else:
        print("提示：加 --run 可以真实跑一轮（需要 .env 配好模型）")


if __name__ == "__main__":
    main()
