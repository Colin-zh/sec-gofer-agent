#
# 构建上下文必须是**仓库根**（要拷 `src/sec` 这个 editable 依赖）：
#
#   docker build -f apps/server/Dockerfile -t sec-server .
#
# 依赖来自根 pyproject 的 `[project.optional-dependencies] server`，
# 用 `uv sync --frozen --no-dev --extra server` 装 —— 锁文件保证可重现。

FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# uv 的缓存挂载让重建快；`--no-dev` 不装 ruff/pyright/pytest
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra server --no-install-project

COPY apps/server/pyproject.toml ./apps/server/pyproject.toml
COPY apps/server/src ./apps/server/src

# 再装一次（这次包含项目本身，editable 指向 /app/src）
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra server

# ── 运行时 ─────────────────────────────────────────────
FROM python:3.12-slim AS runtime

# **必须装 git**：程序记忆（`RepoStore`）是「git-as-memory」，`git init --bare`
# 直接调二进制。缺了它 `ProceduralManager` 会静默降级（`git: not found`），
# 表现为「程序记忆永远不积累」—— 排查起来很隐蔽。
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# 非 root 运行；`/data` 是 workspace（harness 目录 / 技能 / procedural 仓库）
RUN useradd --create-home --uid 10001 sec \
    && mkdir -p /data \
    && chown sec:sec /data

WORKDIR /app
COPY --from=builder --chown=sec:sec /app /app

# 能力手册的内容（`GET /api/manual/*` 只读它）。**只拷 docs/notes**：
# 其余设计文档不进镜像（`.dockerignore` 里 `docs/*` + `!docs/notes/`）。
COPY --chown=sec:sec docs/notes ./docs/notes

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/apps/server/src" \
    PYTHONUNBUFFERED=1 \
    SEC_HOST=0.0.0.0 \
    SEC_PORT=8000 \
    SEC_WORKSPACE=/data \
    SEC_DOCS_ROOT=/app/docs/notes

USER sec
# **运行时工作目录 = workspace**（`/data`，sec 可写、且是持久卷）。
# `/app` 是 `WORKDIR` 建的（root 属主）+ 只读代码，agent 在那里 `write` 会
# `Permission denied`（实测：coder 写 `hello_world.py` 直接失败）。
# 代码靠 `PYTHONPATH` / `PATH` 定位，不依赖 cwd。
WORKDIR /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2).status==200 else 1)"

# `--workers 1` 是刻意的：run 状态在进程内存（见 docs/notes/SecGoferServer/runs.md）
CMD ["uvicorn", "sec_server.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
