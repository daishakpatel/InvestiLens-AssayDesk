"""Total liabilities from the balance-sheet identity for filers that tag none (ADR-0084, DR-020).

Figures are the companies' own 10-K balance sheets, in $M.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.finance.concept_map import load_concept_map
from app.finance.facts import LIABILITIES_COMPOSITE, liabilities_from_identity, with_composites
from app.finance.selection import FactView, select_metric


def _sheet(end: date, accession: str, **millions: int) -> list[FactView]:
    return [
        FactView(
            concept_tag=f"us-gaap:{tag}",
            period_start=None,
            period_end=end,
            period_type="instant",
            value=Decimal(value) * 1_000_000,
            unit="USD",
            accession_number=accession,
            filed_date=date(end.year + 1, 2, 1),
            fact_id=i + 1,
        )
        for i, (tag, value) in enumerate(millions.items())
    ]


def _liabilities(ticker: str, facts: list[FactView], end: date) -> tuple[Decimal, str]:
    cmap = load_concept_map(ticker=ticker)
    selection = select_metric(
        with_composites(facts, cmap.composites), cmap, "total_liabilities", period_end=end
    )
    assert selection is not None
    return selection.value / 1_000_000, selection.source_tag


def test_amd_liabilities_are_the_total_less_equity() -> None:
    end = date(2025, 12, 27)
    facts = _sheet(
        end,
        "0000002488-26-000018",
        LiabilitiesAndStockholdersEquity=76_926,
        StockholdersEquity=62_999,
    )
    assert _liabilities("AMD", facts, end) == (Decimal(13_927), LIABILITIES_COMPOSITE)
    (derived,) = liabilities_from_identity(facts)
    assert derived.component_ids == (1, 2)  # each input cites its own XBRL fact


def test_intel_equity_includes_its_noncontrolling_interest_once() -> None:
    # Mobileye and the Arizona fab: $12,079M of NCI. The parent's equity alone would overstate
    # liabilities by that much; the parent plus NCI on top of the total would understate them.
    end = date(2025, 12, 27)
    facts = _sheet(
        end,
        "0000050863-26-000011",
        LiabilitiesAndStockholdersEquity=211_429,
        StockholdersEquity=114_281,
        MinorityInterest=12_079,
        StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest=126_360,
    )
    assert _liabilities("INTC", facts, end)[0] == Decimal(85_069)


def test_parent_equity_plus_noncontrolling_interest_when_no_total_is_tagged() -> None:
    end = date(2025, 12, 31)
    facts = _sheet(
        end,
        "x",
        LiabilitiesAndStockholdersEquity=1_000,
        StockholdersEquity=600,
        MinorityInterest=50,
    )
    assert _liabilities("TEST", facts, end)[0] == Decimal(350)


def test_temporary_equity_is_neither_liability_nor_equity() -> None:
    # Tesla FY2020: convertible notes ($51M) and redeemable NCI ($604M) sit between the two; with
    # both taken out the identity gives Tesla's reported $28,418M exactly.
    end = date(2020, 12, 31)
    facts = _sheet(
        end,
        "0000950170-21-000046",
        LiabilitiesAndStockholdersEquity=52_148,
        StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest=23_075,
        TemporaryEquityCarryingAmountAttributableToParent=51,
        RedeemableNoncontrollingInterestEquityCarryingAmount=604,
    )
    assert _liabilities("TSLA", facts, end) == (Decimal(28_418), LIABILITIES_COMPOSITE)


def test_a_reported_total_always_wins() -> None:
    end = date(2020, 12, 31)
    facts = _sheet(
        end,
        "0000950170-21-000046",
        Liabilities=28_418,
        LiabilitiesAndStockholdersEquity=52_148,
        StockholdersEquity=22_225,  # parent only: the identity would say $29,923M here
    )
    assert _liabilities("TSLA", facts, end) == (Decimal(28_418), "us-gaap:Liabilities")


def test_no_equity_or_no_total_means_no_derived_figure() -> None:
    end = date(2025, 12, 31)
    assert liabilities_from_identity(_sheet(end, "x", LiabilitiesAndStockholdersEquity=1_000)) == []
    assert liabilities_from_identity(_sheet(end, "x", StockholdersEquity=600)) == []
    # Parts from two different filings are never combined.
    mixed = [
        *_sheet(end, "a", LiabilitiesAndStockholdersEquity=1_000),
        *_sheet(end, "b", StockholdersEquity=600),
    ]
    assert liabilities_from_identity(mixed) == []
