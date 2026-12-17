"""FastAPI application entry point."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import analyses, deliveries, email_connection, internal, models
from app.auth import CurrentCustomer
from app.db import get_db, get_engine


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Creates missing tables. A production system would use migrations (Alembic).
    models.Base.metadata.create_all(get_engine())
    yield


app = FastAPI(title="Competitive Analysis API", lifespan=lifespan)
app.include_router(analyses.router)
app.include_router(deliveries.router)
app.include_router(email_connection.router)
app.include_router(internal.router)


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str


@app.get("/health")
def health(db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.get("/me", response_model=CustomerOut)
def me(customer: CurrentCustomer) -> models.Customer:
    return customer
