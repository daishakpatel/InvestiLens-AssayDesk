"""Company, financials, prices, and ownership response schemas (spec §24.2)."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.common import Freshness
from app.schemas.sources import MetricResult


class Company(BaseModel):
    ticker: str
    cik: str
    name: str
    exchange: str | None = None
    sector: str | None = None
    industry: str | None = None
    fiscal_year_end: str | None = None


class CompanySearchResult(BaseModel):
    """A single fuzzy-search hit (FR-001)."""

    ticker: str
    cik: str
    name: str
    exchange: str | None = None
    score: float = Field(ge=0, le=1)


class CompanyResponse(BaseModel):
    company: Company
    freshness: Freshness


class MetricSeriesPoint(BaseModel):
    period: str  # "FY2025", "Q3-FY2026", "TTM-Q3-FY2026" (fiscal, separate from calendar dates)
    period_end: str | None = None  # ISO-8601 calendar date
    value: Decimal | None
    unit: str
    source_id: str | None = None  # backend-issued; resolves via GET /sources/{source_id}
    formula: str | None = None  # derived rows only, e.g. "Q3 = 9M YTD - 6M YTD" (CIT-003)


class MetricSeries(BaseModel):
    metric_name: str
    points: list[MetricSeriesPoint]
    applicable: bool = True  # false: N/A for the company's sector (DR-042), not a missing value


class FinancialsResponse(BaseModel):
    ticker: str
    period_type: str  # FY|Q|TTM
    series: list[MetricSeries]
    freshness: Freshness


class MetricGapItem(BaseModel):
    period: str  # "Q2-FY2026" or "TTM-Q2-FY2026"
    reason: str  # missing_ytd_2q, missing_fy, incomplete_window, NEGATIVE_BASE, ...


class MetricCoverage(BaseModel):
    """Which quarterly / TTM periods of one metric exist, and why the others do not (FR-QT-010)."""

    metric_name: str
    # False = not applicable to the company's sector (DR-042): render N/A, never as missing data.
    applicable: bool
    present: list[str]  # periods with a stored value, oldest first
    missing: list[MetricGapItem]


class MetricsCoverageResponse(BaseModel):
    ticker: str
    quarters: list[str]  # the stored quarter window (up to 12), oldest first
    metrics: list[MetricCoverage]
    freshness: Freshness


class ValuationResponse(BaseModel):
    ticker: str
    metrics: list[MetricResult]
    freshness: Freshness


class PricePoint(BaseModel):
    date: str  # ISO-8601 date
    open: Decimal | None = None
    high: Decimal | None = None
    low: Decimal | None = None
    close: Decimal | None = None
    adj_close: Decimal | None = None
    volume: int | None = None


class PricesResponse(BaseModel):
    ticker: str
    unit: str = "USD"
    interval: str = "1d"
    points: list[PricePoint]
    freshness: Freshness


class InsiderTransaction(BaseModel):
    """One common-stock transaction from a Form 4 (§10.15, ADR-0079)."""

    insider_name: str
    role: str | None = None
    transaction_date: str | None = None
    filing_date: str | None = None
    code: str | None = None  # SEC code: P buy, S sell, A grant, F tax withholding, G gift…
    security_title: str | None = None
    shares: Decimal | None = None
    price: Decimal | None = None
    value: Decimal | None = None  # shares x price, when a price was paid
    acquired_disposed: str | None = None  # "A" acquired, "D" disposed
    post_holdings: Decimal | None = None
    ownership: str | None = None  # "D" direct, "I" indirect
    is_10b5_1: bool | None = None  # under a Rule 10b5-1 plan; None when the filing does not say
    accession_number: str | None = None
    source_url: str | None = None


class InsiderTally(BaseModel):
    """Open-market trades (codes P and S) in the summary window."""

    count: int = 0
    insiders: int = 0
    shares: Decimal = Decimal(0)
    value: Decimal = Decimal(0)
    planned_value: Decimal = Decimal(0)  # of `value`, under a Rule 10b5-1 plan


class InsiderMonth(BaseModel):
    month: str  # YYYY-MM, by transaction date
    bought_value: Decimal = Decimal(0)
    sold_value: Decimal = Decimal(0)
    planned_sold_value: Decimal = Decimal(0)


class InsiderActivity(BaseModel):
    ticker: str
    # The summary covers the 12 months to the newest transaction, not to today, so a quiet
    # spell reads as dated rather than as nothing.
    window_start: str | None = None
    window_end: str | None = None
    purchases: InsiderTally = InsiderTally()
    sales: InsiderTally = InsiderTally()
    months: list[InsiderMonth] = []
    transactions: list[InsiderTransaction] = []
    amendments_skipped: int = 0
    note: str


class OwnershipHolding(BaseModel):
    filer_name: str
    period_end: str | None = None
    shares: int | None = None
    value: Decimal | None = None
    change_shares: int | None = None


class DcfAssumptions(BaseModel):
    """Ratios as decimals (0.09 = 9%)."""

    growth: Decimal  # annual revenue growth, years 1-5
    fcf_margin: Decimal  # free cash flow / revenue
    discount_rate: Decimal
    terminal_growth: Decimal


class DcfInput(BaseModel):
    name: str
    value: Decimal
    unit: str
    source_id: str  # resolves via /sources/{id}


class DcfYear(BaseModel):
    year: int
    revenue: Decimal
    free_cash_flow: Decimal
    present_value: Decimal


class DcfGrid(BaseModel):
    """Value per share with two assumptions moved around the chosen ones; null where the discount
    rate would not exceed terminal growth."""

    rows: str
    cols: str
    row_values: list[Decimal]
    col_values: list[Decimal]
    values: list[list[Decimal | None]]


class DcfResponse(BaseModel):
    """A deterministic DCF and reverse DCF for one company (§37.6, ADR-0080)."""

    ticker: str
    applicable: bool
    reason: str | None = None  # why there is no model, when `applicable` is false
    price_date: str | None = None
    price: Decimal | None = None
    basis: str | None = None
    inputs: list[DcfInput] = []
    defaults: DcfAssumptions | None = None
    default_notes: dict[str, str] = {}
    assumptions: DcfAssumptions | None = None
    projection: list[DcfYear] = []
    terminal_value: Decimal | None = None
    terminal_present_value: Decimal | None = None
    enterprise_value: Decimal | None = None
    net_cash: Decimal | None = None
    equity_value: Decimal | None = None
    value_per_share: Decimal | None = None
    upside: Decimal | None = None  # value per share / price - 1
    implied_growth: Decimal | None = None  # growth at which value per share = price
    sensitivity: list[DcfGrid] = []
    note: str
