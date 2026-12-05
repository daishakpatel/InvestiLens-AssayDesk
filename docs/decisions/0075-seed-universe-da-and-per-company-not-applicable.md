# ADR-0075: D&A for Alphabet and Microsoft, none for Tesla, and per-company "not applicable"

- **Status:** Accepted
- **Date:** 2026-12-05
- **Spec refs:** §4.1, §11, DR-001, DR-020, DR-042, ADR-0046

## Problem

After the seed set grew to ten companies (ADR-0074), three of them tagged no total depreciation
and amortization (`DepreciationDepletionAndAmortization` / `DepreciationAndAmortization`), so
their EBITDA and EV/EBITDA were missing. Each one's cash-flow line uses a different tag, and
Microsoft's and Tesla's use company tags that companyfacts does not carry. Visa and Mastercard
report no cost of revenue, so their gross margin showed as missing data although no figure
exists to miss; sector rules (DR-042) could not say so, because both sit in the standard sector.

## Decision

Company overrides, each with its numbers in the file's note (spec §11). Alphabet maps D&A to
`us-gaap:Depreciation`, which is its cash-flow line "Depreciation of property and equipment"
(FY2025 21,136M, exact). Microsoft sums `us-gaap:Depreciation` and
`AmortizationOfIntangibleAssets` (FY2026 39.0B against its line "Depreciation, amortization,
and other" of 38,534M; within 5% in FY2024-2026, under 1% of EBITDA), as AMD and Intel do
(ADR-0046). Tesla gets no override: the standard tags it files (depreciation 5,030M,
finance-lease amortization 118M in FY2025) fall about 16% short of its line (6,148M, which adds
lease-vehicle and solar depreciation and impairment), which would overstate EV/EBITDA by about
a tenth, so it stays missing. A new override key, `not_applicable`, lists metrics that are N/A
for that company alone; Visa and Mastercard list cost of revenue, gross profit and gross margin.

## Consequences

Alphabet and Microsoft gain EBITDA and EV/EBITDA for every period and at the latest close
(17.4x and 17.5x on 2026-11-25); Visa and Mastercard show gross margin as "not applicable" rather
than a gap. Microsoft's D&A leaves out the line's "other" (up to 5%). Revisit Tesla if its
companyfacts gain a total D&A tag, or if parsing the statement line itself is ever added.
