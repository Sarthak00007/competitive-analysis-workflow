"""Calls to Google: OAuth sign-in, token handling and sending email."""

import base64
import logging
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
# Permission to send only. The app cannot read the customer's mailbox.
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"


class GoogleError(Exception):
    """A Google request failed. The message is safe to show to the customer."""


class AuthorizationExpired(GoogleError):
    """The customer must connect their Gmail account again."""


def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=20, **kwargs)
    except httpx.HTTPError as exc:
        # Log the type only: the request itself contains tokens.
        logger.error("Google request failed: %s", type(exc).__name__)
        raise GoogleError("Google could not be reached") from exc


def _request_token(**fields: str) -> dict[str, Any]:
    settings = get_settings()
    response = _request(
        "POST",
        TOKEN_URL,
        data={
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret.get_secret_value(),
            **fields,
        },
    )
    body = response.json() if "json" in response.headers.get("content-type", "") else {}
    if response.is_success:
        return body
    error = body.get("error", f"HTTP {response.status_code}")
    logger.error("Google token request was refused: %s", error)
    if error == "invalid_grant":
        raise AuthorizationExpired(
            "Gmail authorisation has expired or was revoked. Connect the account again."
        )
    raise GoogleError(f"Google refused the sign-in request ({error})")


def authorization_url(state: str) -> str:
    settings = get_settings()
    return f"{AUTH_URL}?" + urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": settings.google_redirect_uri,
            "response_type": "code",
            "scope": f"openid email {SEND_SCOPE}",
            "state": state,
            # Both are needed to always receive a refresh token.
            "access_type": "offline",
            "prompt": "consent select_account",
        }
    )


def exchange_code(code: str) -> tuple[str, str]:
    """Return the Gmail address that gave permission, and its refresh token."""
    tokens = _request_token(
        grant_type="authorization_code",
        code=code,
        redirect_uri=get_settings().google_redirect_uri,
    )
    # Google lets people untick individual permissions.
    if SEND_SCOPE not in tokens.get("scope", "").split():
        raise GoogleError("Permission to send email was not granted. Connect again and allow it.")
    if not tokens.get("refresh_token"):
        raise GoogleError("Google did not return a long-term authorisation. Connect again.")

    # Ask Google for the address rather than trusting one typed by the customer.
    response = _request(
        "GET", USERINFO_URL, headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    if not response.is_success or not response.json().get("email_verified"):
        raise GoogleError("Google did not confirm the account's email address")
    return response.json()["email"].lower(), tokens["refresh_token"]


def revoke(refresh_token: str) -> None:
    _request("POST", REVOKE_URL, data={"token": refresh_token})


def send_email(refresh_token: str, message: EmailMessage) -> str:
    """Send from the account that owns the token. Returns Gmail's message ID."""
    access_token = _request_token(grant_type="refresh_token", refresh_token=refresh_token)[
        "access_token"
    ]
    try:
        response = httpx.post(
            SEND_URL,
            json={"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30,
        )
    except httpx.HTTPError as exc:
        logger.error("Gmail send failed: %s", type(exc).__name__)
        # Gmail may have accepted the message before the connection broke.
        raise GoogleError(
            "Gmail did not confirm the email. Check the Sent folder before trying again."
        ) from exc
    if response.status_code == 401:
        raise AuthorizationExpired("Gmail rejected the authorisation. Connect the account again.")
    if not response.is_success:
        is_json = "json" in response.headers.get("content-type", "")
        detail = response.json().get("error", {}).get("message", "") if is_json else ""
        logger.error("Gmail refused the email: HTTP %s", response.status_code)
        raise GoogleError(f"Gmail refused the email (HTTP {response.status_code}). {detail[:300]}")
    return response.json()["id"]
