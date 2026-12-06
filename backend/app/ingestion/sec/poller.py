"""New-filing poller (Phase 1a stub; wired to Celery Beat in Phase 5d, and to app start in
ADR-0076).

For each watched company, discover accession numbers that are not yet in `filings`. The actual
scheduling/queueing is added with the background-jobs infrastructure; this provides the pure
detection function so it can be tested and reused now.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from app.config import get_settings
from app.ingestion.sec.pipeline import _within_backfill
from app.providers.sec import SecSource, get_sec_source
from app.repositories.filings import filing_exists


def find_new_accessions(
    session: Session, cik: str, *, sec: SecSource | None = None, today: date | None = None
) -> list[str]:
    """Accession numbers at EDGAR that ingest would store but has not yet: in-scope forms within
    their backfill window. A Form 4 or an old 8-K is never stored, so it never counts as new."""
    sec = sec or get_sec_source()
    settings = get_settings()
    today = today or datetime.now(UTC).date()
    return [
        ref.accession_number
        for ref in sec.list_filings(cik)
        if _within_backfill(ref, settings, today)
        and not filing_exists(session, ref.accession_number)
    ]
