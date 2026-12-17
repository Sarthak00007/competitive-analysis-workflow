"""Customer endpoints: submit an analysis and check its status."""

import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth import CurrentCustomer
from app.config import get_settings
from app.db import get_db
from app.models import (
    Analysis,
    AnalysisStatus,
    Customer,
    Delivery,
    DeliveryStatus,
    utcnow,
)
from app.n8n import WorkflowTriggerError, trigger_analysis
from app.report import render_html
from app.schemas import AnalysisCreate, AnalysisOut

router = APIRouter(prefix="/analyses", tags=["analyses"])
Db = Annotated[Session, Depends(get_db)]


def fail_timed_out_work(db: Session, customer: Customer) -> None:
    """Fail runs that never reported back, for example because n8n crashed."""
    settings = get_settings()
    minutes = settings.analysis_timeout_minutes
    db.execute(
        update(Analysis)
        .where(
            Analysis.customer_id == customer.id,
            Analysis.status.in_([AnalysisStatus.QUEUED, AnalysisStatus.RUNNING]),
            Analysis.created_at < utcnow() - timedelta(minutes=minutes),
        )
        .values(
            status=AnalysisStatus.FAILED,
            error=f"No result from the workflow within {minutes} minutes",
            finished_at=utcnow(),
        )
    )
    own_analyses = select(Analysis.id).where(Analysis.customer_id == customer.id)
    db.execute(
        update(Delivery)
        .where(
            Delivery.analysis_id.in_(own_analyses),
            Delivery.status.in_([DeliveryStatus.QUEUED, DeliveryStatus.SENDING]),
            Delivery.created_at < utcnow() - timedelta(minutes=settings.delivery_timeout_minutes),
        )
        .values(
            status=DeliveryStatus.FAILED,
            error="Sending was not confirmed. Check the Sent folder before trying again.",
            finished_at=utcnow(),
        )
    )
    db.commit()


def get_own_analysis(analysis_id: uuid.UUID, customer: CurrentCustomer, db: Db) -> Analysis:
    """Load an analysis only if it belongs to the authenticated customer.

    Someone else's analysis gives the same 404 as a missing one, so a caller
    cannot discover which IDs exist.
    """
    fail_timed_out_work(db, customer)
    analysis = db.scalar(
        select(Analysis).where(Analysis.id == analysis_id, Analysis.customer_id == customer.id)
    )
    if analysis is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Analysis not found")
    return analysis


OwnAnalysis = Annotated[Analysis, Depends(get_own_analysis)]


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AnalysisOut,
    responses={502: {"model": AnalysisOut, "description": "Saved as failed: n8n unavailable"}},
)
def submit_analysis(
    body: AnalysisCreate, customer: CurrentCustomer, db: Db, response: Response
) -> Analysis:
    analysis = Analysis(
        customer_id=customer.id,
        request=body.model_dump(mode="json", exclude={"recipient_email"}),
        recipient_email=body.recipient_email,
    )
    db.add(analysis)
    # Commit first: n8n may call back before this request finishes.
    db.commit()

    try:
        trigger_analysis(analysis)
    except WorkflowTriggerError as exc:
        analysis.status = AnalysisStatus.FAILED
        analysis.error = str(exc)
        analysis.finished_at = utcnow()
        db.commit()
        response.status_code = status.HTTP_502_BAD_GATEWAY
    return analysis


@router.get("", response_model=list[AnalysisOut])
def list_analyses(customer: CurrentCustomer, db: Db) -> list[Analysis]:
    fail_timed_out_work(db, customer)
    query = select(Analysis).where(Analysis.customer_id == customer.id)
    return list(db.scalars(query.order_by(Analysis.created_at.desc())))


@router.get("/{analysis_id}", response_model=AnalysisOut)
def get_analysis(analysis: OwnAnalysis) -> Analysis:
    return analysis


@router.get("/{analysis_id}/report", response_class=HTMLResponse)
def get_report(analysis: OwnAnalysis) -> HTMLResponse:
    """The readable report. The same data is in GET /analyses/{id} as JSON."""
    if analysis.report is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"No report: analysis is {analysis.status}")
    return HTMLResponse(render_html(analysis.report))
