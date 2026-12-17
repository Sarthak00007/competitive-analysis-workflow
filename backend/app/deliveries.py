"""Email a finished report from the customer's own Gmail account."""

import uuid
from email.message import EmailMessage
from typing import Annotated

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import google
from app.analyses import OwnAnalysis
from app.crypto import decrypt
from app.db import get_db
from app.email_connection import find_connection
from app.models import AnalysisStatus, Delivery, DeliveryStatus, utcnow
from app.n8n import WorkflowTriggerError, trigger_delivery
from app.report import render_html
from app.schemas import DeliveryCreate, DeliveryOut

router = APIRouter(prefix="/analyses/{analysis_id}/deliveries", tags=["deliveries"])
Db = Annotated[Session, Depends(get_db)]
IN_PROGRESS = (DeliveryStatus.QUEUED, DeliveryStatus.SENDING)


def same_mailbox(first: str, second: str) -> bool:
    """Compare addresses. Gmail ignores dots and anything after a plus sign."""

    def canonical(address: str) -> str:
        local, _, domain = address.lower().rpartition("@")
        if domain in ("gmail.com", "googlemail.com"):
            local, domain = local.split("+")[0].replace(".", ""), "gmail.com"
        return f"{local}@{domain}"

    return canonical(first) == canonical(second)


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DeliveryOut,
    responses={502: {"model": DeliveryOut, "description": "Saved as failed: n8n unavailable"}},
)
def request_delivery(
    analysis: OwnAnalysis, db: Db, response: Response, body: DeliveryCreate | None = None
) -> Delivery:
    """The sender is always the authenticated customer's connected account."""
    if analysis.status != AnalysisStatus.COMPLETED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"No report: analysis is {analysis.status}")
    connection = find_connection(db, analysis.customer_id)
    if connection is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect an email account first")
    recipient = (body and body.recipient_email) or analysis.recipient_email
    if same_mailbox(recipient, connection.email):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The recipient must be different from the connected sender account",
        )
    if any(delivery.status in IN_PROGRESS for delivery in analysis.deliveries):
        raise HTTPException(status.HTTP_409_CONFLICT, "A delivery is already in progress")

    delivery = Delivery(
        analysis_id=analysis.id, sender_email=connection.email, recipient_email=recipient
    )
    db.add(delivery)
    db.commit()
    try:
        trigger_delivery(delivery)
    except WorkflowTriggerError as exc:
        _fail(delivery, str(exc))
        db.commit()
        response.status_code = status.HTTP_502_BAD_GATEWAY
    return delivery


@router.get("", response_model=list[DeliveryOut])
def list_deliveries(analysis: OwnAnalysis) -> list[Delivery]:
    return analysis.deliveries


def send_delivery(db: Session, delivery_id: uuid.UUID) -> Delivery | None:
    """Called when n8n runs the delivery step."""
    delivery = db.scalar(select(Delivery).where(Delivery.id == delivery_id).with_for_update())
    if delivery is None or delivery.status != DeliveryStatus.QUEUED:
        return delivery  # A repeated call must not send the email twice.
    delivery.status = DeliveryStatus.SENDING
    db.commit()

    # The account is found through the analysis owner, never from workflow input.
    connection = find_connection(db, delivery.analysis.customer_id)
    if connection is None or connection.email != delivery.sender_email:
        _fail(delivery, "The connected email account changed. Request the delivery again.")
        db.commit()
        return delivery

    try:
        refresh_token = decrypt(connection.refresh_token_encrypted)
        delivery.gmail_message_id = google.send_email(refresh_token, _build_message(delivery))
    except google.AuthorizationExpired as exc:
        connection.needs_reconnect = True
        _fail(delivery, str(exc))
    except InvalidToken:
        connection.needs_reconnect = True
        _fail(delivery, "The saved authorisation cannot be read. Connect the account again.")
    except google.GoogleError as exc:
        _fail(delivery, str(exc))
    else:
        # "sent" is recorded only after Gmail has accepted the message.
        delivery.status = DeliveryStatus.SENT
        delivery.finished_at = utcnow()
    db.commit()
    return delivery


def _fail(delivery: Delivery, error: str) -> None:
    delivery.status = DeliveryStatus.FAILED
    delivery.error = error
    delivery.finished_at = utcnow()


def _build_message(delivery: Delivery) -> EmailMessage:
    report = delivery.analysis.report
    company, *competitors = (item["name"] for item in report["companies"])
    html = render_html(report)

    message = EmailMessage()
    message["From"] = delivery.sender_email
    message["To"] = delivery.recipient_email
    message["Subject"] = f"Competitive analysis: {company}"
    message.set_content(
        f"Competitive analysis of {company}, compared with {' and '.join(competitors)}.\n\n"
        + "\n".join(f"- {point['text']}" for point in report["executive_summary"])
        + "\n\nThe full report is in the HTML version of this email and in the attachment."
    )
    message.add_alternative(html, subtype="html")
    message.add_attachment(html, subtype="html", filename="competitive-analysis.html")
    return message
