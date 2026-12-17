"""Request and response shapes for the API."""

import ipaddress
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    StringConstraints,
    model_validator,
)

from app.report import AiAnalysis, Source


def _require_public_website(url: HttpUrl) -> HttpUrl:
    """Reject addresses that could point the workflow at internal services.

    n8n also blocks private addresses after DNS lookup; this check gives the
    customer a clear error before anything runs.
    """
    host = (url.host or "").strip("[]").rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip or "." not in host or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("must be a public website address")
    if url.username or url.password or url.port not in (80, 443):
        raise ValueError("must not contain a login or a custom port")
    return url


Website = Annotated[HttpUrl, AfterValidator(_require_public_website)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\r\n]+$"),
]


class Priority(StrEnum):
    PRICING = "pricing"
    FEATURES = "features"
    POSITIONING = "positioning"
    TARGET_CUSTOMERS = "target_customers"
    MARKETING = "marketing"


class Company(BaseModel):
    name: Name
    website: Website | None = None
    description: str | None = Field(None, min_length=1, max_length=2000)

    @model_validator(mode="after")
    def _require_website_or_description(self) -> Self:
        if not self.website and not self.description:
            raise ValueError("provide a website or a description")
        return self


class Competitor(BaseModel):
    name: Name
    website: Website


class AnalysisCreate(BaseModel):
    company: Company
    competitors: Annotated[list[Competitor], Field(min_length=2, max_length=2)]
    priorities: list[Priority] = Field(default_factory=list, max_length=len(Priority))
    recipient_email: EmailStr

    @model_validator(mode="after")
    def _require_three_different_companies(self) -> Self:
        names = {c.name.casefold() for c in [self.company, *self.competitors]}
        if len(names) != 3:
            raise ValueError("the company and both competitors must be different")
        return self


class DeliveryCreate(BaseModel):
    # Defaults to the recipient given with the analysis.
    recipient_email: EmailStr | None = None


class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    error: str | None
    sender_email: str
    recipient_email: str
    gmail_message_id: str | None
    created_at: datetime
    finished_at: datetime | None


class AnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    error: str | None
    request: dict[str, Any]
    recipient_email: str
    report: dict[str, Any] | None
    # Separate from the analysis status: a failed email leaves the report intact.
    deliveries: list[DeliveryOut]
    created_at: datetime
    finished_at: datetime | None


class RunningEvent(BaseModel):
    status: Literal["running"]
    execution_id: str = Field(min_length=1, max_length=64)


class CompletedEvent(BaseModel):
    status: Literal["completed"]
    execution_id: str = Field(min_length=1, max_length=64)
    model: str
    analysis: AiAnalysis
    sources: list[Source]
    limitations: list[str]


WorkflowEvent = Annotated[RunningEvent | CompletedEvent, Field(discriminator="status")]


class ExecutionFailure(BaseModel):
    error: str
