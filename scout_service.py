"""Multi-source scout service (Telegram MTProto + Reddit + GitHub Bounties + RSS).

Safety guarantees:
- Never deletes, recreates, modifies, or logs out existing Kurigram .session files.
- Opens Kurigram Client strictly in read-only mode (no_updates=True, in_memory=False).
- Serializes MTProto operations with self._scan_lock and external HTTP scans with
  a separate self._external_lock so external fetching never blocks Telegram scans.
- Keeps scan_once() strictly Telegram-only for 100% backward compatibility.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any

from pyrogram import Client

from channel_discovery import ChannelDiscoveryService
from contracts import (
    EXTERNAL_SOURCE_TYPES,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
    SOURCE_TG_WEB,
    STATUS_NEW,
    VALID_SOURCES,
    BotConfig,
    DiscoveryReport,
    ExternalFetcherProtocol,
    ExternalItem,
    ExternalSource,
    Lead,
    LeadStorageProtocol,
    PostFilterProtocol,
    ScanReport,
    SourceType,
    compute_canonical_text_hash,
    compute_content_hash,
    compute_token_jaccard,
    extract_dedup_fingerprint,
    normalize_author,
    normalize_chat_id,
    normalize_source_target,
    stable_external_message_id,
)
from external_sources import ExternalRadarFetcher
from llm_filter import LLMPostFilter, prefilter_post
from mtproto_scout import (
    _to_utc_dt,
    dump_candidates,
    extract_budget,
    is_real_client_order,
)
from payment_policy import detect_legal_docs_requirement
from scoring import (
    CONTACT_FALLBACK,
    NOT_SPECIFIED,
    apply_filter_result_to_lead,
    build_fallback_draft_reply,
    enrich_lead,
    extract_budget_usd,
)
from source_health import SourceHealthTracker

logger = logging.getLogger(__name__)

_MSG_LINK_ID_RE = re.compile(r"/(\d+)/?$")
_WHITESPACE_RE = re.compile(r"\s+")

_AUTHOR_SIMILARITY_THRESHOLD = 0.50
_GLOBAL_SIMILARITY_THRESHOLD = 0.78
_MIN_BODY_HASH_CHARS = 60

_FALSY_VALUES: frozenset[str] = frozenset({"0", "false", "no", "off"})
_TRUTHY_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on"})


def _extract_message_id(msg_data: dict[str, Any]) -> int | None:
    """Extract integer message_id from dump entry id or trailing msg_link segment."""
    raw_id = msg_data.get("id")
    if raw_id is not None and str(raw_id).strip() != "":
        try:
            return int(raw_id)
        except (TypeError, ValueError):
            pass

    msg_link = str(msg_data.get("msg_link") or "").strip()
    if msg_link:
        match = _MSG_LINK_ID_RE.search(msg_link)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                return None
    return None


def _resolve_contact(
    current_contact: str,
    direct_contacts: Sequence[Any] | None,
    chat_id: str,
) -> str:
    """Return a direct customer contact handle or CONTACT_FALLBACK; never substitute channel username."""
    channel_low = normalize_chat_id(chat_id).lstrip("@").lower()
    contact = (current_contact or "").strip()
    if contact and contact not in (NOT_SPECIFIED, CONTACT_FALLBACK):
        if not channel_low or contact.lstrip("@").lower() != channel_low:
            return contact

    for raw in direct_contacts or ():
        candidate = str(raw).strip()
        if not candidate or candidate in (NOT_SPECIFIED, CONTACT_FALLBACK):
            continue
        if channel_low and candidate.lstrip("@").lower() == channel_low:
            continue
        return candidate

    return CONTACT_FALLBACK


def _lead_priority_key(item: Lead) -> tuple[bool, bool, int]:
    """Sort key: KZT/Kaspi strictly first, then crypto payment, then highest relevance score."""
    return (
        not bool(item.is_kzt_payment),
        not bool(item.is_crypto_payment),
        -int(item.relevance_score),
    )


def _resolve_cutoff(max_post_age_hours: int, days: int | None) -> datetime:
    """Compute UTC cutoff respecting max_post_age_hours and optional stricter days limit."""
    now = datetime.now(timezone.utc)
    max_age = timedelta(hours=max(1, int(max_post_age_hours)))
    if days is not None:
        eff_delta = min(max_age, timedelta(days=max(1, int(days))))
    else:
        eff_delta = max_age
    return now - eff_delta


def _is_budget_prefilter_reason(reason: str) -> bool:
    low = (reason or "").strip().lower()
    return low.startswith("low_budget") or low.startswith("low_hourly")


def _build_source_breakdown(leads: Sequence[Lead]) -> dict[str, int]:
    breakdown: dict[str, int] = {}
    for lead in leads:
        stype = str(lead.source_type or SOURCE_TELEGRAM).strip().lower()
        breakdown[stype] = breakdown.get(stype, 0) + 1
    return breakdown


def _is_similar_in_batch(
    *,
    canonical_hash: str,
    body_hash: str,
    norm_author: str,
    fingerprint: str,
    seen_hashes: set[str],
    seen_author_fps: dict[str, list[str]],
    seen_global_fps: list[str],
) -> bool:
    if canonical_hash and canonical_hash in seen_hashes:
        return True
    if body_hash and body_hash in seen_hashes:
        return True

    fp = (fingerprint or "").strip()
    if not fp:
        return False
    fp_len = len(fp.split())

    if norm_author and fp_len >= 4:
        for prev_fp in seen_author_fps.get(norm_author, ()):
            if compute_token_jaccard(fp, prev_fp) >= _AUTHOR_SIMILARITY_THRESHOLD:
                return True

    if fp_len >= 6:
        for prev_fp in seen_global_fps:
            if compute_token_jaccard(fp, prev_fp) >= _GLOBAL_SIMILARITY_THRESHOLD:
                return True

    return False


def _remember_in_batch(
    *,
    canonical_hash: str,
    body_hash: str,
    norm_author: str,
    fingerprint: str,
    seen_hashes: set[str],
    seen_author_fps: dict[str, list[str]],
    seen_global_fps: list[str],
) -> None:
    if canonical_hash:
        seen_hashes.add(canonical_hash)
    if body_hash:
        seen_hashes.add(body_hash)
    fp = (fingerprint or "").strip()
    if fp:
        fp_len = len(fp.split())
        if norm_author and fp_len >= 4:
            seen_author_fps.setdefault(norm_author, []).append(fp)
        if fp_len >= 6:
            seen_global_fps.append(fp)


@dataclass(slots=True)
class _CandidatePost:
    chat_id: str
    chat_username: str
    chat_title: str
    message_id: int
    text: str
    content_hash: str
    norm_author: str
    fingerprint: str
    msg_data: dict[str, Any]


@dataclass(slots=True)
class _ExternalCandidate:
    item: ExternalItem
    canonical_hash: str
    body_hash: str
    norm_author: str
    fingerprint: str


class ScoutService:
    """Coordinates read-only MTProto scans, external radar fetching, discovery, and LLM filtering."""

    def __init__(
        self,
        config: BotConfig,
        storage: LeadStorageProtocol,
        client_factory: Callable[[], Any] | None = None,
        post_filter: PostFilterProtocol | None = None,
        discovery_service: ChannelDiscoveryService | None = None,
        external_fetcher: ExternalFetcherProtocol | None = None,
        health_tracker: SourceHealthTracker | None = None,
    ) -> None:
        self.config = config
        self.storage = storage
        self._client_factory = client_factory
        self._scan_lock = asyncio.Lock()
        self._external_lock = asyncio.Lock()
        self.post_filter: PostFilterProtocol = (
            post_filter
            if post_filter is not None
            else LLMPostFilter(
                router_url=config.router_url,
                model=config.filter_model,
                tpm_limit=config.filter_tpm_limit,
                batch_size=config.llm_batch_size,
                enabled=config.llm_filter_enabled,
            )
        )
        self.discovery_service = (
            discovery_service
            if discovery_service is not None
            else ChannelDiscoveryService(storage=storage)
        )
        self.external_fetcher: ExternalFetcherProtocol = (
            external_fetcher
            if external_fetcher is not None
            else ExternalRadarFetcher(config=config)
        )
        if health_tracker is not None:
            self.health_tracker: SourceHealthTracker | None = health_tracker
        else:
            conn = getattr(storage, "_conn", None)
            self.health_tracker = SourceHealthTracker(conn) if conn is not None else None

    def _create_client(self) -> Any:
        """Create a read-only Kurigram Client using the existing .session file."""
        if self._client_factory is not None:
            return self._client_factory()
        return Client(
            name=str(self.config.session_path),
            api_id=self.config.tg_api_id,
            api_hash=self.config.tg_api_hash,
            no_updates=True,
            in_memory=False,
        )

    # --- Runtime settings (DB override -> BotConfig fallback) ---

    def _safe_get_setting(self, key: str) -> str | None:
        try:
            getter = getattr(self.storage, "get_setting", None)
            if callable(getter):
                return getter(key, None)
        except Exception:
            logger.exception("Failed to read setting %r from storage", key)
        return None

    def get_effective_min_score(self) -> int:
        """Return active minimum relevance score (storage 'min_score' or config.min_score)."""
        raw = self._safe_get_setting("min_score")
        if raw is not None and raw.strip() != "":
            try:
                return max(0, min(100, int(float(raw.strip()))))
            except ValueError:
                logger.warning("Invalid min_score setting value: %r", raw)
        return max(0, min(100, int(self.config.min_score)))

    def get_effective_min_budget_usd(self) -> float:
        """Return active minimum USD budget (storage 'min_budget_usd' or config.min_budget_usd)."""
        raw = self._safe_get_setting("min_budget_usd")
        if raw is not None and raw.strip() != "":
            try:
                val = float(raw.strip())
                return max(0.0, val) if val == val else 0.0
            except ValueError:
                logger.warning("Invalid min_budget_usd setting value: %r", raw)
        return max(0.0, float(self.config.min_budget_usd))

    def is_crypto_only_external(self) -> bool:
        """Return True when external sources should keep only crypto/bounty-payable leads."""
        raw = self._safe_get_setting("crypto_only_external")
        if raw is not None and raw.strip() != "":
            low = raw.strip().lower()
            if low in _TRUTHY_VALUES:
                return True
            if low in _FALSY_VALUES:
                return False
        return bool(self.config.crypto_only_external)

    def is_source_type_enabled(self, source_type: SourceType) -> bool:
        """Return whether a source type is enabled (storage override or BotConfig flag)."""
        stype = str(source_type or "").strip().lower()
        if stype not in VALID_SOURCES:
            return False
        raw = self._safe_get_setting(f"source_enabled:{stype}")
        if raw is not None and raw.strip() != "":
            low = raw.strip().lower()
            if low in _TRUTHY_VALUES:
                return True
            if low in _FALSY_VALUES:
                return False
        config_flag = f"{stype}_enabled"
        return bool(getattr(self.config, config_flag, True))

    # --- Source management ---

    def get_active_channels(self) -> list[str]:
        """Return normalized, deduplicated union of configured and active discovered channels."""
        channels: list[str] = []
        seen: set[str] = set()

        for raw in self.config.channels:
            normalized = normalize_chat_id(raw)
            if normalized and normalized not in seen:
                seen.add(normalized)
                channels.append(normalized)

        try:
            discovered = self.storage.list_channels(active_only=True)
        except Exception:
            logger.exception("Failed to load active discovered channels from storage")
            discovered = []

        for ch in discovered:
            normalized = normalize_chat_id(ch.username)
            if normalized and normalized not in seen:
                seen.add(normalized)
                channels.append(normalized)

        return channels

    def is_no_legal_docs_only(self) -> bool:
        """Return True when orders requiring ИП/ТОО/ООО/документы/договор/KYC must be blocked."""
        raw = self._safe_get_setting("no_legal_docs_only")
        if raw is not None and raw.strip() != "":
            low = raw.strip().lower()
            if low in _TRUTHY_VALUES:
                return True
            if low in _FALSY_VALUES:
                return False
        return bool(getattr(self.config, "no_legal_docs_only", True))

    def is_strict_platform_wall(self) -> bool:
        """Return True when KYC-walled exchanges (FL.ru, Kwork, Freelancehunt, Upwork, Deel, etc.) must be blocked."""
        raw = self._safe_get_setting("strict_platform_wall")
        if raw is not None and raw.strip() != "":
            low = raw.strip().lower()
            if low in _TRUTHY_VALUES:
                return True
            if low in _FALSY_VALUES:
                return False
        return bool(getattr(self.config, "strict_platform_wall", True))

    def is_us_usd_card_mode(self) -> bool:
        """Return True when US USD-to-Card mode is enabled (fiat USD to bank card, zero crypto, zero W-2/US-only)."""
        raw = self._safe_get_setting("us_usd_card_mode")
        if raw is not None and raw.strip() != "":
            low = raw.strip().lower()
            if low in _TRUTHY_VALUES:
                return True
            if low in _FALSY_VALUES:
                return False
        return bool(getattr(self.config, "us_usd_card_mode", False))

    def _default_external_sources(self) -> list[ExternalSource]:
        sources: list[ExternalSource] = []
        for sub in self.config.reddit_subreddits:
            norm = normalize_source_target(SOURCE_REDDIT, sub)
            if norm:
                sources.append(ExternalSource(source_type=SOURCE_REDDIT, target=norm))
        for query in self.config.github_queries:
            norm = normalize_source_target(SOURCE_GITHUB, query)
            if norm:
                sources.append(ExternalSource(source_type=SOURCE_GITHUB, target=norm))
        for repo in self.config.github_repos:
            norm = normalize_source_target(SOURCE_GITHUB, repo)
            if norm:
                sources.append(ExternalSource(source_type=SOURCE_GITHUB, target=norm))
        for feed_url in self.config.rss_feeds:
            norm = normalize_source_target(SOURCE_RSS, feed_url)
            if norm:
                sources.append(ExternalSource(source_type=SOURCE_RSS, target=norm))
        for st_target in getattr(self.config, "superteam_targets", ()):
            norm = normalize_source_target(SOURCE_SUPERTEAM, st_target)
            if norm:
                sources.append(ExternalSource(source_type=SOURCE_SUPERTEAM, target=norm))
        for tgw_ch in getattr(self.config, "tg_web_channels", ()):
            norm = normalize_source_target(SOURCE_TG_WEB, tgw_ch)
            if norm:
                sources.append(ExternalSource(source_type=SOURCE_TG_WEB, target=norm))
        return sources

    def get_active_external_sources(
        self,
        source_types: Sequence[SourceType] | None = None,
    ) -> list[ExternalSource]:
        """Merge BotConfig defaults with DB sources, honoring DB is_active=False overrides."""
        if source_types is None:
            allowed_types = {
                st for st in EXTERNAL_SOURCE_TYPES if self.is_source_type_enabled(st)
            }
        else:
            allowed_types = {
                str(st).strip().lower()
                for st in source_types
                if str(st).strip().lower() in EXTERNAL_SOURCE_TYPES
            }

        if not allowed_types:
            return []

        db_sources: list[ExternalSource] = []
        try:
            list_fn = getattr(self.storage, "list_sources", None)
            if callable(list_fn):
                db_sources = list(list_fn(active_only=False))
        except Exception:
            logger.exception("Failed to load external sources from storage")
            db_sources = []

        disabled_keys: set[tuple[str, str]] = set()
        merged: list[ExternalSource] = []
        seen_keys: set[tuple[str, str]] = set()

        for src in db_sources:
            norm_target = normalize_source_target(src.source_type, src.target)
            if not norm_target:
                continue
            key = (src.source_type, norm_target)
            if not src.is_active:
                disabled_keys.add(key)
                continue
            if src.source_type not in allowed_types or key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(src)

        for default_src in self._default_external_sources():
            if default_src.source_type not in allowed_types:
                continue
            norm_target = normalize_source_target(default_src.source_type, default_src.target)
            if not norm_target:
                continue
            key = (default_src.source_type, norm_target)
            if key in disabled_keys or key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(default_src)

        return merged

    def _max_age_hours_for_source(self, source_type: SourceType) -> int:
        if source_type == SOURCE_REDDIT:
            return max(1, int(self.config.reddit_max_age_hours))
        if source_type == SOURCE_GITHUB:
            return max(1, int(self.config.github_max_age_hours))
        if source_type == SOURCE_RSS:
            return max(1, int(self.config.rss_max_age_hours))
        if source_type == SOURCE_SUPERTEAM:
            return max(1, int(getattr(self.config, "superteam_max_age_hours", 336)))
        if source_type == SOURCE_TG_WEB:
            return max(1, int(getattr(self.config, "tg_web_max_age_hours", 48)))
        return max(1, int(self.config.max_post_age_hours))

    def _safe_is_author_muted(self, author: str | None, *, source_type: SourceType | str = "") -> bool:
        if not author:
            return False
        try:
            checker = getattr(self.storage, "is_author_muted", None)
            if callable(checker):
                return bool(checker(author, source_type=source_type))
        except Exception:
            logger.exception("Failed to check muted author %r", author)
        return False

    def _safe_find_similar_hash(
        self,
        *,
        content_hash: str,
        body_hash: str,
        author: str,
        fingerprint: str,
    ) -> bool:
        try:
            finder = getattr(self.storage, "find_similar_content_hash", None)
            if callable(finder):
                return bool(
                    finder(
                        content_hash=content_hash,
                        body_hash=body_hash,
                        author=author,
                        fingerprint=fingerprint,
                        within_hours=self.config.content_dedup_hours,
                        author_similarity_threshold=_AUTHOR_SIMILARITY_THRESHOLD,
                        global_similarity_threshold=_GLOBAL_SIMILARITY_THRESHOLD,
                    )
                )
            return bool(
                self.storage.has_recent_content_hash(
                    content_hash,
                    within_hours=self.config.content_dedup_hours,
                )
            )
        except Exception:
            logger.exception("Failed to check content hash similarity in storage")
            return False

    def _safe_record_hash(
        self,
        content_hash: str,
        *,
        chat_id: str,
        message_id: int,
        author: str = "",
        fingerprint: str = "",
    ) -> None:
        if not content_hash:
            return
        try:
            self.storage.record_content_hash(
                content_hash,
                chat_id=chat_id,
                message_id=message_id,
                author=author,
                fingerprint=fingerprint,
            )
        except TypeError:
            # Compatibility with lightweight test doubles accepting only (hash, chat_id, message_id)
            self.storage.record_content_hash(
                content_hash,
                chat_id=chat_id,
                message_id=message_id,
            )

    # --- Telegram dump conversion & filtering ---

    def convert_dump_to_leads(
        self,
        dump_payload: dict[str, Any],
        days: int | None = None,
    ) -> list[Lead]:
        """Convert a dump_candidates() payload into enriched, deduplicated Lead objects."""
        cutoff = _resolve_cutoff(self.config.max_post_age_hours, days)
        min_score = self.get_effective_min_score()

        leads: list[Lead] = []
        seen_texts: set[str] = set()

        for ch in dump_payload.get("chats", []):
            if not isinstance(ch, dict) or ch.get("status") != "ok":
                continue

            chat_username = str(ch.get("username") or "").strip().lstrip("@")
            if not chat_username:
                continue
            chat_id = normalize_chat_id(chat_username)
            chat_title = str(ch.get("title") or f"@{chat_username}").strip()

            for m in ch.get("messages", []):
                if not isinstance(m, dict):
                    continue

                dt = _to_utc_dt(m.get("date"))
                if dt is None or dt < cutoff:
                    continue

                text = str(m.get("text") or "").strip()
                prefilter_ok, _ = prefilter_post(text)
                if not prefilter_ok or not is_real_client_order(text):
                    continue

                norm_key = _WHITESPACE_RE.sub(" ", text.lower())[:140]
                if norm_key in seen_texts:
                    continue

                msg_id = _extract_message_id(m)
                if msg_id is None:
                    continue
                seen_texts.add(norm_key)

                msg_link = str(m.get("msg_link") or "").strip() or (
                    f"https://t.me/{chat_username}/{msg_id}"
                )
                published_at = str(m.get("date") or "").strip()

                lead = Lead(
                    chat_id=chat_id,
                    message_id=msg_id,
                    chat_title=chat_title,
                    text=text,
                    msg_link=msg_link,
                    published_at=published_at,
                    sender_username=m.get("sender_username"),
                    sender_id=m.get("sender_id"),
                    budget=extract_budget(text),
                    status=STATUS_NEW,
                    source_type=SOURCE_TELEGRAM,
                    source_key=chat_id,
                    author=str(m.get("sender_username") or "").strip(),
                )

                enriched = enrich_lead(lead)
                if enriched is None:
                    enriched = lead

                enriched.contact = _resolve_contact(
                    enriched.contact,
                    m.get("direct_contacts"),
                    chat_id,
                )
                if int(enriched.relevance_score) < min_score:
                    continue

                leads.append(enriched)

        leads.sort(key=_lead_priority_key)
        return leads

    async def filter_dump_to_leads_async(
        self,
        dump_payload: dict[str, Any],
        days: int | None = None,
    ) -> tuple[list[Lead], int, int, int, int]:
        """Filter Telegram dump messages with author mute, cross-channel dedup, prefilter, and LLM batching.

        Returns:
            (leads, content_deduped, prefiltered_out, llm_checked, llm_rejected)
        """
        cutoff = _resolve_cutoff(self.config.max_post_age_hours, days)

        leads: list[Lead] = []
        candidates: list[_CandidatePost] = []
        batch_inputs: list[dict[str, Any]] = []
        seen_msg_keys: set[tuple[str, int]] = set()
        seen_content_hashes: set[str] = set()
        content_deduped = 0
        prefiltered_out = 0
        llm_checked = 0
        llm_rejected = 0

        for ch in dump_payload.get("chats", []):
            if not isinstance(ch, dict) or ch.get("status") != "ok":
                continue

            chat_username = str(ch.get("username") or "").strip().lstrip("@")
            if not chat_username:
                continue
            chat_id = normalize_chat_id(chat_username)
            chat_title = str(ch.get("title") or f"@{chat_username}").strip()

            for m in ch.get("messages", []):
                if not isinstance(m, dict):
                    continue

                dt = _to_utc_dt(m.get("date"))
                if dt is None or dt < cutoff:
                    continue

                text = str(m.get("text") or "").strip()
                if not text:
                    prefiltered_out += 1
                    continue

                msg_id = _extract_message_id(m)
                if msg_id is None:
                    continue

                msg_key = (chat_id, msg_id)
                if msg_key in seen_msg_keys:
                    continue
                seen_msg_keys.add(msg_key)

                sender_username = m.get("sender_username")
                if sender_username and self._safe_is_author_muted(
                    str(sender_username),
                    source_type=SOURCE_TELEGRAM,
                ):
                    continue

                # Step A: Message ID dedup (0 tokens, preserves matched_orders count)
                existing = self.storage.get_lead_by_message(chat_id, msg_id)
                if existing is not None:
                    leads.append(existing)
                    seen_content_hashes.add(compute_content_hash(existing.text or text))
                    continue

                # Step B: Cross-channel SHA-256 content dedup BEFORE LLM
                content_hash = compute_content_hash(text)
                if content_hash in seen_content_hashes or self.storage.has_recent_content_hash(
                    content_hash,
                    within_hours=self.config.content_dedup_hours,
                ):
                    content_deduped += 1
                    continue
                seen_content_hashes.add(content_hash)

                # Step C: Zero-token regex prefilter BEFORE LLM
                prefilter_ok, _ = prefilter_post(text)
                if not prefilter_ok:
                    prefiltered_out += 1
                    continue

                norm_author = normalize_author(sender_username, SOURCE_TELEGRAM)
                fingerprint = extract_dedup_fingerprint(text)

                candidates.append(
                    _CandidatePost(
                        chat_id=chat_id,
                        chat_username=chat_username,
                        chat_title=chat_title,
                        message_id=msg_id,
                        text=text,
                        content_hash=content_hash,
                        norm_author=norm_author,
                        fingerprint=fingerprint,
                        msg_data=m,
                    )
                )
                batch_inputs.append(
                    {
                        "text": text,
                        "sender_username": sender_username,
                        "sender_id": m.get("sender_id"),
                        "chat_username": chat_username,
                    }
                )

        # Step D: Parallel multi-post chunked LLM classification
        if batch_inputs:
            results = await self.post_filter.analyze_posts_batch_async(
                batch_inputs,
                concurrency=self.config.llm_concurrency,
                batch_size=self.config.llm_batch_size,
            )
        else:
            results = []

        # Step E: Process decisions, enrich accepted leads, and record content hashes
        min_score = self.get_effective_min_score()
        for candidate, result in zip(candidates, results):
            if result.rejected_by_prefilter:
                prefiltered_out += 1
                continue
            if result.used_llm:
                llm_checked += 1
            if result.used_fallback:
                logger.debug(
                    "Skipping post due to LLM fallback (chat=%s, msg=%s)",
                    candidate.chat_id,
                    candidate.message_id,
                )
                continue
            if not result.is_order:
                if result.used_llm:
                    llm_rejected += 1
                continue

            m = candidate.msg_data
            msg_link = str(m.get("msg_link") or "").strip() or (
                f"https://t.me/{candidate.chat_username}/{candidate.message_id}"
            )
            published_at = str(m.get("date") or "").strip()
            sender_username = m.get("sender_username")

            lead = Lead(
                chat_id=candidate.chat_id,
                message_id=candidate.message_id,
                chat_title=candidate.chat_title,
                text=candidate.text,
                msg_link=msg_link,
                published_at=published_at,
                sender_username=sender_username,
                sender_id=m.get("sender_id"),
                budget=extract_budget(candidate.text),
                status=STATUS_NEW,
                source_type=SOURCE_TELEGRAM,
                source_key=candidate.chat_id,
                author=str(sender_username or "").strip(),
            )

            enriched = enrich_lead(lead)
            if enriched is None:
                enriched = lead
            enriched = apply_filter_result_to_lead(enriched, result)
            if result.title:
                enriched.title = result.title
            if result.category:
                enriched.category = result.category
            if result.reason:
                enriched.reason = result.reason

            enriched.contact = _resolve_contact(
                enriched.contact,
                m.get("direct_contacts"),
                candidate.chat_id,
            )

            if int(enriched.relevance_score) < min_score:
                if result.used_llm:
                    llm_rejected += 1
                continue

            if self.config.auto_draft_enabled and result.used_llm and not (enriched.draft_reply or "").strip():
                enriched.draft_reply = build_fallback_draft_reply(enriched)

            self._safe_record_hash(
                candidate.content_hash,
                chat_id=candidate.chat_id,
                message_id=candidate.message_id,
                author=candidate.norm_author,
                fingerprint=candidate.fingerprint,
            )
            leads.append(enriched)

        leads.sort(key=_lead_priority_key)
        return leads, content_deduped, prefiltered_out, llm_checked, llm_rejected

    # --- External radar filtering pipeline ---

    async def filter_external_items_async(
        self,
        items: Sequence[ExternalItem],
        *,
        min_score: int | None = None,
        min_budget_usd: float | None = None,
        crypto_only: bool | None = None,
    ) -> tuple[list[Lead], int, int, int, int, int, int]:
        """Filter external items (Reddit/GitHub/RSS) with 3-layer dedup, budget gate, and LLM batching.

        Returns:
            (leads, content_deduped, prefiltered_out, budget_rejected, author_muted, llm_checked, llm_rejected)
        """
        eff_min_score = self.get_effective_min_score() if min_score is None else max(0, min(100, int(min_score)))
        eff_min_budget = (
            self.get_effective_min_budget_usd() if min_budget_usd is None else max(0.0, float(min_budget_usd))
        )
        eff_crypto_only = self.is_crypto_only_external() if crypto_only is None else bool(crypto_only)
        min_hourly_usd = max(0.0, float(self.config.min_hourly_usd))
        now = datetime.now(timezone.utc)

        leads: list[Lead] = []
        candidates: list[_ExternalCandidate] = []
        batch_inputs: list[dict[str, Any]] = []

        seen_ext_keys: set[tuple[str, str]] = set()
        seen_hashes: set[str] = set()
        seen_author_fps: dict[str, list[str]] = {}
        seen_global_fps: list[str] = []

        content_deduped = 0
        prefiltered_out = 0
        budget_rejected = 0
        author_muted = 0
        llm_checked = 0
        llm_rejected = 0

        for item in items:
            # Freshness filter per source type
            cutoff = now - timedelta(hours=self._max_age_hours_for_source(item.source_type))
            if item.published_at:
                dt = _to_utc_dt(item.published_at)
                if dt is not None and dt < cutoff:
                    continue

            # Muted author check
            if item.author and self._safe_is_author_muted(item.author, source_type=item.source_type):
                author_muted += 1
                continue

            # Run-level external_id dedup
            ext_id = (item.external_id or "").strip()
            if ext_id:
                ext_key = (item.source_type, ext_id)
                if ext_key in seen_ext_keys:
                    content_deduped += 1
                    continue
                seen_ext_keys.add(ext_key)

            text = (item.text or "").strip()
            if not text:
                prefiltered_out += 1
                continue

            canonical_hash = compute_canonical_text_hash(text) or compute_content_hash(text)
            body_clean = (item.body or "").strip()
            body_hash = compute_canonical_text_hash(body_clean) if len(body_clean) >= _MIN_BODY_HASH_CHARS else ""
            norm_author = normalize_author(item.author, item.source_type)
            fingerprint = extract_dedup_fingerprint(text)

            # DB external_id dedup (0 tokens, preserves matched_orders)
            if ext_id:
                existing = self.storage.get_lead_by_external_id(item.source_type, ext_id)
                if existing is not None:
                    leads.append(existing)
                    _remember_in_batch(
                        canonical_hash=canonical_hash,
                        body_hash=body_hash,
                        norm_author=norm_author,
                        fingerprint=fingerprint,
                        seen_hashes=seen_hashes,
                        seen_author_fps=seen_author_fps,
                        seen_global_fps=seen_global_fps,
                    )
                    continue

            # 3-layer cross-subreddit/cross-source dedup BEFORE LLM (0 tokens)
            if _is_similar_in_batch(
                canonical_hash=canonical_hash,
                body_hash=body_hash,
                norm_author=norm_author,
                fingerprint=fingerprint,
                seen_hashes=seen_hashes,
                seen_author_fps=seen_author_fps,
                seen_global_fps=seen_global_fps,
            ) or self._safe_find_similar_hash(
                content_hash=canonical_hash,
                body_hash=body_hash,
                author=norm_author,
                fingerprint=fingerprint,
            ):
                content_deduped += 1
                continue

            _remember_in_batch(
                canonical_hash=canonical_hash,
                body_hash=body_hash,
                norm_author=norm_author,
                fingerprint=fingerprint,
                seen_hashes=seen_hashes,
                seen_author_fps=seen_author_fps,
                seen_global_fps=seen_global_fps,
            )

            # Zero-token regex prefilter BEFORE LLM
            outbound_urls = [t[4:] for t in (item.tags or ()) if isinstance(t, str) and t.startswith("url:")]
            prefilter_ok, prefilter_reason = prefilter_post(
                text,
                source_type=item.source_type,
                title=item.title,
                flair=item.flair,
                min_budget_usd=eff_min_budget,
                min_hourly_usd=min_hourly_usd,
                no_legal_docs_only=self.is_no_legal_docs_only(),
                url=item.url,
                contact=item.contact,
                outbound_urls=outbound_urls,
                source_key=item.source_key,
                strict_platform_wall=self.is_strict_platform_wall(),
            )
            if not prefilter_ok:
                prefiltered_out += 1
                if _is_budget_prefilter_reason(prefilter_reason):
                    budget_rejected += 1
                continue

            candidates.append(
                _ExternalCandidate(
                    item=item,
                    canonical_hash=canonical_hash,
                    body_hash=body_hash,
                    norm_author=norm_author,
                    fingerprint=fingerprint,
                )
            )
            batch_inputs.append(
                {
                    "text": text,
                    "sender_username": item.author,
                    "sender_id": None,
                    "chat_username": item.source_key,
                    "source_type": item.source_type,
                    "source_key": item.source_key,
                    "title": item.title,
                    "flair": item.flair,
                    "min_budget_usd": eff_min_budget,
                    "min_hourly_usd": min_hourly_usd,
                }
            )

        # Batch LLM classification
        if batch_inputs:
            results = await self.post_filter.analyze_posts_batch_async(
                batch_inputs,
                concurrency=self.config.llm_concurrency,
                batch_size=self.config.llm_batch_size,
            )
        else:
            results = []

        for candidate, result in zip(candidates, results):
            item = candidate.item
            if result.rejected_by_prefilter:
                prefiltered_out += 1
                if _is_budget_prefilter_reason(result.reason):
                    budget_rejected += 1
                continue
            if result.used_llm:
                llm_checked += 1
            if result.used_fallback:
                logger.debug(
                    "Skipping external item due to LLM fallback (%s:%s)",
                    item.source_type,
                    item.external_id,
                )
                continue
            if not result.is_order:
                if result.used_llm:
                    llm_rejected += 1
                continue

            lead = Lead(
                chat_id=item.source_key,
                message_id=stable_external_message_id(item.external_id),
                chat_title=item.chat_title or item.source_key,
                text=item.text,
                msg_link=item.url,
                published_at=item.published_at,
                sender_username=item.author or None,
                contact=item.contact or item.author or CONTACT_FALLBACK,
                budget=item.budget_hint or extract_budget(item.text),
                stack=list(item.tags),
                status=STATUS_NEW,
                title=item.title,
                source_type=item.source_type,
                source_key=item.source_key,
                external_id=item.external_id,
                author=item.author,
                is_crypto_payment=item.is_crypto_hint,
            )

            enriched = enrich_lead(lead)
            if enriched is None:
                enriched = lead
            enriched = apply_filter_result_to_lead(enriched, result)
            if result.title:
                enriched.title = result.title
            if result.category:
                enriched.category = result.category
            if result.reason:
                enriched.reason = result.reason

            # Post-LLM minimum budget check (skip hourly rates here)
            if eff_min_budget > 0 and enriched.budget_usd is not None and enriched.budget_usd < eff_min_budget:
                budget_src = enriched.budget if enriched.budget and enriched.budget != NOT_SPECIFIED else enriched.text
                _, is_hourly = extract_budget_usd(budget_src)
                if not is_hourly:
                    _, is_hourly = extract_budget_usd(enriched.text)
                if not is_hourly:
                    budget_rejected += 1
                    llm_rejected += 1
                    continue

            # Crypto-only filter for external sources
            if eff_crypto_only and not enriched.is_crypto_payment:
                llm_rejected += 1
                continue

            # Minimum score check
            if int(enriched.relevance_score) < eff_min_score:
                if result.used_llm:
                    llm_rejected += 1
                continue

            # Fill draft reply locally if LLM left it empty
            if self.config.auto_draft_enabled and not (enriched.draft_reply or "").strip():
                enriched.draft_reply = build_fallback_draft_reply(enriched)

            self._safe_record_hash(
                candidate.canonical_hash,
                chat_id=enriched.chat_id,
                message_id=enriched.message_id,
                author=candidate.norm_author,
                fingerprint=candidate.fingerprint,
            )
            if candidate.body_hash and candidate.body_hash != candidate.canonical_hash:
                self._safe_record_hash(
                    candidate.body_hash,
                    chat_id=enriched.chat_id,
                    message_id=enriched.message_id,
                    author=candidate.norm_author,
                    fingerprint=candidate.fingerprint,
                )
            leads.append(enriched)

        try:
            from dedup_engine import deduplicate_leads

            leads, extra_deduped = deduplicate_leads(leads, threshold=0.72)
            content_deduped += extra_deduped
        except Exception:
            pass

        leads.sort(key=_lead_priority_key)
        return (
            leads,
            content_deduped,
            prefiltered_out,
            budget_rejected,
            author_muted,
            llm_checked,
            llm_rejected,
        )

    # --- Discovery ---

    async def discover_channels(
        self,
        keywords: Sequence[str] | None = None,
        seed_channels: Sequence[str] | None = None,
        *,
        use_mtproto: bool = False,
        catalog_urls: Sequence[str] | None = None,
        extra_texts: Sequence[str] | None = None,
        validate_web: bool = True,
        max_new_channels: int = 30,
    ) -> DiscoveryReport:
        """Discover, validate, and save new Telegram freelance channels."""
        eff_seeds = (
            list(seed_channels)
            if seed_channels is not None
            else self.get_active_channels()
        )

        if use_mtproto:
            async with self._scan_lock:
                try:
                    client = self._create_client()
                    async with client:
                        return await self.discovery_service.discover_and_save(
                            keywords=keywords,
                            seed_channels=eff_seeds,
                            catalog_urls=catalog_urls,
                            extra_texts=extra_texts,
                            mtproto_client=client,
                            validate_web=validate_web,
                            max_new_channels=max_new_channels,
                        )
                except Exception as exc:
                    logger.exception("MTProto channel discovery failed")
                    return DiscoveryReport(errors=[f"{type(exc).__name__}: {exc}"])

        return await self.discovery_service.discover_and_save(
            keywords=keywords,
            seed_channels=eff_seeds,
            catalog_urls=catalog_urls,
            extra_texts=extra_texts,
            mtproto_client=None,
            validate_web=validate_web,
            max_new_channels=max_new_channels,
        )

    # --- Scans ---

    async def scan_once(
        self,
        channels: Sequence[str] | None = None,
        days: int | None = None,
        limit: int | None = None,
    ) -> ScanReport:
        """Run a single serialized read-only MTProto scan of Telegram channels only."""
        async with self._scan_lock:
            raw_channels = (
                channels if channels is not None else self.get_active_channels()
            )
            target_channels = [
                normalized
                for c in raw_channels
                if (normalized := normalize_chat_id(c))
            ]
            eff_limit = (
                limit if (limit is not None and limit > 0) else self.config.fetch_limit
            )

            scanned_chats = 0
            fetched_messages = 0
            errors: list[str] = []

            if not target_channels:
                return ScanReport(errors=["No target channels configured for scanning."])

            try:
                client = self._create_client()
                async with client:
                    dump_payload = await dump_candidates(
                        client,
                        target_channels,
                        limit=eff_limit,
                    )
            except Exception as exc:
                logger.exception("MTProto scan failed")
                errors.append(f"{type(exc).__name__}: {exc}")
                return ScanReport(
                    scanned_chats=scanned_chats,
                    fetched_messages=fetched_messages,
                    matched_orders=0,
                    new_leads=[],
                    errors=errors,
                )

            for ch in dump_payload.get("chats", []):
                if not isinstance(ch, dict):
                    continue
                ch_name = ch.get("username") or "unknown"
                status = ch.get("status")
                if status == "ok":
                    scanned_chats += 1
                    fetched_messages += int(ch.get("fetched_count") or 0)
                else:
                    err_detail = ch.get("error") or status or "unknown error"
                    errors.append(f"@{ch_name}: {status} ({err_detail})")

            try:
                (
                    leads,
                    content_deduped,
                    prefiltered_out,
                    llm_checked,
                    llm_rejected,
                ) = await self.filter_dump_to_leads_async(dump_payload, days=days)
                new_leads = self.storage.save_leads(leads)
                new_leads.sort(key=_lead_priority_key)
            except Exception as exc:
                logger.exception("Failed to filter or persist leads from scan dump")
                errors.append(f"{type(exc).__name__}: {exc}")
                return ScanReport(
                    scanned_chats=scanned_chats,
                    fetched_messages=fetched_messages,
                    matched_orders=0,
                    new_leads=[],
                    errors=errors,
                )

            return ScanReport(
                scanned_chats=scanned_chats,
                fetched_messages=fetched_messages,
                matched_orders=len(leads),
                new_leads=new_leads,
                errors=errors,
                content_deduped=content_deduped,
                prefiltered_out=prefiltered_out,
                llm_checked=llm_checked,
                llm_rejected=llm_rejected,
                source_breakdown=_build_source_breakdown(new_leads),
            )

    async def scan_external_once(
        self,
        source_types: Sequence[SourceType] | None = None,
    ) -> ScanReport:
        """Fetch, filter, and persist leads from active Reddit, GitHub, and RSS sources."""
        async with self._external_lock:
            sources = self.get_active_external_sources(source_types=source_types)
            if not sources:
                return ScanReport()

            errors: list[str] = []
            scanned_sources = 0
            fetched_items = 0
            collected_items: list[ExternalItem] = []

            try:
                fetch_results = await self.external_fetcher.fetch_sources(sources)
            except Exception as exc:
                logger.exception("External radar fetch failed")
                return ScanReport(errors=[f"{type(exc).__name__}: {exc}"])

            updater = getattr(self.storage, "update_source_check_status", None)
            for res in fetch_results:
                scanned_sources += 1
                fetched_items += len(res.items)
                if res.error:
                    errors.append(f"{res.source_type}:{res.target}: {res.error}")
                if callable(updater):
                    try:
                        updater(res.source_type, res.target, error=res.error)
                    except Exception:
                        logger.debug(
                            "Failed to update source check status for %s:%s",
                            res.source_type,
                            res.target,
                        )
                if res.items:
                    collected_items.extend(res.items)

            try:
                (
                    leads,
                    content_deduped,
                    prefiltered_out,
                    budget_rejected,
                    author_muted,
                    llm_checked,
                    llm_rejected,
                ) = await self.filter_external_items_async(collected_items)
                new_leads = self.storage.save_leads(leads)
                new_leads.sort(key=_lead_priority_key)
            except Exception as exc:
                logger.exception("Failed to filter or persist external leads")
                errors.append(f"{type(exc).__name__}: {exc}")
                return ScanReport(
                    scanned_sources=scanned_sources,
                    fetched_items=fetched_items,
                    errors=errors,
                )

            if self.health_tracker is not None:
                yielded_by_key: dict[str, int] = {}
                for lead in leads:
                    key = (lead.source_key or f"{lead.source_type}:{lead.chat_id}").strip()
                    yielded_by_key[key] = yielded_by_key.get(key, 0) + 1
                for res in fetch_results:
                    s_key = f"{res.source_type}:{res.target}"
                    legal_blocked = sum(
                        1 for it in res.items if detect_legal_docs_requirement(it.text)[0]
                    )
                    yielded_cnt = yielded_by_key.get(s_key, 0)
                    if not yielded_cnt and res.items:
                        item_keys = {it.source_key for it in res.items if it.source_key}
                        yielded_cnt = sum(yielded_by_key.get(k, 0) for k in item_keys)
                    try:
                        self.health_tracker.record_run(
                            res.source_type,
                            res.target,
                            fetched=len(res.items),
                            yielded=yielded_cnt,
                            legal_docs_blocked=legal_blocked,
                            error=res.error or "",
                        )
                    except Exception:
                        logger.debug(
                            "Failed to record source health for %s:%s",
                            res.source_type,
                            res.target,
                        )

            return ScanReport(
                matched_orders=len(leads),
                new_leads=new_leads,
                errors=errors,
                content_deduped=content_deduped,
                prefiltered_out=prefiltered_out,
                llm_checked=llm_checked,
                llm_rejected=llm_rejected,
                scanned_sources=scanned_sources,
                fetched_items=fetched_items,
                budget_rejected=budget_rejected,
                author_muted=author_muted,
                source_breakdown=_build_source_breakdown(new_leads),
            )

    async def scan_all(
        self,
        source_types: Sequence[SourceType] | None = None,
    ) -> ScanReport:
        """Run Telegram and external radar scans concurrently and merge into a single ScanReport."""
        if source_types is None:
            run_tg = self.is_source_type_enabled(SOURCE_TELEGRAM)
            ext_types: Sequence[SourceType] | None = None
        else:
            norm_types = [
                str(st).strip().lower()
                for st in source_types
                if str(st).strip().lower() in VALID_SOURCES
            ]
            run_tg = SOURCE_TELEGRAM in norm_types
            ext_types = [st for st in norm_types if st in EXTERNAL_SOURCE_TYPES]  # type: ignore[misc]

        tasks: list[asyncio.Future[ScanReport] | Any] = []
        if run_tg:
            tasks.append(self.scan_once())
        if ext_types is None or len(ext_types) > 0:
            tasks.append(self.scan_external_once(source_types=ext_types))

        if not tasks:
            return ScanReport()

        raw_reports = await asyncio.gather(*tasks, return_exceptions=True)

        combined_leads: list[Lead] = []
        combined_errors: list[str] = []
        scanned_chats = 0
        fetched_messages = 0
        matched_orders = 0
        content_deduped = 0
        prefiltered_out = 0
        llm_checked = 0
        llm_rejected = 0
        scanned_sources = 0
        fetched_items = 0
        budget_rejected = 0
        author_muted = 0

        for rep in raw_reports:
            if isinstance(rep, BaseException):
                if isinstance(rep, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
                    raise rep
                combined_errors.append(f"scan_task_error: {rep}")
                continue
            scanned_chats += rep.scanned_chats
            fetched_messages += rep.fetched_messages
            matched_orders += rep.matched_orders
            content_deduped += rep.content_deduped
            prefiltered_out += rep.prefiltered_out
            llm_checked += rep.llm_checked
            llm_rejected += rep.llm_rejected
            scanned_sources += rep.scanned_sources
            fetched_items += rep.fetched_items
            budget_rejected += rep.budget_rejected
            author_muted += rep.author_muted
            combined_leads.extend(rep.new_leads)
            combined_errors.extend(rep.errors)

        combined_leads.sort(key=_lead_priority_key)
        return ScanReport(
            scanned_chats=scanned_chats,
            fetched_messages=fetched_messages,
            matched_orders=matched_orders,
            new_leads=combined_leads,
            errors=combined_errors,
            content_deduped=content_deduped,
            prefiltered_out=prefiltered_out,
            llm_checked=llm_checked,
            llm_rejected=llm_rejected,
            scanned_sources=scanned_sources,
            fetched_items=fetched_items,
            budget_rejected=budget_rejected,
            author_muted=author_muted,
            source_breakdown=_build_source_breakdown(combined_leads),
        )
