"""Live GitHub Issues API fetcher for non-crypto FIAT USD paid bounties & freelance contracts."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
from typing import Any, Sequence
import urllib.error
import urllib.parse
import urllib.request

from contracts import ExternalFetchResult, ExternalItem, SOURCE_GITHUB

logger = logging.getLogger(__name__)

GITHUB_SEARCH_ISSUES_URL = "https://api.github.com/search/issues"
DEFAULT_MAX_UNAUTH_QUERIES = 3
MAX_RESPONSE_BYTES = 4 * 1024 * 1024 + 1
_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})

# Curated GitHub Search queries targeting FIAT USD bounties/contracts.
# Each query stays safely under GitHub's 256-char and <=5 boolean operator limits.
DEFAULT_US_GITHUB_FIAT_QUERIES: tuple[str, ...] = (
    'is:issue is:open ("algora" OR "polar.sh" OR "bounty") "$" -USDC -USDT -crypto -solana -ton -web3',
    'is:issue is:open ("stripe" OR "wise" OR "paypal" OR "invoice") ("bounty" OR "paid") -USDC -USDT -crypto -web3',
    'is:issue is:open ("$" OR "USD") ("freelance" OR "contract" OR "bounty") -USDC -USDT -crypto -solana -ton -web3',
)

_CRYPTO_EXCLUSION_RE = re.compile(
    r"(?:"
    r"\busdc\b|\busdt\b|\bbusd\b|\bdai\b|\bbtc\b|\bbitcoin\b"
    r"|\beth\b|\bethereum\b|\bsol\b|\bsolana\b|\btoncoin\b"
    r"|\bton\s+(?:bounty|reward|grant|payment|wallet|network|blockchain)\b"
    r"|\bweb3\b|\bsuperteam\b|\bcrypto(?:currency)?\b|\bdefi\b|\bnft\b"
    r"|\berc-?20\b|\btrc-?20\b|\bmetamask\b|\bphantom\b|\bairdrop\b|\bon-?chain\b"
    r"|\bsmart\s*contract\b|\btoken\s+reward\b"
    r")",
    re.IGNORECASE,
)

_USD_DOLLAR_PREFIX_RE = re.compile(
    r"\$\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?:\s*(?:usd|us\s*dollars?))?\b",
    re.IGNORECASE,
)
_USD_SUFFIX_RE = re.compile(
    r"\b(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s*(?:usd|us\s*dollars?|dollars?)\b",
    re.IGNORECASE,
)
_GITHUB_REPO_PATH_RE = re.compile(
    r"(?:https?://(?:api\.)?github\.com/(?:repos/)?)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)


def _parse_iso_datetime(raw: str) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_owner_repo(issue: dict[str, Any]) -> tuple[str, str]:
    for key in ("repository_url", "html_url", "url"):
        val = str(issue.get(key) or "")
        match = _GITHUB_REPO_PATH_RE.search(val)
        if match:
            owner_repo = match.group(1)
            owner, _, repo = owner_repo.partition("/")
            if owner and repo:
                return owner, repo
    return "", ""


def _extract_usd_budget_hint(*texts: str) -> str:
    best_val = 0.0
    best_str = ""
    for text in texts:
        if not text:
            continue
        for pattern in (_USD_DOLLAR_PREFIX_RE, _USD_SUFFIX_RE):
            for match in pattern.finditer(text):
                whole = match.group(1).replace(",", "")
                frac = match.group(2) or ""
                try:
                    amount = float(f"{whole}.{frac}" if frac else whole)
                except ValueError:
                    continue
                if amount <= 0:
                    continue
                if amount > best_val:
                    best_val = amount
                    if frac and int(frac) > 0:
                        best_str = f"${amount:,.2f}"
                    else:
                        best_str = f"${int(amount):,}"
    return best_str


def _is_crypto_issue(
    *,
    title: str,
    body: str,
    labels: Sequence[str],
    owner_repo: str,
    html_url: str,
) -> bool:
    combined = "\n".join([title, body, " ".join(labels), owner_repo, html_url])
    return bool(_CRYPTO_EXCLUSION_RE.search(combined))


def _validate_http_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in _ALLOWED_URL_SCHEMES:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")


def parse_github_usd_issues(
    payload: dict[str, Any],
    *,
    limit: int = 30,
    max_age_hours: int = 336,
    exclude_crypto: bool = True,
) -> list[ExternalItem]:
    """Parse GitHub Search Issues API JSON payload into fiat-USD ExternalItems."""
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return []

    capped_limit = max(1, int(limit))
    cutoff: datetime | None = None
    if max_age_hours > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=int(max_age_hours))

    results: list[ExternalItem] = []
    seen_ids: set[str] = set()

    for issue in raw_items:
        if not isinstance(issue, dict):
            continue
        if "pull_request" in issue:
            continue
        state = str(issue.get("state") or "open").strip().lower()
        if state and state != "open":
            continue

        title = str(issue.get("title") or "").strip()
        if not title:
            continue
        body = str(issue.get("body") or "").strip()
        html_url = str(issue.get("html_url") or "").strip()

        # Reject random users begging maintainers with "[Bounty Proposal]" or non-maintainer issues
        if re.search(r"\[?\s*bounty\s+proposal\b|proposing\s+a\s+(?:paid\s+contribution|documentation\s+bounty)", f"{title}\n{body[:400]}", re.IGNORECASE):
            continue
        assoc = str(issue.get("author_association") or "").strip().upper()
        if assoc and assoc not in ("OWNER", "MEMBER", "COLLABORATOR"):
            continue

        created_raw = str(issue.get("created_at") or issue.get("updated_at") or "").strip()
        if cutoff is not None and created_raw:
            created_dt = _parse_iso_datetime(created_raw)
            if created_dt is not None and created_dt < cutoff:
                continue

        owner, repo = _extract_owner_repo(issue)
        owner_repo = f"{owner}/{repo}" if owner and repo else "unknown/unknown"

        raw_labels = issue.get("labels")
        labels: list[str] = []
        if isinstance(raw_labels, list):
            for lbl in raw_labels:
                if isinstance(lbl, dict):
                    name = str(lbl.get("name") or "").strip()
                    if name:
                        labels.append(name)
                elif isinstance(lbl, str) and lbl.strip():
                    labels.append(lbl.strip())

        if exclude_crypto and _is_crypto_issue(
            title=title,
            body=body,
            labels=labels,
            owner_repo=owner_repo,
            html_url=html_url,
        ):
            continue

        user_obj = issue.get("user")
        author = ""
        if isinstance(user_obj, dict):
            author = str(user_obj.get("login") or "").strip()

        number = issue.get("number")
        if owner_repo != "unknown/unknown" and number is not None:
            external_id = f"us_github_usd:{owner_repo}#{number}"
        elif issue.get("id") is not None:
            external_id = f"us_github_usd:{issue['id']}"
        elif html_url:
            external_id = f"us_github_usd:{html_url}"
        else:
            continue

        if external_id in seen_ids:
            continue
        seen_ids.add(external_id)

        budget_hint = _extract_usd_budget_hint(title, body, " ".join(labels))
        contact = f"@{author}" if author else html_url
        source_key = f"us_github_usd:{owner_repo}"

        text_parts = [title]
        if budget_hint:
            text_parts.append(f"Budget: {budget_hint} USD")
        if labels:
            text_parts.append(f"Labels: {', '.join(labels[:6])}")
        if body:
            text_parts.append(body[:1200])
        if html_url:
            text_parts.append(html_url)
        combined_text = "\n".join(text_parts)

        tags = list(labels)
        for tag in ("usd", "fiat"):
            if tag not in {t.lower() for t in tags}:
                tags.append(tag)

        results.append(
            ExternalItem(
                source_type=SOURCE_GITHUB,
                source_key=source_key,
                external_id=external_id,
                title=title,
                text=combined_text,
                body=body,
                url=html_url,
                published_at=created_raw,
                author=author,
                contact=contact,
                chat_title=f"GitHub USD: {owner_repo}",
                flair=", ".join(labels[:5]),
                tags=tags,
                budget_hint=budget_hint,
                is_crypto_hint=False,
            )
        )
        if len(results) >= capped_limit:
            break

    return results


class _GitHubRateLimitError(RuntimeError):
    """Raised internally when GitHub Search API returns HTTP 403/429 rate limit."""


class USGitHubFiatFetcher:
    """Async GitHub Issues API fetcher for non-crypto FIAT USD bounties and contracts."""

    def __init__(
        self,
        *,
        token: str | None = None,
        timeout_sec: float = 15.0,
        max_unauth_queries: int = DEFAULT_MAX_UNAUTH_QUERIES,
        user_agent: str = "tg-scout-radar-fiat/2.0",
    ) -> None:
        env_token = os.getenv("GITHUB_TOKEN", "").strip()
        self._token = (token if token is not None else env_token).strip()
        self._timeout_sec = max(2.0, float(timeout_sec))
        self._max_unauth_queries = max(1, int(max_unauth_queries))
        self._user_agent = user_agent or "tg-scout-radar-fiat/2.0"

    def _fetch_query_sync(self, query: str, per_page: int) -> dict[str, Any]:
        params = urllib.parse.urlencode(
            {
                "q": query,
                "sort": "created",
                "order": "desc",
                "per_page": str(max(1, min(100, int(per_page)))),
            }
        )
        url = f"{GITHUB_SEARCH_ISSUES_URL}?{params}"
        _validate_http_url(url)
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": self._user_agent,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"

        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout_sec) as resp:
                raw_bytes = resp.read(MAX_RESPONSE_BYTES)
                if len(raw_bytes) >= MAX_RESPONSE_BYTES:
                    raise RuntimeError(
                        f"GitHub API response exceeded maximum size ({MAX_RESPONSE_BYTES - 1} bytes)"
                    )
                raw = raw_bytes.decode("utf-8", errors="replace")
                data = json.loads(raw)
                return data if isinstance(data, dict) else {}
        except urllib.error.HTTPError as exc:
            body_text = ""
            try:
                body_text = exc.read(1024).decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            if exc.code in (403, 429):
                raise _GitHubRateLimitError(
                    f"GitHub API rate limit ({exc.code}): {body_text or exc.reason}"
                ) from exc
            raise RuntimeError(f"GitHub API HTTP {exc.code}: {body_text or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"GitHub API network error: {exc.reason}") from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"GitHub API invalid JSON: {exc}") from exc

    async def fetch(
        self,
        *,
        queries: Sequence[str] | None = None,
        limit: int = 30,
        max_age_hours: int = 336,
        exclude_crypto: bool = True,
    ) -> ExternalFetchResult:
        """Fetch open FIAT USD issues from GitHub Search API without crashing on rate limits."""
        selected_queries = list(queries) if queries is not None else list(DEFAULT_US_GITHUB_FIAT_QUERIES)
        selected_queries = [q.strip() for q in selected_queries if q and q.strip()]
        if not self._token:
            selected_queries = selected_queries[: self._max_unauth_queries]

        if not selected_queries:
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target="us_github_usd",
                items=[],
                error="No GitHub USD queries configured",
            )

        capped_limit = max(1, int(limit))
        per_page = min(100, max(capped_limit, 30))
        collected: list[ExternalItem] = []
        seen_external_ids: set[str] = set()
        errors: list[str] = []

        for query in selected_queries:
            if len(collected) >= capped_limit:
                break
            try:
                payload = await asyncio.to_thread(self._fetch_query_sync, query, per_page)
            except _GitHubRateLimitError as exc:
                logger.warning("%s", exc)
                errors.append(str(exc))
                break
            except Exception as exc:
                logger.warning("GitHub USD query failed (%s): %s", query[:60], exc)
                errors.append(str(exc))
                continue

            parsed = parse_github_usd_issues(
                payload,
                limit=capped_limit - len(collected),
                max_age_hours=max_age_hours,
                exclude_crypto=exclude_crypto,
            )
            for item in parsed:
                if item.external_id in seen_external_ids:
                    continue
                seen_external_ids.add(item.external_id)
                collected.append(item)
                if len(collected) >= capped_limit:
                    break

        error_msg = "; ".join(errors) if (errors and not collected) else ""
        return ExternalFetchResult(
            source_type=SOURCE_GITHUB,
            target="us_github_usd",
            items=collected,
            error=error_msg,
        )
