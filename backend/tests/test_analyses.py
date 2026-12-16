import copy
import uuid
from datetime import timedelta

import pytest

from app.models import Analysis, utcnow
from app.n8n import WorkflowTriggerError

REQUEST = {
    "company": {"name": "Basecamp", "website": "https://basecamp.com"},
    "competitors": [
        {"name": "Asana", "website": "https://asana.com"},
        {"name": "Trello", "website": "https://trello.com"},
    ],
    "priorities": ["pricing"],
    "recipient_email": "manager@example.com",
}
SECRET = {"X-Workflow-Secret": "test-secret-of-at-least-32-characters"}


def submit(client, headers) -> str:
    response = client.post("/analyses", json=REQUEST, headers=headers)
    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    return response.json()["id"]


def send_event(client, analysis_id, headers=SECRET, **event):
    return client.post(f"/internal/analyses/{analysis_id}/events", json=event, headers=headers)


def get(client, analysis_id, headers):
    return client.get(f"/analyses/{analysis_id}", headers=headers).json()


# --- Status tracking ---


def test_queued_running_completed(client, customer_a):
    analysis_id = submit(client, customer_a)

    assert send_event(client, analysis_id, status="running", execution_id="1").status_code == 204
    assert get(client, analysis_id, customer_a)["status"] == "running"

    event = {"status": "completed", "execution_id": "1", "report": {"summary": "ok"}}
    assert send_event(client, analysis_id, **event).status_code == 204
    assert send_event(client, analysis_id, **event).status_code == 204  # A retry is harmless.
    result = get(client, analysis_id, customer_a)
    assert result["status"] == "completed"
    assert result["report"] == {"summary": "ok"}


def test_failed_execution_is_reported(client, customer_a):
    analysis_id = submit(client, customer_a)
    send_event(client, analysis_id, status="running", execution_id="1")
    client.post("/internal/executions/1/failed", json={"error": "LLM down"}, headers=SECRET)

    result = get(client, analysis_id, customer_a)
    assert (result["status"], result["error"]) == ("failed", "LLM down")
    late = send_event(client, analysis_id, status="completed", execution_id="1", report={})
    assert late.status_code == 409


def test_unreachable_n8n_is_reported(client, customer_a, monkeypatch):
    def fail(analysis):
        raise WorkflowTriggerError("The workflow service is unavailable")

    monkeypatch.setattr("app.analyses.trigger_workflow", fail)
    response = client.post("/analyses", json=REQUEST, headers=customer_a)
    assert response.status_code == 502
    assert response.json()["status"] == "failed"
    assert response.json()["error"] == "The workflow service is unavailable"


def test_silent_workflow_times_out(client, db, customer_a):
    analysis_id = submit(client, customer_a)
    db.get(Analysis, uuid.UUID(analysis_id)).created_at = utcnow() - timedelta(hours=1)
    db.commit()
    assert get(client, analysis_id, customer_a)["status"] == "failed"


def test_execution_cannot_complete_another_analysis(client, customer_a, customer_b):
    a_id, b_id = submit(client, customer_a), submit(client, customer_b)
    send_event(client, a_id, status="running", execution_id="1")
    send_event(client, b_id, status="running", execution_id="2")
    wrong = send_event(client, b_id, status="completed", execution_id="1", report={})
    assert wrong.status_code == 409


def test_reused_execution_id_does_not_change_old_analyses(client, customer_a):
    old_id, new_id = submit(client, customer_a), submit(client, customer_a)
    send_event(client, old_id, status="running", execution_id="1")
    send_event(client, old_id, status="completed", execution_id="1", report={})
    send_event(client, new_id, status="running", execution_id="1")
    client.post("/internal/executions/1/failed", json={"error": "boom"}, headers=SECRET)
    assert get(client, old_id, customer_a)["status"] == "completed"
    assert get(client, new_id, customer_a)["status"] == "failed"


def test_callbacks_need_the_workflow_secret(client, customer_a):
    analysis_id = submit(client, customer_a)
    for headers in ({}, {"X-Workflow-Secret": "wrong"}, customer_a):
        event = {"status": "running", "execution_id": "1"}
        assert send_event(client, analysis_id, headers=headers, **event).status_code == 401


# --- Customer isolation ---


def test_customers_cannot_see_each_others_analyses(client, customer_a, customer_b):
    b_id = submit(client, customer_b)
    assert client.get(f"/analyses/{b_id}", headers=customer_a).status_code == 404
    assert client.get("/analyses", headers=customer_a).json() == []
    assert len(client.get("/analyses", headers=customer_b).json()) == 1


# --- Validation ---


def test_exactly_two_competitors_are_required(client, customer_a):
    body = REQUEST | {"competitors": REQUEST["competitors"][:1]}
    assert client.post("/analyses", json=body, headers=customer_a).status_code == 422


def test_company_needs_a_website_or_description(client, customer_a):
    body = REQUEST | {"company": {"name": "Basecamp"}}
    assert client.post("/analyses", json=body, headers=customer_a).status_code == 422


@pytest.mark.parametrize(
    "website",
    [
        "http://localhost",
        "http://127.0.0.1",
        "http://[::1]",
        "http://2130706433",  # 127.0.0.1 written as a number
        "http://backend",
        "http://host.docker.internal",
        "https://user:pass@example.com",
        "https://example.com:8000",
        "ftp://example.com",
    ],
)
def test_non_public_websites_are_rejected(client, customer_a, website):
    body = copy.deepcopy(REQUEST)
    body["competitors"][0]["website"] = website
    assert client.post("/analyses", json=body, headers=customer_a).status_code == 422
