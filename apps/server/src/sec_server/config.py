"""server 配置：在 SDK 的 `Settings` 之上叠加「服务端」关心的几项。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from sec import Settings


def _in_container() -> bool:
    """是不是跑在容器里（Docker 会建 `/.dockerenv`）。"""
    return Path("/.dockerenv").exists()


def _containerize(url: str | None) -> str | None:
    """把 `127.0.0.1` / `localhost` 换成 `host.docker.internal`。

    **为什么需要**：`.env` 里的地址是给**宿主机**看的（`127.0.0.1:5432` = 我宿主上
    的 postgres）。同一个变量拿到容器里，`127.0.0.1` 就变成了**容器自己** ——
    连接被拒，而且错误信息完全不提「地址不对」，很难查。

    所以容器内自动改写：用户只配一处，两边都能跑。`db` / `postgres` 这种
    服务名不受影响（本来就不是回环地址）。

    Linux 上要配 `extra_hosts: host.docker.internal:host-gateway`（compose 里已有）。
    """
    if not url or not _in_container():
        return url
    return re.sub(r"@(127\.0\.0\.1|localhost)([:/])", r"@host.docker.internal\2", url)


@dataclass(frozen=True, slots=True)
class ServerSettings:
    """HTTP 层配置。SDK 的 `Settings` 通过 `.sdk` 取。

    分两层的原因：`Settings` 是「模型 / 存储 / 预算」，属于业务；
    这里的是「监听 / CORS / 工作区」，属于部署。
    """

    sdk: Settings
    workspace: Path = field(default_factory=lambda: Path.cwd() / ".agents")
    """工作区根：每用户的 agent 目录（`{user_id}/`）+ 程序记忆（`procedural/`）等。

    默认 `./.agents/`，可用 `SEC_WORKSPACE` 环境变量（.env）覆盖。
    """

    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: tuple[str, ...] = ("http://localhost:5173",)
    """Vite dev server 的默认端口。生产时改成真实域名。"""

    docs_root: Path = field(default_factory=lambda: Path.cwd() / "docs" / "notes")
    """能力手册的文档根（**只读**）。默认仓库里的 `docs/notes`，`SEC_DOCS_ROOT` 覆盖。

    容器里是 `/app/docs/notes`（Dockerfile 会 COPY 进来）。不存在时手册页空列表，
    不报错 —— 「文档没打进镜像」不该让整个页面 500。"""

    default_agent_id: str = "assistant"
    """没有指定 agent 时用哪个。"""

    run_timeout_s: float = 900.0
    #: 攒够多少个「未整理的 turn」才自动沉淀记忆（0 = 关闭自动沉淀）。
    #:
    #: **不传就永远不会写记忆**：`run(memory_maintenance_threshold=)` 是唯一入口，
    #: 检索侧接好了但写入侧没接 = 记忆库永远是空的（「开了记忆也没用」实测就是它）。
    #: 每次整理是一次额外 LLM 调用，所以是「攒 N 个 turn 才跑一次」，不是每轮。
    memory_maintenance_every: int = 4
    #: 单次整理**最多补几个 turn**。关记忆很久再打开会积压一堆待整理 turn，
    #: 一次全跑完会让那一轮卡几十秒。按批处理，剩下的下次接着补
    #: （`consolidated` 标记保证不重复）。
    memory_maintenance_batch: int = 4
    #: 同理，程序记忆（从对话里总结可复用规则）。默认关闭：成本更高、收益更慢。
    procedural_maintenance_every: int = 0
    """单次 run 的硬上限（15 分钟）。超时强制取消——防止前端关掉后无限跑。"""

    @property
    def agents_dir(self) -> Path:
        """已废弃：agent 现在是「builtin（SDK）+ `workspace/{user_id}/`」，没有单一目录。

        每用户的 agent 目录由 `AgentRegistry.user_dir(user_id)` 计算。保留此属性只为
        不破坏旧引用，新代码不要用它。
        """
        return self.workspace

    @classmethod
    def from_env(cls) -> ServerSettings:
        import os

        sdk = Settings.from_env()
        # **回环地址在容器里指向容器自己** → 统一改成 `host.docker.internal`。
        # 同一个 `.env` 在宿主和容器里都能跑（详见 `_containerize`）。
        sdk = replace(
            sdk,
            database_url=_containerize(sdk.database_url),
            embedding_base_url=_containerize(sdk.embedding_base_url),
        )
        workspace = Path(os.getenv("SEC_WORKSPACE", str(Path.cwd() / ".agents")))
        origins = os.getenv("SEC_CORS_ORIGINS", "http://localhost:5173")
        return cls(
            sdk=sdk,
            workspace=workspace,
            host=os.getenv("SEC_HOST", "127.0.0.1"),
            port=int(os.getenv("SEC_PORT", "8000")),
            cors_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
            default_agent_id=os.getenv("SEC_DEFAULT_AGENT", "assistant"),
            docs_root=Path(os.getenv("SEC_DOCS_ROOT", str(Path.cwd() / "docs" / "notes"))),
            memory_maintenance_every=int(os.getenv("SEC_MEMORY_MAINTENANCE_EVERY", "4")),
            memory_maintenance_batch=int(os.getenv("SEC_MEMORY_BATCH", "4")),
            procedural_maintenance_every=int(os.getenv("SEC_PROCEDURAL_MAINTENANCE_EVERY", "0")),
        )
