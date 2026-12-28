"""Form 4 ingestion, the insider activity API and chat answers on the frozen NVIDIA Form 4s
(§10.15, ADR-0079, ADR-0081; ING-002 backfill window, ING-005 per-filing isolation, RAG-031)."""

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

from app.chat.service import answer_question
from app.citation.resolver import resolve_source
from app.db import get_db
from app.insiders.ingest import ingest_insiders
from app.main import app
from app.models import IngestionDeadLetter, InsiderFiling, InsiderTransaction, User
from app.providers.sec.base import FilingRef
from app.providers.sec.mock import MockSecSource
from app.rag import retrieval as retrieval_mod
from app.rag.pipeline import run_retrieval
from app.repositories import companies as company_repo
from tests.fakes import FakeLLM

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


# --- chat: insider questions answered from stored Form 4s (ADR-0081; RAG-030, RAG-031) ---------


def test_an_insider_question_is_answered_from_stored_form_4s(
    session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_a: object, **_k: object) -> list:  # type: ignore[type-arg]
        raise AssertionError("an insider question must not search documents")

    monkeypatch.setattr(retrieval_mod, "vector_search_many", _boom)
    monkeypatch.setattr(retrieval_mod, "keyword_search", _boom)
    ingest_insiders(session, "NVDA", sec=MockSecSource(), today=_TODAY)

    result = run_retrieval(session, question="Have insiders been selling the stock?", ticker="NVDA")
    assert result.sufficient and result.structured_source_ids == ["insider:NVDA:2026-09-02"]
    assert [t["tool"] for t in result.tool_trace] == ["get_insider_transactions"]

    # The cited source is rebuilt from the ID alone, with the Governance tab's totals.
    detail = resolve_source(session, "insider:NVDA:2026-09-02")
    assert detail is not None and detail.deep_link and "type=4" in detail.deep_link
    text = detail.text or ""
    assert "from 2025-09-02 to 2026-09-02" in text
    assert "10 open-market sales by 2 insiders" in text and "$417.38 million" in text
    assert "$6.54 million of it under Rule 10b5-1 plans" in text
    assert "no open-market purchases" in text and "pre-scheduled" in text
    assert "4 other transactions" in text  # the grants, withholding and gift: listed, not totalled
    assert client.get("/api/v1/sources/insider:NVDA:2026-09-02").status_code == 200
    for unknown in ("insider:NVDA:2001-01-01", "insider:ZZZZ:2026-09-02"):
        assert resolve_source(session, unknown) is None

    # End to end: answered without the model, every sentence cited and verified.
    user = User(email="insider@example.com", password_hash="x")  # noqa: S106  # test fixture
    session.add(user)
    session.flush()

    class _NoModel(FakeLLM):
        async def complete(self, *args: object, **kwargs: object) -> str:
            raise AssertionError("stored Form 4 totals must not go to the model")

    turn = answer_question(
        session, company="NVDA", question="Did the CEO sell stock?", user_id=user.id, llm=_NoModel()
    )
    assert not turn.abstained and not turn.refused
    assert "$417.38 million" in turn.answer
    assert {c.source_id for c in turn.citations} == {"insider:NVDA:2026-09-02"}


def test_an_insider_question_without_form_4s_abstains(session: Session) -> None:
    result = run_retrieval(session, question="Are insiders buying?", ticker="AAPL")
    assert not result.sufficient and result.abstain_reason == "no_insider_data"
    assert result.structured_source_ids == []
