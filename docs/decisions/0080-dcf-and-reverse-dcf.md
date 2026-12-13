# ADR-0080: DCF and reverse DCF with fixed default rates and scenarios in the URL

- **Status:** Accepted
- **Date:** 2026-12-13
- **Spec refs:** §37.6, CIT-003, DR-020

## Problem

§37.6 asks for a reverse DCF (the growth today's price implies), a bear/base/bull scenario
calculator and sensitivity tables, with every assumption visible and editable. The numbers must
be deterministic Python, never model output, and every input taken from a filing must carry a
source ID. Two things were not decided: where the default discount rate comes from (deriving it
by CAPM needs a Treasury yield and an index to compute beta against, neither of which the app
stores), and whether a user's scenarios are saved.

## Decision

`app/finance/dcf.py` builds a five-year model: revenue grows at one rate, free cash flow is a
fixed margin of revenue, a Gordon terminal value follows year 5, everything is discounted at one
rate, net cash (cash + short-term investments − debt) is added and the result is divided by the
shares outstanding. Its starting figures are TTM revenue and free cash flow as filed by the
latest price date (`figures_as_of`), the share count on that date and that price, each with its
source ID. The defaults are a fixed 9% discount rate and 2.5% terminal growth for every company,
the latest fiscal year's 3-year revenue CAGR kept between 0% and 20% (5% when none is stored) as
growth, and the TTM free cash flow margin. The reverse DCF solves growth by bisection over −50% to
+100%, the other assumptions held. `GET /companies/{ticker}/dcf` takes the four assumptions as
optional query parameters and returns the model, two 5×5 sensitivity grids (discount rate ×
terminal growth, growth × margin) and the implied growth; a discount rate at or below terminal
growth is a 422. Banks get a reason instead of a number, since free cash flow does not apply to
them (DR-020). Scenarios are not stored: the Financials DCF section keeps edited assumptions in
the URL (`dcf_growth`, `dcf_fcf_margin`, `dcf_discount_rate`, `dcf_terminal_growth`), so a
scenario is shared as a link and needs no account or table. The cited starting point is memoised
per API process on the company's price bar, fact count and highest id, splits and CAGR row, so an
edit recomputes in tens of milliseconds instead of re-reading every fact.

## Consequences

The tool adds no data source, table or migration, and every figure on screen traces to a filing
or a price. The cost is a deliberately simple model: one growth rate for five years, no margin
path, no reinvestment or dilution, and a discount rate that ignores each company's risk, which the
UI says next to the default. Bear/base/bull are the user's own edits and the growth × margin grid
rather than three stored cases. Revisit the discount rate if a risk-free and beta source is added,
and saved scenarios if users ask to keep them across devices; the per-process memo moves to Redis
if the DCF becomes a hot path across many workers.
