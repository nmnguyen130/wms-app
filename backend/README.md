# WMS Backend

Clean FastAPI modular-monolith base on Python 3.13, async SQLAlchemy 2.0, PostgreSQL 18, and Redis 8.

## Structure

- `app/core/` — Configuration, request context, async database, error handling, JSON logging, Redis
- `app/security/` — Argon2id password hashing (`pwdlib`), JWT tokens, per-warehouse RBAC & SoD guards
- `app/api/` — Dependencies, health endpoints, ASGI middlewares (request context, body limit, rate limit), router
- `app/modules/` — Domain modules (`models`, `schemas`, `repo`, `service`, `router`) with automatic Alembic model discovery

## Local Development

```bash
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
```

## Quality & Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
```

## Docker

```bash
docker compose up -d --build
```

Endpoints:
- Docs: `http://127.0.0.1:8000/api/v1/docs`
- Liveness: `http://127.0.0.1:8000/api/v1/health/live`
- Readiness: `http://127.0.0.1:8000/api/v1/health/ready`
