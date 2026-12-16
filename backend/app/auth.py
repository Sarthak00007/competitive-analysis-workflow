"""Customer authentication.

The API key is the only thing that identifies a customer. No endpoint accepts a
customer ID from the caller.
"""

import hashlib
import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Customer

bearer = HTTPBearer(auto_error=False, description="Customer API key")


def generate_api_key() -> str:
    return f"ca_{secrets.token_urlsafe(32)}"


def hash_api_key(api_key: str) -> str:
    # Plain SHA-256 is enough here: the key is 256 random bits, so unlike a
    # human-chosen password it cannot be guessed from its hash.
    return hashlib.sha256(api_key.encode()).hexdigest()


def get_current_customer(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> Customer:
    customer = None
    if credentials:
        key_hash = hash_api_key(credentials.credentials)
        customer = db.scalar(select(Customer).where(Customer.api_key_hash == key_hash))
    if customer is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Missing or invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return customer


CurrentCustomer = Annotated[Customer, Depends(get_current_customer)]
