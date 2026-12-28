# ADR-0082: "What changed?" answered from the filing diff, and the diff cached

- **Status:** Accepted
- **Date:** 2026-12-28
- **Spec refs:** §16.7 (`get_filing_diff`), §37.4, RAG-030, RAG-031, CIT-001, CIT-006

## Problem

Chat classified "What changed in the latest 10-K?" as `FILING_DIFF` but then searched passages.
Passages can't say what is new or gone: only the comparison of two filings can, and the Filings
page already computes that comparison deterministically (ADR-0027). The spec lists
`get_filing_diff(ticker, filing_type, period_a, period_b)` as a P2 tool. The diff was also
recomputed on every request, taking 0.3–3.4 s for a pair of 10-Ks (JPMorgan's is the slowest).
A chat answer would need it twice: once in the tool, and again when its citation is resolved.
Measuring the 12 dev companies also showed page footers ("Apple Inc. | 2026 Form 10-K | 7",
"MASTERCARD 2024 FORM 10-K 33"), running heads ("ITEM 1A. RISK FACTORS") and "Part I" lines
being read as sub-headings. That split risk factors in two, and because footers carry page
numbers, the halves showed up as "new" or "removed" on the Filings page.

## Decision

A `FILING_DIFF` question goes to `get_filing_diff` (`app/rag/tools.py`), which diffs the latest
parsed pair of 10-Ks, or of 10-Qs when the question says "10-Q" or "quarter". The intent rule
now also covers "new / added / removed / dropped risk factors". A question that names a metric
is still classified `FINANCIAL_METRIC` first. Like price and insider questions (ADR-0054,
ADR-0081), the answer uses no model and no passage search. The citation ID is
`filingdiff:<TICKER>:<accession>:<baseline accession>`. The resolver rebuilds it as a
`text_chunk` with the Filings page's counts sentence, up to five new and five removed headings
(with "and N more" so they add up to the counts), the three most-rewritten risk factors, and a
warning when captions were guessed. Its deep link is the newer filing on EDGAR. The spec's
`period_a`/`period_b` arguments are left out, because the latest pair is what "what changed?"
asks about. A deterministic diff (no adjudicator) is cached per process: an LRU of 16 pairs
keyed by both filings, the diff settings, and a count/max-id signature of both filings' chunks,
so a re-parse is never served a stale diff. Diffs adjudicated by an LLM are not cached. The
page-furniture filter in `app/filings/units.py` now also drops bare "Part" and "Item" labels,
an item label followed by "Risk Factors", bare page numbers, and footers with a year, then
"Form 10-K/10-Q", then a page number.

## Consequences

"What changed?" now gets a short, cited, deterministic answer that matches the Filings page.
A repeat diff costs about 3 ms instead of 0.3–3.4 s, which also speeds up the Filings page and
report risk statuses. The furniture fix changes what the Filings page shows for Apple,
Mastercard, Microsoft and JPMorgan: their false "new" and "removed" risk factors are gone. The
cache is per API worker, so each worker computes a diff once; move it to Redis (ADR-0072) if cold
misses across workers matter. Still open: a heavily rewritten and renamed risk factor can show
as one removed and one new (JPMorgan), and AMD's group labels count as risk factors. Questions
about an older pair ("2023 vs 2024") get the latest pair, so revisit with period arguments if
they come up.
