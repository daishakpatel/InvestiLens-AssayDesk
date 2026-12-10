# ADR-0078: Run E2E on every push, against the demo seed

- **Status:** Accepted
- **Date:** 2026-12-09
- **Spec refs:** §30.3, §36, NFR-ME-012, UI-003, UI-006, ADR-0019, ADR-0050

## Problem

The E2E workflow ran only by hand (ADR-0019), against `scripts/seed.py`'s placeholder rows, which
no spec matches. The specs were written against the dev database instead, whose rows change with
every re-parse and ingest. Run on 2026-12-09, 12 of 100 failed even there. Nobody saw it, and
some of those failures were real: a 360 px overflow on Financials and Filings, a tab list that
had grown from five to nine, and a vertical slice that clicked a tab removed in Phase 7j. The
visual baselines were macOS-only and two months stale, and their recording no longer covered
what the screens request.

## Decision

`e2e.yml` runs on every push to `develop` and `main` and on demand. It is not a PR gate. It
seeds the stack from the offline demo fixtures (`scripts/demo_db.py`: fixed rows and ids, mock
providers, no key). It runs `scripts/vertical_slice.sh` (demo-mode API), then the behavioural
specs and axe against an ordinary mock-mode API on the same database, because the demo closes
sign-up. Tests that need the dev database's own rows carry the `@devdb` tag (`DEVDB` in
`e2e/tests/helpers.ts`), and CI runs `--grep-invert "@visual|@devdb"`. Visual regression runs in
a second job inside `mcr.microsoft.com/playwright:v1.64.0-noble`, against Linux baselines taken
in that image (x86-64), on the preview origin the API recording was made on (`:5180`, checked
by the spec).

## Consequences

Every push now checks 92 behavioural tests, the five-minute path and 36 screenshots on data
that cannot drift, so breakage shows up the day it lands. The 7 `@devdb` tests remain manual
until each is ported onto the demo seed. That is the way to shrink the tag, and the TODO lists
them. Porting may add to the offline fixtures: NVIDIA's FY2025 10-K was added so the filing
diff has a prior year, which every backend test that reads the NVDA manifest now also sees. The demo's recorded model answers are keyed by the exact prompt (ADR-0050), so a prompt
or retrieval change silently turns them into abstentions. The vertical slice now catches that,
and fixing it means re-recording (`make record-demo`, a few cents of live calls). Bumping
`@playwright/test` means bumping the image tag and retaking the Linux baselines. Revisit as a
PR gate once the run is reliably under ten minutes.
