import pytest

from app.models import utcnow
from app.report import (
    AiAnalysis,
    Fact,
    ReportError,
    Source,
    build_report,
    is_supported,
    render_html,
)
from tests.samples import completed_event
from tests.test_analyses import REQUEST, get, send_event, submit


def build(event):
    return build_report(
        request=REQUEST | {"company": REQUEST["company"] | {"description": None}},
        analysis=AiAnalysis(**event["analysis"]),
        sources=[Source(**source) for source in event["sources"]],
        limitations=event["limitations"],
        model=event["model"],
        generated_at=utcnow(),
    )


@pytest.mark.parametrize(
    ("change", "supported"),
    [
        ({}, True),
        ({"quote": "PRO  costs $15/user, per month"}, True),  # Only style differs.
        ({"quote": "Pro costs $12/user per month"}, False),  # Not on the page.
        ({"claim": "Pro costs $12 per user."}, False),  # Number differs from the quote.
        ({"quote": "Pro"}, False),  # Too short to prove anything.
        ({"source_id": "S2"}, False),  # Another company's page.
        ({"source_id": "S99"}, False),  # No such source.
    ],
)
def test_fact_checking(change, supported):
    event = completed_event("1")
    sources = {source["id"]: Source(**source) for source in event["sources"]}
    fact = Fact(**event["analysis"]["companies"][0]["facts"][0] | change)
    assert is_supported(fact, "customer", sources) is supported


def test_unsupported_content_is_removed_and_shown_as_unavailable():
    event = completed_event("1")
    event["analysis"]["companies"][0]["facts"][0]["quote"] = "Free for everyone forever"
    event["analysis"]["threats"] = [{"text": "Rivals charge $999.", "source_ids": ["S2"]}]
    report = build(event)
    assert report["companies"][0]["facts"]["pricing"] == []
    assert report["threats"] == []
    assert report["unsupported_statements_removed"] == 2
    assert "Unavailable" in render_html(report)


def test_recommendations_are_prioritised_and_unknown_sources_dropped():
    recommendations = build(completed_event("1"))["recommendations"]
    assert [item["action"] for item in recommendations] == ["First", "Later"]
    assert recommendations[0]["source_ids"] == []


def test_report_without_any_verified_fact_is_rejected():
    event = completed_event("1")
    for company in event["analysis"]["companies"]:
        company["facts"] = []
    with pytest.raises(ReportError):
        build(event)


def test_html_in_sources_is_escaped():
    event = completed_event("1")
    event["sources"][0]["title"] = "<script>alert(1)</script>"
    assert "<script>" not in render_html(build(event))


def test_only_the_owner_can_open_the_report(client, customer_a, customer_b):
    analysis_id = submit(client, customer_a)
    url = f"/analyses/{analysis_id}/report"
    assert client.get(url, headers=customer_a).status_code == 409  # Not ready yet.

    send_event(client, analysis_id, status="running", execution_id="1")
    send_event(client, analysis_id, **completed_event("1"))
    page = client.get(url, headers=customer_a)
    assert page.status_code == 200
    assert "https://example.com/competitor_1" in page.text
    assert client.get(url, headers=customer_b).status_code == 404


def test_unverifiable_answer_fails_the_analysis(client, customer_a):
    analysis_id = submit(client, customer_a)
    send_event(client, analysis_id, status="running", execution_id="1")
    event = completed_event("1")
    event["analysis"]["companies"].pop()
    assert send_event(client, analysis_id, **event).status_code == 204
    result = get(client, analysis_id, customer_a)
    assert result["status"] == "failed"
    assert "all three companies" in result["error"]
