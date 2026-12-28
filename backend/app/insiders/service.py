"""Insider activity for one company: its Form 4 transactions and their totals (§10.15).

All arithmetic is here, in Decimal (never in the model or the browser). "Buys" and "sells" are
open-market trades only (codes P and S): grants, tax withholding and gifts move shares without
an insider choosing to trade at a price, so they are listed but not totalled.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.finance.display import format_metric_value, format_price
from app.models import Company, IngestionRun, InsiderTransaction
from app.schemas.company import InsiderActivity, InsiderMonth, InsiderTally
from app.schemas.company import InsiderTransaction as InsiderTransactionOut
from app.utils.dates import months_ago

NOTE = (
    "Form 4 sales may be pre-scheduled: many are made under a Rule 10b5-1 trading plan set up "
    "months earlier, so a sale says little about an insider's view of the company."
)
_BUY, _SELL = "P", "S"
SOURCE_PREFIX = "insider:"
_LARGEST = 3  # trades named in a chat answer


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


def _rows(session: Session, company_id: int) -> list[InsiderTransaction]:
    return list(
        session.scalars(
            select(InsiderTransaction)
            .where(InsiderTransaction.company_id == company_id)
            .order_by(
                InsiderTransaction.transaction_date.desc().nulls_last(),
                InsiderTransaction.accession_number,
                InsiderTransaction.line,
            )
        )
    )


def _window(rows: list[InsiderTransaction], end: date) -> list[InsiderTransaction]:
    """The 12 months to `end`: the Governance tab's totals and a chat answer share this rule."""
    start = months_ago(end, 12)
    return [r for r in rows if r.transaction_date and start < r.transaction_date <= end]


def insider_activity(session: Session, company: Company) -> InsiderActivity:
    rows = _rows(session, company.id)
    dated = [r.transaction_date for r in rows if r.transaction_date]
    end: date | None = max(dated) if dated else None
    start = months_ago(end, 12) if end else None
    recent = _window(rows, end) if end else []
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


# --- chat answers (RAG-031 get_insider_transactions, ADR-0081) ------------------------------


def source_id(ticker: str, end: date) -> str:
    """The citation ID of the 12 months of Form 4 trades ending on `end` (backend-issued)."""
    return f"{SOURCE_PREFIX}{ticker.upper()}:{end.isoformat()}"


def parse_source_id(value: str) -> tuple[str, date] | None:
    """(ticker, window end) of an `insider:` ID, or None when it is not a well-formed one."""
    if not value.startswith(SOURCE_PREFIX):
        return None
    ticker, _, day = value.removeprefix(SOURCE_PREFIX).partition(":")
    try:
        return (ticker, date.fromisoformat(day)) if ticker else None
    except ValueError:
        return None


def latest_trade_date(session: Session, company_id: int) -> date | None:
    return session.scalar(
        select(func.max(InsiderTransaction.transaction_date)).where(
            InsiderTransaction.company_id == company_id
        )
    )


def _tally_text(kind: str, tally: InsiderTally) -> str:
    if not tally.count:
        return f"There were no open-market {kind}s."
    who = "1 insider" if tally.insiders == 1 else f"{tally.insiders} insiders"
    shares = format_metric_value(tally.shares, "shares")
    value = format_metric_value(tally.value, "USD")
    text = (
        f"There {'was' if tally.count == 1 else 'were'} {tally.count} open-market {kind}"
        f"{'' if tally.count == 1 else 's'} by {who}: {shares} for {value}"
    )
    if tally.planned_value:
        text += f", {format_metric_value(tally.planned_value, 'USD')} of it under Rule 10b5-1 plans"
    return text + "."


def _trade_text(r: InsiderTransaction) -> str:
    name = r.insider_name or "An unnamed insider"
    role = f" ({r.role})" if r.role else ""
    verb = "bought" if r.code == _BUY else "sold"
    shares = format_metric_value(r.shares, "shares")
    price = f" at {format_price(r.price)}" if r.price else ""
    plan = ", under a Rule 10b5-1 plan" if r.is_10b5_1 else ""
    return f"{name}{role} {verb} {shares}{price} on {r.transaction_date}{plan}."


def summary_text(session: Session, company: Company, end: date) -> str | None:
    """Plain sentences on the open-market trades in the 12 months to `end`, every figure computed
    here in Decimal; None when no trade in the window is stored."""
    recent = _window(_rows(session, company.id), end)
    if not recent:
        return None
    start = months_ago(end, 12)
    trades = [r for r in recent if r.code in (_BUY, _SELL)]
    other = len(recent) - len(trades)
    parts = [
        f"Form 4 filings for {company.ticker} cover the 12 months from {start} to {end}.",
        _tally_text("sale", _tally([r for r in trades if r.code == _SELL])),
        _tally_text("purchase", _tally([r for r in trades if r.code == _BUY])),
    ]
    largest = sorted(trades, key=lambda r: _value(r) or Decimal(0), reverse=True)[:_LARGEST]
    parts += [_trade_text(r) for r in largest]
    if other:  # grants, tax withholding and gifts: listed on the Governance tab, never totalled
        parts.append(
            f"{other} other transaction{'' if other == 1 else 's'} (grants, tax withholding, "
            "gifts) moved shares without an open-market trade and are not counted."
        )
    return " ".join([*parts, NOTE])
