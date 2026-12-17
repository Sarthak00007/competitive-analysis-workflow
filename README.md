# Competitive Analysis Workflow

A proof of concept that compares a company with two competitors, using a FastAPI
backend, PostgreSQL, n8n and an LLM. Work in progress.

## Setup

Requires Docker Desktop.

```bash
cp .env.example .env        # then fill in each value as described in the file
docker compose up -d --build   # the first start takes a minute or two
curl http://localhost:8000/health
```

Interactive API docs: http://localhost:8000/docs

n8n needs no manual setup. The `n8n-setup` container loads the
credentials and [the workflow](n8n/competitive-analysis.json), then publishes it.
To view it, open http://localhost:5678 and create a local owner account. Changes
made in the n8n editor are replaced by the file on the next `docker compose up`.

## Customers

Each customer has an API key. It is printed once, and only its hash is stored.

```bash
docker compose exec backend python -m app.create_customer "Customer A"
curl -H "Authorization: Bearer $CUSTOMER_A_KEY" http://localhost:8000/me
```

The backend works out the customer from the key alone. It never accepts a
customer ID from the caller.

## Analyses

```bash
curl -H "Authorization: Bearer $CUSTOMER_A_KEY" -H "Content-Type: application/json" \
  -d @samples/customer_a.json http://localhost:8000/analyses

curl -H "Authorization: Bearer $CUSTOMER_A_KEY" http://localhost:8000/analyses/<id>
```

| Status | Set when |
|---|---|
| `queued` | The request is saved |
| `running` | n8n calls back to say it has started |
| `completed` | n8n calls back with the report |
| `failed` | n8n is unreachable, a step fails, or no result arrives in 15 minutes |

The backend receives callbacks rather than polling n8n, so it needs no n8n API
key and status changes appear immediately. The timeout covers lost callbacks.

When it is complete, `GET /analyses/<id>` includes the report as JSON, and this
returns the readable version:

```bash
curl -H "Authorization: Bearer $CUSTOMER_A_KEY" \
  http://localhost:8000/analyses/<id>/report -o report.html
```

### How a report is made

1. n8n reads each company's `robots.txt`, homepage and up to four more public
   pages (pricing, features, customers, about).
2. Gemini returns structured JSON. Each fact must name a source and include a
   quote copied from it.
3. The backend checks every quote and number against the page text, and removes
   facts that do not match. Empty areas are shown as "Unavailable".

## Tests

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
