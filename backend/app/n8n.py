"""Starts the n8n workflow."""

import logging
from datetime import timedelta
from typing import Any

import httpx
import jwt

from app.config import get_settings
from app.models import Analysis, Delivery, utcnow

logger = logging.getLogger(__name__)


class WorkflowTriggerError(Exception):
    """n8n could not be reached or refused the request."""


def _create_token() -> str:
    """Prove the call is from this backend without sending the secret itself.

    n8n keeps request headers in its run history, so it must only ever see a
    token that stops working after a minute.
    """
    secret = get_settings().workflow_secret.get_secret_value()
    return jwt.encode({"exp": utcnow() + timedelta(minutes=1)}, secret, algorithm="HS256")


def trigger_analysis(analysis: Analysis) -> None:
    """Start the research. n8n reports progress later through /internal.

    Only what the research needs is sent: no customer ID, recipient or secret.
    """
    _call_webhook("competitive-analysis", {"analysis_id": str(analysis.id), **analysis.request})


def trigger_delivery(delivery: Delivery) -> None:
    """Start a delivery. n8n never sees the sender, recipient or any token."""
    _call_webhook("report-delivery", {"delivery_id": str(delivery.id)})


def _call_webhook(path: str, payload: dict[str, Any]) -> None:
    settings = get_settings()
    try:
        response = httpx.post(
            f"{settings.n8n_webhook_base_url}/{path}",
            json=payload,
            headers={"Authorization": f"Bearer {_create_token()}"},
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        logger.error("n8n returned HTTP %s", exc.response.status_code)
        raise WorkflowTriggerError(
            f"The workflow service rejected the request (HTTP {exc.response.status_code})"
        ) from exc
    except httpx.HTTPError as exc:
        logger.error("Could not reach n8n: %s", type(exc).__name__)
        raise WorkflowTriggerError("The workflow service is unavailable") from exc
