"""Live fetcher for Opire one-off coding bounties paid in fiat USD.

Opire (https://api.opire.dev/rewards) lists paid GitHub coding tasks whose
rewards are denominated in USD cents (fiat payout via Stripe/bank transfer).
This module fetches and normalizes those rewards into ``ExternalItem`` objects
compatible with the tg-scout radar pipeline.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from contracts import ExternalFetchResult, ExternalItem, SOURCE_GITHUB

OPIRE_API_URL: str = "https://api.opire.dev/rewards"
OPIRE_SOURCE_KEY: str = "us_opire_usd"
DEFAULT_TIMEOUT_SEC: float = 20.0
DEFAULT_USER_AGENT: str = "tg-scout-radar/2.0 (+https://api.opire.dev/rewards)"
MAX_RESPONSE_BYTES: int = 4 * 1024 * 1024 + 1

_CRYPTO_RE = re.compile(
    r"(?:"
    r"\b(?:crypto|cryptocurrency|web3|x402|on-?chain|blockchain|defi|dapp|nft|nfts"
    r"|solana|ethereum|polygon|arbitrum|optimism|avalanche|cosmos|bitcoin|btc|eth"
    r"|usdc|usdt|dai|memecoin|airdrop|tokenomics|erc-?20|erc-?721|spl\s+token"
    r"|solidity|hardhat|foundry|wagmi|viem|metamask|walletconnect|phantom\s+wallet"
    r"|smart\s+contracts?|crypto\s+wallet|crypto\s+token|on-?chain\s+token|dex|zk-?proof|zkp)\b"
    r")",
    re.IGNORECASE,
)


def _validate_api_url(url: str) -> str:
    """Ensure the API URL uses strictly http:// or https:// with a host."""
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme or missing host: {url!r}")
    return urllib.parse.urlunsplit(parsed)


def _format_usd_fixed(amount_usd: float) -> str:
    """Format a USD amount as '$100 USD fixed' or '$100.50 USD fixed'."""
    if amount_usd.is_integer():
        return f"${int(amount_usd)} USD fixed"
    return f"${amount_usd:.2f} USD fixed"


def _parse_epoch_ms(value: Any) -> tuple[str, float]:
    """Convert an epoch-ms timestamp to (ISO-8601 UTC string, sort key seconds)."""
    if value is None or isinstance(value, bool):
        return "", 0.0
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return "", 0.0
    if raw <= 0:
        return "", 0.0
    seconds = raw / 1000.0 if raw > 1e11 else raw
    try:
        dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return "", 0.0
    return dt.isoformat(), seconds


def _extract_repo_slug(project_url: str, issue_url: str) -> str:
    """Extract 'owner/repo' from a GitHub project or issue URL."""
    for candidate in (project_url, issue_url):
        if not candidate:
            continue
        parsed = urllib.parse.urlsplit(candidate)
        if parsed.hostname and "github.com" in parsed.hostname.lower():
            parts = [p for p in parsed.path.strip("/").split("/") if p]
            if len(parts) >= 2:
                return f"{parts[0]}/{parts[1].removesuffix('.git')}"
    return ""


def _is_crypto_reward(
    title: str,
    issue_url: str,
    project_url: str,
    org_name: str,
    langs: list[str],
) -> bool:
    """Return True when reward metadata clearly targets crypto/web3/x402/on-chain work."""
    haystack = " ".join((title, issue_url, project_url, org_name, " ".join(langs)))
    return bool(_CRYPTO_RE.search(haystack))


def parse_opire_rewards(
    data: list[Any],
    *,
    limit: int = 40,
    min_usd: float = 30.0,
    exclude_crypto: bool = True,
) -> list[ExternalItem]:
    """Parse raw JSON rewards list from Opire API into ``ExternalItem`` objects."""
    if not isinstance(data, list) or limit <= 0:
        return []

    parsed_rows: list[tuple[float, ExternalItem]] = []
    seen_ids: set[str] = set()

    for raw in data:
        if not isinstance(raw, dict):
            continue

        pending = raw.get("pendingPrice")
        if not isinstance(pending, dict):
            continue
        if str(pending.get("unit") or "").strip().upper() != "USD_CENT":
            continue

        raw_value = pending.get("value")
        if raw_value is None or isinstance(raw_value, bool):
            continue
        try:
            cents = float(raw_value)
        except (TypeError, ValueError):
            continue

        amount_usd = cents / 100.0
        if amount_usd <= 0 or amount_usd < float(min_usd):
            continue

        title = str(raw.get("title") or "").strip()
        issue_url = str(raw.get("url") or "").strip()
        if not title and not issue_url:
            continue

        raw_langs = raw.get("programmingLanguages")
        langs: list[str] = []
        if isinstance(raw_langs, list):
            seen_lang: set[str] = set()
            for lang in raw_langs:
                cleaned = str(lang or "").strip()
                low = cleaned.lower()
                if cleaned and low not in seen_lang:
                    seen_lang.add(low)
                    langs.append(cleaned)

        project = raw.get("project") if isinstance(raw.get("project"), dict) else {}
        project_url = str(project.get("url") or "").strip()

        org = raw.get("organization") if isinstance(raw.get("organization"), dict) else {}
        org_name = str(org.get("name") or org.get("login") or "").strip()

        if exclude_crypto and _is_crypto_reward(title, issue_url, project_url, org_name, langs):
            continue

        raw_id = str(raw.get("id") or "").strip()
        external_id = f"opire:{raw_id}" if raw_id else f"opire:{issue_url or title}"
        if external_id in seen_ids:
            continue
        seen_ids.add(external_id)

        published_at, sort_ts = _parse_epoch_ms(raw.get("createdAt"))
        budget_hint = _format_usd_fixed(amount_usd)
        repo_slug = _extract_repo_slug(project_url, issue_url)
        platform = str(raw.get("platform") or "GitHub").strip() or "GitHub"

        lines = [title or "Opire paid coding task", f"Reward: {budget_hint} (fiat USD payout via Opire)"]
        if repo_slug:
            lines.append(f"Repository: {repo_slug}")
        elif org_name:
            lines.append(f"Organization: {org_name}")
        if langs:
            lines.append(f"Languages: {', '.join(langs)}")
        lines.append(f"Platform: {platform}")
        if issue_url:
            lines.append(f"Issue: {issue_url}")

        text = "\n".join(lines)
        tags = ["us_usd_gig", "one_off_task", "opire_fiat_usd", *langs]
        author = org_name or (repo_slug.split("/", 1)[0] if repo_slug else "")
        chat_title = f"Opire: {repo_slug}" if repo_slug else "Opire Fiat USD"

        item = ExternalItem(
            source_type=SOURCE_GITHUB,
            source_key=OPIRE_SOURCE_KEY,
            external_id=external_id,
            title=title or f"{repo_slug} bounty ({budget_hint})",
            text=text,
            body=text,
            url=issue_url or project_url,
            published_at=published_at,
            author=author,
            contact=issue_url,
            chat_title=chat_title,
            flair="fiat_usd",
            tags=tags,
            budget_hint=budget_hint,
            is_crypto_hint=False,
        )
        parsed_rows.append((sort_ts, item))

    parsed_rows.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in parsed_rows[: int(limit)]]


class USOpireFiatFetcher:
    """Async client that fetches fiat USD coding bounties from the Opire API."""

    def __init__(
        self,
        *,
        api_url: str = OPIRE_API_URL,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.api_url = api_url
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.user_agent = user_agent

    def _fetch_json_sync(self) -> Any:
        validated_url = _validate_api_url(self.api_url)
        req = urllib.request.Request(
            validated_url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            raw_bytes = resp.read(MAX_RESPONSE_BYTES)
            if len(raw_bytes) >= MAX_RESPONSE_BYTES:
                raise ValueError(
                    f"Opire API response exceeded maximum size of {MAX_RESPONSE_BYTES - 1} bytes"
                )
            payload = raw_bytes.decode(charset, errors="replace")
        return json.loads(payload)

    async def fetch(
        self,
        *,
        limit: int = 40,
        min_usd: float = 30.0,
        exclude_crypto: bool = True,
    ) -> ExternalFetchResult:
        """Fetch and normalize Opire fiat USD rewards into an ``ExternalFetchResult``."""
        try:
            payload = await asyncio.to_thread(self._fetch_json_sync)
        except urllib.error.HTTPError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target=OPIRE_SOURCE_KEY,
                items=[],
                error=f"HTTP {exc.code}: {exc.reason}",
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target=OPIRE_SOURCE_KEY,
                items=[],
                error=f"Network error: {exc}",
            )
        except json.JSONDecodeError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target=OPIRE_SOURCE_KEY,
                items=[],
                error=f"Invalid JSON from Opire API: {exc}",
            )
        except Exception as exc:  # pragma: no cover - defensive boundary
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target=OPIRE_SOURCE_KEY,
                items=[],
                error=str(exc),
            )

        if not isinstance(payload, list):
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target=OPIRE_SOURCE_KEY,
                items=[],
                error=f"Unexpected Opire payload type: {type(payload).__name__}",
            )

        items = parse_opire_rewards(
            payload,
            limit=limit,
            min_usd=min_usd,
            exclude_crypto=exclude_crypto,
        )
        return ExternalFetchResult(
            source_type=SOURCE_GITHUB,
            target=OPIRE_SOURCE_KEY,
            items=items,
        )
