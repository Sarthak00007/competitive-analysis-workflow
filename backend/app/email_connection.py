"""Connect, view and remove the customer's own Gmail account."""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import google
from app.auth import CurrentCustomer
from app.config import get_settings
from app.crypto import decrypt, encrypt
from app.db import get_db
from app.models import EmailConnection, OAuthState, utcnow

router = APIRouter(tags=["email connection"])
Db = Annotated[Session, Depends(get_db)]
STATE_LIFETIME = timedelta(minutes=10)


class ConnectOut(BaseModel):
    authorization_url: str


class ConnectionOut(BaseModel):
    """Deliberately has no token field."""

    model_config = ConfigDict(from_attributes=True)

    email: str
    needs_reconnect: bool
    connected_at: datetime


def find_connection(db: Session, customer_id: uuid.UUID) -> EmailConnection | None:
    return db.scalar(select(EmailConnection).where(EmailConnection.customer_id == customer_id))


def _hash_state(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


@router.post("/email-connection/google")
def start_google_connection(customer: CurrentCustomer, db: Db) -> ConnectOut:
    """Return a Google sign-in link for the authenticated customer."""
    if not get_settings().google_client_id:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Google sign-in is not configured")
    # Google's redirect carries no API key, so this one-time value is what links
    # it back to the customer who started the connection.
    state = secrets.token_urlsafe(32)
    db.execute(delete(OAuthState).where(OAuthState.expires_at < utcnow()))
    db.add(
        OAuthState(
            state_hash=_hash_state(state),
            customer_id=customer.id,
            expires_at=utcnow() + STATE_LIFETIME,
        )
    )
    db.commit()
    return ConnectOut(authorization_url=google.authorization_url(state))


@router.get("/oauth/google/callback", response_class=PlainTextResponse)
def google_callback(db: Db, state: str = "", code: str = "", error: str = "") -> str:
    """Google sends the customer's browser here after sign-in."""
    # Deleting and reading in one statement means a state can be used only once.
    customer_id = db.scalar(
        delete(OAuthState)
        .where(OAuthState.state_hash == _hash_state(state), OAuthState.expires_at > utcnow())
        .returning(OAuthState.customer_id)
    )
    db.commit()
    if customer_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This sign-in link is invalid or expired")
    if error or not code:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Google sign-in was cancelled")

    try:
        email, refresh_token = google.exchange_code(code)
    except google.GoogleError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    connection = find_connection(db, customer_id) or EmailConnection(customer_id=customer_id)
    connection.email = email
    connection.refresh_token_encrypted = encrypt(refresh_token)
    connection.needs_reconnect = False
    connection.connected_at = utcnow()
    db.add(connection)
    try:
        db.commit()
    except IntegrityError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This Gmail account is already connected to another customer"
        ) from exc
    return f"Connected {email}. You can close this page."


@router.get("/email-connection")
def get_connection(customer: CurrentCustomer, db: Db) -> ConnectionOut:
    connection = find_connection(db, customer.id)
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No email account is connected")
    return ConnectionOut.model_validate(connection)


@router.delete("/email-connection", status_code=status.HTTP_204_NO_CONTENT)
def remove_connection(customer: CurrentCustomer, db: Db) -> None:
    connection = find_connection(db, customer.id)
    if connection is None:
        return
    try:
        google.revoke(decrypt(connection.refresh_token_encrypted))
    except google.GoogleError:
        pass  # Still delete our copy. The customer can also revoke access at Google.
    db.delete(connection)
    db.commit()
