from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app import google
from app.crypto import decrypt
from app.models import EmailConnection, OAuthState, utcnow

CALLBACK = "/oauth/google/callback"


@pytest.fixture
def google_account(monkeypatch):
    """Stands in for Google. Set account["email"] to choose who signs in."""
    account = {"email": "sender.a@gmail.com"}
    monkeypatch.setattr(
        google, "exchange_code", lambda code: (account["email"], f"refresh-token-{code}")
    )
    monkeypatch.setattr(google, "revoke", lambda token: None)
    return account


def start(client, headers) -> str:
    url = client.post("/email-connection/google", headers=headers).json()["authorization_url"]
    return parse_qs(urlparse(url).query)["state"][0]


def connect(client, headers, code="1"):
    return client.get(CALLBACK, params={"state": start(client, headers), "code": code})


def test_each_customer_connects_their_own_account(client, customer_a, customer_b, google_account):
    assert connect(client, customer_a).status_code == 200
    google_account["email"] = "sender.b@gmail.com"
    assert connect(client, customer_b).status_code == 200

    a = client.get("/email-connection", headers=customer_a).json()
    b = client.get("/email-connection", headers=customer_b).json()
    assert (a["email"], b["email"]) == ("sender.a@gmail.com", "sender.b@gmail.com")


def test_one_account_cannot_serve_two_customers(client, customer_a, customer_b, google_account):
    connect(client, customer_a)
    assert connect(client, customer_b).status_code == 409


def test_token_is_encrypted_and_never_returned(client, db, customer_a, google_account):
    connect(client, customer_a, code="secret")
    stored = db.scalar(select(EmailConnection)).refresh_token_encrypted
    assert "refresh-token" not in stored
    assert decrypt(stored) == "refresh-token-secret"
    assert "token" not in client.get("/email-connection", headers=customer_a).text


def test_sign_in_link_works_once(client, customer_a, google_account):
    params = {"state": start(client, customer_a), "code": "1"}
    assert client.get(CALLBACK, params=params).status_code == 200
    assert client.get(CALLBACK, params=params).status_code == 400


def test_forged_or_expired_links_are_rejected(client, db, customer_a, google_account):
    assert client.get(CALLBACK, params={"state": "forged", "code": "1"}).status_code == 400
    state = start(client, customer_a)
    db.scalar(select(OAuthState)).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert client.get(CALLBACK, params={"state": state, "code": "1"}).status_code == 400


def test_cancelled_sign_in(client, customer_a, google_account):
    params = {"state": start(client, customer_a), "error": "access_denied"}
    assert client.get(CALLBACK, params=params).status_code == 400
    assert client.get("/email-connection", headers=customer_a).status_code == 404


def test_reconnecting_replaces_the_account_and_removing_deletes_it(
    client, customer_a, google_account
):
    connect(client, customer_a)
    google_account["email"] = "new@gmail.com"
    connect(client, customer_a)
    assert client.get("/email-connection", headers=customer_a).json()["email"] == "new@gmail.com"
    client.delete("/email-connection", headers=customer_a)
    assert client.get("/email-connection", headers=customer_a).status_code == 404


def test_connecting_needs_an_api_key(client):
    assert client.post("/email-connection/google").status_code == 401
