"""server 配置：在 SDK 的 `Settings` 之上叠加「服务端」关心的几项。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sec import Settings


@dataclass(frozen=True, slots=True)
class ServerSettings:
    """HTTP 层配置。SDK 的 `Settings` 通过 `.sdk` 取。

    分两层的原因：`Settings` 是「模型 / 存储 / 预算」，属于业务；
    这里的是「监听 / CORS / 工作区」，属于部署。
    """

    sdk: Settings
    workspace: Path = field(default_factory=lambda: Path.cwd() / ".sec")
    """agent 定义目录（`harness.load_all`）与技能目录的根。"""

    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: tuple[str, ...] = ("http://localhost:5173",)
    """Vite dev server 的默认端口。生产时改成真实域名。"""

    default_agent_id: str = "assistant"
    """没有指定 agent 时用哪个。"""

    run_timeout_s: float = 900.0
    """单次 run 的硬上限（15 分钟）。超时强制取消——防止前端关掉后无限跑。"""

    @property
    def agents_dir(self) -> Path:
        return self.workspace / "agents"

    @classmethod
    def from_env(cls) -> ServerSettings:
        import os

        sdk = Settings.from_env()
        workspace = Path(os.getenv("SEC_WORKSPACE", str(Path.cwd() / ".sec")))
        origins = os.getenv("SEC_CORS_ORIGINS", "http://localhost:5173")
        return cls(
            sdk=sdk,
            workspace=workspace,
            host=os.getenv("SEC_HOST", "127.0.0.1"),
            port=int(os.getenv("SEC_PORT", "8000")),
            cors_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
            default_agent_id=os.getenv("SEC_DEFAULT_AGENT", "assistant"),
        )
