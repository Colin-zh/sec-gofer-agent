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

# 类型检查（src + tutorial + examples 都要，CI 也一样）
typecheck:
	uv run pyright
	uv run pyright tutorial/
	uv run pyright examples/
	uv run pyright apps/server/src apps/server/tests

# 文档一致性：严格双链 + 所属模块存在 + 示例 import 可解析
db: ## 进 psql 看数据（Ctrl+D 退出）
	docker compose exec db psql -U sec -d sec

tables: ## 列出表 + 行数
	@docker compose exec -T db psql -U sec -d sec -c "SELECT relname AS table, n_live_tup AS rows FROM pg_stat_user_tables ORDER BY relname;"

# 从 server 的 OpenAPI 重新生成 web 的类型（web 不再手抄 server 的模型）
types: ## 生成 apps/web/src/api/schema.gen.ts
	cd apps/server && ../../.venv/bin/python -c "\
	import json, sys; sys.path.insert(0, 'src');\
	from sec import Agent, SessionStore, Settings;\
	from sec_server.config import ServerSettings;\
	from sec_server.main import create_app;\
	from pathlib import Path;\
	app = create_app(settings=ServerSettings(sdk=Settings(openai_api_key='d', storage_backend='in_memory'), workspace=Path('/tmp/t')), store=SessionStore('in_memory'), agent_factory=lambda a: Agent(name=a or 'a', instructions='x'));\
	Path('../../openapi.json').write_text(json.dumps(app.openapi(), ensure_ascii=False))"
	cd apps/web && npm run types

docs-check:
	uv run python scripts/check_docs.py

# 导包：模块级循环 + 分层倒挂（已知取舍在 scripts/check_deps.py 里登记）
deps-check:
	uv run python scripts/check_deps.py

# 运行测试（先修复 hidden，因为测试会 import sec）
# 注意：tests/ 是本地资产（.gitignore 忽略），CI 不跑测试，只在本地跑
test: _unhide
	uv run pytest
	cd apps/server && ../../.venv/bin/python -m pytest -q

# 起 server（http://127.0.0.1:8000/docs）
# `apps/server/src` 是 src 布局、没装进根 venv，所以显式给 PYTHONPATH
serve: _unhide
	PYTHONPATH=apps/server/src uv run uvicorn sec_server.main:app --reload --port 8000

# 起 web（http://localhost:5173，代理 /api 与 /ws 到 :8000）
web:
	cd apps/web && npm run dev

# 完整质量门禁（对应 CI 流程）
check: lint typecheck docs-check deps-check test
