"""Top-level RAG retrieval pipeline (RAG-001, §16.1).

Orchestrates: classify intent → rewrite/decompose → route (structured vs documents) → retrieve →
assemble context → log. Its contract with Phase 3 is a `RetrievalResult`: ranked evidence with
backend-issued source IDs, scores, and metadata, plus a sufficiency signal (it never generates an
answer — that is Phase 3a/3b/3c). Out-of-scope and advice questions abstain before any retrieval.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.finance.concept_map import load_concept_map
from app.models import Company
from app.observability.metrics import record_retrieval_score
from app.observability.tracing import span
from app.rag.assembly import assemble_context
from app.rag.intent import classify_intent
from app.rag.prices import is_price_question, price_day
from app.rag.retrieval import retrieve_evidence
from app.rag.rewrite import rewrite_query
from app.rag.tools import ToolRunner
from app.rag.types import Evidence, Intent, RetrievalResult, RewrittenQuery
from app.repositories import companies as company_repo
from app.repositories import fiscal as fiscal_repo
from app.repositories import prices as price_repo
from app.repositories import retrieval_logs as log_repo

_ABSTAIN_INTENTS = {Intent.OUT_OF_SCOPE, Intent.OUT_OF_SCOPE_ADVICE}

# Map question phrasing → canonical `financial_metrics.metric_name` for routing (RAG-030).
_METRIC_LEXICON: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (re.compile(r"\bgross margin\b", re.I), ("gross_margin",)),
    (re.compile(r"\bgross profit\b", re.I), ("gross_profit",)),
    (re.compile(r"\boperating margin\b", re.I), ("operating_margin",)),
    (re.compile(r"\bnet margin\b", re.I), ("net_margin",)),
    # Plain "margins": the three margins together, after the specific ones.
    (re.compile(r"\bmargins?\b", re.I), ("gross_margin", "operating_margin", "net_margin")),
    (re.compile(r"\boperating income\b", re.I), ("operating_income",)),
    (re.compile(r"\b(free cash flow|fcf)\b", re.I), ("free_cash_flow",)),
    (re.compile(r"\bebitda\b", re.I), ("ebitda",)),
    (re.compile(r"\b(capex|capital (expenditures?|spending))\b", re.I), ("capex",)),
    # Before net income, which "earnings" in "earnings per share" would otherwise match.
    (re.compile(r"\b((diluted )?eps|(diluted )?earnings per share)\b", re.I), ("eps_diluted",)),
    (re.compile(r"\b(net income|earnings|profit)\b", re.I), ("net_income",)),
    (re.compile(r"\b(revenue|sales|top line)\b", re.I), ("revenue",)),
]
_TREND_YEARS = 5  # "how did margins trend?" with no stated period: the last five fiscal years
_TREND_WORD = re.compile(r"\b(trend\w*|over time|history|recent (fiscal )?years)\b", re.I)


# "How has revenue grown over three years?" asks for stored figures; "why did it grow?" does not.
_WHY = re.compile(r"\b(why|drove|drive[sn]?|driver|reason|attribut|because|explain)", re.I)


def _is_metric_trend(question: str, rewritten: RewrittenQuery) -> bool:
    """A stored metric over several fiscal years (or a "trend" with no period given), asked as
    "how", not "why" (RAG-030)."""
    years = rewritten.fiscal_years
    return (
        rewritten.is_over_time
        and (len(years) > 1 or (not years and bool(_TREND_WORD.search(question))))
        and bool(_extract_metrics(question))
        and not _WHY.search(question)
    )


_GROWTH_WORD = re.compile(r"\b(gr[eo]w\w*|growth)\b", re.I)


def _all_metrics(question: str) -> list[str]:
    """Every metric a question names, in the question's order. A matched phrase is consumed, so
    "gross margin" is not also read as plain "margins", nor "earnings per share" as "earnings"."""
    found: list[tuple[int, str]] = []
    for pattern, names in _METRIC_LEXICON:
        match = pattern.search(question)
        if match:
            question = pattern.sub(lambda m: " " * len(m[0]), question)  # keeps positions
            found += [(match.start(), n) for n in names if n not in {f for _, f in found}]
    return [name for _, name in sorted(found)]


def _growth_answer(
    session: Session, *, ticker: str, metrics: list[str], end: int
) -> tuple[list[str], list[str], list[dict[str, object]]]:
    """Each metric's growth into FY`end`, from the finance layer, cited by its growth ID."""
    runner = ToolRunner(session, max_calls=len(metrics))
    blocks: list[str] = []
    source_ids: list[str] = []
    for name in metrics:
        result = runner.call(
            "calculate_growth",
            ticker=ticker,
            metric=name,
            period_1=f"FY{end - 1}",
            period_2=f"FY{end}",
        )
        if result.get("value") is not None:
            sid = f"derived:{ticker}:{name}_yoy:FY{end - 1}-FY{end}"  # resolver recomputes it
            blocks.append(
                f"[metric] {name} growth FY{end} = {result['value']} ratio (source_id={sid})"
            )
            source_ids.append(sid)
    return blocks, source_ids, [{"tool": c.name, "latency_ms": c.latency_ms} for c in runner.log]


# Words that frame a question but name nothing to find: every word counts in keyword ranking and
# the lexical reranker, so "management" and the company's own name (in nearly every passage of its
# own filings) outranked the passage that answers "how did management characterize capex?".
_FRAME_WORDS = (
    r"how|did|does|do|what|why|explain|tell|about|management|say|said|says|"
    r"characteri[sz]e[ds]?|describe[ds]?|discuss(?:e[ds])?|comment(?:ed|s)?"
)
_LEGAL_SUFFIX = {"inc", "corp", "corporation", "co", "company", "ltd", "plc", "holdings", "the"}


def _keyword_noise(company: Company) -> re.Pattern[str]:
    """Frame words plus the company's own ticker and name words, possessive included (ADR-0067)."""
    words = {w for w in re.findall(r"[a-z0-9]+", company.name.lower()) if w not in _LEGAL_SUFFIX}
    names = "|".join(re.escape(w) for w in sorted({company.ticker.lower(), *words}))
    return re.compile(rf"\b(?:{_FRAME_WORDS}|{names})(?:['\u2019]s)?\b", re.I)


def _extract_metrics(question: str) -> tuple[str, ...]:
    for pattern, names in _METRIC_LEXICON:
        if pattern.search(question):
            return names
    return ()


def _structured_answer(
    session: Session, *, ticker: str, metrics: tuple[str, ...], years: list[int]
) -> tuple[list[str], list[str], list[dict[str, object]]]:
    """Answer a pure metric question from `financial_metrics` → (blocks, ids, tool_trace)."""
    if not metrics or not years:
        # No resolvable metric or period → caller abstains rather than guessing (RAG-018).
        return [], [], []
    # Over several years, revenue also brings its stored year-on-year growth (from the second year).
    with_growth = metrics == ("revenue",) and len(years) > 1
    runner = ToolRunner(session, max_calls=len(years) * (len(metrics) + with_growth))
    blocks: list[str] = []
    source_ids: list[str] = []
    for index, period in enumerate(f"FY{y}" for y in years):
        names = [*metrics, "yoy_growth"] if with_growth and index > 0 else list(metrics)
        for name in names:
            result = runner.call("get_financial_metric", ticker=ticker, metric=name, period=period)
            if result.get("value") is not None:
                blocks.append(
                    f"[metric] {name} {period} = {result['value']} {result.get('unit', '')} "
                    f"(source_id={result['source_ids'][0] if result['source_ids'] else 'n/a'})"
                )
                source_ids.extend(result["source_ids"])
    trace = [{"tool": c.name, "latency_ms": c.latency_ms} for c in runner.log]
    return blocks, source_ids, trace


# Form 4 trading by the company's own people (ADR-0081): filings hold none of it, so document search
# could only miss. "Insider" or "Form 4" is enough; otherwise a person, a trading verb and shares or
# stock must all appear, in any order ("buyback" is not "buy").
_INSIDER_WORD = re.compile(r"\binsiders?\b|\bform 4s?\b", re.IGNORECASE)
_INSIDER_PARTS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(who|executives?|officers?|directors?|ceo|cfo|founders?|management)\b",
        r"\b(b(ought|uy(ing|s)?)|s(old|ell(ing|s)?)|purchas(e[ds]?|ing))\b",
        r"\b(shares?|stock)\b",
    )
]


def is_insider_question(question: str) -> bool:
    return bool(_INSIDER_WORD.search(question)) or all(p.search(question) for p in _INSIDER_PARTS)


def _insider_answer(
    session: Session, company: Company, question: str, rewritten: RewrittenQuery
) -> tuple[RetrievalResult, float]:
    """The stored Form 4 trades of the 12 months to the latest one, cited as `insider:T:DATE`."""
    runner = ToolRunner(session, max_calls=1)
    found = runner.call("get_insider_transactions", ticker=company.ticker)
    source_ids: list[str] = found["source_ids"]
    blocks = [f"[insiders] {found['text']} (source_id={source_ids[0]})"] if source_ids else []
    assembled = assemble_context(
        intent=Intent.FINANCIAL_METRIC, evidence=[], structured_blocks=blocks
    )
    result = RetrievalResult(
        question=question,
        intent=Intent.FINANCIAL_METRIC,
        rewritten=rewritten,
        evidence=[],
        structured_source_ids=source_ids,
        assembled_context=assembled.context_block,
        sufficient=bool(source_ids),
        abstain_reason=None if source_ids else "no_insider_data",
        tool_trace=[{"tool": c.name, "latency_ms": c.latency_ms} for c in runner.log],
    )
    return result, 1.0 if source_ids else 0.0


_QUARTERLY = re.compile(r"\b(10-?q|quarter\w*)\b", re.IGNORECASE)


def _diff_answer(
    session: Session, company: Company, question: str, rewritten: RewrittenQuery
) -> tuple[RetrievalResult, float]:
    """What changed since the prior filing, from the deterministic filing diff (ADR-0082)."""
    filing_type = "10-Q" if _QUARTERLY.search(question) else "10-K"
    runner = ToolRunner(session, max_calls=1)
    found = runner.call("get_filing_diff", ticker=company.ticker, filing_type=filing_type)
    source_ids: list[str] = found["source_ids"]
    blocks = [f"[filing diff] {found['text']} (source_id={source_ids[0]})"] if source_ids else []
    assembled = assemble_context(intent=Intent.FILING_DIFF, evidence=[], structured_blocks=blocks)
    result = RetrievalResult(
        question=question,
        intent=Intent.FILING_DIFF,
        rewritten=rewritten,
        evidence=[],
        structured_source_ids=source_ids,
        assembled_context=assembled.context_block,
        sufficient=bool(source_ids),
        abstain_reason=None if source_ids else "no_filing_pair",
        tool_trace=[{"tool": c.name, "latency_ms": c.latency_ms} for c in runner.log],
    )
    return result, 1.0 if source_ids else 0.0


def _price_answer(
    session: Session, company: Company, question: str, rewritten: RewrittenQuery
) -> tuple[RetrievalResult, float]:
    """The asked-for trading day's bar (or the last one before it), cited as `price:T:DATE`."""
    latest = price_repo.bar_on_or_before(session, company_id=company.id, day=date.max)
    bar = None
    if latest is not None:
        try:
            day = price_day(question, latest=latest.date, today=datetime.now(UTC).date())
        except ValueError:
            day = None  # an impossible date ("Feb 30"): abstain rather than answer another day
        if day is not None:
            bar = price_repo.bar_on_or_before(session, company_id=company.id, day=day)
    source_ids = [f"price:{company.ticker}:{bar.date.isoformat()}"] if bar else []
    blocks = (
        [f"[price] {company.ticker} {bar.date.isoformat()} (source_id={source_ids[0]})"]
        if bar
        else []
    )
    assembled = assemble_context(
        intent=Intent.FINANCIAL_METRIC, evidence=[], structured_blocks=blocks
    )
    result = RetrievalResult(
        question=question,
        intent=Intent.FINANCIAL_METRIC,
        rewritten=rewritten,
        evidence=[],
        structured_source_ids=source_ids,
        assembled_context=assembled.context_block,
        sufficient=bool(bar),
        abstain_reason=None if bar else "no_price_data",
        tool_trace=[{"tool": "get_stock_history", "latency_ms": None}],
    )
    return result, 1.0 if bar else 0.0


def run_retrieval(
    session: Session,
    *,
    question: str,
    ticker: str,
    request_id: str | None = None,
    settings: Settings | None = None,
) -> RetrievalResult:
    """Run the full retrieval pipeline for one question against one company (§16.1).

    Wrapped in an OTel span (OBS-001, ADR-0021) carrying `company`; `intent` is added once known
    so the full "life of a question" (API → retrieval → LLM → citation validator) is traceable by
    `request_id` even though intent classification happens inside the pipeline, not before it.
    """
    with span("rag.run_retrieval", tracer_name=__name__, attributes={"company": ticker}) as sp:
        result = _run_retrieval(
            session, question=question, ticker=ticker, request_id=request_id, settings=settings
        )
        sp.set_attribute("intent", result.intent.value)
        return result


def _run_retrieval(
    session: Session,
    *,
    question: str,
    ticker: str,
    request_id: str | None,
    settings: Settings | None,
) -> RetrievalResult:
    settings = settings or get_settings()
    started = time.monotonic()
    intent_res = classify_intent(question)
    intent = intent_res.intent

    empty_rewrite = RewrittenQuery(original=question, expanded=question)

    def _log(result: RetrievalResult, top_score: float) -> RetrievalResult:
        latency_ms = int((time.monotonic() - started) * 1000)
        log_repo.record_retrieval(
            session,
            query=question,
            intent=result.intent.value,
            top_k=len(result.evidence),
            scores={
                "intent_confidence": intent_res.confidence,
                "intent_rule": intent_res.rule,
                "top_score": top_score,
                "sufficient": result.sufficient,
            },
            latency_ms=latency_ms,
            chunk_ids=[e.source_id for e in result.evidence] + result.structured_source_ids,
            request_id=request_id,
        )
        record_retrieval_score(intent=result.intent.value, top_score=top_score)
        return result

    # Out-of-scope / advice: abstain before any retrieval (RAG-040, §16.2).
    if intent in _ABSTAIN_INTENTS:
        reason = "out_of_scope_advice" if intent == Intent.OUT_OF_SCOPE_ADVICE else "out_of_scope"
        return _log(
            RetrievalResult(
                question=question,
                intent=intent,
                rewritten=empty_rewrite,
                evidence=[],
                sufficient=False,
                abstain_reason=reason,
            ),
            0.0,
        )

    company = company_repo.get_by_ticker(session, ticker)
    if company is None:
        return _log(
            RetrievalResult(
                question=question,
                intent=intent,
                rewritten=empty_rewrite,
                evidence=[],
                sufficient=False,
                abstain_reason="unknown_company",
            ),
            0.0,
        )

    # DR-042: a metric N/A for the sector (a bank's gross margin) is declined, never explained
    # from documents. Plain "margins" still applies to a bank through net margin.
    named = _extract_metrics(question)
    cmap = load_concept_map(ticker=company.ticker, cik=company.cik, sector=company.sector)
    if named and not any(cmap.applies(m) for m in named):
        return _log(
            RetrievalResult(
                question=question,
                intent=intent,
                rewritten=empty_rewrite,
                evidence=[],
                sufficient=False,
                abstain_reason="not_applicable_sector",
                not_applicable=named,
            ),
            0.0,
        )

    fiscal_years = fiscal_repo.get_fiscal_years(session, company_id=company.id)
    rewritten = rewrite_query(question, intent=intent, available_fiscal_years=fiscal_years)

    # Insider trading is answered from stored Form 4s (ADR-0081); before prices, since "at what
    # price did insiders sell?" is about the trades.
    if is_insider_question(question):
        return _log(*_insider_answer(session, company, question, rewritten))

    # "What changed in the 10-K?" is answered from the filing diff, not passages (ADR-0082). A
    # named metric ("what changed in margins?") is classified FINANCIAL_METRIC before this.
    if intent == Intent.FILING_DIFF:
        return _log(*_diff_answer(session, company, question, rewritten))

    # A stock-price question is answered from stored daily bars (ADR-0054).
    if is_price_question(question):
        return _log(*_price_answer(session, company, question, rewritten))

    # "Did revenue grow faster than net income?": two or more stored flows' growth, compared from
    # structured data, never from documents or model arithmetic (RAG-030, ADR-0066).
    growing = [m for m in _all_metrics(question) if not m.endswith("_margin")]
    if (
        len(growing) > 1
        and fiscal_years
        and _GROWTH_WORD.search(question)
        and not _WHY.search(question)
    ):
        end = (rewritten.fiscal_years or sorted(fiscal_years))[-1]
        blocks, source_ids, trace = _growth_answer(session, ticker=ticker, metrics=growing, end=end)
        assembled = assemble_context(intent=intent, evidence=[], structured_blocks=blocks)
        result = RetrievalResult(
            question=question,
            intent=intent,
            rewritten=rewritten,
            evidence=[],
            structured_source_ids=source_ids,
            assembled_context=assembled.context_block,
            sufficient=bool(source_ids),
            abstain_reason=None if source_ids else "no_structured_metric",
            tool_trace=trace,
        )
        return _log(result, 1.0 if source_ids else 0.0)

    # RAG-030: a pure metric lookup, or a stored metric's trend over several years, is answered
    # from structured data, never via document search.
    trend = _is_metric_trend(question, rewritten)
    if intent == Intent.FINANCIAL_METRIC or trend:
        # A lookup with no period means the latest fiscal year; a trend, the last five.
        default = sorted(fiscal_years)[-_TREND_YEARS:] if trend else sorted(fiscal_years)[-1:]
        years = rewritten.fiscal_years or default
        blocks, source_ids, trace = _structured_answer(
            session, ticker=ticker, metrics=_extract_metrics(question), years=years
        )
        assembled = assemble_context(intent=intent, evidence=[], structured_blocks=blocks)
        sufficient = bool(source_ids)
        result = RetrievalResult(
            question=question,
            intent=intent,
            rewritten=rewritten,
            evidence=[],
            structured_source_ids=source_ids,
            assembled_context=assembled.context_block,
            sufficient=sufficient,
            abstain_reason=None if sufficient else "no_structured_metric",
            tool_trace=trace,
        )
        return _log(result, 1.0 if sufficient else 0.0)

    # Document intents: hybrid retrieval → fusion → rerank → assemble.
    outcome = retrieve_evidence(
        session,
        company_id=company.id,
        rewritten=rewritten,
        settings=settings,
        keyword_noise=_keyword_noise(company),
    )
    evidence: list[Evidence] = outcome.evidence
    assembled = assemble_context(intent=intent, evidence=evidence, structured_blocks=[])
    result = RetrievalResult(
        question=question,
        intent=intent,
        rewritten=rewritten,
        evidence=evidence,
        assembled_context=assembled.context_block,
        sufficient=outcome.sufficient,
        abstain_reason=None if outcome.sufficient else "insufficient_evidence",
        tool_trace=[{"tool": "search_company_documents", "latency_ms": None}],
    )
    return _log(result, outcome.top_score)
