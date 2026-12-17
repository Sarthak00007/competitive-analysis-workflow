# Competitive Analysis Workflow

A proof of concept that compares a company with two competitors, using a FastAPI
backend, PostgreSQL, n8n and Gemini. Each report is emailed from the customer's own
Gmail account.

See [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md) for the design and its limits.

## Setup

Requires Docker Desktop.

```bash
cp .env.example .env        # then fill in each value as described in the file
                            # (the Google values can wait until "Connect Gmail")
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

## Connect Gmail

Each customer connects their own Gmail account through Google sign-in. The app
asks only for permission to send, so it cannot read mail.

### One-time Google setup

1. Create a project at https://console.cloud.google.com and enable the
   **Gmail API**.
2. Open **Google Auth Platform**. Set the audience to **External** and leave the
   publishing status as **Testing**.
3. Under **Audience**, add both Gmail sender accounts as **test users**.
4. Under **Data Access**, add the scope
   `https://www.googleapis.com/auth/gmail.send`.
5. Under **Clients**, create a **Web application** client with this redirect URI:
   `http://localhost:8000/oauth/google/callback`
6. Put the client ID and secret in `.env`, then run `docker compose up -d`.

### Connect each customer

```bash
curl -X POST -H "Authorization: Bearer $CUSTOMER_A_KEY" \
  http://localhost:8000/email-connection/google
```

Open the returned `authorization_url` in a browser, choose that customer's Gmail
account and allow sending. Then repeat with Customer B's key and account.
`GET /email-connection` shows the connected address, and `DELETE` removes it.

While the Google app is in Testing, Google shows an "unverified app" warning, and
each connection expires after 7 days. The customer then connects again.

## Email a report

```bash
curl -X POST -H "Authorization: Bearer $CUSTOMER_A_KEY" \
  http://localhost:8000/analyses/<id>/deliveries
```

This sends to the analysis's `recipient_email`. To use another address, add a
JSON body: `{"recipient_email": "someone@example.com"}`. The sender is always the
customer's connected account and cannot be chosen in the request.

`GET /analyses/<id>` shows `deliveries` separately from the analysis `status`, so
a completed report with a failed email looks like this:

```json
{"status": "completed", "deliveries": [{"status": "failed", "error": "Gmail authorisation has expired..."}]}
```

A delivery is `queued`, `sending`, `sent` or `failed`. `sent` means Gmail accepted
the message and returned a message ID. A later bounce arrives in the sender's
inbox, which the app cannot read.

## Demo

Create Customer A and Customer B, connect a Gmail account to each, then run:

```bash
export CUSTOMER_A_KEY=... CUSTOMER_B_KEY=...
export RECIPIENT_A=... RECIPIENT_B=...     # inboxes you control
python3 demo.py
```

The script runs both analyses, saves the reports to `demo_output/`, emails them,
shows that A cannot reach B's data, and shows a failed analysis.

To see a failed email after a completed analysis, remove the app's access at
https://myaccount.google.com/connections and request a delivery. To see n8n being
unavailable, run `docker compose stop n8n` and submit an analysis.

## Tests

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
