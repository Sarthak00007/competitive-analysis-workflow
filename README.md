# Competitive Analysis Workflow

A proof of concept that compares a company with two competitors, using a FastAPI
backend, PostgreSQL, n8n and an LLM. Work in progress.

## Setup

Requires Docker Desktop.

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD (openssl rand -hex 24)
docker compose up -d --build
curl http://localhost:8000/health
```

Interactive API docs: http://localhost:8000/docs

## Customers

Each customer has an API key. It is printed once, and only its hash is stored.

```bash
docker compose exec backend python -m app.create_customer "Customer A"
curl -H "Authorization: Bearer $CUSTOMER_A_KEY" http://localhost:8000/me
```

The backend works out the customer from the key alone. It never accepts a
customer ID from the caller.

## Tests

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
