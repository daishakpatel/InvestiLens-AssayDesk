# ADR-0084: Total liabilities from the balance-sheet identity

- **Status:** Accepted (supersedes one cost listed in ADR-0042)
- **Date:** 2026-12-29
- **Spec refs:** DR-020, FR-EQ (Altman Z, balance-sheet accruals), §10.4

## Problem

AMD, Amazon and Intel never tag `us-gaap:Liabilities`, nor do NVIDIA's 2009–2015 balance sheets.
The first three had `insufficient_data` Altman Z and balance-sheet accruals in every year.
ADR-0042 rejected
deriving the figure as assets − equity because temporary equity (redeemable stock, convertible
notes, redeemable noncontrolling interest) sits between liabilities and equity and would be
counted as a liability.

## Decision

A built-in composite, `composite:total_liabilities` (`app/finance/facts.py`), is computed from
one filing's balance sheet for every filer: `LiabilitiesAndStockholdersEquity` less total equity
and less temporary equity.
- **Total equity** is the tag including noncontrolling interest. If that isn't tagged, it is
  the parent's `StockholdersEquity` plus `MinorityInterest`.
- **Temporary equity** is its total tag. If that isn't tagged, it is the parent's part plus the
  redeemable noncontrolling part (two tags each); an untagged part counts as none.

The concept map lists the composite after `us-gaap:Liabilities`, so a reported total always
wins and only gaps are filled. As with the D&A composites (ADR-0046), every input cites its own
XBRL fact. The concept-map version is not bumped, because no existing value changes.

**Checked against reported totals:** across the nine dev companies that tag `Liabilities`, the
identity matches exactly in 1,103 of 1,121 balance sheets. The 18 misses are Tesla 2013–16
(temporary equity tagged only in a note), Visa 2008 (redeemable class C stock) and one JPM 2009
filing. All three of those companies report the total, so the composite is never used for them.
Against figures from AMD's, Intel's and Amazon's own FY2024 10-Ks, the derived values are exact:
$11,658M, $91,453M and $338,924M.

## Consequences

AMD, Amazon and Intel gain total liabilities, Altman Z and balance-sheet accruals (FY2025 Z:
AMD 16.1 safe, Amazon 2.81 safe, Intel 2.00 grey). The figure is wrong by the amount of any
temporary equity tagged under a tag not listed here. Altman's original Z still needs a
fiscal-year-end price, so years before the stored price history stay insufficient.
