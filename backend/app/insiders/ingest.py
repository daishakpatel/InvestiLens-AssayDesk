"""Fetch a company's Form 4s from EDGAR and store their transactions (§10.15, ADR-0079).

Form 4s are not filings in the `filings` table: there are dozens a year per company, they carry
no prose to parse or embed, and the Filings tab would drown in them. Each is read once, from its
XML, within the backfill window; one that fails is dead-lettered and tried again next run.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cache.cache import invalidate_company
from app.config import get_settings
from app.ingestion.sec.form4 import parse_form4, raw_xml_document
from app.models import InsiderFiling, InsiderTransaction
from app.providers.sec import get_sec_source
from app.providers.sec.base import FilingRef, SecSource
from app.repositories import companies as company_repo
from app.repositories.ingestion import dead_letter, finish_run, start_run
from app.utils.dates import months_ago
from app.utils.logging import get_logger, log_event

logger = get_logger(__name__)


@dataclass
class InsiderCounts:
    filings: int = 0  # Form 4s read this run
    transactions: int = 0
    known: int = 0  # already stored
    amendments: int = 0  # 4/A, not read (see ingest_insiders)
    dead_letters: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


def _raw_ref(ref: FilingRef) -> FilingRef:
    """The filing's XML, not the XSL rendering EDGAR lists as its primary document."""
    document = raw_xml_document(ref.primary_document)
    url = ref.primary_doc_url.removesuffix(ref.primary_document) + document
    return replace(ref, primary_document=document, primary_doc_url=url)


def _store(session: Session, company_id: int, ref: FilingRef, xml: bytes) -> int:
    form = parse_form4(xml)
    for t in form.transactions:
        session.add(
            InsiderTransaction(
                company_id=company_id,
                accession_number=ref.accession_number,
                line=t.line,
                filing_date=date.fromisoformat(ref.filing_date),
                source_url=ref.primary_doc_url,  # the readable rendering, for people
                insider_name=t.insider_name,
                role=t.role or None,
                security_title=t.security_title,
                transaction_date=t.transaction_date,
                code=t.code,
                shares=t.shares,
                price=t.price,
                acquired_disposed=t.acquired_disposed,
                post_holdings=t.post_holdings,
                ownership=t.ownership,
                is_10b5_1=t.is_10b5_1,
            )
        )
    # Recorded even when empty, so a filing with no row to store is not fetched again.
    session.add(
        InsiderFiling(
            company_id=company_id,
            accession_number=ref.accession_number,
            filing_date=date.fromisoformat(ref.filing_date),
            transactions=len(form.transactions),
        )
    )
    session.flush()
    return len(form.transactions)


def ingest_insiders(
    session: Session, ticker: str, *, sec: SecSource | None = None, today: date | None = None
) -> InsiderCounts:
    """Store the transactions of every Form 4 filed within the window and not yet read."""
    settings = get_settings()
    sec = sec or get_sec_source()
    today = today or datetime.now(UTC).date()
    company = company_repo.get_by_ticker(session, ticker)
    if company is None:
        raise ValueError(f"unknown ticker: {ticker}")
    counts = InsiderCounts()
    run = start_run(session, source="form4", company_id=company.id)
    since = months_ago(today, settings.backfill_form4_months)
    try:
        listed = [
            r
            for r in sec.list_filings(company.cik, since=since)
            if r.form in ("4", "4/A") and r.filing_date >= since.isoformat()
        ]
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        dead_letter(session, source="form4", payload_ref=company.cik, error=error)
        finish_run(session, run, status="failed", counts=counts.as_dict(), error=error)
        log_event(logger, logging.ERROR, "form4.list.failed", ticker=ticker, error=error)
        return counts

    # shortcut: a 4/A restates a Form 4 without naming which rows it replaces, so amendments are
    # counted and skipped rather than risk counting a trade twice; read them if one matters.
    counts.amendments = sum(1 for r in listed if r.form == "4/A")
    known = set(
        session.scalars(
            select(InsiderFiling.accession_number).where(InsiderFiling.company_id == company.id)
        )
    )
    for ref in (r for r in listed if r.form == "4"):
        if ref.accession_number in known:
            counts.known += 1
            continue
        try:
            with session.begin_nested():  # one bad filing never loses the others (ING-005)
                xml = sec.fetch_document(_raw_ref(ref))
                counts.transactions += _store(session, company.id, ref, xml)
                counts.filings += 1
        except Exception as exc:
            counts.dead_letters += 1
            error = f"{type(exc).__name__}: {exc}"
            dead_letter(session, source="form4", payload_ref=ref.accession_number, error=error)
            log_event(
                logger,
                logging.ERROR,
                "form4.filing.failed",
                accession=ref.accession_number,
                error=error,
            )

    status = "success" if counts.dead_letters == 0 else "partial"
    finish_run(session, run, status=status, counts=counts.as_dict())
    if counts.filings:
        invalidate_company(company.ticker)
    log_event(
        logger, logging.INFO, "form4.company.ingested", ticker=company.ticker, **counts.as_dict()
    )
    return counts
