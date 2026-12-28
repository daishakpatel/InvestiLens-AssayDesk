"""Insider-trading questions route to stored Form 4s; their citation IDs round-trip (ADR-0081;
RAG-030, RAG-031, CIT-001)."""

from __future__ import annotations

from datetime import date

import pytest

from app.insiders.service import parse_source_id, source_id
from app.rag.pipeline import is_insider_question


@pytest.mark.parametrize(
    "question",
    [
        "Have insiders been selling NVDA stock?",
        "Are insiders buying?",
        "Did the CEO sell stock this year?",
        "How much stock did executives sell under 10b5-1 plans?",
        "Who sold shares recently?",
        "At what price did insiders sell?",  # the trades, not the stock price
        "Show me the latest Form 4s",
    ],
)
def test_insider_questions_are_recognised(question: str) -> None:
    assert is_insider_question(question)


@pytest.mark.parametrize(
    "question",
    [
        "Did directors approve a stock buyback?",
        "How did management describe demand?",
        "Who are the largest customers?",
        "What did the stock close at?",
        "How much stock-based compensation was there?",
    ],
)
def test_other_questions_are_not(question: str) -> None:
    assert not is_insider_question(question)


def test_source_id_round_trips_and_rejects_malformed_ids() -> None:
    sid = source_id("nvda", date(2026, 9, 2))
    assert sid == "insider:NVDA:2026-09-02"
    assert parse_source_id(sid) == ("NVDA", date(2026, 9, 2))
    for bad in ("insider:NVDA", "insider::2026-09-02", "insider:NVDA:2026-02-30", "price:NVDA:x"):
        assert parse_source_id(bad) is None
