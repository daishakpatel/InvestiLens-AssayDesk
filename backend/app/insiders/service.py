"""Insider activity for one company: its Form 4 transactions and their totals (§10.15).

All arithmetic is here, in Decimal (never in the model or the browser). "Buys" and "sells" are
open-market trades only (codes P and S): grants, tax withholding and gifts move shares without
an insider choosing to trade at a price, so they are listed but not totalled.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Company, IngestionRun, InsiderTransaction
from app.schemas.company import InsiderActivity, InsiderMonth, InsiderTally
from app.schemas.company import InsiderTransaction as InsiderTransactionOut
from app.utils.dates import months_ago

NOTE = (
    "Form 4 sales may be pre-scheduled: many are made under a Rule 10b5-1 trading plan set up "
    "months earlier, so a sale says little about an insider's view of the company."
)
_BUY, _SELL = "P", "S"


def _value(row: InsiderTransaction) -> Decimal | None:
    if row.shares is None or not row.price:  # grants and gifts carry no price
        return None
    return row.shares * row.price


def _tally(rows: list[InsiderTransaction]) -> InsiderTally:
    values = [(r, _value(r) or Decimal(0)) for r in rows]
    return InsiderTally(
        count=len(rows),
        insiders=len({r.insider_name for r in rows}),
        shares=sum((r.shares or Decimal(0) for r in rows), Decimal(0)),
        value=sum((v for _, v in values), Decimal(0)),
        planned_value=sum((v for r, v in values if r.is_10b5_1), Decimal(0)),
    )


def _months(rows: list[InsiderTransaction]) -> list[InsiderMonth]:
    sums: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for r in rows:
        if r.transaction_date is None or r.code not in (_BUY, _SELL):
            continue
        key = r.transaction_date.strftime("%Y-%m")
        value = _value(r) or Decimal(0)
        if r.code == _BUY:
            sums[key]["bought"] += value
        else:
            sums[key]["sold"] += value
            if r.is_10b5_1:
                sums[key]["planned"] += value
    return [
        InsiderMonth(
            month=key,
            bought_value=sums[key]["bought"],
            sold_value=sums[key]["sold"],
            planned_sold_value=sums[key]["planned"],
        )
        for key in sorted(sums)
    ]


def _amendments_skipped(session: Session, company_id: int) -> int:
    run = session.scalars(
        select(IngestionRun)
        .where(IngestionRun.source == "form4", IngestionRun.company_id == company_id)
        .order_by(IngestionRun.started_at.desc().nulls_last(), IngestionRun.id.desc())
        .limit(1)
    ).first()
    return int((run.counts or {}).get("amendments", 0)) if run else 0


def insider_activity(session: Session, company: Company) -> InsiderActivity:
    rows = list(
        session.scalars(
            select(InsiderTransaction)
            .where(InsiderTransaction.company_id == company.id)
            .order_by(
                InsiderTransaction.transaction_date.desc().nulls_last(),
                InsiderTransaction.accession_number,
                InsiderTransaction.line,
            )
        )
    )
    dated = [r.transaction_date for r in rows if r.transaction_date]
    end: date | None = max(dated) if dated else None
    start = months_ago(end, 12) if end else None
    recent = [r for r in rows if r.transaction_date and start and r.transaction_date > start]
    return InsiderActivity(
        ticker=company.ticker,
        window_start=start.isoformat() if start else None,
        window_end=end.isoformat() if end else None,
        purchases=_tally([r for r in recent if r.code == _BUY]),
        sales=_tally([r for r in recent if r.code == _SELL]),
        months=_months(rows),
        transactions=[
            InsiderTransactionOut(
                insider_name=r.insider_name or "Unknown",
                role=r.role,
                transaction_date=r.transaction_date.isoformat() if r.transaction_date else None,
                filing_date=r.filing_date.isoformat() if r.filing_date else None,
                code=r.code,
                security_title=r.security_title,
                shares=r.shares,
                price=r.price,
                value=_value(r),
                acquired_disposed=r.acquired_disposed,
                post_holdings=r.post_holdings,
                ownership=r.ownership,
                is_10b5_1=r.is_10b5_1,
                accession_number=r.accession_number,
                source_url=r.source_url,
            )
            for r in rows
        ],
        amendments_skipped=_amendments_skipped(session, company.id),
        note=NOTE,
    )
