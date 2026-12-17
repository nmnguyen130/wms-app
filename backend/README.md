# WMS Backend

Production-grade Warehouse Management System (WMS) REST API built with **FastAPI**, **Python 3.13**, **async SQLAlchemy 2.1**, **PostgreSQL 18**, **Redis 8**, and **Alembic**.

## Core Capabilities

- **Auth, RBAC & Multi-Warehouse Isolation:** Argon2id password hashing, JWT access/refresh token rotation, per-warehouse role-based permissions, Segregation of Duties (SoD) guards, and PostgreSQL Row-Level Security (RLS) policies.
- **Ledger-Driven Inventory:** Append-only `stock_ledger` with PostgreSQL trigger-guarded `stock_balances`, FEFO lot/expiry allocation, replenishment rules, blind cycle counts, and approval-gated adjustments.
- **Inbound, Outbound & Logistics:** Purchase orders, receiving & QC inspection, putaway, sales orders, picking & packing, shipments, delivery trips, and customer/supplier returns.
- **Work Execution & Maintenance:** Warehouse work orders/tasks (`SKIP LOCKED` self-claim), operational exceptions, warehouse assets/assignments, preventive maintenance plans, and maintenance work orders.
- **AI Operations Module:** Deterministic demand forecasting, putaway/slotting recommendations, anomaly & SLA-risk scanning, plus optional LLM Copilot, shift handover summaries, and vision OCR/damage assessment (`AI_PROVIDER=disabled` by default).

## Local Development

```bash
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
```

## Docker

```bash
docker compose up -d --build
docker compose down
```

Endpoints:
- Swagger UI: `http://127.0.0.1:8000/api/v1/docs`
- Liveness: `http://127.0.0.1:8000/api/v1/health/live`
- Readiness: `http://127.0.0.1:8000/api/v1/health/ready`

## Tests & Lint

> Note: The test suites in `tests/unit/` and `tests/e2e/` are **AI-generated tests** covering AI module fallbacks/RBAC, end-to-end PostgreSQL 18 workflows, concurrency (`SKIP LOCKED`, parallel FEFO allocation, idempotency), and database trigger guards.

```bash
uv run ruff check app tests
uv run pytest -m unit -q     # Fast unit tests (no PostgreSQL required)
uv run pytest -m e2e -q      # End-to-end tests against PostgreSQL 18
uv run pytest -q             # Run the full test suite
```
