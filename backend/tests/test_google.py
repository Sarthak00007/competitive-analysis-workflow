import httpx
import pytest

from app import google

TOKENS = {
    "access_token": "access",
    "refresh_token": "refresh",
    "scope": f"openid email {google.SEND_SCOPE}",
}
USER = {"email": "Sender@gmail.com", "email_verified": True}


@pytest.fixture
def google_replies(monkeypatch):
    """Replace the network with fixed replies, keyed by URL."""
    replies = {google.TOKEN_URL: (200, TOKENS), google.USERINFO_URL: (200, USER)}

    def respond(request: httpx.Request) -> httpx.Response:
        status, body = replies[str(request.url)]
        return httpx.Response(status, json=body)

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(google.httpx, "request", client.request)
    return replies


def test_exchange_code_returns_the_verified_address(google_replies):
    assert google.exchange_code("code") == ("sender@gmail.com", "refresh")


def test_send_permission_is_required(google_replies):
    google_replies[google.TOKEN_URL] = (200, TOKENS | {"scope": "openid email"})
    with pytest.raises(google.GoogleError, match="not granted"):
        google.exchange_code("code")


def test_expired_authorisation_is_recognised(google_replies):
    google_replies[google.TOKEN_URL] = (400, {"error": "invalid_grant"})
    with pytest.raises(google.AuthorizationExpired):
        google.exchange_code("code")
