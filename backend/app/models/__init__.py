"""SQLAlchemy models.

Importing this package registers every table on `Base.metadata`. Alembic's env and any test
that builds the schema import from here so nothing is missed.
"""

from app.models.base import Base
from app.models.company import Company, CompanyIdentifier, FiscalCalendar
from app.models.document import Document, DocumentChunk, Filing
from app.models.earnings import EarningsBrief, EarningsEvent
from app.models.financial import (
    CorporateAction,
    FinancialFact,
    FinancialMetric,
    MetricGap,
    PriceHistory,
)
from app.models.governance import ExecCompFact
from app.models.guidance import GuidanceItem, GuidanceOutcome
from app.models.news import InsiderFiling, InsiderTransaction, InstitutionalHolding, News
from app.models.ops import (
    DataFreshness,
    DataQualityIssue,
    EvalResult,
    EvalRun,
    IngestionDeadLetter,
    IngestionRun,
    Job,
    LlmCall,
    RetrievalLog,
)
from app.models.peers import PeerSet, PeerSetMember, ValuationHistory
from app.models.redflag import RedFlag
from app.models.research import ClaimVerification, ResearchReport, ResearchSource
from app.models.thesis import Thesis, ThesisEvent, ThesisKpi, ThesisRevision
from app.models.user import (
    Alert,
    AuthToken,
    ChatMessage,
    ChatSession,
    Notification,
    RefreshToken,
    ReportFeedback,
    User,
    Watchlist,
    WatchlistItem,
)

__all__ = [
    "Alert",
    "AuthToken",
    "Base",
    "ChatMessage",
    "ChatSession",
    "ClaimVerification",
    "Company",
    "CompanyIdentifier",
    "CorporateAction",
    "DataFreshness",
    "DataQualityIssue",
    "Document",
    "DocumentChunk",
    "EarningsBrief",
    "EarningsEvent",
    "EvalResult",
    "EvalRun",
    "ExecCompFact",
    "Filing",
    "FinancialFact",
    "FinancialMetric",
    "FiscalCalendar",
    "GuidanceItem",
    "GuidanceOutcome",
    "IngestionDeadLetter",
    "IngestionRun",
    "InsiderFiling",
    "InsiderTransaction",
    "InstitutionalHolding",
    "Job",
    "LlmCall",
    "MetricGap",
    "News",
    "Notification",
    "PeerSet",
    "PeerSetMember",
    "PriceHistory",
    "RedFlag",
    "RefreshToken",
    "ReportFeedback",
    "ResearchReport",
    "ResearchSource",
    "RetrievalLog",
    "Thesis",
    "ThesisEvent",
    "ThesisKpi",
    "ThesisRevision",
    "User",
    "ValuationHistory",
    "Watchlist",
    "WatchlistItem",
]
