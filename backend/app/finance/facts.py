"""Adapters that build `FactView`s from storage/raw forms (keeps selection logic pure)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from app.finance.selection import FactView
from app.models import FinancialFact


def fact_view_from_mapping(row: dict[str, Any]) -> FactView:
    """From a `parse_companyfacts` row mapping."""
    return FactView(
        concept_tag=row["concept_tag"],
        period_start=row["period_start"],
        period_end=row["period_end"],
        period_type=row["period_type"],
        value=row["value"],
        unit=row["unit"],
        accession_number=row["accession_number"],
        filed_date=row["filed_date"],
        is_amended=row["is_amended"],
    )


def fact_view_from_orm(fact: FinancialFact) -> FactView:
    return FactView(
        concept_tag=fact.concept_tag,
        period_start=fact.period_start,
        period_end=fact.period_end,
        period_type=fact.period_type or "duration",
        value=Decimal(fact.value) if fact.value is not None else Decimal(0),
        unit=fact.unit or "",
        accession_number=fact.accession_number,
        filed_date=fact.filed_date,
        is_amended=fact.is_amended,
        fact_id=fact.id,
    )


def fact_views(rows: Iterable[dict[str, Any]]) -> list[FactView]:
    return [fact_view_from_mapping(r) for r in rows]


LIABILITIES_COMPOSITE = "composite:total_liabilities"
_LIABILITIES_AND_EQUITY = "us-gaap:LiabilitiesAndStockholdersEquity"
_EQUITY_WITH_NCI = "us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"
_PARENT_EQUITY = "us-gaap:StockholdersEquity"
_NCI = "us-gaap:MinorityInterest"
_TEMPORARY_EQUITY = (
    "us-gaap:TemporaryEquityCarryingAmountIncludingPortionAttributableToNoncontrollingInterests"
)
_TEMPORARY_PARENT = (
    "us-gaap:TemporaryEquityCarryingAmountAttributableToParent",
    "us-gaap:TemporaryEquityValueExcludingAdditionalPaidInCapital",
)
_TEMPORARY_NCI = (
    "us-gaap:RedeemableNoncontrollingInterestEquityCarryingAmount",
    "us-gaap:RedeemableNoncontrollingInterestEquityFairValue",
)
_IDENTITY_TAGS = {
    _LIABILITIES_AND_EQUITY,
    _EQUITY_WITH_NCI,
    _PARENT_EQUITY,
    _NCI,
    _TEMPORARY_EQUITY,
    *_TEMPORARY_PARENT,
    *_TEMPORARY_NCI,
}


def _first(parts: Mapping[str, FactView], tags: Sequence[str]) -> list[FactView]:
    return next(([parts[t]] for t in tags if t in parts), [])


def liabilities_from_identity(facts: Sequence[FactView]) -> list[FactView]:
    """Total liabilities for a filer that tags none (AMD, Amazon, Intel), from its own balance
    sheet: total liabilities and equity, less total equity and temporary equity, which is
    neither (ADR-0084). Total equity includes noncontrolling interest. Temporary equity is its
    total, else the parent's part plus the redeemable noncontrolling part; untagged means none.
    Against the dev companies that do tag `Liabilities` this matches 1,103 of 1,121 balance
    sheets exactly; the rest put temporary equity under tags not listed here."""
    groups: dict[tuple[Any, ...], dict[str, FactView]] = {}
    for fact in facts:
        if fact.period_type == "instant" and fact.concept_tag in _IDENTITY_TAGS:
            key = (fact.period_end, fact.accession_number)
            groups.setdefault(key, {}).setdefault(fact.concept_tag, fact)
    out: list[FactView] = []
    for parts in groups.values():
        total = parts.get(_LIABILITIES_AND_EQUITY)
        if total is None:
            continue
        if _EQUITY_WITH_NCI in parts:
            equity = [parts[_EQUITY_WITH_NCI]]
        elif _PARENT_EQUITY in parts:
            equity = [parts[_PARENT_EQUITY], *_first(parts, [_NCI])]
        else:
            continue
        temporary = _first(parts, [_TEMPORARY_EQUITY]) or [
            *_first(parts, _TEMPORARY_PARENT),
            *_first(parts, _TEMPORARY_NCI),
        ]
        used = [total, *equity, *temporary]
        out.append(
            FactView(
                concept_tag=LIABILITIES_COMPOSITE,
                period_start=total.period_start,
                period_end=total.period_end,
                period_type="instant",
                value=total.value - sum((f.value for f in used[1:]), Decimal(0)),
                unit=total.unit,
                accession_number=total.accession_number,
                filed_date=max((f.filed_date for f in used if f.filed_date), default=None),
                is_amended=any(f.is_amended for f in used),
                component_ids=tuple(f.fact_id for f in used if f.fact_id is not None),
            )
        )
    return out


def with_composites(
    facts: Sequence[FactView], composites: Mapping[str, Sequence[str]]
) -> list[FactView]:
    """`facts` plus one synthetic fact per composite tag for every period a filing reports all
    of its components: their sum (Phase 7h, ADR-0046). A filer that stopped tagging a total
    (AMD's and Intel's depreciation & amortization) keeps its parts, and selection treats the
    composite like any other tag, so annual, quarterly and point-in-time paths all see it.
    Total liabilities from the balance-sheet identity is added for every filer (ADR-0084)."""
    out = [*facts, *liabilities_from_identity(facts)]
    for tag, components in composites.items():
        groups: dict[tuple[Any, ...], dict[str, FactView]] = {}
        for fact in facts:
            if fact.concept_tag in components:
                key = (fact.period_start, fact.period_end, fact.period_type, fact.accession_number)
                groups.setdefault(key, {}).setdefault(fact.concept_tag, fact)
        for parts in groups.values():
            if len(parts) != len(components):
                continue  # a component missing for this period: no total, never a partial sum
            first = parts[components[0]]
            out.append(
                FactView(
                    concept_tag=tag,
                    period_start=first.period_start,
                    period_end=first.period_end,
                    period_type=first.period_type,
                    value=sum((parts[c].value for c in components), Decimal(0)),
                    unit=first.unit,
                    accession_number=first.accession_number,
                    filed_date=max(
                        (p.filed_date for p in parts.values() if p.filed_date), default=None
                    ),
                    is_amended=any(p.is_amended for p in parts.values()),
                    component_ids=tuple(p.fact_id for p in parts.values() if p.fact_id is not None),
                )
            )
    return out
