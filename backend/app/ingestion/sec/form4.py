"""Parse an SEC Form 4 (ownershipDocument XML) into its common-stock transactions (§10.15).

Only the non-derivative table is read: it holds the trades in the shares themselves (open-market
sales and purchases, grants, tax withholding, gifts). Option exercises' derivative side and the
holdings-only rows are left out. The XML is filer-supplied, so it is data, never instructions,
and it is read with defusedxml, which refuses DTDs and entity expansion outright.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # types only; parsing goes through defusedxml
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from defusedxml.ElementTree import fromstring

_PLAN = re.compile(r"10b5-1", re.IGNORECASE)
_TRUE = {"1", "true"}


@dataclass(frozen=True)
class Form4Transaction:
    line: int  # position in the filing's table, so a re-ingest is idempotent
    insider_name: str
    role: str
    security_title: str | None
    transaction_date: date | None
    code: str | None  # SEC transaction code: P buy, S sell, A grant, F tax, G gift, M exercise…
    shares: Decimal | None
    price: Decimal | None
    acquired_disposed: str | None  # "A" acquired, "D" disposed
    post_holdings: Decimal | None
    ownership: str | None  # "D" direct, "I" indirect
    is_10b5_1: bool | None  # None: the filing predates the 10b5-1 box and says nothing


@dataclass(frozen=True)
class Form4:
    document_type: str  # "4" or "4/A"
    period_of_report: date | None
    transactions: list[Form4Transaction]


def _text(node: ET.Element | None, path: str) -> str | None:
    if node is None:
        return None
    value = node.findtext(path)
    return value.strip() if value and value.strip() else None


def _decimal(value: str | None) -> Decimal | None:
    try:
        return Decimal(value) if value else None
    except InvalidOperation:
        return None


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def _role(owner: ET.Element | None) -> str:
    """The reporting person's relationship to the company, as the filing states it."""
    rel = owner.find("reportingOwnerRelationship") if owner is not None else None
    if rel is None:
        return ""
    parts = []
    if _text(rel, "isOfficer") in _TRUE:
        parts.append(_text(rel, "officerTitle") or "Officer")
    if _text(rel, "isDirector") in _TRUE:
        parts.append("Director")
    if _text(rel, "isTenPercentOwner") in _TRUE:
        parts.append("10% owner")
    if _text(rel, "isOther") in _TRUE:
        parts.append(_text(rel, "otherText") or "Other")
    return ", ".join(parts)


def parse_form4(xml: bytes) -> Form4:
    root = fromstring(xml, forbid_dtd=True)
    if root.tag != "ownershipDocument":
        raise ValueError(f"not a Form 4 ownership document: <{root.tag}>")
    owners = root.findall("reportingOwner")
    # shortcut: a joint filing is attributed to its first reporting person; NVIDIA's are all
    # single-owner. Name every owner if a seeded company files jointly.
    owner = owners[0] if owners else None
    name = _text(owner, "reportingOwnerId/rptOwnerName") or "Unknown"
    role = _role(owner)
    box = _text(root, "aff10b5One")  # absent before the April 2023 form revision
    plan_notes = {
        note.get("id")
        for note in root.findall("footnotes/footnote")
        if _PLAN.search("".join(note.itertext()))
    }
    rows = []
    for line, t in enumerate(root.findall("nonDerivativeTable/nonDerivativeTransaction")):
        cited = {ref.get("id") for ref in t.iter("footnoteId")}
        if cited & plan_notes:
            planned: bool | None = True  # the transaction's own footnote names the plan
        elif box is not None:
            planned = False  # the box exists, and this transaction is not footnoted as planned
        else:
            planned = None
        rows.append(
            Form4Transaction(
                line=line,
                insider_name=name,
                role=role,
                security_title=_text(t, "securityTitle/value"),
                transaction_date=_date(_text(t, "transactionDate/value")),
                code=_text(t, "transactionCoding/transactionCode"),
                shares=_decimal(_text(t, "transactionAmounts/transactionShares/value")),
                price=_decimal(_text(t, "transactionAmounts/transactionPricePerShare/value")),
                acquired_disposed=_text(
                    t, "transactionAmounts/transactionAcquiredDisposedCode/value"
                ),
                post_holdings=_decimal(
                    _text(t, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")
                ),
                ownership=_text(t, "ownershipNature/directOrIndirectOwnership/value"),
                is_10b5_1=planned,
            )
        )
    return Form4(
        document_type=_text(root, "documentType") or "4",
        period_of_report=_date(_text(root, "periodOfReport")),
        transactions=rows,
    )


def raw_xml_document(primary_document: str) -> str:
    """EDGAR lists a Form 4's primary document as its XSL rendering
    (`xslF345X06/wk-form4_1.xml`); the XML itself sits beside it without the style folder."""
    return re.sub(r"^xslF345X\d+/", "", primary_document)
