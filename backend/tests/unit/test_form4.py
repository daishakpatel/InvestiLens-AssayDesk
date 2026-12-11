"""Form 4 parsing on real NVIDIA filings (§10.15, ADR-0079; ING-002)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from defusedxml import DTDForbidden

from app.ingestion.sec.form4 import parse_form4, raw_xml_document
from app.providers.mocks._fixtures import fixture_gzip_bytes


def _form(accession: str) -> bytes:
    return fixture_gzip_bytes("nvda", f"form4_{accession}.xml.gz")


def test_planned_sales_are_flagged_by_their_own_footnote() -> None:
    form = parse_form4(_form("0001696841-26-000010"))
    assert form.document_type == "4"
    assert [t.code for t in form.transactions] == ["S", "S", "S"]
    first = form.transactions[0]
    assert (first.insider_name, first.role) == ("Teter Timothy S.", "EVP, General Counsel and Sec")
    assert first.transaction_date == date(2026, 8, 31)
    assert (first.shares, first.price) == (Decimal("6692"), Decimal("216.8411"))
    assert (first.acquired_disposed, first.ownership) == ("D", "I")
    assert all(t.is_10b5_1 for t in form.transactions)
    assert [t.line for t in form.transactions] == [0, 1, 2]


def test_sales_outside_a_plan_are_marked_not_planned() -> None:
    form = parse_form4(_form("0001199039-26-000012"))
    assert len(form.transactions) == 7
    assert {t.is_10b5_1 for t in form.transactions} == {False}
    assert form.transactions[0].role == "Director"


def test_a_gift_can_be_planned_and_held_indirectly() -> None:
    (gift,) = parse_form4(_form("0001197647-26-000005")).transactions
    assert (gift.code, gift.price, gift.ownership, gift.is_10b5_1) == ("G", Decimal(0), "I", True)


def test_grants_and_withholding_carry_the_officer_title_and_director_role() -> None:
    grants = parse_form4(_form("0001197649-26-000003")).transactions
    assert [t.code for t in grants] == ["A", "A"]
    assert grants[0].role == "President and CEO, Director"
    (withheld,) = parse_form4(_form("0001197649-26-000010")).transactions
    assert (withheld.code, withheld.acquired_disposed, withheld.is_10b5_1) == ("F", "D", False)


def test_an_amendment_says_so() -> None:
    assert parse_form4(_form("0002152188-26-000007")).document_type == "4/A"


def test_a_filing_from_before_the_10b5_1_box_leaves_the_flag_unknown() -> None:
    xml = b"""<ownershipDocument><documentType>4</documentType>
      <reportingOwner><reportingOwnerId><rptOwnerName>A Person</rptOwnerName></reportingOwnerId>
      <reportingOwnerRelationship><isTenPercentOwner>1</isTenPercentOwner>
      </reportingOwnerRelationship></reportingOwner>
      <nonDerivativeTable><nonDerivativeTransaction>
        <transactionDate><value>2022-05-02</value></transactionDate>
        <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
        <transactionAmounts><transactionShares><value>100</value></transactionShares>
        <transactionPricePerShare><value>not a number</value></transactionPricePerShare>
        </transactionAmounts>
      </nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""
    (row,) = parse_form4(xml).transactions
    assert (row.code, row.is_10b5_1, row.role, row.price) == ("P", None, "10% owner", None)


def test_other_documents_and_dtds_are_refused() -> None:
    with pytest.raises(ValueError, match="not a Form 4"):
        parse_form4(b"<html><body>Form 4</body></html>")
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><ownershipDocument/>'
    with pytest.raises(DTDForbidden):
        parse_form4(bomb)


def test_the_raw_xml_sits_beside_its_rendering() -> None:
    assert raw_xml_document("xslF345X06/wk-form4_1796940724.xml") == "wk-form4_1796940724.xml"
    assert raw_xml_document("wk-form4_1.xml") == "wk-form4_1.xml"
