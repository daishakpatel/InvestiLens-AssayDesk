# ADR-0076: Catch SEC filings up at API start, without model calls

- **Status:** Accepted
- **Date:** 2026-12-06
- **Spec refs:** §21.3, §28.3, FR-EX-015, ING-001, ING-002, ADR-0035, ADR-0058

## Problem

Locally, new SEC filings arrived only when ingestion was run by hand: the ≤10-minute EDGAR poll
needs Celery Beat, which is off on a laptop because it fires overdue jobs that spend Gemini
credit (ADR-0058). Prices already catch up at API start (ADR-0035); filings had no equivalent.
The poll's detection was also wrong: `find_new_accessions` counted every EDGAR accession not
stored, including Form 4s, S-8s and filings older than their backfill window, which ingest never
stores. Each company showed about 900 "new" filings (JPMorgan about 26,000) on every pass, so a
running poll would re-run every company's full refresh, model steps included, every 10 minutes.

## Decision

Detection applies the same rule as ingest (`_within_backfill`: in-scope form, within its
window), so a filing is "new" only if ingest would store it. A new setting,
`INGEST_FILINGS_ON_STARTUP` (default off, like `REFRESH_PRICES_ON_STARTUP`), runs
`catch_up_filings` on the API's background start-up thread, after the price catch-up so new
figures are valued at today's close. For each active company with new filings it runs the refresh
chain with `models=False`: ingest, parse, metrics, ratios, valuation, bands, peers, earnings
quality, footnotes, red flags, governance and guidance tables, and theses. It skips every step
that calls a model (embeddings, news headline embeddings, note summaries, proxy facts, guidance
extraction, earnings briefs) and the price and news fetches. One company's failure is logged
and the rest go on; deferred steps are logged as a warning (`sec.catch_up.deferred`).

## Consequences

Starting the API locally brings filings current without spending credit (first live run:
17 filings for 7 companies in 148 s, `llm_calls` unchanged). Their new passages are not found by
vector search, and new notes, proxies and releases have no AI summaries, until the next
embedding run or full refresh (`refresh_company_data`); both are idempotent and pick them up.
Leave the setting off wherever Beat runs the poll. Each API process with it on catches up once;
run one locally.
