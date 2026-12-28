# ADR-0081: Insider-trading questions answered from stored Form 4s

- **Status:** Accepted
- **Date:** 2026-12-28
- **Spec refs:** §16.7 (`get_insider_transactions`), §10.15, RAG-030, RAG-031, CIT-001, CIT-006

## Problem

Since ADR-0079 the database holds each company's Form 4 trades, but chat could not use them.
"Have insiders been selling?" was classified as a document question and searched the filings,
which hold no Form 4 data, so at best it abstained and at worst it quoted an unrelated passage
about stock compensation. The spec lists `get_insider_transactions(ticker, days)` as a P2 tool.
Any answer must use the Governance tab's figures (all arithmetic in the backend, never the
model), carry a backend-issued source ID that `GET /sources/{id}` resolves, and state that sales
may be pre-scheduled under a Rule 10b5-1 plan.

## Decision

A question that names insiders or Form 4s, or names a person (CEO, director, executives, "who")
with a trading verb and shares or stock, is routed before the price check to
`get_insider_transactions` (`app/rag/tools.py`). It answers from structured data the way price
questions do (ADR-0054): no document search and no model. The tool takes no `days` argument.
Its window is always the Governance tab's 12 months to the latest stored trade, so chat and tab
agree, and the citation ID `insider:<TICKER>:<window end>` can be rebuilt from the ID alone. The
resolver turns the ID into a `text_chunk` of sentences computed in `app/insiders/service.py`:
open-market sale and purchase totals with the 10b5-1 share, the three largest trades, a count of
the grants, withholding and gifts left out, and the pre-scheduled note. Its deep link is the
company's Form 4 list on EDGAR. Because the citation verifier checks one sentence at a time, a
structured answer now tags each sentence of its source text with the citation. Single-sentence
metric answers come out byte-identical.

## Consequences

Insider questions get a deterministic, cited answer that matches the Governance tab, at no model
cost. A citation keeps resolving as new Form 4s arrive, because its window is fixed by the date in
the ID. It changes only if a stored row inside that window changes, which nothing does today:
4/A amendments are not read (ADR-0079). Questions about a different window ("in the last
3 months"), one named insider, or a past year still get the latest 12 months. Revisit with a
`days` or `insider` argument if usage shows those questions matter. The detector is
keyword-based: "who bought shares?" about a tender offer would be routed here too.
