"""Callbacks from n8n. Protected by the shared workflow secret, not an API key."""

import secrets
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deliveries import send_delivery
from app.models import Analysis, AnalysisStatus, utcnow
from app.report import ReportError, build_report
from app.schemas import CompletedEvent, ExecutionFailure, WorkflowEvent


def require_workflow_secret(x_workflow_secret: Annotated[str, Header()] = "") -> None:
    expected = get_settings().workflow_secret.get_secret_value()
    # compare_digest takes the same time whether or not the values match.
    if not secrets.compare_digest(x_workflow_secret.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid workflow secret")


router = APIRouter(
    prefix="/internal", tags=["n8n callbacks"], dependencies=[Depends(require_workflow_secret)]
)
Db = Annotated[Session, Depends(get_db)]


@router.post("/analyses/{analysis_id}/events", status_code=status.HTTP_204_NO_CONTENT)
def record_event(analysis_id: uuid.UUID, event: WorkflowEvent, db: Db) -> None:
    """Move an analysis forward: queued -> running -> completed."""
    # The row lock stops two simultaneous callbacks from overwriting each other.
    analysis = db.scalar(select(Analysis).where(Analysis.id == analysis_id).with_for_update())
    if analysis is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Analysis not found")

    if analysis.execution_id == event.execution_id and analysis.status == event.status:
        return  # n8n retried a callback that was already saved.

    if isinstance(event, CompletedEvent):
        allowed = (
            analysis.status == AnalysisStatus.RUNNING
            and analysis.execution_id == event.execution_id
        )
    else:
        allowed = analysis.status == AnalysisStatus.QUEUED
    if not allowed:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot move from {analysis.status} to {event.status} for this execution",
        )

    analysis.status = event.status
    analysis.execution_id = event.execution_id
    if isinstance(event, CompletedEvent):
        _finish(analysis, event)
    db.commit()


def _finish(analysis: Analysis, event: CompletedEvent) -> None:
    analysis.finished_at = utcnow()
    try:
        analysis.report = build_report(
            request=analysis.request,
            analysis=event.analysis,
            sources=event.sources,
            limitations=event.limitations,
            model=event.model,
            generated_at=analysis.finished_at,
        )
    except ReportError as exc:
        analysis.status = AnalysisStatus.FAILED
        analysis.error = str(exc)


@router.post("/executions/{execution_id}/failed", status_code=status.HTTP_204_NO_CONTENT)
def record_failure(execution_id: str, failure: ExecutionFailure, db: Db) -> None:
    """Called by n8n's Error Trigger, which knows the execution but not the analysis."""
    analysis = db.scalar(
        select(Analysis)
        .where(Analysis.execution_id == execution_id, Analysis.status == AnalysisStatus.RUNNING)
        .with_for_update()
    )
    if analysis is None:
        return  # Already finished or timed out, so there is nothing to update.
    analysis.status = AnalysisStatus.FAILED
    analysis.error = failure.error[:500]
    analysis.finished_at = utcnow()
    db.commit()


@router.post("/deliveries/{delivery_id}/send")
def send(delivery_id: uuid.UUID, db: Db) -> dict[str, str]:
    """n8n passes only the delivery ID. Sender, recipient and report come from the database."""
    delivery = send_delivery(db, delivery_id)
    if delivery is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery not found")
    return {"status": delivery.status}
