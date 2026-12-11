"""Unit tests for SEC ingestion helpers (offline; fixtures only)."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from app.config import Settings
from app.ingestion.documents.eightk_items import item_codes_in_document
from app.ingestion.sec import poller
from app.ingestion.sec.pipeline import _within_backfill
from app.ingestion.sec.xbrl import parse_companyfacts
from app.providers.mocks._fixtures import fixture_gzip_bytes
from app.providers.sec.base import FilingRef
from app.providers.sec.mock import MockSecSource


def test_parse_8k_items_from_fixture() -> None:
    # FR-EX-003: the fallback item list read from the 8-K's own HTML.
    items = item_codes_in_document(fixture_gzip_bytes("aapl", "8k.htm.gz"))
    assert "2.02" in items and "9.01" in items  # AAPL earnings 8-K


def test_parse_companyfacts_produces_numeric_rows() -> None:
    facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "val": 100,
                                "end": "2025-12-31",
                                "start": "2025-01-01",
                                "accn": "a1",
                                "filed": "2026-01-15",
                                "form": "10-K",
                                "decimals": -6,
                            },
                            {
                                "val": "not-a-number",
                                "end": "2025-12-31",
                                "accn": "a1",
                                "filed": "2026-01-15",
                            },
                        ]
                    }
                }
            }
        }
    }
    rows, skipped = parse_companyfacts(company_id=1, companyfacts=facts)
    assert len(rows) == 1 and skipped == 1
    row = rows[0]
    assert row["concept_tag"] == "us-gaap:Revenues"
    assert row["period_type"] == "duration"
    assert str(row["value"]) == "100"
    assert row["accession_number"] == "a1"


def test_within_backfill_window() -> None:
    settings = Settings()
    today = date(2026, 9, 30)
    recent_10k = FilingRef(
        cik="1",
        form="10-K",
        accession_number="x",
        primary_document="d",
        filing_date="2026-02-25",
        report_date="2026-01-25",
        primary_doc_url="u",
    )
    old_10k = FilingRef(
        cik="1",
        form="10-K",
        accession_number="y",
        primary_document="d",
        filing_date="2015-02-25",
        report_date="2015-01-25",
        primary_doc_url="u",
    )
    assert _within_backfill(recent_10k, settings, today) is True
    assert _within_backfill(old_10k, settings, today) is False


def test_poller_counts_only_filings_ingest_would_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Form 4 or a filing older than its backfill window is never stored, so it must never
    count as new: the poll would re-run the whole refresh chain on every pass."""

    def ref(form: str, accession: str, filed: str) -> FilingRef:
        return FilingRef("1", form, accession, "d", filed, None, "u")

    sec = MagicMock()
    sec.list_filings.return_value = [
        ref("4", "form-4", "2026-12-01"),
        ref("10-K", "too-old", "2001-02-01"),
        ref("10-K", "stored", "2026-02-01"),
        ref("10-Q", "new-10q", "2026-11-01"),
    ]
    monkeypatch.setattr(poller, "filing_exists", lambda _session, accession: accession == "stored")
    found = poller.find_new_accessions(MagicMock(), "1", sec=sec, today=date(2026, 12, 6))
    assert found == ["new-10q"]


def test_mock_source_lists_filings_and_facts() -> None:
    # FR-EX-009: the NVDA fixtures cover every ingested form type (Form 4 and 4/A: ADR-0079).
    source = MockSecSource()
    filings = source.list_filings("0001045810")
    assert {f.form for f in filings} == {
        "4",
        "4/A",
        "10-K",
        "10-Q",
        "8-K",
        "8-K/A",
        "DEF 14A",
        "DEFA14A",
        "NT 10-K",
        "NT 10-Q",
    }
    facts = source.companyfacts("0001045810")
    assert "facts" in facts and "us-gaap" in facts["facts"]
