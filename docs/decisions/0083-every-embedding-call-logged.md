# ADR-0083: Every embedding call logs its spend

- **Status:** Accepted
- **Date:** 2026-12-29
- **Spec refs:** EMB-002, OBS-005, NFR-008

## Problem

OBS-005 says every paid model call is recorded in `llm_calls`, which feeds the per-user budget,
the daily global spend alert and the eval report's cost table. Only passage embedding
(`embed_pending`) recorded its calls. Four other call sites paid the embedding provider and left
no row: news headlines (grouped into events), a chat question's query vectors (every new
question), re-embedding into a new model, and the opt-in embedding similarity of the filing
diff. Their spend is small (about 1,700 headlines for seven companies cost under a cent), but
the calls, their tokens and their latency were invisible.

## Decision

One helper, `app/embeddings/pipeline.py::embed_logged(session, client, texts, input_type,
purpose)`, makes the call, takes the provider's token count (or the project's estimate) and
records it with its cost at `embedding_cost_per_1m_tokens`. Every embedding call site uses it,
`embed_pending` included, under these purposes: `embedding` (passages and re-embedding),
`query_embedding` (only on a query-vector cache miss, ADR-0072), `news_embedding` and
`filing_diff_embedding`. A call that fails records nothing, as before. `cost_usd` stays `Money`
(`Numeric(24, 4)`, the convention for every USD column): a call under $0.00005 is stored as
$0.0000, while its tokens are kept and the Prometheus cost counter gets the exact amount.

## Consequences

Embedding calls are now counted, by purpose, in `llm_calls`, on the cost dashboard and in the
eval report. Each uncached chat question adds one row. Per-call costs for single questions and
small headline batches round to zero in the database, so sums of `cost_usd` still undercount them
slightly. Their tokens make the true figure recoverable. Revisit with a finer-grained cost column
if embedding spend ever becomes material. Query embeddings carry no `user_id` (retrieval does not
know the user), so they count toward the daily global spend, not a user's monthly budget.
