"""Form 4 ingestion and the insider activity API on the frozen NVIDIA Form 4s (§10.15,
ADR-0079; ING-002 backfill window, ING-005 per-filing isolation)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.insiders.ingest import ingest_insiders
from app.main import app
from app.models import IngestionDeadLetter, InsiderFiling, InsiderTransaction
from app.providers.sec.base import FilingRef
from app.providers.sec.mock import MockSecSource
from app.repositories import companies as company_repo

_TODAY = date(2026, 12, 10)


@pytest.fixture(scope="module")
def _migrated(test_db_url: str) -> None:
    from tests.integration.conftest import _MIGRATIONS_DIR

    cfg = Config()
    cfg.set_main_option("script_location", _MIGRATIONS_DIR)
    cfg.set_main_option("sqlalchemy.url", test_db_url)
    command.upgrade(cfg, "head")


@pytest.fixture
def session(_migrated: None, test_engine: Engine) -> Iterator[Session]:
    with Session(test_engine) as s:
        company_repo.upsert_company(s, ticker="NVDA", cik="0001045810", name="NVIDIA CORP")
        company_repo.upsert_company(s, ticker="AAPL", cik="0000320193", name="Apple Inc.")
        yield s
        s.rollback()


@pytest.fixture
def client(session: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session, "commit", session.flush)
    app.dependency_overrides[get_db] = lambda: session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _stored(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(InsiderTransaction)) or 0


def test_ingest_reads_each_form_4_once_and_skips_amendments(session: Session) -> None:
    first = ingest_insiders(session, "NVDA", sec=MockSecSource(), today=_TODAY)
    assert (first.filings, first.transactions, first.amendments) == (5, 14, 1)
    assert first.dead_letters == 0
    row = session.scalars(
        select(InsiderTransaction).where(
            InsiderTransaction.accession_number == "0001696841-26-000010",
            InsiderTransaction.line == 0,
        )
    ).one()
    assert (row.code, row.shares, row.is_10b5_1, row.filing_date) == (
        "S",
        Decimal("6692"),
        True,
        date(2026, 9, 2),
    )
    # People get the readable rendering, not the XML the ingest read.
    assert row.source_url is not None
    assert row.source_url.endswith("/xslF345X06/wk-form4_1788386836.xml")

    again = ingest_insiders(session, "NVDA", sec=MockSecSource(), today=_TODAY)
    assert (again.filings, again.known, again.transactions) == (0, 5, 0)
    assert _stored(session) == 14


def test_the_backfill_window_bounds_what_is_read(session: Session) -> None:
    # 24 months back from 2028-07-15 reaches 2026-07-15: only the August/September filings.
    counts = ingest_insiders(session, "NVDA", sec=MockSecSource(), today=date(2028, 7, 15))
    assert (counts.filings, counts.amendments) == (2, 1)


def test_one_unreadable_filing_is_dead_lettered_and_the_rest_are_kept(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = MockSecSource.fetch_document

    def flaky(self: MockSecSource, ref: FilingRef) -> bytes:
        if ref.accession_number == "0001199039-26-000012":
            return b"<html>not XML"
        return real(self, ref)

    monkeypatch.setattr(MockSecSource, "fetch_document", flaky)
    counts = ingest_insiders(session, "NVDA", sec=MockSecSource(), today=_TODAY)
    assert (counts.filings, counts.dead_letters, counts.transactions) == (4, 1, 7)
    letters = session.scalars(
        select(IngestionDeadLetter.payload_ref).where(IngestionDeadLetter.source == "form4")
    ).all()
    assert "0001199039-26-000012" in letters


def test_a_form_4_with_nothing_to_store_is_read_once(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filing with only derivative trades leaves no transaction row, but is still recorded as
    read, so the next run does not fetch it again."""
    real = MockSecSource.fetch_document
    fetched: list[str] = []

    def derivative_only(self: MockSecSource, ref: FilingRef) -> bytes:
        fetched.append(ref.accession_number)
        if ref.accession_number == "0001197647-26-000005":
            return b"<ownershipDocument><documentType>4</documentType></ownershipDocument>"
        return real(self, ref)

    monkeypatch.setattr(MockSecSource, "fetch_document", derivative_only)
    first = ingest_insiders(session, "NVDA", sec=MockSecSource(), today=_TODAY)
    assert (first.filings, first.transactions) == (5, 13)
    empty = session.scalars(
        select(InsiderFiling).where(InsiderFiling.accession_number == "0001197647-26-000005")
    ).one()
    assert empty.transactions == 0

    fetched.clear()
    again = ingest_insiders(session, "NVDA", sec=MockSecSource(), today=_TODAY)
    assert (again.filings, again.known) == (0, 5)
    assert fetched == []


def test_activity_totals_open_market_trades_and_says_sales_may_be_planned(
    session: Session, client: TestClient
) -> None:
    ingest_insiders(session, "NVDA", sec=MockSecSource(), today=_TODAY)
    body = client.get("/api/v1/companies/NVDA/insiders").json()
    assert "pre-scheduled" in body["note"] and "10b5-1" in body["note"]
    assert (body["window_start"], body["window_end"]) == ("2025-09-02", "2026-09-02")
    sales = body["sales"]
    assert (sales["count"], sales["insiders"]) == (10, 2)
    assert Decimal(sales["shares"]) == Decimal("1878501")
    assert Decimal(sales["value"]) == Decimal("417380185.6058")
    assert Decimal(sales["planned_value"]) == Decimal("6536514.9369")
    assert body["purchases"]["count"] == 0
    assert body["amendments_skipped"] == 1

    # Grants, withholding and gifts are listed but never totalled; a gift carries no value.
    codes = [t["code"] for t in body["transactions"]]
    assert sorted(codes) == sorted(["S"] * 10 + ["G", "F", "A", "A"])
    gift = next(t for t in body["transactions"] if t["code"] == "G")
    assert gift["value"] is None and gift["is_10b5_1"] is True
    dates = [t["transaction_date"] for t in body["transactions"]]
    assert dates == sorted(dates, reverse=True)

    months = {m["month"]: m for m in body["months"]}
    assert set(months) == {"2026-08", "2026-09"}  # only months with a buy or a sale
    assert Decimal(months["2026-08"]["planned_sold_value"]) > 0


def test_a_company_without_form_4s_gets_the_note_and_nothing_else(client: TestClient) -> None:
    body = client.get("/api/v1/companies/AAPL/insiders").json()
    assert body["transactions"] == [] and body["months"] == []
    assert body["window_end"] is None and body["sales"]["count"] == 0
    assert "pre-scheduled" in body["note"]
    assert client.get("/api/v1/companies/ZZZZ/insiders").status_code == 404
