"""Unified async orchestrator combining all 9 US USD-to-Card fetchers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import inspect
import logging
import time
from typing import Any, Sequence
import urllib.parse

from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS, SourceType

try:
    from us_github_fiat_fetcher import USGitHubFiatFetcher
except ImportError:  # pragma: no cover
    USGitHubFiatFetcher = None  # type: ignore[assignment,misc]

try:
    from us_himalayas_fetcher import USHimalayasFetcher
except ImportError:  # pragma: no cover
    USHimalayasFetcher = None  # type: ignore[assignment,misc]

try:
    from us_hn_contract_fetcher import USHNContractFetcher
except ImportError:  # pragma: no cover
    USHNContractFetcher = None  # type: ignore[assignment,misc]

try:
    from us_jobicy_fetcher import USJobicyFetcher
except ImportError:  # pragma: no cover
    USJobicyFetcher = None  # type: ignore[assignment,misc]

try:
    from us_reddit_direct_fetcher import USRedditDirectFetcher
except ImportError:  # pragma: no cover
    USRedditDirectFetcher = None  # type: ignore[assignment,misc]

try:
    from us_remoteok_fetcher import USRemoteOKFetcher
except ImportError:  # pragma: no cover
    USRemoteOKFetcher = None  # type: ignore[assignment,misc]

try:
    from us_remotive_fetcher import USRemotiveFetcher
except ImportError:  # pragma: no cover
    USRemotiveFetcher = None  # type: ignore[assignment,misc]

try:
    from us_rss_boards_fetcher import USRSSBoardsFetcher
except ImportError:  # pragma: no cover
    USRSSBoardsFetcher = None  # type: ignore[assignment,misc]

try:
    from us_workingnomads_fetcher import USWorkingNomadsFetcher
except ImportError:  # pragma: no cover
    USWorkingNomadsFetcher = None  # type: ignore[assignment,misc]

try:
    from us_discourse_orders_fetcher import USDiscourseOrdersFetcher
except ImportError:  # pragma: no cover
    USDiscourseOrdersFetcher = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_US_DIRECT_SWARM_SOURCES",
    "DEFAULT_US_GIG_SOURCES",
    "DEFAULT_US_SOURCES",
    "USAggregateReport",
    "USSourceAggregator",
    "deduplicate_external_items",
]

DEFAULT_US_SOURCES: tuple[str, ...] = (
    "hn_contract",
    "remotive",
    "jobicy",
    "remoteok",
    "himalayas",
    "workingnomads",
    "rss_boards",
    "github_fiat",
)

DEFAULT_US_DIRECT_SWARM_SOURCES: tuple[str, ...] = (
    "discourse_direct",
    "hn_contract",
    "github_fiat",
)

DEFAULT_US_GIG_SOURCES: tuple[str, ...] = (
    "discourse_direct",
    "hn_contract",
    "github_fiat",
    "us_opire_usd",
)

ALL_US_SOURCES: tuple[str, ...] = (
    *DEFAULT_US_SOURCES,
    "discourse_direct",
    "us_freelance_projects",
    "us_opire_usd",
    "reddit_direct",
)

_SOURCE_TYPE_MAP: dict[str, SourceType] = {
    "discourse_direct": "rss",
    "hn_contract": "rss",
    "remotive": "rss",
    "jobicy": "rss",
    "remoteok": "rss",
    "himalayas": "rss",
    "workingnomads": "rss",
    "rss_boards": "rss",
    "github_fiat": "github",
    "us_opire_usd": "github",
    "us_freelance_projects": "rss",
    "reddit_direct": "reddit",
}


@dataclass(slots=True)
class USAggregateReport:
    """Aggregated outcome of running all configured US USD-to-Card fetchers."""

    items: list[ExternalItem] = field(default_factory=list)
    results_by_source: dict[str, ExternalFetchResult] = field(default_factory=dict)
    total_fetched: int = 0
    deduped_count: int = 0
    errors_by_source: dict[str, str] = field(default_factory=dict)
    elapsed_sec: float = 0.0


def _normalize_url(url: str) -> str:
    """Normalize an item URL for deduplication."""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme and parsed.netloc:
            path = parsed.path.rstrip("/")
            return urllib.parse.urlunsplit(
                (
                    parsed.scheme.lower(),
                    parsed.netloc.lower(),
                    path,
                    parsed.query,
                    "",
                )
            )
    except ValueError:
        pass
    return raw.rstrip("/").lower()


def _normalize_title_fingerprint(title: str) -> str:
    """Normalize item title to a lowercase 80-char fingerprint."""
    return " ".join((title or "").lower().split())[:80]


def deduplicate_external_items(
    items: Sequence[ExternalItem],
) -> tuple[list[ExternalItem], int]:
    """Deduplicate ExternalItem sequence by normalized (url or external_id, title[:80])."""
    deduped: list[ExternalItem] = []
    seen_keys: set[tuple[str, str]] = set()
    seen_urls: set[str] = set()

    for item in items:
        norm_url = _normalize_url(item.url)
        norm_id = (item.external_id or "").strip().lower()
        norm_title = _normalize_title_fingerprint(item.title)
        primary_id = norm_url or norm_id
        key = (primary_id, norm_title)

        if norm_url and norm_url in seen_urls:
            continue
        if primary_id and key in seen_keys:
            continue
        if not primary_id and norm_title and ("", norm_title) in seen_keys:
            continue

        if norm_url:
            seen_urls.add(norm_url)
        seen_keys.add(key)
        deduped.append(item)

    deduped_count = len(items) - len(deduped)
    return deduped, deduped_count


def _call_with_supported_kwargs(fn: Any, candidate_kwargs: dict[str, Any]) -> Any:
    """Invoke a callable passing only keyword arguments it accepts."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn()

    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(**candidate_kwargs)

    filtered = {k: v for k, v in candidate_kwargs.items() if k in params}
    return fn(**filtered)


class USSourceAggregator:
    """Async orchestrator for all 9 US USD-to-Card freelance/contract fetchers."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_concurrency: int = 5,
        github_token: str = "",
    ) -> None:
        self.timeout = max(1.0, float(timeout))
        self.max_concurrency = max(1, int(max_concurrency))
        self.github_token = (github_token or "").strip()

    async def _run_source(
        self,
        source_name: str,
        *,
        limit_per_source: int,
        max_age_hours: int,
        worldwide_only: bool,
        exclude_crypto: bool,
    ) -> list[tuple[str, ExternalFetchResult]]:
        """Execute a single named fetcher and normalize its output into (key, ExternalFetchResult) pairs."""
        src = source_name.strip().lower()
        source_type: SourceType = _SOURCE_TYPE_MAP.get(src, SOURCE_RSS)

        if src == "hn_contract":
            if USHNContractFetcher is None:
                raise RuntimeError("USHNContractFetcher is unavailable")
            fetcher = USHNContractFetcher(timeout_sec=self.timeout)
            raw = await fetcher.fetch(
                limit=limit_per_source,
                max_age_hours=max_age_hours,
                exclude_crypto=exclude_crypto,
                exclude_us_only=worldwide_only,
            )
        elif src == "remotive":
            if USRemotiveFetcher is None:
                raise RuntimeError("USRemotiveFetcher is unavailable")
            fetcher = USRemotiveFetcher(timeout=self.timeout)
            raw = await fetcher.fetch(
                limit=limit_per_source,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
            )
        elif src == "jobicy":
            if USJobicyFetcher is None:
                raise RuntimeError("USJobicyFetcher is unavailable")
            fetcher = USJobicyFetcher()
            raw = await fetcher.fetch(
                count=limit_per_source,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
            )
        elif src == "remoteok":
            if USRemoteOKFetcher is None:
                raise RuntimeError("USRemoteOKFetcher is unavailable")
            fetcher = USRemoteOKFetcher(timeout=self.timeout)
            raw = await fetcher.fetch(
                limit=limit_per_source,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
                exclude_crypto=exclude_crypto,
            )
        elif src == "himalayas":
            if USHimalayasFetcher is None:
                raise RuntimeError("USHimalayasFetcher is unavailable")
            fetcher = USHimalayasFetcher(timeout=self.timeout)
            raw = await fetcher.fetch(
                limit=limit_per_source,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
                usd_only=True,
            )
        elif src == "workingnomads":
            if USWorkingNomadsFetcher is None:
                raise RuntimeError("USWorkingNomadsFetcher is unavailable")
            fetcher = USWorkingNomadsFetcher(timeout=self.timeout)
            raw = await fetcher.fetch(
                limit=limit_per_source,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
            )
        elif src == "rss_boards":
            if USRSSBoardsFetcher is None:
                raise RuntimeError("USRSSBoardsFetcher is unavailable")
            fetcher = USRSSBoardsFetcher(
                timeout_sec=self.timeout,
                max_concurrency=self.max_concurrency,
            )
            raw = await fetcher.fetch_all(
                limit_per_board=limit_per_source,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
                exclude_crypto=exclude_crypto,
            )
        elif src == "github_fiat":
            if USGitHubFiatFetcher is None:
                raise RuntimeError("USGitHubFiatFetcher is unavailable")
            fetcher = USGitHubFiatFetcher(
                token=self.github_token,
                timeout_sec=self.timeout,
            )
            raw = await fetcher.fetch(
                limit=limit_per_source,
                max_age_hours=max_age_hours,
                exclude_crypto=exclude_crypto,
            )
        elif src == "reddit_direct":
            if USRedditDirectFetcher is None:
                raise RuntimeError("USRedditDirectFetcher is unavailable")
            fetcher = USRedditDirectFetcher()
            raw = await _call_with_supported_kwargs(
                fetcher.fetch_all,
                {
                    "limit": limit_per_source,
                    "limit_per_subreddit": limit_per_source,
                    "max_age_hours": max_age_hours,
                    "worldwide_only": worldwide_only,
                    "exclude_crypto": exclude_crypto,
                },
            )
        elif src == "discourse_direct":
            if USDiscourseOrdersFetcher is None:
                raise RuntimeError("USDiscourseOrdersFetcher is unavailable")
            fetcher = USDiscourseOrdersFetcher(
                timeout_sec=self.timeout,
                max_concurrency=self.max_concurrency,
            )
            raw = await fetcher.fetch_all(
                limit_per_board=limit_per_source,
                max_age_hours=max_age_hours,
                exclude_crypto=exclude_crypto,
            )
        elif src == "us_opire_usd":
            from us_opire_fiat_fetcher import USOpireFiatFetcher

            fetcher = USOpireFiatFetcher()
            raw = await fetcher.fetch(
                limit=limit_per_source,
                exclude_crypto=exclude_crypto,
            )
        elif src == "us_freelance_projects":
            from us_freelancer_projects_fetcher import USFreelancerProjectsFetcher

            fetcher = USFreelancerProjectsFetcher()
            raw = await fetcher.fetch(
                limit=limit_per_source,
                exclude_crypto=exclude_crypto,
            )
        else:
            raise ValueError(f"Unknown US source: {source_name!r}")

        return self._normalize_raw_result(src, source_type, raw)

    @staticmethod
    def _normalize_raw_result(
        source_name: str,
        source_type: SourceType,
        raw: Any,
    ) -> list[tuple[str, ExternalFetchResult]]:
        """Normalize ExternalFetchResult, list[ExternalFetchResult], or list[ExternalItem]."""
        if isinstance(raw, ExternalFetchResult):
            return [(source_name, raw)]

        if isinstance(raw, list):
            if not raw:
                return [
                    (
                        source_name,
                        ExternalFetchResult(
                            source_type=source_type,
                            target=source_name,
                            items=[],
                        ),
                    )
                ]
            if all(isinstance(x, ExternalFetchResult) for x in raw):
                normalized: list[tuple[str, ExternalFetchResult]] = []
                for idx, res in enumerate(raw):
                    board_target = (res.target or f"board_{idx}").strip()
                    key = f"{source_name}:{board_target}"
                    normalized.append((key, res))
                return normalized
            if all(isinstance(x, ExternalItem) for x in raw):
                return [
                    (
                        source_name,
                        ExternalFetchResult(
                            source_type=source_type,
                            target=source_name,
                            items=list(raw),
                        ),
                    )
                ]

        raise TypeError(
            f"Unexpected return type from {source_name}: {type(raw).__name__}"
        )

    async def fetch_all(
        self,
        *,
        sources: Sequence[str] | None = None,
        limit_per_source: int = 30,
        max_age_hours: int = 336,
        worldwide_only: bool = True,
        exclude_crypto: bool = True,
    ) -> USAggregateReport:
        """Fetch from all selected US USD-to-Card sources concurrently with error isolation."""
        started = time.monotonic()
        selected = list(sources) if sources is not None else list(DEFAULT_US_SOURCES)
        deduped_sources: list[str] = []
        seen_src: set[str] = set()
        for s in selected:
            norm = str(s).strip().lower()
            if norm and norm not in seen_src:
                seen_src.add(norm)
                deduped_sources.append(norm)

        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def _guarded_run(src: str) -> tuple[str, list[tuple[str, ExternalFetchResult]] | None, str]:
            async with semaphore:
                try:
                    pairs = await self._run_source(
                        src,
                        limit_per_source=limit_per_source,
                        max_age_hours=max_age_hours,
                        worldwide_only=worldwide_only,
                        exclude_crypto=exclude_crypto,
                    )
                    return src, pairs, ""
                except Exception as exc:  # noqa: BLE001
                    logger.warning("US source %s failed: %s", src, exc)
                    return src, None, str(exc) or exc.__class__.__name__

        outcomes = await asyncio.gather(
            *(_guarded_run(src) for src in deduped_sources),
            return_exceptions=False,
        )

        raw_items: list[ExternalItem] = []
        results_by_source: dict[str, ExternalFetchResult] = {}
        errors_by_source: dict[str, str] = {}

        for src, pairs, err in outcomes:
            if err or pairs is None:
                err_msg = err or "Unknown error"
                errors_by_source[src] = err_msg
                results_by_source[src] = ExternalFetchResult(
                    source_type=_SOURCE_TYPE_MAP.get(src, SOURCE_RSS),
                    target=src,
                    items=[],
                    error=err_msg,
                )
                continue

            for key, res in pairs:
                results_by_source[key] = res
                if res.error:
                    errors_by_source[key] = res.error
                if res.items:
                    raw_items.extend(res.items)

        total_fetched = len(raw_items)
        deduped_items, deduped_count = deduplicate_external_items(raw_items)
        elapsed_sec = round(time.monotonic() - started, 4)

        return USAggregateReport(
            items=deduped_items,
            results_by_source=results_by_source,
            total_fetched=total_fetched,
            deduped_count=deduped_count,
            errors_by_source=errors_by_source,
            elapsed_sec=elapsed_sec,
        )
