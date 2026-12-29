"""Shared data structures, configuration loader, and module protocols for tg-scout radar.

All parallel workers import types and constants from this contract module so that
storage, external fetchers (Reddit/GitHub/RSS), MTProto scout service, scoring/router client,
LLM filter, aiogram 3 bot, and tests integrate cleanly without circular dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
from typing import Any, Literal, Protocol, Sequence
import urllib.parse

BASE_DIR: Path = Path(__file__).resolve().parent
DEFAULT_ENV_PATH: Path = BASE_DIR / ".env"
DEFAULT_DB_PATH: Path = BASE_DIR / "leads.db"

DEFAULT_SESSION_NAME: str = "tg_scout_readonly"
DEFAULT_ROUTER_URL: str = "http://127.0.0.1:4000"
DEFAULT_ROUTER_MODEL: str = "gemini-3.5-flash-lite"
DEFAULT_LLM_FILTER_MODEL: str = "gemini-3.5-flash-lite"
DEFAULT_FILTER_TPM_LIMIT: int = 250000
DEFAULT_LLM_CONCURRENCY: int = 2
DEFAULT_LLM_BATCH_SIZE: int = 8
DEFAULT_MAX_POST_AGE_HOURS: int = 48
DEFAULT_MIN_SCORE: int = 75
DEFAULT_FETCH_LIMIT: int = 60
DEFAULT_CONTENT_DEDUP_HOURS: int = 72
DEFAULT_MIN_POST_CHARS: int = 30
DEFAULT_MAX_POST_CHARS: int = 1500
DEFAULT_DISCOVERY_INTERVAL_SEC: int = 3600
DEFAULT_POLL_INTERVAL_SEC: int = 300
DEFAULT_EXTERNAL_POLL_INTERVAL_SEC: int = 180
DEFAULT_LOOKBACK_DAYS: int = 14
DEFAULT_MESSAGES_LIMIT: int = 200
DEFAULT_CHANNELS: tuple[str, ...] = (
    "itmankz",
    "freelance_chat_it",
    "kzfreelance",
    "web3hiring",
    "program_job",
    "freelancetaverna",
    "vakansii_tehspecialists",
    "freeworkfeed",
    "job_python",
    "normrabota",
    "remoteit",
    "cryptojobslist",
)

# External freelance & crypto-bounty radar defaults
DEFAULT_REDDIT_SUBREDDITS: tuple[str, ...] = (
    "forhire",
    "slavelabour",
    "DoneDirtCheap",
    "Jobs4Bitcoins",
    "freelance_forhire",
)
# Each GitHub Search query intentionally uses <= 4 boolean OR operators and < 200 chars
# to stay safely within GitHub Search API limits (max 5 boolean operators, 256 chars).
DEFAULT_GITHUB_QUERIES: tuple[str, ...] = (
    'is:issue is:open ("bounty" OR "reward") (python OR golang OR android OR telegram)',
    'is:issue is:open ("usdt" OR "usdc" OR "btc" OR "crypto") bounty',
    'is:issue is:open ("ton" OR "telegram" OR "solana") ("bounty" OR "reward")',
    'is:issue is:open ("opire.dev" OR "Escrowed") (USDC OR USDT OR "$")',
)
DEFAULT_GITHUB_REPOS: tuple[str, ...] = (
    "ton-society/grants-and-bounties",
)
DEFAULT_RSS_FEEDS: tuple[str, ...] = (
    "https://hn.algolia.com/api/v1/search_by_date?query=%22SEEKING+FREELANCER%22&tags=comment&hitsPerPage=20",
    "https://cryptojobslist.com/rss",
    "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    "https://remoteok.com/api?tag=dev",
    "https://remotive.com/api/remote-jobs?category=software-dev&limit=25",
)
DEFAULT_SUPERTEAM_TARGETS: tuple[str, ...] = ("bounty",)
DEFAULT_TG_WEB_CHANNELS: tuple[str, ...] = (
    "web3hiring",
    "kzfreelance",
    "program_job",
    "freelancetaverna",
    "vakansii_tehspecialists",
    "freeworkfeed",
    "job_python",
    "normrabota",
    "remoteit",
    "cryptojobslist",
)
DEFAULT_REDDIT_LIMIT: int = 25
DEFAULT_GITHUB_LIMIT: int = 25
DEFAULT_RSS_LIMIT: int = 30
DEFAULT_SUPERTEAM_LIMIT: int = 30
DEFAULT_TG_WEB_LIMIT: int = 25
DEFAULT_REDDIT_MAX_AGE_HOURS: int = 24
DEFAULT_GITHUB_MAX_AGE_HOURS: int = 168
DEFAULT_RSS_MAX_AGE_HOURS: int = 48
DEFAULT_SUPERTEAM_MAX_AGE_HOURS: int = 336
DEFAULT_TG_WEB_MAX_AGE_HOURS: int = 48
DEFAULT_REDDIT_USER_AGENT: str = "linux:tg-scout-radar:v2.0 (by /u/tg_scout_reader)"
DEFAULT_MIN_BUDGET_USD: float = 30.0
DEFAULT_MIN_HOURLY_USD: float = 15.0

_HASH_URL_RE = re.compile(r"(?:https?://\S+|(?:www\.)?t(?:elegram)?\.me/\S+)", re.IGNORECASE)
_HASH_WS_RE = re.compile(r"\s+")
_CANONICAL_TAG_RE = re.compile(
    r"(?:\[\s*(?:hiring|task|paid|bounty|for\s*hire|offer|offering|meta|serious|urgent|crypto|btc|usdt|x-?post[^\]]*)\s*\]"
    r"|\(\s*(?:hiring|task|paid|bounty|x-?post[^)]*)\s*\))",
    re.IGNORECASE,
)
_CANONICAL_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_TOKEN_RE = re.compile(r"[a-zа-яё0-9]{3,}", re.IGNORECASE)
_SUBREDDIT_RE = re.compile(r"^[a-z0-9_]{2,32}$")
_REDDIT_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.|old\.|new\.|np\.)?reddit\.com/r/([A-Za-z0-9_]{2,32})(?:/.*|\?.*|#.*)?$",
    re.IGNORECASE,
)
_GITHUB_REPO_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:/.*|\?.*|#.*)?$",
    re.IGNORECASE,
)

_DEDUP_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "you",
        "your",
        "are",
        "have",
        "will",
        "can",
        "need",
        "want",
        "looking",
        "someone",
        "hiring",
        "task",
        "paid",
        "pay",
        "paying",
        "job",
        "work",
        "project",
        "please",
        "hello",
        "hey",
        "budget",
        "price",
        "rate",
        "about",
        "into",
        "more",
        "some",
        "just",
        "like",
        "very",
        "must",
        "should",
        "would",
        "could",
        "also",
        "here",
        "there",
        "their",
        "they",
        "them",
        "what",
        "when",
        "where",
        "which",
        "who",
        "how",
        "any",
        "all",
        "our",
        "out",
        "not",
        "but",
        "was",
        "were",
        "been",
        "has",
        "had",
        "its",
        "send",
        "message",
        "comment",
        "below",
        "для",
        "нужен",
        "нужна",
        "нужно",
        "нужны",
        "требуется",
        "ищу",
        "ищем",
        "привет",
        "добрый",
        "день",
        "здравствуйте",
        "есть",
        "или",
        "что",
        "как",
        "это",
        "все",
        "под",
        "при",
        "без",
        "оплата",
        "бюджет",
        "заказ",
        "задача",
        "проект",
        "срочно",
        "пишите",
        "писать",
    }
)

LeadStatus = Literal["new", "applied", "skipped"]
STATUS_NEW: LeadStatus = "new"
STATUS_APPLIED: LeadStatus = "applied"
STATUS_SKIPPED: LeadStatus = "skipped"
VALID_STATUSES: frozenset[str] = frozenset({STATUS_NEW, STATUS_APPLIED, STATUS_SKIPPED})

SourceType = Literal["telegram", "reddit", "github", "rss", "superteam", "tg_web"]
SOURCE_TELEGRAM: SourceType = "telegram"
SOURCE_REDDIT: SourceType = "reddit"
SOURCE_GITHUB: SourceType = "github"
SOURCE_RSS: SourceType = "rss"
SOURCE_SUPERTEAM: SourceType = "superteam"
SOURCE_TG_WEB: SourceType = "tg_web"
VALID_SOURCES: frozenset[str] = frozenset(
    {
        SOURCE_TELEGRAM,
        SOURCE_REDDIT,
        SOURCE_GITHUB,
        SOURCE_RSS,
        SOURCE_SUPERTEAM,
        SOURCE_TG_WEB,
    }
)
EXTERNAL_SOURCE_TYPES: tuple[SourceType, ...] = (
    SOURCE_REDDIT,
    SOURCE_GITHUB,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
)


def normalize_chat_id(chat_id: str | int) -> str:
    """Normalize Telegram channel username, t.me link, numeric ID, or external source key.

    Examples:
        "@ItManKz" -> "itmankz"
        "https://t.me/s/ItManKz/12" -> "itmankz"
        "itmankz" -> "itmankz"
        "reddit:forhire" -> "reddit:forhire"
        -1001234567890 -> "-1001234567890"
    """
    raw = str(chat_id).strip()
    if not raw:
        return ""
    lower = raw.lower()
    for prefix in (
        "https://t.me/s/",
        "http://t.me/s/",
        "https://www.t.me/s/",
        "http://www.t.me/s/",
        "https://telegram.me/s/",
        "http://telegram.me/s/",
        "https://t.me/",
        "http://t.me/",
        "https://www.t.me/",
        "http://www.t.me/",
        "https://telegram.me/",
        "http://telegram.me/",
        "t.me/s/",
        "t.me/",
        "telegram.me/s/",
        "telegram.me/",
    ):
        if lower.startswith(prefix):
            raw = raw[len(prefix) :]
            raw = raw.split("?", 1)[0].split("#", 1)[0].split("/", 1)[0].strip()
            break
    if raw.startswith("@"):
        raw = raw[1:].strip()
    return raw.lower()


def stable_external_message_id(external_id: str) -> int:
    """Derive a deterministic 56-bit positive integer message_id for external items."""
    digest = hashlib.blake2b((external_id or "").encode("utf-8"), digest_size=7).digest()
    val = int.from_bytes(digest, "big")
    return val if val > 0 else 1


def normalize_source_target(source_type: SourceType | str, target: str) -> str:
    """Validate and canonicalize a target string for external and telegram sources."""
    stype = str(source_type or "").strip().lower()
    raw = (target or "").strip()
    if not raw:
        return ""

    if stype in (SOURCE_TELEGRAM, SOURCE_TG_WEB):
        return normalize_chat_id(raw)

    if stype == SOURCE_REDDIT:
        m = _REDDIT_URL_RE.match(raw)
        if m:
            sub = m.group(1).lower()
        else:
            cleaned = raw.strip().strip("/")
            if cleaned.lower().startswith("r/"):
                cleaned = cleaned[2:]
            cleaned = cleaned.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
            sub = cleaned.lower()
        return sub if _SUBREDDIT_RE.match(sub) else ""

    if stype == SOURCE_GITHUB:
        m = _GITHUB_REPO_URL_RE.match(raw)
        if m:
            repo = m.group(1).removesuffix(".git")
            return repo
        cleaned = _HASH_WS_RE.sub(" ", raw).strip()
        if not cleaned or len(cleaned) > 256:
            return ""
        return cleaned

    if stype == SOURCE_RSS:
        if any(ch.isspace() for ch in raw):
            return ""
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return ""
        return raw

    if stype == SOURCE_SUPERTEAM:
        low = raw.lower().strip("/")
        if low in ("bounty", "bounties"):
            return "bounty"
        if low in ("project", "projects"):
            return "project"
        if low in ("all", "any", "listings"):
            return "all"
        if low.startswith(("http://", "https://")):
            parsed = urllib.parse.urlsplit(raw)
            if parsed.hostname and "superteam.fun" in parsed.hostname.lower():
                return raw
        return ""

    return ""


def normalize_author(author: str | None, source_type: SourceType | str = "") -> str:
    """Normalize an author/sender handle into a stable lowercase key for dedup & muting."""
    if not author:
        return ""
    cleaned = str(author).strip()
    if not cleaned:
        return ""
    low = cleaned.lower()
    if ":" in low:
        prefix, rest = low.split(":", 1)
        if prefix in VALID_SOURCES:
            low = rest.strip()
            if not source_type:
                source_type = prefix
    if low.startswith("/u/"):
        low = low[3:]
    elif low.startswith("u/"):
        low = low[2:]
    low = low.lstrip("@").strip().strip("/")
    if not low or low in {"[deleted]", "[removed]", "deleted", "removed", "none", "unknown", "automoderator"}:
        return ""
    stype = str(source_type or "").strip().lower()
    if stype in VALID_SOURCES:
        return f"{stype}:{low}"
    return low


def compute_content_hash(text: str, *, max_chars: int = 250) -> str:
    """Compute a stable SHA-256 hash of normalized post text for cross-channel deduplication.

    Lowercases text, strips URLs, collapses whitespace, and hashes the first `max_chars` characters.
    """
    cleaned = _HASH_URL_RE.sub(" ", text or "")
    cleaned = _HASH_WS_RE.sub(" ", cleaned.lower()).strip()
    prefix = cleaned[: max(1, int(max_chars))]
    return hashlib.sha256(prefix.encode("utf-8")).hexdigest()


def compute_canonical_text_hash(text: str, *, max_chars: int = 250) -> str:
    """Compute a tag/markdown/punctuation-insensitive SHA-256 hash for cross-subreddit dedup."""
    cleaned = _HASH_URL_RE.sub(" ", text or "")
    cleaned = _CANONICAL_TAG_RE.sub(" ", cleaned)
    cleaned = _CANONICAL_PUNCT_RE.sub(" ", cleaned.lower())
    cleaned = _HASH_WS_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return ""
    prefix = cleaned[: max(1, int(max_chars))]
    return hashlib.sha256(prefix.encode("utf-8")).hexdigest()


def extract_dedup_fingerprint(text: str, *, max_tokens: int = 40) -> str:
    """Extract sorted unique significant lowercase tokens for fast Jaccard cross-post dedup."""
    cleaned = _HASH_URL_RE.sub(" ", text or "")
    cleaned = _CANONICAL_TAG_RE.sub(" ", cleaned)
    tokens: list[str] = []
    seen: set[str] = set()
    for tok in _TOKEN_RE.findall(cleaned.lower()):
        if tok in _DEDUP_STOPWORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.add(tok)
            tokens.append(tok)
            if len(tokens) >= max(5, int(max_tokens)):
                break
    tokens.sort()
    return " ".join(tokens)


def compute_token_jaccard(fp_a: str, fp_b: str) -> float:
    """Compute Jaccard similarity (0.0..1.0) between two space-delimited token fingerprints."""
    if not fp_a or not fp_b:
        return 0.0
    set_a = set(fp_a.split())
    set_b = set(fp_b.split())
    if not set_a or not set_b:
        return 0.0
    union = len(set_a | set_b)
    if union == 0:
        return 0.0
    return len(set_a & set_b) / union


def load_dotenv_file(path: Path = DEFAULT_ENV_PATH, *, override: bool = False) -> None:
    """Minimal zero-dependency .env loader."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if not key:
            continue
        if override or key not in os.environ:
            os.environ[key] = val


@dataclass(slots=True)
class Lead:
    """Normalized freelance order or bounty lead from Telegram, TG Web, Reddit, GitHub, Superteam, or RSS."""

    chat_id: str
    message_id: int
    text: str
    chat_title: str = ""
    msg_link: str = ""
    published_at: str = ""
    sender_username: str | None = None
    sender_id: int | None = None
    contact: str = "не указан"
    budget: str = "не указан"
    stack: list[str] = field(default_factory=list)
    relevance_score: int = 0
    status: LeadStatus = STATUS_NEW
    draft_reply: str = ""
    title: str = ""
    category: str = ""
    reason: str = ""
    is_kzt_payment: bool = False
    id: int | None = None
    created_at: str = ""
    source_type: SourceType = SOURCE_TELEGRAM
    source_key: str = ""
    external_id: str = ""
    author: str = ""
    is_crypto_payment: bool = False
    payment_methods: list[str] = field(default_factory=list)
    budget_usd: float | None = None
    language: str = ""

    def __post_init__(self) -> None:
        self.chat_id = normalize_chat_id(self.chat_id)
        self.message_id = int(self.message_id)
        if self.status not in VALID_STATUSES:
            raise ValueError(
                f"Invalid Lead.status: {self.status!r} (expected one of {sorted(VALID_STATUSES)})"
            )
        if self.source_type not in VALID_SOURCES:
            raise ValueError(
                f"Invalid Lead.source_type: {self.source_type!r} (expected one of {sorted(VALID_SOURCES)})"
            )
        if not self.source_key:
            self.source_key = self.chat_id
        self.relevance_score = max(0, min(100, int(self.relevance_score)))
        self.is_kzt_payment = bool(self.is_kzt_payment)
        self.is_crypto_payment = bool(self.is_crypto_payment)
        if not isinstance(self.stack, list):
            self.stack = list(self.stack)
        if not isinstance(self.payment_methods, list):
            self.payment_methods = list(self.payment_methods)
        if self.budget_usd is not None:
            try:
                val = float(self.budget_usd)
                self.budget_usd = max(0.0, val) if val == val else None
            except (TypeError, ValueError):
                self.budget_usd = None


@dataclass(slots=True)
class ExternalItem:
    """Normalized raw item fetched from Reddit, GitHub Issues, Superteam, TG Web, or an RSS/Atom feed."""

    source_type: SourceType
    source_key: str
    external_id: str
    title: str
    text: str
    body: str = ""
    url: str = ""
    published_at: str = ""
    author: str = ""
    contact: str = ""
    chat_title: str = ""
    flair: str = ""
    tags: list[str] = field(default_factory=list)
    budget_hint: str = ""
    is_crypto_hint: bool = False

    def __post_init__(self) -> None:
        if self.source_type not in VALID_SOURCES:
            raise ValueError(f"Invalid ExternalItem.source_type: {self.source_type!r}")
        if not isinstance(self.tags, list):
            self.tags = list(self.tags)
        self.is_crypto_hint = bool(self.is_crypto_hint)


@dataclass(slots=True)
class ExternalSource:
    """Configured or DB-persisted external source (subreddit, GitHub query/repo, RSS, Superteam, or TG Web)."""

    source_type: SourceType
    target: str
    label: str = ""
    is_active: bool = True
    notes: str = ""
    id: int | None = None
    created_at: str = ""
    last_checked_at: str = ""
    last_error: str = ""

    def __post_init__(self) -> None:
        if self.source_type not in VALID_SOURCES:
            raise ValueError(f"Invalid ExternalSource.source_type: {self.source_type!r}")
        normalized = normalize_source_target(self.source_type, self.target)
        if normalized:
            self.target = normalized
        if not self.label:
            if self.source_type == SOURCE_REDDIT and self.target:
                self.label = f"r/{self.target}"
            elif self.source_type == SOURCE_GITHUB and self.target:
                self.label = self.target[:48]
            elif self.source_type == SOURCE_RSS and self.target:
                parsed = urllib.parse.urlsplit(self.target)
                self.label = parsed.hostname or self.target[:48]
            elif self.source_type == SOURCE_SUPERTEAM and self.target:
                self.label = f"Superteam Earn ({self.target})"
            elif self.source_type == SOURCE_TG_WEB and self.target:
                self.label = f"@{self.target} (web)"
        self.is_active = bool(self.is_active)


@dataclass(slots=True)
class ExternalFetchResult:
    """Outcome of fetching a single ExternalSource."""

    source_type: SourceType
    target: str
    items: list[ExternalItem] = field(default_factory=list)
    error: str = ""


@dataclass(slots=True)
class LeadAnalysis:
    """Structured extraction & relevance scoring result produced by scoring.py."""

    budget: str = "не указан"
    stack: list[str] = field(default_factory=list)
    contact: str = "не указан"
    relevance_score: int = 0
    is_crypto_payment: bool = False
    is_kzt_payment: bool = False
    payment_methods: list[str] = field(default_factory=list)
    budget_usd: float | None = None
    is_hourly_budget: bool = False
    requires_legal_docs: bool = False
    legal_docs_reason: str = ""


@dataclass(slots=True)
class StorageStats:
    """Aggregated lead counts by status, source type, and payment type from SQLite storage."""

    total: int = 0
    new: int = 0
    applied: int = 0
    skipped: int = 0
    by_source: dict[str, int] = field(default_factory=dict)
    crypto_leads: int = 0
    kzt_leads: int = 0


@dataclass(slots=True)
class DiscoveredChannel:
    """Normalized Telegram channel/chat discovered for freelance order monitoring."""

    username: str
    url: str = ""
    title: str = ""
    source: str = "manual"
    subscribers: int = 0
    is_active: bool = True
    is_validated: bool = False
    notes: str = ""
    id: int | None = None
    discovered_at: str = ""
    last_checked_at: str = ""

    def __post_init__(self) -> None:
        self.username = normalize_chat_id(self.username)
        if self.username and not self.url:
            self.url = f"https://t.me/{self.username}"
        self.subscribers = max(0, int(self.subscribers or 0))
        self.is_active = bool(self.is_active)
        self.is_validated = bool(self.is_validated)


@dataclass(slots=True)
class PostFilterResult:
    """Decision and extracted metadata from the LLM post filtering pipeline."""

    is_order: bool
    relevance_score: int = 0
    title: str = ""
    budget: str = "не указан"
    stack: list[str] = field(default_factory=list)
    category: str = ""
    contact: str = "не указан"
    reason: str = ""
    rejected_by_prefilter: bool = False
    used_llm: bool = False
    used_fallback: bool = False
    estimated_tokens: int = 0
    is_kzt_payment: bool = False
    is_crypto_payment: bool = False
    payment_methods: list[str] = field(default_factory=list)
    budget_usd: float | None = None
    draft_reply: str = ""
    language: str = ""

    def __post_init__(self) -> None:
        self.is_order = bool(self.is_order)
        self.relevance_score = max(0, min(100, int(self.relevance_score)))
        self.is_kzt_payment = bool(self.is_kzt_payment)
        self.is_crypto_payment = bool(self.is_crypto_payment)
        if not isinstance(self.stack, list):
            self.stack = list(self.stack)
        if not isinstance(self.payment_methods, list):
            self.payment_methods = list(self.payment_methods)
        if self.budget_usd is not None:
            try:
                val = float(self.budget_usd)
                self.budget_usd = max(0.0, val) if val == val else None
            except (TypeError, ValueError):
                self.budget_usd = None


@dataclass(slots=True)
class DiscoveryReport:
    """Summary of a channel discovery and validation run."""

    candidates_found: int = 0
    validated_count: int = 0
    saved_channels: list[DiscoveredChannel] = field(default_factory=list)
    skipped_duplicates: int = 0
    rejected_count: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ScanReport:
    """Summary of a Telegram, external, or combined multi-source scan run."""

    scanned_chats: int = 0
    fetched_messages: int = 0
    matched_orders: int = 0
    new_leads: list[Lead] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    content_deduped: int = 0
    prefiltered_out: int = 0
    llm_checked: int = 0
    llm_rejected: int = 0
    scanned_sources: int = 0
    fetched_items: int = 0
    budget_rejected: int = 0
    legal_docs_rejected: int = 0
    author_muted: int = 0
    source_breakdown: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class BotConfig:
    """Runtime configuration loaded from .env / environment variables."""

    tg_api_id: int
    tg_api_hash: str
    tg_session_name: str = DEFAULT_SESSION_NAME
    bot_token: str = ""
    admin_chat_id: int = 0
    poll_interval_sec: int = DEFAULT_POLL_INTERVAL_SEC
    router_url: str = DEFAULT_ROUTER_URL
    router_model: str = DEFAULT_ROUTER_MODEL
    filter_model: str = DEFAULT_LLM_FILTER_MODEL
    filter_tpm_limit: int = DEFAULT_FILTER_TPM_LIMIT
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY
    llm_batch_size: int = DEFAULT_LLM_BATCH_SIZE
    max_post_age_hours: int = DEFAULT_MAX_POST_AGE_HOURS
    min_score: int = DEFAULT_MIN_SCORE
    fetch_limit: int = DEFAULT_FETCH_LIMIT
    content_dedup_hours: int = DEFAULT_CONTENT_DEDUP_HOURS
    llm_filter_enabled: bool = True
    discovery_enabled: bool = True
    discovery_interval_sec: int = DEFAULT_DISCOVERY_INTERVAL_SEC
    channels: tuple[str, ...] = DEFAULT_CHANNELS
    lookback_days: int = DEFAULT_LOOKBACK_DAYS
    messages_limit: int = DEFAULT_MESSAGES_LIMIT
    db_path: Path = DEFAULT_DB_PATH
    # Multi-source radar settings (all defaulted for full backward compatibility)
    telegram_enabled: bool = True
    reddit_enabled: bool = True
    github_enabled: bool = True
    rss_enabled: bool = True
    superteam_enabled: bool = True
    tg_web_enabled: bool = True
    reddit_subreddits: tuple[str, ...] = DEFAULT_REDDIT_SUBREDDITS
    reddit_limit: int = DEFAULT_REDDIT_LIMIT
    reddit_max_age_hours: int = DEFAULT_REDDIT_MAX_AGE_HOURS
    reddit_user_agent: str = DEFAULT_REDDIT_USER_AGENT
    github_queries: tuple[str, ...] = DEFAULT_GITHUB_QUERIES
    github_repos: tuple[str, ...] = DEFAULT_GITHUB_REPOS
    github_token: str = ""
    github_limit: int = DEFAULT_GITHUB_LIMIT
    github_max_age_hours: int = DEFAULT_GITHUB_MAX_AGE_HOURS
    github_include_assigned: bool = False
    rss_feeds: tuple[str, ...] = DEFAULT_RSS_FEEDS
    rss_limit: int = DEFAULT_RSS_LIMIT
    rss_max_age_hours: int = DEFAULT_RSS_MAX_AGE_HOURS
    superteam_targets: tuple[str, ...] = DEFAULT_SUPERTEAM_TARGETS
    superteam_limit: int = DEFAULT_SUPERTEAM_LIMIT
    superteam_max_age_hours: int = DEFAULT_SUPERTEAM_MAX_AGE_HOURS
    tg_web_channels: tuple[str, ...] = DEFAULT_TG_WEB_CHANNELS
    tg_web_limit: int = DEFAULT_TG_WEB_LIMIT
    tg_web_max_age_hours: int = DEFAULT_TG_WEB_MAX_AGE_HOURS
    min_budget_usd: float = DEFAULT_MIN_BUDGET_USD
    min_hourly_usd: float = DEFAULT_MIN_HOURLY_USD
    crypto_only_external: bool = False
    no_legal_docs_only: bool = True
    strict_platform_wall: bool = True
    us_usd_card_mode: bool = False
    auto_draft_enabled: bool = True
    external_poll_interval_sec: int = DEFAULT_EXTERNAL_POLL_INTERVAL_SEC

    @property
    def session_path(self) -> Path:
        """Path prefix for Kurigram Client(name=...) without '.session' suffix."""
        raw = self.tg_session_name.removesuffix(".session")
        p = Path(raw)
        return p if p.is_absolute() else (BASE_DIR / p)


def _parse_bool_env(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _parse_channels(raw: str) -> tuple[str, ...]:
    items: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = normalize_chat_id(part)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            items.append(cleaned)
    return tuple(items) if items else DEFAULT_CHANNELS


def _parse_csv_targets(
    raw: str,
    source_type: SourceType,
    *,
    delimiter: str = ",",
) -> tuple[str, ...]:
    items: list[str] = []
    seen: set[str] = set()
    for part in raw.split(delimiter):
        cleaned = normalize_source_target(source_type, part)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            items.append(cleaned)
    return tuple(items)


def load_bot_config(
    env_path: Path | None = DEFAULT_ENV_PATH,
    *,
    require_bot_credentials: bool = True,
    require_mtproto_credentials: bool = True,
) -> BotConfig:
    """Load and validate BotConfig from .env and current process environment."""
    if env_path is not None:
        load_dotenv_file(env_path)

    telegram_enabled = _parse_bool_env("TELEGRAM_ENABLED", True)

    raw_api_id = os.getenv("TG_API_ID", "").strip()
    api_hash = os.getenv("TG_API_HASH", "").strip()
    session_name = os.getenv("TG_SESSION_NAME", DEFAULT_SESSION_NAME).strip() or DEFAULT_SESSION_NAME

    if require_mtproto_credentials and telegram_enabled:
        if not raw_api_id or not api_hash or api_hash == "your_api_hash_here":
            raise ValueError("TG_API_ID and TG_API_HASH must be configured in .env")
    try:
        tg_api_id = int(raw_api_id) if raw_api_id else 0
    except ValueError as exc:
        raise ValueError(f"TG_API_ID must be an integer, got {raw_api_id!r}") from exc

    bot_token = os.getenv("BOT_TOKEN", "").strip()
    raw_admin_id = os.getenv("ADMIN_CHAT_ID", "").strip()

    if require_bot_credentials:
        if not bot_token or bot_token == "1234567890:AAExampleBotTokenHere":
            raise ValueError("BOT_TOKEN must be configured in .env")
        if not raw_admin_id:
            raise ValueError("ADMIN_CHAT_ID must be configured in .env")

    try:
        admin_chat_id = int(raw_admin_id) if raw_admin_id else 0
    except ValueError as exc:
        raise ValueError(f"ADMIN_CHAT_ID must be an integer, got {raw_admin_id!r}") from exc

    if require_bot_credentials and admin_chat_id == 0:
        raise ValueError("ADMIN_CHAT_ID cannot be 0")

    raw_poll = os.getenv("POLL_INTERVAL_SEC", str(DEFAULT_POLL_INTERVAL_SEC)).strip()
    try:
        poll_interval_sec = max(10, int(raw_poll))
    except ValueError as exc:
        raise ValueError(f"POLL_INTERVAL_SEC must be an integer, got {raw_poll!r}") from exc

    raw_ext_poll = os.getenv("EXTERNAL_POLL_INTERVAL_SEC", str(DEFAULT_EXTERNAL_POLL_INTERVAL_SEC)).strip()
    try:
        external_poll_interval_sec = max(30, int(raw_ext_poll)) if raw_ext_poll else DEFAULT_EXTERNAL_POLL_INTERVAL_SEC
    except ValueError as exc:
        raise ValueError(
            f"EXTERNAL_POLL_INTERVAL_SEC must be an integer, got {raw_ext_poll!r}"
        ) from exc

    router_url = os.getenv("ROUTER_URL", DEFAULT_ROUTER_URL).strip() or DEFAULT_ROUTER_URL
    router_model = os.getenv("ROUTER_MODEL", DEFAULT_ROUTER_MODEL).strip() or DEFAULT_ROUTER_MODEL
    filter_model = os.getenv("LLM_FILTER_MODEL", DEFAULT_LLM_FILTER_MODEL).strip() or DEFAULT_LLM_FILTER_MODEL

    raw_tpm = (
        os.getenv("FILTER_TPM_LIMIT", "").strip()
        or os.getenv("LLM_FILTER_TPM_LIMIT", str(DEFAULT_FILTER_TPM_LIMIT)).strip()
    )
    try:
        filter_tpm_limit = max(1000, int(raw_tpm)) if raw_tpm else DEFAULT_FILTER_TPM_LIMIT
    except ValueError as exc:
        raise ValueError(f"FILTER_TPM_LIMIT must be an integer, got {raw_tpm!r}") from exc

    raw_conc = os.getenv("LLM_CONCURRENCY", str(DEFAULT_LLM_CONCURRENCY)).strip()
    try:
        llm_concurrency = max(1, min(32, int(raw_conc))) if raw_conc else DEFAULT_LLM_CONCURRENCY
    except ValueError as exc:
        raise ValueError(f"LLM_CONCURRENCY must be an integer, got {raw_conc!r}") from exc

    raw_batch = os.getenv("LLM_BATCH_SIZE", str(DEFAULT_LLM_BATCH_SIZE)).strip()
    try:
        llm_batch_size = max(1, min(50, int(raw_batch))) if raw_batch else DEFAULT_LLM_BATCH_SIZE
    except ValueError as exc:
        raise ValueError(f"LLM_BATCH_SIZE must be an integer, got {raw_batch!r}") from exc

    raw_max_age = os.getenv("MAX_POST_AGE_HOURS", str(DEFAULT_MAX_POST_AGE_HOURS)).strip()
    try:
        max_post_age_hours = max(1, int(raw_max_age)) if raw_max_age else DEFAULT_MAX_POST_AGE_HOURS
    except ValueError as exc:
        raise ValueError(f"MAX_POST_AGE_HOURS must be an integer, got {raw_max_age!r}") from exc

    raw_min_score = os.getenv("MIN_SCORE", str(DEFAULT_MIN_SCORE)).strip()
    try:
        min_score = max(0, min(100, int(raw_min_score))) if raw_min_score else DEFAULT_MIN_SCORE
    except ValueError as exc:
        raise ValueError(f"MIN_SCORE must be an integer, got {raw_min_score!r}") from exc

    raw_fetch_limit = os.getenv("FETCH_LIMIT", str(DEFAULT_FETCH_LIMIT)).strip()
    try:
        fetch_limit = max(1, int(raw_fetch_limit)) if raw_fetch_limit else DEFAULT_FETCH_LIMIT
    except ValueError as exc:
        raise ValueError(f"FETCH_LIMIT must be an integer, got {raw_fetch_limit!r}") from exc

    raw_dedup_h = os.getenv("CONTENT_DEDUP_HOURS", str(DEFAULT_CONTENT_DEDUP_HOURS)).strip()
    try:
        content_dedup_hours = max(1, int(raw_dedup_h)) if raw_dedup_h else DEFAULT_CONTENT_DEDUP_HOURS
    except ValueError as exc:
        raise ValueError(f"CONTENT_DEDUP_HOURS must be an integer, got {raw_dedup_h!r}") from exc

    llm_filter_enabled = _parse_bool_env("LLM_FILTER_ENABLED", True)
    discovery_enabled = _parse_bool_env("DISCOVERY_ENABLED", True)

    raw_disc_interval = os.getenv("DISCOVERY_INTERVAL_SEC", str(DEFAULT_DISCOVERY_INTERVAL_SEC)).strip()
    try:
        discovery_interval_sec = (
            max(60, int(raw_disc_interval)) if raw_disc_interval else DEFAULT_DISCOVERY_INTERVAL_SEC
        )
    except ValueError as exc:
        raise ValueError(
            f"DISCOVERY_INTERVAL_SEC must be an integer, got {raw_disc_interval!r}"
        ) from exc

    raw_channels = os.getenv("SCOUT_CHANNELS", ",".join(DEFAULT_CHANNELS)).strip()
    channels = _parse_channels(raw_channels) if raw_channels else DEFAULT_CHANNELS

    raw_days = os.getenv("SCOUT_LOOKBACK_DAYS", str(DEFAULT_LOOKBACK_DAYS)).strip()
    lookback_days = max(1, int(raw_days)) if raw_days else DEFAULT_LOOKBACK_DAYS

    raw_limit = os.getenv("SCOUT_MESSAGES_LIMIT", str(DEFAULT_MESSAGES_LIMIT)).strip()
    messages_limit = max(1, int(raw_limit)) if raw_limit else DEFAULT_MESSAGES_LIMIT

    raw_db = os.getenv("SCOUT_DB_PATH", "").strip()
    if raw_db:
        db_p = Path(raw_db)
        db_path = db_p if db_p.is_absolute() else (BASE_DIR / db_p)
    else:
        db_path = DEFAULT_DB_PATH

    reddit_enabled = _parse_bool_env("REDDIT_ENABLED", True)
    github_enabled = _parse_bool_env("GITHUB_ENABLED", True)
    rss_enabled = _parse_bool_env("RSS_ENABLED", True)
    superteam_enabled = _parse_bool_env("SUPERTEAM_ENABLED", True)
    tg_web_enabled = _parse_bool_env("TG_WEB_ENABLED", True)

    raw_subs = os.getenv("REDDIT_SUBREDDITS")
    if raw_subs is None:
        reddit_subreddits = DEFAULT_REDDIT_SUBREDDITS
    elif raw_subs.strip():
        reddit_subreddits = _parse_csv_targets(raw_subs, SOURCE_REDDIT)
    else:
        reddit_subreddits = ()

    raw_r_limit = os.getenv("REDDIT_LIMIT", str(DEFAULT_REDDIT_LIMIT)).strip()
    reddit_limit = max(1, min(100, int(raw_r_limit))) if raw_r_limit else DEFAULT_REDDIT_LIMIT

    raw_r_age = os.getenv("REDDIT_MAX_AGE_HOURS", str(DEFAULT_REDDIT_MAX_AGE_HOURS)).strip()
    reddit_max_age_hours = max(1, int(raw_r_age)) if raw_r_age else DEFAULT_REDDIT_MAX_AGE_HOURS

    reddit_user_agent = (
        os.getenv("REDDIT_USER_AGENT", DEFAULT_REDDIT_USER_AGENT).strip() or DEFAULT_REDDIT_USER_AGENT
    )

    raw_gh_queries = os.getenv("GITHUB_QUERIES")
    if raw_gh_queries is None:
        github_queries = DEFAULT_GITHUB_QUERIES
    elif raw_gh_queries.strip():
        github_queries = _parse_csv_targets(raw_gh_queries, SOURCE_GITHUB, delimiter="||")
    else:
        github_queries = ()

    raw_gh_repos = os.getenv("GITHUB_REPOS", "").strip()
    github_repos = _parse_csv_targets(raw_gh_repos, SOURCE_GITHUB) if raw_gh_repos else DEFAULT_GITHUB_REPOS

    github_token = os.getenv("GITHUB_TOKEN", "").strip()
    raw_gh_limit = os.getenv("GITHUB_LIMIT", str(DEFAULT_GITHUB_LIMIT)).strip()
    github_limit = max(1, min(100, int(raw_gh_limit))) if raw_gh_limit else DEFAULT_GITHUB_LIMIT

    raw_gh_age = os.getenv("GITHUB_MAX_AGE_HOURS", str(DEFAULT_GITHUB_MAX_AGE_HOURS)).strip()
    github_max_age_hours = max(1, int(raw_gh_age)) if raw_gh_age else DEFAULT_GITHUB_MAX_AGE_HOURS

    github_include_assigned = _parse_bool_env("GITHUB_INCLUDE_ASSIGNED", False)

    raw_rss = os.getenv("RSS_FEEDS")
    if raw_rss is None:
        rss_feeds = DEFAULT_RSS_FEEDS
    elif raw_rss.strip():
        rss_feeds = _parse_csv_targets(raw_rss, SOURCE_RSS)
    else:
        rss_feeds = ()

    raw_rss_limit = os.getenv("RSS_LIMIT", str(DEFAULT_RSS_LIMIT)).strip()
    rss_limit = max(1, min(100, int(raw_rss_limit))) if raw_rss_limit else DEFAULT_RSS_LIMIT

    raw_rss_age = os.getenv("RSS_MAX_AGE_HOURS", str(DEFAULT_RSS_MAX_AGE_HOURS)).strip()
    rss_max_age_hours = max(1, int(raw_rss_age)) if raw_rss_age else DEFAULT_RSS_MAX_AGE_HOURS

    raw_st_targets = os.getenv("SUPERTEAM_TARGETS")
    if raw_st_targets is None:
        superteam_targets = DEFAULT_SUPERTEAM_TARGETS
    elif raw_st_targets.strip():
        superteam_targets = _parse_csv_targets(raw_st_targets, SOURCE_SUPERTEAM)
    else:
        superteam_targets = ()

    raw_st_limit = os.getenv("SUPERTEAM_LIMIT", str(DEFAULT_SUPERTEAM_LIMIT)).strip()
    superteam_limit = max(1, min(100, int(raw_st_limit))) if raw_st_limit else DEFAULT_SUPERTEAM_LIMIT

    raw_st_age = os.getenv("SUPERTEAM_MAX_AGE_HOURS", str(DEFAULT_SUPERTEAM_MAX_AGE_HOURS)).strip()
    superteam_max_age_hours = max(1, int(raw_st_age)) if raw_st_age else DEFAULT_SUPERTEAM_MAX_AGE_HOURS

    raw_tgw = os.getenv("TG_WEB_CHANNELS")
    if raw_tgw is None:
        tg_web_channels = DEFAULT_TG_WEB_CHANNELS
    elif raw_tgw.strip():
        tg_web_channels = _parse_csv_targets(raw_tgw, SOURCE_TG_WEB)
    else:
        tg_web_channels = ()

    raw_tgw_limit = os.getenv("TG_WEB_LIMIT", str(DEFAULT_TG_WEB_LIMIT)).strip()
    tg_web_limit = max(1, min(100, int(raw_tgw_limit))) if raw_tgw_limit else DEFAULT_TG_WEB_LIMIT

    raw_tgw_age = os.getenv("TG_WEB_MAX_AGE_HOURS", str(DEFAULT_TG_WEB_MAX_AGE_HOURS)).strip()
    tg_web_max_age_hours = max(1, int(raw_tgw_age)) if raw_tgw_age else DEFAULT_TG_WEB_MAX_AGE_HOURS

    raw_min_budget = os.getenv("MIN_BUDGET_USD", str(DEFAULT_MIN_BUDGET_USD)).strip()
    try:
        min_budget_usd = max(0.0, float(raw_min_budget)) if raw_min_budget else DEFAULT_MIN_BUDGET_USD
    except ValueError as exc:
        raise ValueError(f"MIN_BUDGET_USD must be numeric, got {raw_min_budget!r}") from exc

    raw_min_hourly = os.getenv("MIN_HOURLY_USD", str(DEFAULT_MIN_HOURLY_USD)).strip()
    try:
        min_hourly_usd = max(0.0, float(raw_min_hourly)) if raw_min_hourly else DEFAULT_MIN_HOURLY_USD
    except ValueError as exc:
        raise ValueError(f"MIN_HOURLY_USD must be numeric, got {raw_min_hourly!r}") from exc

    crypto_only_external = _parse_bool_env("CRYPTO_ONLY_EXTERNAL", False)
    no_legal_docs_only = _parse_bool_env("NO_LEGAL_DOCS_ONLY", True)
    strict_platform_wall = _parse_bool_env("STRICT_PLATFORM_WALL", True)
    us_usd_card_mode = _parse_bool_env("US_USD_CARD_MODE", False)
    auto_draft_enabled = _parse_bool_env("AUTO_DRAFT_ENABLED", True)

    return BotConfig(
        tg_api_id=tg_api_id,
        tg_api_hash=api_hash,
        tg_session_name=session_name,
        bot_token=bot_token,
        admin_chat_id=admin_chat_id,
        poll_interval_sec=poll_interval_sec,
        router_url=router_url,
        router_model=router_model,
        filter_model=filter_model,
        filter_tpm_limit=filter_tpm_limit,
        llm_concurrency=llm_concurrency,
        llm_batch_size=llm_batch_size,
        max_post_age_hours=max_post_age_hours,
        min_score=min_score,
        fetch_limit=fetch_limit,
        content_dedup_hours=content_dedup_hours,
        llm_filter_enabled=llm_filter_enabled,
        discovery_enabled=discovery_enabled,
        discovery_interval_sec=discovery_interval_sec,
        channels=channels,
        lookback_days=lookback_days,
        messages_limit=messages_limit,
        db_path=db_path,
        telegram_enabled=telegram_enabled,
        reddit_enabled=reddit_enabled,
        github_enabled=github_enabled,
        rss_enabled=rss_enabled,
        superteam_enabled=superteam_enabled,
        tg_web_enabled=tg_web_enabled,
        reddit_subreddits=reddit_subreddits,
        reddit_limit=reddit_limit,
        reddit_max_age_hours=reddit_max_age_hours,
        reddit_user_agent=reddit_user_agent,
        github_queries=github_queries,
        github_repos=github_repos,
        github_token=github_token,
        github_limit=github_limit,
        github_max_age_hours=github_max_age_hours,
        github_include_assigned=github_include_assigned,
        rss_feeds=rss_feeds,
        rss_limit=rss_limit,
        rss_max_age_hours=rss_max_age_hours,
        superteam_targets=superteam_targets,
        superteam_limit=superteam_limit,
        superteam_max_age_hours=superteam_max_age_hours,
        tg_web_channels=tg_web_channels,
        tg_web_limit=tg_web_limit,
        tg_web_max_age_hours=tg_web_max_age_hours,
        min_budget_usd=min_budget_usd,
        min_hourly_usd=min_hourly_usd,
        crypto_only_external=crypto_only_external,
        no_legal_docs_only=no_legal_docs_only,
        strict_platform_wall=strict_platform_wall,
        us_usd_card_mode=us_usd_card_mode,
        auto_draft_enabled=auto_draft_enabled,
        external_poll_interval_sec=external_poll_interval_sec,
    )


class PostFilterProtocol(Protocol):
    """Contract implemented by llm_filter.LLMPostFilter."""

    def analyze_post(
        self,
        text: str,
        *,
        sender_username: str | None = None,
        sender_id: int | None = None,
        chat_username: str = "",
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
        flair: str = "",
        min_budget_usd: float | None = None,
        min_hourly_usd: float | None = None,
    ) -> PostFilterResult: ...
    async def analyze_post_async(
        self,
        text: str,
        *,
        sender_username: str | None = None,
        sender_id: int | None = None,
        chat_username: str = "",
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
        flair: str = "",
        min_budget_usd: float | None = None,
        min_hourly_usd: float | None = None,
    ) -> PostFilterResult: ...
    async def analyze_posts_batch_async(
        self,
        posts: Sequence[dict[str, Any]],
        *,
        concurrency: int = DEFAULT_LLM_CONCURRENCY,
        batch_size: int | None = None,
    ) -> list[PostFilterResult]: ...


class ExternalFetcherProtocol(Protocol):
    """Contract implemented by external_sources.ExternalRadarFetcher."""

    async def fetch_sources(
        self,
        sources: Sequence[ExternalSource],
    ) -> list[ExternalFetchResult]: ...


class LeadStorageProtocol(Protocol):
    """Contract implemented by storage.LeadStorage."""

    def init_db(self) -> None: ...
    def save_lead(self, lead: Lead) -> tuple[Lead, bool]: ...
    def save_leads(self, leads: Sequence[Lead]) -> list[Lead]: ...
    def get_lead(self, lead_id: int) -> Lead | None: ...
    def get_lead_by_message(self, chat_id: str | int, message_id: int) -> Lead | None: ...
    def get_lead_by_external_id(self, source_type: SourceType, external_id: str) -> Lead | None: ...
    def update_status(self, lead_id: int, status: LeadStatus) -> bool: ...
    def save_draft_reply(self, lead_id: int, draft_reply: str) -> bool: ...
    def list_leads(
        self,
        status: LeadStatus | None = None,
        limit: int = 50,
        *,
        source_type: SourceType | None = None,
        crypto_only: bool = False,
    ) -> list[Lead]: ...
    def get_stats(self) -> StorageStats: ...
    def save_channel(self, channel: DiscoveredChannel) -> tuple[DiscoveredChannel, bool]: ...
    def save_channels(self, channels: Sequence[DiscoveredChannel]) -> list[DiscoveredChannel]: ...
    def get_channel(self, username: str) -> DiscoveredChannel | None: ...
    def list_channels(self, active_only: bool = True, limit: int = 200) -> list[DiscoveredChannel]: ...
    def set_channel_active(self, username: str, is_active: bool) -> bool: ...
    def delete_channel(self, username: str) -> bool: ...
    def count_channels(self, active_only: bool = False) -> int: ...
    def has_recent_content_hash(
        self,
        content_hash: str,
        *,
        within_hours: int = DEFAULT_CONTENT_DEDUP_HOURS,
    ) -> bool: ...
    def record_content_hash(
        self,
        content_hash: str,
        *,
        chat_id: str = "",
        message_id: int = 0,
        author: str = "",
        fingerprint: str = "",
    ) -> bool: ...
    def find_similar_content_hash(
        self,
        *,
        content_hash: str = "",
        body_hash: str = "",
        author: str = "",
        fingerprint: str = "",
        within_hours: int = DEFAULT_CONTENT_DEDUP_HOURS,
        author_similarity_threshold: float = 0.50,
        global_similarity_threshold: float = 0.78,
    ) -> bool: ...
    def prune_content_hashes(
        self,
        *,
        older_than_hours: int = DEFAULT_CONTENT_DEDUP_HOURS,
    ) -> int: ...
    # External sources management
    def save_source(self, source: ExternalSource) -> tuple[ExternalSource, bool]: ...
    def get_source(self, source_type: SourceType, target: str) -> ExternalSource | None: ...
    def get_source_by_id(self, source_id: int) -> ExternalSource | None: ...
    def list_sources(
        self,
        *,
        source_type: SourceType | None = None,
        active_only: bool = False,
        limit: int = 200,
    ) -> list[ExternalSource]: ...
    def set_source_active(self, source_id: int, is_active: bool) -> bool: ...
    def update_source_check_status(self, source_type: SourceType, target: str, *, error: str = "") -> bool: ...
    def delete_source(self, source_id: int) -> bool: ...
    def count_sources(self, *, source_type: SourceType | None = None, active_only: bool = False) -> int: ...
    # Muted authors blacklist
    def mute_author(self, author: str, *, reason: str = "") -> bool: ...
    def unmute_author(self, author: str) -> bool: ...
    def is_author_muted(self, author: str, *, source_type: SourceType | str = "") -> bool: ...
    def list_muted_authors(self, limit: int = 100) -> list[str]: ...
    # Persistent runtime bot settings
    def get_setting(self, key: str, default: str | None = None) -> str | None: ...
    def set_setting(self, key: str, value: str) -> None: ...
    def list_settings(self) -> dict[str, str]: ...
    def close(self) -> None: ...


class ScoutServiceProtocol(Protocol):
    """Contract implemented by scout_service.ScoutService."""

    def get_active_channels(self) -> list[str]: ...
    def get_active_external_sources(
        self,
        source_types: Sequence[SourceType] | None = None,
    ) -> list[ExternalSource]: ...
    def is_source_type_enabled(self, source_type: SourceType) -> bool: ...
    def get_effective_min_score(self) -> int: ...
    def get_effective_min_budget_usd(self) -> float: ...
    def is_crypto_only_external(self) -> bool: ...
    def convert_dump_to_leads(self, dump_payload: dict[str, Any], days: int | None = None) -> list[Lead]: ...
    async def discover_channels(
        self,
        keywords: Sequence[str] | None = None,
        seed_channels: Sequence[str] | None = None,
    ) -> DiscoveryReport: ...
    async def scan_once(
        self,
        channels: Sequence[str] | None = None,
        days: int | None = None,
        limit: int | None = None,
    ) -> ScanReport: ...
    async def scan_external_once(
        self,
        source_types: Sequence[SourceType] | None = None,
    ) -> ScanReport: ...
    async def scan_all(
        self,
        source_types: Sequence[SourceType] | None = None,
    ) -> ScanReport: ...
