import httpx
import jwt

from app import n8n
from app.models import Analysis
from tests.test_analyses import REQUEST, SECRET, submit


def test_n8n_receives_only_what_it_needs(client, db, customer_a, monkeypatch):
    calls = []

    def post(url, json, headers, timeout):
        calls.append((json, headers))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(n8n.httpx, "post", post)
    submit(client, customer_a)
    n8n.trigger_workflow(db.query(Analysis).one())

    body, headers = calls[0]
    assert set(body) == {"analysis_id", "company", "competitors", "priorities"}
    assert REQUEST["recipient_email"] not in str(calls)
    secret = SECRET["X-Workflow-Secret"]
    assert secret not in str(calls)
    token = headers["Authorization"].removeprefix("Bearer ")
    assert "exp" in jwt.decode(token, secret, algorithms=["HS256"])
