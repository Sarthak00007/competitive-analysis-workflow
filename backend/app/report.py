"""Turns the AI's answer into a checked report, and renders it as HTML.

The AI must support each fact with a quote copied from a source page. Facts that
fail the checks below are dropped, so an invented price cannot reach the report.
"""

import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel, Field, HttpUrl

CompanyKey = Literal["customer", "competitor_1", "competitor_2"]
COMPANY_KEYS: tuple[CompanyKey, ...] = ("customer", "competitor_1", "competitor_2")
MIN_QUOTE_LENGTH = 8


class Dimension(StrEnum):
    PRODUCTS_FEATURES = "products_features"
    TARGET_CUSTOMERS = "target_customers"
    PRICING = "pricing"
    POSITIONING = "positioning"
    DIFFERENTIATORS = "differentiators"
    MARKETING = "marketing"


DIMENSION_LABELS = {
    Dimension.PRODUCTS_FEATURES: "Products and key features",
    Dimension.TARGET_CUSTOMERS: "Target customers and industries",
    Dimension.PRICING: "Pricing and packaging",
    Dimension.POSITIONING: "Positioning and value proposition",
    Dimension.DIFFERENTIATORS: "Differentiators",
    Dimension.MARKETING: "Marketing and go-to-market",
}


class ReportError(ValueError):
    """The AI's answer cannot be turned into a trustworthy report."""


# --- What n8n sends ---


class Source(BaseModel):
    id: str
    company: CompanyKey
    url: HttpUrl | None  # None when the customer provided the text.
    title: str
    text: str
    retrieved_at: datetime


class Fact(BaseModel):
    dimension: Dimension
    claim: str
    source_id: str
    quote: str


class Insight(BaseModel):
    text: str
    source_ids: list[str]


class Recommendation(BaseModel):
    priority: Literal["high", "medium", "low"]
    action: str
    rationale: str
    source_ids: list[str]


class CompanyAnalysis(BaseModel):
    key: CompanyKey
    overview: Insight
    facts: list[Fact]
    strengths: list[Insight]
    weaknesses: list[Insight]


class AiAnalysis(BaseModel):
    executive_summary: list[Insight] = Field(min_length=1)
    companies: list[CompanyAnalysis]
    similarities: list[Insight]
    key_differentiators: list[Insight]
    market_gaps: list[Insight]
    opportunities: list[Insight]
    threats: list[Insight]
    recommendations: list[Recommendation] = Field(min_length=1)


# --- Checks ---


def _normalise(text: str) -> str:
    """Ignore case, spacing and punctuation style when comparing a quote with a page."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+(?:[.,]\d+)*|[$€£₹%]", text))


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)*", text)}


def _prices_and_percentages(text: str) -> set[str]:
    found = re.findall(r"[$€£₹]\s?\d[\d.,]*|\d[\d.,]*\s?%", text)
    return {re.sub(r"[\s,]", "", value).rstrip(".") for value in found}


def is_supported(fact: Fact, company: CompanyKey, sources: dict[str, Source]) -> bool:
    """A fact needs a real quote, from that company's own source, with the same numbers."""
    source = sources.get(fact.source_id)
    quote = _normalise(fact.quote)
    return (
        source is not None
        and source.company == company
        and len(quote) >= MIN_QUOTE_LENGTH
        and f" {quote} " in f" {_normalise(source.text)} "
        and _numbers(fact.claim) <= _numbers(fact.quote)
    )


# --- Building and rendering ---


def build_report(
    request: dict[str, Any],
    analysis: AiAnalysis,
    sources: list[Source],
    limitations: list[str],
    model: str,
    generated_at: datetime,
) -> dict[str, Any]:
    """Keep only supported content and arrange it for JSON and HTML output."""
    by_id = {source.id: source for source in sources}
    known_amounts = _prices_and_percentages(" ".join(source.text for source in sources))
    companies_by_key = {company.key: company for company in analysis.companies}
    if set(companies_by_key) != set(COMPANY_KEYS):
        raise ReportError("The AI answer does not cover all three companies")
    removed = 0

    def known_ids(source_ids: Iterable[str]) -> list[str]:
        return [source_id for source_id in dict.fromkeys(source_ids) if source_id in by_id]

    def amounts_are_known(*texts: str) -> bool:
        nonlocal removed
        if _prices_and_percentages(" ".join(texts)) <= known_amounts:
            return True
        removed += 1
        return False

    def insights(items: list[Insight]) -> list[dict[str, Any]]:
        return [
            {"text": item.text, "source_ids": known_ids(item.source_ids)}
            for item in items
            if amounts_are_known(item.text)
        ]

    details = [request["company"], *request["competitors"]]
    companies = []
    for key, detail in zip(COMPANY_KEYS, details, strict=True):
        company = companies_by_key[key]
        facts: dict[str, list[dict[str, Any]]] = {dimension: [] for dimension in Dimension}
        for fact in company.facts:
            if is_supported(fact, key, by_id):
                url = by_id[fact.source_id].url
                facts[fact.dimension].append(
                    {
                        "claim": fact.claim,
                        "quote": fact.quote,
                        "source_id": fact.source_id,
                        "source_url": str(url) if url else None,
                    }
                )
            else:
                removed += 1
        companies.append(
            {
                "key": key,
                "name": detail["name"],
                "website": detail["website"],
                "overview": next(iter(insights([company.overview])), None),
                "facts": facts,
                "strengths": insights(company.strengths),
                "weaknesses": insights(company.weaknesses),
            }
        )

    if not any(facts for company in companies for facts in company["facts"].values()):
        raise ReportError("None of the AI's facts could be verified against the sources")

    order = ["high", "medium", "low"]
    recommendations = [
        item.model_dump() | {"source_ids": known_ids(item.source_ids)}
        for item in sorted(analysis.recommendations, key=lambda item: order.index(item.priority))
        if amounts_are_known(item.action, item.rationale)
    ]

    return {
        "executive_summary": insights(analysis.executive_summary),
        "companies": companies,
        "similarities": insights(analysis.similarities),
        "key_differentiators": insights(analysis.key_differentiators),
        "market_gaps": insights(analysis.market_gaps),
        "opportunities": insights(analysis.opportunities),
        "threats": insights(analysis.threats),
        "recommendations": recommendations,
        "sources": [source.model_dump(mode="json", exclude={"text"}) for source in sources],
        "limitations": limitations,
        "unsupported_statements_removed": removed,
        "model": model,
        "generated_at": generated_at.isoformat(),
    }


_templates = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=True,  # Page text and AI output are untrusted.
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_html(report: dict[str, Any]) -> str:
    return _templates.get_template("report.html").render(
        report=report,
        dimensions=DIMENSION_LABELS,
        sources={source["id"]: source for source in report["sources"]},
    )
