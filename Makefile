# Everything reads assistant.config.yaml. Override per command: make deploy OWNER=sam
.PHONY: setup dev stop status smoke test lint seed
setup:        ## install python + node deps
	uv sync --python 3.12 && cd frontend && npm install
dev:          ## run all agents, orchestrator and backend locally (Bedrock needed)
	scripts/dev.sh start
stop:
	scripts/dev.sh stop
status:
	scripts/dev.sh status
ui:           ## React dev server on http://localhost:5180
	cd frontend && npm run dev
smoke:        ## golden conversations; MODULE=n limits to what should pass by module n
	uv run python scripts/smoke.py
test:
	uv run pytest -q
lint:
	uv run ruff check . && cd frontend && npm run lint

db-up:         ## local Postgres + pgvector (Docker), schema applied, catalogue loaded
	docker compose up -d --wait
	PYTHONPATH=. uv run python scripts/db.py migrate
	PYTHONPATH=. uv run python scripts/db.py seed
	PYTHONPATH=. uv run python scripts/embed_catalog.py   # semantic search vectors (Bedrock Titan, ~$0.01)
test-pg:       ## whole suite on Postgres
	REPO_BACKEND=postgres uv run pytest -q
