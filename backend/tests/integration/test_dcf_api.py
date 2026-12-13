"""The DCF endpoint on the NVDA and JPM fixtures (§37.6, ADR-0080; CIT-003 every input cited)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.citation.resolver import resolve_source
from app.db import get_db
from app.finance.builder import build_company_metrics
from app.finance.ratio_builder import build_company_ratios
from app.ingestion.prices import ingest_prices
from app.ingestion.sec import ingest_company
from app.main import app
from app.models import Company
from app.providers.prices.mock import MockPriceSource
from app.providers.sec.mock import MockSecSource
from app.repositories import companies as company_repo
from app.utils.storage import FilesystemObjectStorage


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


def _company(session: Session, ticker: str, tmp_path: Path) -> None:
    ingest_company(session, ticker, sec=MockSecSource(), storage=FilesystemObjectStorage(tmp_path))
    company = session.scalars(select(Company).where(Company.ticker == ticker)).one()
    build_company_metrics(session, company)
    build_company_ratios(session, company)
    ingest_prices(session, company, source=MockPriceSource())


def test_default_model_is_cited_and_internally_consistent(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    _company(session, "NVDA", tmp_path)
    body = client.get("/api/v1/companies/NVDA/dcf").json()
    assert body["applicable"] is True
    names = {i["name"] for i in body["inputs"]}
    assert {"revenue", "free_cash_flow", "shares_outstanding", "price"} <= names
    for i in body["inputs"]:  # every input resolves to its filing, metric or price bar
        assert resolve_source(session, i["source_id"]) is not None, i

    d, a = body["defaults"], body["assumptions"]
    assert a == d
    assert (Decimal(d["discount_rate"]), Decimal(d["terminal_growth"])) == (
        Decimal("0.09"),
        Decimal("0.025"),
    )
    assert Decimal(0) <= Decimal(d["growth"]) <= Decimal("0.20")
    assert "TTM free cash flow" in body["default_notes"]["fcf_margin"]

    assert [y["year"] for y in body["projection"]] == [1, 2, 3, 4, 5]
    equity, shares = (
        Decimal(body["equity_value"]),
        next(Decimal(i["value"]) for i in body["inputs"] if i["name"] == "shares_outstanding"),
    )
    assert abs(equity / shares - Decimal(body["value_per_share"])) < Decimal("0.01")
    price, per_share = Decimal(body["price"]), Decimal(body["value_per_share"])
    assert abs(per_share / price - 1 - Decimal(body["upside"])) < Decimal("0.0001")
    for g in body["sensitivity"]:  # 5 x 5, centred on the chosen case
        assert len(g["values"]) == 5 and all(len(r) == 5 for r in g["values"])
        assert Decimal(g["values"][2][2]) == per_share

    # Feeding the implied growth back in values the stock at its price.
    implied = body["implied_growth"]
    assert implied is not None
    at_price = client.get("/api/v1/companies/NVDA/dcf", params={"growth": implied}).json()
    assert abs(Decimal(at_price["value_per_share"]) / price - 1) < Decimal("0.01")
    assert at_price["defaults"] == d  # the defaults do not move with the user's choice

    # Impossible or out-of-range assumptions are refused (one setup: ingesting NVDA is slow).
    url = "/api/v1/companies/NVDA/dcf"
    too_low = client.get(url, params={"discount_rate": "0.03", "terminal_growth": "0.05"})
    assert too_low.status_code == 422
    assert client.get(url, params={"growth": "5"}).status_code == 422
    assert client.get("/api/v1/companies/ZZZZ/dcf").status_code == 404


def test_a_bank_gets_a_reason_not_a_number(session: Session, client: TestClient) -> None:
    # The bank check comes before any figure is read, so the company row is enough.
    company_repo.upsert_company(session, ticker="JPM", cik="0000019617", name="JPMORGAN CHASE")
    body = client.get("/api/v1/companies/JPM/dcf").json()
    assert body["applicable"] is False and "banks" in body["reason"]
    assert body["value_per_share"] is None and body["note"]
