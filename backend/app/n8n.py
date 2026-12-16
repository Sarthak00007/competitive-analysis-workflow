"""Starts the n8n workflow."""

import logging
from datetime import timedelta

import httpx
import jwt

from app.config import get_settings
from app.models import Analysis, utcnow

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


def trigger_workflow(analysis: Analysis) -> None:
    """Start the workflow. It reports progress later through /internal.

    Only what the research needs is sent: no customer ID, recipient or secret.
    """
    settings = get_settings()
    try:
        response = httpx.post(
            settings.n8n_webhook_url,
            json={"analysis_id": str(analysis.id), **analysis.request},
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
