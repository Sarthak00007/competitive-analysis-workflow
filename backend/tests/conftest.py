from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.auth import generate_api_key, hash_api_key
from app.db import Base, get_db
from app.main import app
from app.models import Customer


@pytest.fixture
def db() -> Iterator[Session]:
    """A fresh in-memory database for each test."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _headers_for(db: Session, name: str) -> dict[str, str]:
    api_key = generate_api_key()
    db.add(Customer(name=name, api_key_hash=hash_api_key(api_key)))
    db.commit()
    return {"Authorization": f"Bearer {api_key}"}


@pytest.fixture
def customer_a(db: Session) -> dict[str, str]:
    return _headers_for(db, "Customer A")


@pytest.fixture
def customer_b(db: Session) -> dict[str, str]:
    return _headers_for(db, "Customer B")
