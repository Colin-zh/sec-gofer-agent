# sec-agent-sdk 开发工作流
#
# 关于 _unhide：macOS 上 uv 给 editable 安装的 .pth 文件设置 UF_HIDDEN 标志，
# 而 Python 3.12+ 的 site.py 会跳过隐藏的 .pth，导致 import 失败。
# 故每次 uv sync（或 uv 触发重装）后，需清除 .venv 的 hidden 标志（Linux 上为无害 no-op）。

.PHONY: sync dev lint format typecheck test check _unhide

# 清除 macOS UF_HIDDEN 标志（Linux 上自动跳过）
_unhide:
	@command -v chflags >/dev/null 2>&1 && chflags -R nohidden .venv 2>/dev/null || true

# 安装依赖并修复 editable 安装
sync:
	uv sync
	@$(MAKE) --no-print-directory _unhide

# 完整开发环境准备
dev: sync

# 代码检查（lint + 格式检查）
lint:
	uv run ruff check .
	uv run ruff format --check .

# 自动格式化
format:
	uv run ruff format .

# 类型检查
typecheck:
	uv run pyright

# 运行测试（先修复 hidden，因为测试会 import sec）
test: _unhide
	uv run pytest

# 完整质量门禁（对应 CI 流程）
check: lint typecheck test
