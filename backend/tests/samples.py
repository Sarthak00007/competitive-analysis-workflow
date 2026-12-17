"""A small, valid result like the one n8n sends."""

from typing import Any

PAGE_TEXT = "Simple plans for growing teams. Pro costs $15/user per month, billed annually."


def completed_event(execution_id: str) -> dict[str, Any]:
    point = {"text": "A useful point.", "source_ids": ["S1"]}
    keys = ["customer", "competitor_1", "competitor_2"]
    return {
        "status": "completed",
        "execution_id": execution_id,
        "model": "test-model",
        "limitations": ["Trello: could not use one page."],
        "sources": [
            {
                "id": f"S{number}",
                "company": key,
                "url": f"https://example.com/{key}",
                "title": f"Page about {key}",
                "text": PAGE_TEXT,
                "retrieved_at": "2026-12-16T10:00:00Z",
            }
            for number, key in enumerate(keys, start=1)
        ],
        "analysis": {
            "executive_summary": [point],
            "companies": [
                {
                    "key": key,
                    "overview": point,
                    "facts": [
                        {
                            "dimension": "pricing",
                            "claim": "Pro costs $15 per user per month.",
                            "source_id": f"S{number}",
                            "quote": "Pro costs $15/user per month",
                        }
                    ],
                    "strengths": [point],
                    "weaknesses": [],
                }
                for number, key in enumerate(keys, start=1)
            ],
            "similarities": [point],
            "key_differentiators": [point],
            "market_gaps": [point],
            "opportunities": [point],
            "threats": [point],
            "recommendations": [
                {"priority": "low", "action": "Later", "rationale": "x", "source_ids": ["S1"]},
                {"priority": "high", "action": "First", "rationale": "x", "source_ids": ["S99"]},
            ],
        },
    }
