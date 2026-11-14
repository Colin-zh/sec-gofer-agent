"""程序记忆（行为规则 / 技能）的 per-user 装配。

## 为什么 per-user

`RepoStore(path, scope=user_id)` 的 **scope 在构造时就定死**，而且
`ProceduralMaintainer.validate()` 会校验 `context.user_id == repository.scope`。
所以一个 git 仓库 = 一个用户，不能共享。

## 三个对象的区别（容易混）

| 类型 | 有维护吗 | 文件 |
| --- | --- | --- |
| `Procedural` | ❌ 只加载 | `cognition/procedural/api.py:36` |
| **`ProceduralStore`** | ✅ 加载 + 维护（`.maintainer`） | 同文件 `:128` |

`runner` 靠 `getattr(procedural, "maintainer", None)` 找维护器 → **必须传
`ProceduralStore`**（传 `Procedural` 会让 `procedural_maintenance_threshold`
校验永远失败）。

## 仓库布局

```
<workspace>/procedural/<user_id>/     ← 一个 git 仓库，per-user
├── USER.md                            ← 用户偏好（维护目标 preferences）
└── skills/                            ← 技能包（维护目标 methods）
```

## 未实现

- 不接 `ExecutionRules`（`rules/*.md`）：它要 workspace 路径映射，
  而 server 的 workspace 是 `/data`，规则文件的边界语义没定
- 不做跨用户共享的技能仓库
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sec.cognition.procedural.api import ProceduralStore
from sec.cognition.procedural.contract import ProceduralContext
from sec.cognition.procedural.maintenance import ProceduralTarget
from sec.cognition.procedural.skills.source import SkillSource
from sec.storage.repo_store import RepoStore

logger = logging.getLogger(__name__)

__all__ = ["ProceduralManager"]


class ProceduralManager:
    """每个用户一套 `ProceduralStore`（懒建 + 缓存）。"""

    def __init__(
        self,
        workspace: Path,
        provider: Any = None,
        *,
        root: str = "procedural",
    ) -> None:
        self._workspace = workspace
        self._root = root
        self._provider = provider
        self._stores: dict[str, ProceduralStore] = {}

    # ── 装配 ──

    def for_user(self, user_id: str) -> ProceduralStore | None:
        """取（或建）该用户的 `ProceduralStore`。

        没 provider（未配模型）时返回 `None` —— 维护需要 LLM 调用，
        没有就**只能读、不能积累**，而读也依赖仓库存在，所以干脆整体关掉。
        """
        if self._provider is None:
            return None
        cached = self._stores.get(user_id)
        if cached is not None:
            return cached
        try:
            store = self._build(user_id)
        except Exception:  # noqa: BLE001 — git 不可用 / 目录权限问题都不该让 run 挂
            logger.exception("程序记忆装配失败（user=%s），本次按「无程序记忆」运行", user_id)
            return None
        self._stores[user_id] = store
        return store

    def _build(self, user_id: str) -> ProceduralStore:
        # `.resolve()`：`RepoStore` **拒绝含符号链接的路径**（防止越界写）。
        # macOS 的 `/var` → `/private/var` 是软链，不 resolve 会直接抛
        # `repository path contains a symlink`。
        repo_path = (self._workspace / self._root / user_id).resolve()
        repo = RepoStore(repo_path, scope=user_id, initialize=True)
        skills = SkillSource(repository=repo)
        return ProceduralStore(
            sources=(),  # 文件源（USER.md / rules）暂不接，见模块 docstring
            skills=skills,
            repository=repo,
            provider=self._provider,
            targets=(
                # 用户偏好：维护器会把「用户喜欢简洁」这类写回 USER.md
                ProceduralTarget("preferences", "user_preference", "USER.md"),
                # 技能：从对话里总结可复用方法，落成 skills/ 下的包
                ProceduralTarget("methods", "skill", "skills"),
            ),
        )

    # ── run 用 ──

    def context_for(self, user_id: str) -> ProceduralContext:
        """这次 run 的适用范围。`workspace` 必须给（维护目标里有 workspace 绑定的）。"""
        return ProceduralContext(user_id=user_id, workspace=self._workspace.resolve())
