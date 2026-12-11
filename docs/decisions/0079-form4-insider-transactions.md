# ADR-0079: Form 4 insider transactions in, 13F holdings out

- **Status:** Accepted
- **Date:** 2026-12-10
- **Spec refs:** §10.15, ING-002, ING-005, Appendix F #10

## Problem

§10.15 asks for insider trades (Form 4) and institutional ownership (13F); both were P2 stubs
that returned empty lists. They are different problems. A company's Form 4s are filed under its
own CIK, are small structured XML, and fit the EDGAR listing the filing pipeline already reads:
NVIDIA files about 80 a year. A 13F is filed by each fund under the fund's CIK, so finding who
holds one company means scanning every 13F filer each quarter (several thousand filings, 45 days
stale on arrival) or buying a dataset. The spec also requires that any view of insider selling say
that sales may be pre-scheduled under a Rule 10b5-1 plan.

## Decision

Build Form 4 only. `app/insiders/ingest.py` lists a company's Form 4s within
`BACKFILL_FORM4_MONTHS` (default 24, ING-002), fetches each filing's raw XML (EDGAR lists the
XSL rendering as the primary document; the XML sits beside it) and `app/ingestion/sec/form4.py`
parses it with `defusedxml` into one `insider_transactions` row per non-derivative transaction,
keyed by (accession, line). Every Form 4 read is recorded in `insider_filings`, even one with
no row to store (a filing of only derivative trades: 316 of 2,232 across the 12 dev companies),
so a re-run fetches only filings it has not read. The 10b5-1 flag is per transaction: true
when the row cites a footnote naming Rule 10b5-1, false when the filing has the 10b5-1 checkbox
(added in 2023) and the row cites none, null for older filings. Form 4s are not stored as
`filings` rows: they carry no prose to parse, embed or cite, and would swamp the Filings tab. A
failed filing is dead-lettered (ING-005) and retried next run. 4/A amendments are counted and
skipped, because an amendment does not say which rows it replaces. The step runs in the refresh
and catch-up path (`_refresh_one`), as `fetch_insider_and_holdings` in the daily chain, and in
the demo seed (six frozen NVIDIA Form 4s, `scripts/fetch_form4_fixtures.py`). `GET
/companies/{ticker}/insiders` changes from a list to an object (a contract change; nothing
consumed the empty list): transactions newest first, open-market buy and sell totals (codes P and
S only; grants, withholding and gifts are listed but not totalled) for the 12 months to the newest
transaction, a monthly series, the count of skipped amendments, and the required note. All sums
are Decimal on the server. 13F stays out of scope and `/ownership` keeps returning an empty list.

## Consequences

The Governance tab gains an "Insider trades" section with the summary, the trades and links to
each filing on EDGAR; it is data only, with no AI explanation. A refresh now makes one EDGAR
request per new Form 4 (about 80 a year for a large company, within the fair-access rate the SEC
client already keeps). Only the first reporting owner and the non-derivative table are read, so
joint filings name one person and option grants and exercises in the derivative table are not
shown; a corrected trade stays as first filed until 4/A handling is built. Revisit 13F if a
licensed ownership dataset becomes available, or if per-quarter scanning of the 13F full index
proves cheap enough to run nightly.
