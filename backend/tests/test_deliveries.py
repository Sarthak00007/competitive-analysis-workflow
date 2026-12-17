import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app import google
from app.crypto import encrypt
from app.deliveries import same_mailbox
from app.models import Customer, Delivery, EmailConnection, utcnow
from app.n8n import WorkflowTriggerError
from tests.samples import completed_event
from tests.test_analyses import SECRET, get, send_event, submit


@pytest.fixture
def outbox(monkeypatch):
    """Stands in for Gmail and records which token sent which message."""
    sent = []

    def send_email(refresh_token, message):
        sent.append((refresh_token, message["From"], message["To"]))
        return f"gmail-{len(sent)}"

    monkeypatch.setattr(google, "send_email", send_email)
    return sent


def connect(db, name, email):
    customer = db.scalar(select(Customer).where(Customer.name == name))
    token = encrypt(f"token of {email}")
    db.add(EmailConnection(customer_id=customer.id, email=email, refresh_token_encrypted=token))
    db.commit()


@pytest.fixture
def connected(db, customer_a, customer_b):
    connect(db, "Customer A", "sender.a@gmail.com")
    connect(db, "Customer B", "sender.b@gmail.com")


def finished_analysis(client, headers, execution_id="1") -> str:
    analysis_id = submit(client, headers)
    send_event(client, analysis_id, status="running", execution_id=execution_id)
    send_event(client, analysis_id, **completed_event(execution_id))
    return analysis_id


def request_delivery(client, analysis_id, headers, **body):
    return client.post(f"/analyses/{analysis_id}/deliveries", json=body, headers=headers)


def run_n8n_step(client, delivery):
    url = f"/internal/deliveries/{delivery.json()['id']}/send"
    return client.post(url, headers=SECRET).json()["status"]


def test_each_report_is_sent_from_its_own_customers_account(
    client, customer_a, customer_b, connected, outbox
):
    a = request_delivery(
        client, finished_analysis(client, customer_a, "1"), customer_a, recipient_email="a@x.com"
    )
    b = request_delivery(
        client, finished_analysis(client, customer_b, "2"), customer_b, recipient_email="b@x.com"
    )
    assert run_n8n_step(client, b) == "sent"
    assert run_n8n_step(client, a) == "sent"
    assert outbox == [
        ("token of sender.b@gmail.com", "sender.b@gmail.com", "b@x.com"),
        ("token of sender.a@gmail.com", "sender.a@gmail.com", "a@x.com"),
    ]


def test_customer_cannot_send_another_customers_report(
    client, customer_a, customer_b, connected, outbox
):
    b_id = finished_analysis(client, customer_b)
    assert request_delivery(client, b_id, customer_a).status_code == 404
    assert client.get(f"/analyses/{b_id}/deliveries", headers=customer_a).status_code == 404


def test_sender_cannot_be_chosen_by_the_caller(client, customer_a, connected, outbox):
    analysis_id = finished_analysis(client, customer_a)
    delivery = request_delivery(
        client, analysis_id, customer_a, sender_email="sender.b@gmail.com", customer_id="b"
    )
    run_n8n_step(client, delivery)
    assert outbox[0][1] == "sender.a@gmail.com"


def test_repeated_n8n_call_sends_once(client, customer_a, connected, outbox):
    delivery = request_delivery(client, finished_analysis(client, customer_a), customer_a)
    run_n8n_step(client, delivery)
    assert run_n8n_step(client, delivery) == "sent"
    assert len(outbox) == 1


def test_expired_authorisation_fails_delivery_but_not_analysis(
    client, customer_a, connected, monkeypatch
):
    def expired(refresh_token, message):
        raise google.AuthorizationExpired("Connect the account again.")

    monkeypatch.setattr(google, "send_email", expired)
    analysis_id = finished_analysis(client, customer_a)
    assert run_n8n_step(client, request_delivery(client, analysis_id, customer_a)) == "failed"

    result = get(client, analysis_id, customer_a)
    assert result["status"] == "completed"
    assert result["report"] is not None
    assert result["deliveries"][0]["status"] == "failed"
    assert result["deliveries"][0]["error"] == "Connect the account again."
    assert client.get("/email-connection", headers=customer_a).json()["needs_reconnect"] is True


def test_unreachable_n8n_fails_the_delivery(client, customer_a, connected, monkeypatch):
    def fail(delivery):
        raise WorkflowTriggerError("The workflow service is unavailable")

    monkeypatch.setattr("app.deliveries.trigger_delivery", fail)
    response = request_delivery(client, finished_analysis(client, customer_a), customer_a)
    assert response.status_code == 502
    assert response.json()["status"] == "failed"


def test_unconfirmed_delivery_times_out(client, db, customer_a, connected):
    analysis_id = finished_analysis(client, customer_a)
    delivery = request_delivery(client, analysis_id, customer_a).json()
    db.get(Delivery, uuid.UUID(delivery["id"])).created_at = utcnow() - timedelta(hours=1)
    db.commit()
    assert get(client, analysis_id, customer_a)["deliveries"][0]["status"] == "failed"


def test_delivery_is_refused_when_not_possible(client, customer_a, db):
    unfinished = submit(client, customer_a)
    assert request_delivery(client, unfinished, customer_a).status_code == 409
    finished = finished_analysis(client, customer_a)
    assert request_delivery(client, finished, customer_a).status_code == 409  # Not connected.

    connect(db, "Customer A", "sender.a@gmail.com")
    to_self = request_delivery(client, finished, customer_a, recipient_email="Sendera+x@gmail.com")
    assert to_self.status_code == 422
    assert request_delivery(client, finished, customer_a).status_code == 202
    assert request_delivery(client, finished, customer_a).status_code == 409  # In progress.


def test_same_mailbox():
    assert same_mailbox("a.b+c@gmail.com", "AB@googlemail.com")
    assert not same_mailbox("a.b@example.com", "ab@example.com")


@pytest.mark.parametrize(
    ("status", "error"), [(401, google.AuthorizationExpired), (403, google.GoogleError)]
)
def test_gmail_refusal_is_an_error(monkeypatch, status, error):
    monkeypatch.setattr(google, "_request_token", lambda **fields: {"access_token": "x"})
    reply = httpx.Response(status, json={"error": {"message": "Refused"}})
    monkeypatch.setattr(google.httpx, "post", lambda *args, **kwargs: reply)
    with pytest.raises(error):
        google.send_email("token", google.EmailMessage())
