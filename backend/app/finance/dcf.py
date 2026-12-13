"""A deterministic discounted-cash-flow model and its reverse (spec §37.6, ADR-0080).

Five explicit years: revenue grows at one rate from TTM revenue, and free cash flow is a fixed
share of it. After year five a Gordon terminal value grows at the terminal rate. The enterprise
value is the sum of the discounted cash flows; adding net cash (cash and short-term investments
minus debt) gives the equity value, divided by the shares outstanding at the price date. The
reverse DCF solves for the growth rate at which that value equals the price, holding the rest.

Every number is computed here in Decimal; the inputs are the same TTM figures, as filed by the
price date, that the valuation multiples use (ADR-0046), each with its source ID. The assumptions
are the user's: the defaults are documented starting points, never a forecast.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.finance.concept_map import ConceptMap, load_concept_map
from app.finance.facts import fact_view_from_orm, with_composites
from app.finance.point_in_time import derived_values, figures_as_of
from app.finance.valuation_builder import count_as_of, load_splits, share_counts, shares_on
from app.models import Company, CorporateAction, FinancialFact, FinancialMetric
from app.repositories import facts as facts_repo
from app.repositories import prices as price_repo

YEARS = 5
DEFAULT_DISCOUNT_RATE = Decimal("0.09")
DEFAULT_TERMINAL_GROWTH = Decimal("0.025")
DEFAULT_GROWTH_FALLBACK = Decimal("0.05")  # when no 3-year revenue CAGR is stored
DEFAULT_GROWTH_RANGE = (Decimal(0), Decimal("0.20"))  # the CAGR is clamped to this for a default
_SOLVE_RANGE = (Decimal("-0.5"), Decimal("1.0"))  # implied growth searched within -50%..+100%
_CENT = Decimal("0.01")
_BP = Decimal("0.0001")


@dataclass(frozen=True)
class Assumptions:
    growth: Decimal  # annual revenue growth, years 1-5
    fcf_margin: Decimal  # free cash flow / revenue
    discount_rate: Decimal
    terminal_growth: Decimal


@dataclass(frozen=True)
class Year:
    year: int
    revenue: Decimal
    free_cash_flow: Decimal
    present_value: Decimal


@dataclass(frozen=True)
class Valuation:
    years: list[Year]
    terminal_value: Decimal
    terminal_present_value: Decimal
    enterprise_value: Decimal
    equity_value: Decimal
    value_per_share: Decimal


def value(revenue: Decimal, net_cash: Decimal, shares: Decimal, a: Assumptions) -> Valuation:
    """The model itself. The caller ensures discount rate > terminal growth and shares > 0."""
    years, pv_sum = [], Decimal(0)
    for t in range(1, YEARS + 1):
        rev = revenue * (1 + a.growth) ** t
        fcf = rev * a.fcf_margin
        pv = fcf / (1 + a.discount_rate) ** t
        pv_sum += pv
        years.append(Year(t, rev, fcf, pv))
    terminal = (
        years[-1].free_cash_flow * (1 + a.terminal_growth) / (a.discount_rate - a.terminal_growth)
    )
    terminal_pv = terminal / (1 + a.discount_rate) ** YEARS
    ev = pv_sum + terminal_pv
    equity = ev + net_cash
    return Valuation(years, terminal, terminal_pv, ev, equity, equity / shares)


def implied_growth(
    revenue: Decimal, net_cash: Decimal, shares: Decimal, price: Decimal, a: Assumptions
) -> Decimal | None:
    """The growth rate at which the model's value per share equals the price, or None when no
    rate in -50%..+100% does (or a margin of zero or less makes value fall as growth rises)."""
    if a.fcf_margin <= 0 or a.discount_rate <= a.terminal_growth:
        return None

    def gap(g: Decimal) -> Decimal:
        return value(revenue, net_cash, shares, replace(a, growth=g)).value_per_share - price

    lo, hi = _SOLVE_RANGE
    if gap(lo) > 0 or gap(hi) < 0:
        return None
    for _ in range(60):  # bisection: 60 halvings of 1.5 is far below a basis point
        mid = (lo + hi) / 2
        if gap(mid) < 0:
            lo = mid
        else:
            hi = mid
    return ((lo + hi) / 2).quantize(_BP)


@dataclass(frozen=True)
class Grid:
    rows: str  # the assumption that varies down the table
    cols: str  # the assumption that varies across it
    row_values: list[Decimal]
    col_values: list[Decimal]
    values: list[list[Decimal | None]]  # value per share; None where discount <= terminal growth


def grid(
    revenue: Decimal,
    net_cash: Decimal,
    shares: Decimal,
    a: Assumptions,
    rows: tuple[str, Decimal],
    cols: tuple[str, Decimal],
) -> Grid:
    """Value per share with two assumptions, given as (name, step), moved two steps either way
    around the chosen ones."""

    def around(name: str, step: Decimal) -> list[Decimal]:
        centre: Decimal = getattr(a, name)
        return [centre + step * k for k in (-2, -1, 0, 1, 2)]

    row_values, col_values = around(*rows), around(*cols)
    cells: list[list[Decimal | None]] = []
    for rv in row_values:
        line: list[Decimal | None] = []
        for cv in col_values:
            moved = replace(a, **{rows[0]: rv, cols[0]: cv})
            ok = moved.discount_rate > moved.terminal_growth
            per_share = value(revenue, net_cash, shares, moved).value_per_share if ok else None
            line.append(per_share.quantize(_CENT) if per_share is not None else None)
        cells.append(line)
    return Grid(rows[0], cols[0], row_values, col_values, cells)


@dataclass(frozen=True)
class Input:
    name: str
    value: Decimal
    unit: str
    source_id: str


@dataclass(frozen=True)
class Base:
    """What the model starts from, each figure cited, and the default assumptions."""

    price_date: date
    price: Decimal
    revenue: Decimal
    net_cash: Decimal
    shares: Decimal
    basis: str
    inputs: list[Input]
    defaults: Assumptions
    default_notes: dict[str, str]


def _latest_cagr(session: Session, company_id: int) -> FinancialMetric | None:
    return session.scalars(
        select(FinancialMetric)
        .where(
            FinancialMetric.company_id == company_id,
            FinancialMetric.metric_name == "revenue_cagr_3y",
            FinancialMetric.is_latest.is_(True),
            FinancialMetric.metric_value.is_not(None),
        )
        .order_by(FinancialMetric.fiscal_year.desc())
        .limit(1)
    ).first()


# shortcut: a per-process memo, so each API worker warms its own; move it to Redis if the
# DCF becomes a hot path across many workers.
_BASES: dict[tuple[object, ...], Base | str] = {}
_MAX_BASES = 64


def dcf_base(session: Session, company: Company, *, today: date | None = None) -> Base | str:
    """The cited starting point for a company's DCF, or the reason there is none.

    Building it reads every fact the company has filed (seconds for a large filer), and it
    changes only when filings, prices or splits do, so it is memoised on exactly those: facts
    are replaced wholesale on ingest (new ids), so their count and highest id change with them."""
    cmap = load_concept_map(ticker=company.ticker, cik=company.cik, sector=company.sector)
    if not cmap.applies("free_cash_flow"):
        return "Not computed for banks: free cash flow is not a meaningful measure for a bank."
    bar = price_repo.bar_on_or_before(
        session, company_id=company.id, day=today or datetime.now(UTC).date()
    )
    if bar is None or bar.close is None:
        return "No price history is stored for this company."
    cagr = _latest_cagr(session, company.id)
    key = (
        company.id,
        bar.date,
        bar.close,
        *session.execute(
            select(func.count(), func.max(FinancialFact.id)).where(
                FinancialFact.company_id == company.id
            )
        ).one(),
        session.scalar(
            select(func.max(CorporateAction.id)).where(CorporateAction.company_id == company.id)
        ),
        (cagr.id, cagr.metric_value) if cagr else None,
    )
    if key not in _BASES:
        if len(_BASES) >= _MAX_BASES:
            _BASES.clear()
        _BASES[key] = _build_base(session, company, cmap, bar.date, bar.close, cagr)
    return _BASES[key]


def _build_base(
    session: Session,
    company: Company,
    cmap: ConceptMap,
    price_date: date,
    price: Decimal,
    cagr: FinancialMetric | None,
) -> Base | str:
    facts = with_composites(
        [fact_view_from_orm(f) for f in facts_repo.facts_for_company(session, company.id)],
        cmap.composites,
    )
    quarter_end, found = figures_as_of(facts, cmap, price_date)
    derived = derived_values(found)
    count = count_as_of(
        share_counts(session, company.id, sum_classes=cmap.sum_share_classes), price_date
    )
    missing = [n.replace("_", " ") for n in ("revenue", "free_cash_flow") if n not in derived]
    if count is None:
        missing.append("shares outstanding")
    if missing or count is None:
        return f"Not enough filed data for a DCF: missing {', '.join(missing)}."
    shares = shares_on(count, price_date, load_splits(session, company.id))
    revenue, fcf = derived["revenue"][0], derived["free_cash_flow"][0]
    if revenue <= 0 or shares <= 0:
        return "Not enough filed data for a DCF: revenue and shares must be above zero."

    inputs = [
        Input("revenue", revenue, "USD", derived["revenue"][1][0]),
        Input("free_cash_flow", fcf, "USD", derived["free_cash_flow"][1][0]),
    ]
    net_cash = Decimal(0)
    for name, sign in (
        ("cash_and_equivalents", 1),
        ("short_term_investments", 1),
        ("total_debt", -1),
    ):
        if name in derived:  # an unreported balance counts as zero, and is not listed
            amount, ids = derived[name]
            net_cash += sign * amount
            inputs.append(Input(name, amount, "USD", ids[0]))
    inputs += [
        Input("shares_outstanding", shares, "shares", count.source_id),
        Input("price", price, "USD", f"price:{company.ticker}:{price_date.isoformat()}"),
    ]

    low, high = DEFAULT_GROWTH_RANGE
    if cagr is not None and cagr.metric_value is not None:
        growth = min(max(cagr.metric_value, low), high).quantize(_BP)
        growth_note = (
            f"FY{cagr.fiscal_year} 3-year revenue CAGR ({cagr.metric_value:.1%}), "
            f"kept between {low:.0%} and {high:.0%}"
        )
        if cagr.source_id:
            inputs.append(Input("revenue_cagr_3y", cagr.metric_value, "ratio", cagr.source_id))
    else:
        growth, growth_note = DEFAULT_GROWTH_FALLBACK, "No 3-year revenue CAGR stored: a flat 5%"
    return Base(
        price_date=price_date,
        price=price,
        revenue=revenue,
        net_cash=net_cash,
        shares=shares,
        basis=f"TTM to {quarter_end.isoformat() if quarter_end else 'n/a'}, "
        f"as filed by {price_date.isoformat()}",
        inputs=inputs,
        defaults=Assumptions(
            growth=growth,
            fcf_margin=(fcf / revenue).quantize(_BP),
            discount_rate=DEFAULT_DISCOUNT_RATE,
            terminal_growth=DEFAULT_TERMINAL_GROWTH,
        ),
        default_notes={
            "growth": growth_note,
            "fcf_margin": "TTM free cash flow / TTM revenue",
            "discount_rate": "A fixed 9% for every company (ADR-0080), not derived from beta",
            "terminal_growth": "A fixed 2.5%, about long-run nominal GDP growth",
        },
    )
