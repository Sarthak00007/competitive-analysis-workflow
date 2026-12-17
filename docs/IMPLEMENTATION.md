# Implementation note

## Architecture

```
Customer ──API key──> FastAPI backend ──signed token──> n8n workflow ──> public websites
                        │    ▲                              │        └──> Gemini
                        │    └────── status and result ─────┘
                        ├──> PostgreSQL
                        └──> Gmail API (as the customer)
```

- **Backend** owns identity, data, report checking, Gmail tokens and sending.
- **n8n** owns the process: research, AI analysis, and starting each delivery.
- **PostgreSQL** was chosen because customers, analyses and deliveries are linked
  records that need unique constraints and row locks. Reports are stored as JSON.

**Callbacks, not polling.** n8n reports `running`, `completed` or `failed` to the
backend. Changes appear immediately and the backend needs no n8n API key. A
timeout covers lost callbacks.

## Research sources

For each company, n8n reads `robots.txt`, the homepage and up to four linked pages
(pricing, features, customers, about). It uses plain requests with an honest user
agent, waits between batches, and skips pages that `robots.txt` disallows.

Limitations:
- Pages that need a browser to show their text are skipped and listed in the report.
- Each page is cut to 9,000 characters, and only a few pages are read.
- All sources are the companies' own sites, so claims are marketing claims. There
  are no independent reviews or news.

## LLM approach

Gemini (`gemini-3.8-flash`) was chosen for its free tier. It returns JSON that
follows a fixed schema. Free models are sometimes overloaded, so after two failed
tries the workflow switches to `gemini-3.6-flash`. The report names the model
that wrote it. Google may use free-tier content to improve its products;
only public page text and the customer's company details are sent.

The prompt forbids outside knowledge, but a prompt is not a guarantee. The backend
(`backend/app/report.py`) therefore keeps a fact only if:
1. it cites a source that belongs to the same company,
2. its quote appears in that page's text, and
3. every number in the claim is also in the quote.

Prices and percentages in the interpretation sections must also appear in a source.
Empty areas are shown as "Unavailable". The report separates sourced facts from AI
interpretation.

These checks prove that a quote is real, not that the claim is a fair reading of
it, so source links are included for a person to check. Web pages are untrusted
input: the model has no tools, and all output is escaped in the HTML.

## Workflow reuse

There is one workflow, `n8n/competitive-analysis.json`, with no customer names or
settings in it. It has three entry points: analysis, delivery and error handling.
Each request is a separate execution, with everything it needs in its input.

## Customer isolation

- The API key is the only source of identity. No endpoint accepts a customer ID.
- Every query for an analysis also filters by the authenticated customer. Another
  customer's analysis returns the same 404 as one that does not exist.
- Each analysis is tied to one n8n execution. A result from a different execution
  is rejected, so reports cannot be swapped.

## Sender and recipient

1. The customer requests delivery of their own analysis.
2. The backend creates a delivery record and gives n8n only its ID.
3. n8n calls the backend to perform the send.
4. The backend goes from delivery to analysis to customer to Gmail connection, and
   sends with that connection's token.

The sender cannot be chosen in any request. Gmail also sends as the account that
owns the token. The address is confirmed by Google at sign-in, not typed by the
customer, and one Gmail account cannot be connected to two customers. A recipient
that is the same mailbox as the sender is rejected.

**Why not n8n's Gmail node?** Its credential is fixed on the node. Serving many
customers would mean copying the workflow or passing tokens through it, where they
would be saved in n8n's execution history.

## Credential protection

| Secret | Protection |
|---|---|
| Customer API keys | Only a SHA-256 hash is stored |
| Gmail refresh tokens | Encrypted with Fernet. The key is in `.env`, not the database |
| Gmail access tokens | Requested for each send and never stored |
| Workflow secret, Gemini key | Stored encrypted in n8n, absent from the exported JSON |
| Calls to n8n | Signed with a token that lasts one minute, because n8n keeps request headers in its run history |
| Google sign-in codes | Access logging is off, because codes arrive in the URL |

Other measures: the app asks only for the `gmail.send` scope, and sign-in links
expire after 10 minutes and work once. n8n cannot reach the database, and website
URLs that point to private addresses are blocked by both the backend and n8n.

## Errors and status

Analysis and delivery have separate records and statuses, so a failed email never
hides a finished report.

| Problem | Result |
|---|---|
| n8n unreachable | Analysis or delivery `failed`, HTTP 502 |
| Any workflow step fails, such as Gemini | The Error Trigger reports the step and reason |
| Main Gemini model overloaded | The workflow retries, then uses the backup model |
| No result in time | Marked `failed` when next viewed |
| Gmail access expired or revoked | Delivery `failed`, connection marked `needs_reconnect` |
| Gmail does not confirm | Delivery `failed`, with advice to check the Sent folder |

`sent` is recorded only after Gmail returns a message ID. A repeated n8n call does
not send twice.

## Known limitations

- While the Google app is in Testing, only listed test users can connect, and
  connections expire after 7 days. Publishing needs Google's verification because
  `gmail.send` is a sensitive scope.
- Whoever opens a sign-in link connects their Gmail to the customer who created it,
  so links must not be shared. A product with a login page would also check the
  browser session.
- A bounce after Gmail accepts a message is not detected, because the app has no
  permission to read mail.
- Tables are created at startup. Production use would need migrations, HTTPS, rate
  limits and key rotation.
