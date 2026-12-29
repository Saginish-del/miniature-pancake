"""Standalone CLI benchmark for deterministic tg-scout radar stages and anti-ReDoS safety.

Usage:
    python radar_benchmark.py [--count 1000] [--leads 250] [--redos-limit-ms 50.0]

Zero third-party dependencies (stdlib + local project modules only).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import sys
import time
from typing import Callable, Sequence

from budget_intelligence import parse_budget_insight
from contact_extractor import extract_all_contacts
from contracts import (
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
    SourceType,
)
from dedup_engine import deduplicate_leads
from direct_contact_verifier import verify_direct_contact
from docs_and_kyc_shield import inspect_docs_and_kyc
from llm_filter import prefilter_post
from non_dev_filter import detect_non_dev_or_news
from order_heuristics import analyze_order_heuristics
from payment_policy import (
    detect_crypto_payment_extended,
    detect_kzt_payment_extended,
    detect_legal_docs_requirement,
)
from scam_guard import assess_order_risk
from us_client_vetting import vet_us_client
from us_rate_normalizer import parse_us_rate
from us_scoring_engine import evaluate_us_usd_card_order
from us_timezone_overlap import analyze_us_timezone_overlap
from us_usd_policy import inspect_us_usd_order
from usd_card_payout_calculator import compare_usd_card_payouts

DEFAULT_COUNT = 1000
DEFAULT_LEADS_COUNT = 250
DEFAULT_REDOS_LIMIT_MS = 50.0


@dataclass(slots=True)
class SamplePost:
    """Synthetic freelance post for benchmarking."""

    text: str
    title: str = ""
    source_type: SourceType = SOURCE_TELEGRAM
    source_key: str = ""
    stack: tuple[str, ...] = ()
    budget_usd: float | None = None


@dataclass(slots=True)
class StageResult:
    """Throughput timing summary for a single benchmark stage."""

    stage: str
    items: int
    total_ms: float

    @property
    def ms_per_item(self) -> float:
        return (self.total_ms / self.items) if self.items > 0 else 0.0

    @property
    def items_per_sec(self) -> float:
        return (self.items / (self.total_ms / 1000.0)) if self.total_ms > 0 else 0.0


@dataclass(slots=True)
class RedosCheckResult:
    """Worst-case single-input latency across adversarial ReDoS inputs."""

    stage: str
    adv_cases: int
    max_ms_per_item: float
    total_ms: float
    passed: bool


_BASE_POSTS: tuple[SamplePost, ...] = (
    SamplePost(
        text=(
            "Нужен Telegram-бот на Python (aiogram 3) для приема заявок и оплаты. "
            "Без ИП, без договора, перевод на Kaspi Gold или USDT TRC20. "
            "Бюджет: 150 000 тенге. Пишите в тг @kz_client_dev"
        ),
        title="Telegram-бот на Python для заявок",
        source_type=SOURCE_TELEGRAM,
        source_key="kzfreelance",
        stack=("python", "aiogram"),
        budget_usd=300.0,
    ),
    SamplePost(
        text=(
            "Срочно требуется доработать парсер цен (Playwright + FastAPI). "
            "Оплата 250 USDT или на Halyk Bank сразу после сдачи. "
            "ТЗ готово: 1) обход 3 сайтов 2) выгрузка в JSON 3) деплой в Docker. "
            "Контакт: https://t.me/fast_buyer_kz"
        ),
        title="Доработка парсера Playwright",
        source_type=SOURCE_TELEGRAM,
        source_key="zakazy_it",
        stack=("python", "playwright", "fastapi"),
        budget_usd=250.0,
    ),
    SamplePost(
        text=(
            "[Hiring] Looking for a Python/Go developer to build a CLI tool and webhook API "
            "for Solana wallet alerts. Budget: $400 - $600 paid in USDC on Base or SOL. "
            "No KYC required. DM me or email devops@acme-crypto.io"
        ),
        title="[Hiring] Python/Go CLI tool for Solana alerts",
        source_type=SOURCE_REDDIT,
        source_key="Jobs4Bitcoins",
        stack=("python", "go", "solana"),
        budget_usd=500.0,
    ),
    SamplePost(
        text=(
            "[Bounty $350] Implement Telegram Mini App integration and REST endpoint "
            "with acceptance criteria and unit tests. Paid in USDT/TON upon PR merge. "
            "See https://github.com/example-org/cool-repo/issues/42"
        ),
        title="[Bounty $350] Telegram Mini App integration",
        source_type=SOURCE_GITHUB,
        source_key="example-org/cool-repo",
        stack=("telegram", "api"),
        budget_usd=350.0,
    ),
    SamplePost(
        text=(
            "Требуется разработчик по договору ГПХ с оформлением ИП или ТОО. "
            "Нужны ЭСФ, АВР, закрывающие документы и выставить счет на р/с с НДС. "
            "Бюджет 450 000 ₸. Контакт hr@corp-company.kz"
        ),
        title="Разработка сервиса по договору с ТОО",
        source_type=SOURCE_RSS,
        source_key="freelancehunt.com",
        stack=("python", "django"),
        budget_usd=900.0,
    ),
    SamplePost(
        text=(
            "Ищем в штат Middle Python Backend разработчика. Гибридный формат, "
            "офис в Алматы, испытательный срок 3 месяца, ДМС со стоматологией, "
            "зарплатная вилка от 900 000 тенге. Отправьте свое резюме на jobs@bigtech.kz"
        ),
        title="Middle Python Backend в штат",
        source_type=SOURCE_TELEGRAM,
        source_key="job_python",
        stack=("python", "postgres"),
        budget_usd=1800.0,
    ),
    SamplePost(
        text=(
            "Сделать n8n автоматизацию + AI-агент (OpenAI/Claude) для обработки лидов "
            "в Telegram. Оплата 120k ₸ на Freedom Bank или CryptoBot (TON). "
            "Подробности по ТЗ, связь @ai_founder_kz или +7 701 555 44 33"
        ),
        title="AI-агент и автоматизация n8n",
        source_type=SOURCE_TELEGRAM,
        source_key="itmankz",
        stack=("n8n", "openai", "telegram"),
        budget_usd=240.0,
    ),
    SamplePost(
        text=(
            "Superteam bounty: Smart contract security review & AppSec audit for a "
            "DeFi protocol on Solana. Reward: 1000 USDC / 6.5 SOL. "
            "Discord: audit_lead#1234 or https://earn.superteam.fun/listings/bounty/demo"
        ),
        title="Solana Smart Contract Security Audit",
        source_type=SOURCE_SUPERTEAM,
        source_key="bounty",
        stack=("solana", "security"),
        budget_usd=1000.0,
    ),
    SamplePost(
        text=(
            "[For Hire] Full-stack developer looking for work. Check my portfolio. "
            "Rate: $25/hr. Available for freelance projects and quick fixes."
        ),
        title="[For Hire] Full-stack developer",
        source_type=SOURCE_REDDIT,
        source_key="forhire",
        stack=("python",),
        budget_usd=25.0,
    ),
    SamplePost(
        text=(
            "Нужен небольшой скрипт на Python для парсинга объявлений и сохранения в CSV. "
            "Бюджет $80 в BTC (Lightning) или 40 000 тг на Forte Bank. "
            "Писать на wa.me/+77051234567"
        ),
        title="Python скрипт парсинга в CSV",
        source_type=SOURCE_TELEGRAM,
        source_key="freelance_chat_it",
        stack=("python", "scraping"),
        budget_usd=80.0,
    ),
    SamplePost(
        text=(
            "Urgent bug fix in Android Kotlin app (Jetpack Compose). Need to fix webhook "
            "parsing crash today. Paying $150 via ETH or LTC. No formal contract needed. "
            "Contact: discord.gg/devroom123"
        ),
        title="Urgent Android Kotlin bug fix",
        source_type=SOURCE_REDDIT,
        source_key="DoneDirtCheap",
        stack=("android", "kotlin"),
        budget_usd=150.0,
    ),
    SamplePost(
        text=(
            "Quick task: add unit tests and clean up CLI scraper. "
            "Paying $35/hr for 3 hours via PayPal or USDT. US only? No, worldwide! "
            "Email: maintainer@opensource.dev"
        ),
        title="Add unit tests to CLI scraper",
        source_type=SOURCE_RSS,
        source_key="remoteok.com",
        stack=("python", "cli"),
        budget_usd=105.0,
    ),
    SamplePost(
        text=(
            "[Hiring] US startup (Austin, TX, LLC) seeking a worldwide remote Python/FastAPI "
            "contractor for an API integration. Budget: $55-$75/hr paid in real fiat USD via "
            "Wise or Paysend to bank card. Async remote, EST overlap 2 hours."
        ),
        title="Remote Python/FastAPI Contractor (USD Fiat)",
        source_type=SOURCE_RSS,
        source_key="weworkremotely.com",
        stack=("python", "fastapi"),
        budget_usd=1200.0,
    ),
    SamplePost(
        text=(
            "Senior Backend Engineer (W-2 only, no C2C, no sponsorship). US citizens only, "
            "must reside in the United States, active security clearance required. "
            "On-site in New York City. Compensation: $140,000 - $170,000 USD/yr."
        ),
        title="Senior Backend Engineer - US Only W-2",
        source_type=SOURCE_RSS,
        source_key="remotive.com",
        stack=("python", "go"),
        budget_usd=155000.0,
    ),
    SamplePost(
        text=(
            "Web3 DAO token bounty: build Discord bot and subgraph indexer. "
            "Crypto only payout: 800 USDC or 5 SOL via Phantom wallet. No fiat USD."
        ),
        title="Web3 Token Bounty - Crypto Only",
        source_type=SOURCE_GITHUB,
        source_key="web3-dao/bounties",
        stack=("python", "solana"),
        budget_usd=800.0,
    ),
    SamplePost(
        text=(
            "[Hiring] US agency (Delaware Inc.) needs Playwright scraper + Postgres pipeline. "
            "$1,800 fixed price paid in USD via Payoneer or Visa Direct. "
            "Open to international contractors anywhere, PST flexible."
        ),
        title="Playwright Scraper Fixed USD Contract",
        source_type=SOURCE_RSS,
        source_key="remoteok.com",
        stack=("python", "playwright", "postgres"),
        budget_usd=1800.0,
    ),
)


def build_adversarial_posts() -> list[SamplePost]:
    """Construct adversarial inputs designed to stress regex engines (anti-ReDoS)."""
    cases = [
        " " * 3000 + "без " + "   " * 1500 + "ИП",
        "без " + "оформления, " * 200 + "договора " + "и " * 200 + "ТОО",
        "!@#$%^&*()_+-=[]{}|;:',.<>?/" * 150,
        "python " * 600 + "telegram bot",
        "ton " * 500 + "wallet coin usdt",
        "sol " * 500 + "solution solve console solid",
        "1,000," * 250 + " USD",
        "12345 " * 400 + "тг kaspi",
        "@" + "a" * 2500 + " email@" + "b" * 1000 + ".com",
        "https://t.me/" + "x" * 2000 + " " + "https://github.com/org/repo/issues/" + "9" * 500,
        "- item bullet line\n" * 300 + "ТЗ без ИП 500 USDT",
        "не нужно " * 200 + "закрывающие документы " + "не требуются " * 200,
        "+7 701 " + "123 45 67 " * 250,
        "a" * 4000 + " 100-200k ₸/hr",
        "bounty " * 400 + "contract required? no contract!",
        "USD " * 500 + "no crypto " * 200 + "Wise $50-$75/hr",
        "W-2 only " * 300 + "not US-only " * 200 + "SSN W-9 required",
        "EST PST CST MST " * 400 + "9am-5pm overlap worldwide async",
        "CAD $ " * 400 + "AUD $ " * 400 + "$1,000,000,000,000/hr",
    ]
    return [
        SamplePost(
            text=txt,
            title=f"adversarial-{idx}",
            source_type=SOURCE_TELEGRAM if idx % 2 == 0 else SOURCE_GITHUB,
            source_key="adv_bench",
            stack=("python", "go"),
            budget_usd=100.0,
        )
        for idx, txt in enumerate(cases)
    ]


def build_synthetic_posts(count: int) -> list[SamplePost]:
    """Generate `count` realistic synthetic RU/KZ/EN posts."""
    n = max(1, int(count))
    base_len = len(_BASE_POSTS)
    return [_BASE_POSTS[i % base_len] for i in range(n)]


def build_synthetic_leads(count: int) -> list[Lead]:
    """Generate `count` mixed leads with intentional cross-source duplicates."""
    n = max(1, int(count))
    leads: list[Lead] = []
    source_cycle: tuple[SourceType, ...] = (
        SOURCE_TELEGRAM,
        SOURCE_REDDIT,
        SOURCE_GITHUB,
        SOURCE_RSS,
        SOURCE_SUPERTEAM,
    )
    base_len = len(_BASE_POSTS)
    for i in range(n):
        # Every 3rd lead mimics a cross-posted variant of an earlier post.
        if i >= 3 and i % 3 == 0:
            src = _BASE_POSTS[(i - 3) % base_len]
            prefix = "[URGENT] " if i % 2 == 0 else "[HIRING] "
            text = f"{prefix}{src.text} https://example.com/ref/{i}"
            contact = "не указан" if i % 6 == 0 else f"@cross_{i}"
            budget_usd = None if i % 6 == 0 else src.budget_usd
        else:
            src = _BASE_POSTS[i % base_len]
            # Make unique variants so not everything collapses into 16 leads.
            text = f"{src.text} (ticket #{i}, module_{i % 37}, ref_{i})"
            contact = f"@client_{i}" if i % 2 == 0 else "в посте (см. ссылку)"
            budget_usd = src.budget_usd

        leads.append(
            Lead(
                chat_id=src.source_key or "bench",
                message_id=10_000 + i,
                text=text,
                title=src.title,
                contact=contact,
                budget=f"${int(budget_usd)}" if budget_usd else "не указан",
                budget_usd=budget_usd,
                stack=list(src.stack),
                relevance_score=60 + (i % 40),
                source_type=source_cycle[i % len(source_cycle)],
                is_kzt_payment=(i % 4 == 0),
                is_crypto_payment=(i % 3 == 0),
            )
        )
    return leads


def _run_stage(stage: str, items: Sequence[SamplePost], fn: Callable[[SamplePost], object]) -> StageResult:
    start = time.perf_counter()
    for post in items:
        fn(post)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return StageResult(stage=stage, items=len(items), total_ms=elapsed_ms)


def _run_redos_check(
    stage: str,
    adv_items: Sequence[SamplePost],
    fn: Callable[[SamplePost], object],
    limit_ms: float,
) -> RedosCheckResult:
    max_ms = 0.0
    total_ms = 0.0
    for post in adv_items:
        t0 = time.perf_counter()
        fn(post)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        total_ms += dt_ms
        if dt_ms > max_ms:
            max_ms = dt_ms
    return RedosCheckResult(
        stage=stage,
        adv_cases=len(adv_items),
        max_ms_per_item=max_ms,
        total_ms=total_ms,
        passed=(max_ms <= limit_ms),
    )


def _print_throughput_table(results: Sequence[StageResult]) -> None:
    header = f"{'stage':<40} {'items':>7} {'total_ms':>10} {'ms_per_item':>12} {'items_per_sec':>14}"
    sep = "-" * len(header)
    print("=== Deterministic Pipeline Throughput ===")
    print(header)
    print(sep)
    for res in results:
        print(
            f"{res.stage:<40} {res.items:>7d} {res.total_ms:>10.2f} "
            f"{res.ms_per_item:>12.4f} {res.items_per_sec:>14.1f}"
        )
    print(sep)


def _print_redos_table(checks: Sequence[RedosCheckResult], limit_ms: float) -> None:
    header = f"{'stage':<40} {'adv_cases':>9} {'total_ms':>10} {'max_ms/item':>12} {'status':>8}"
    sep = "-" * len(header)
    print(f"\n=== Anti-ReDoS Safety Check (limit: {limit_ms:.1f} ms/item) ===")
    print(header)
    print(sep)
    for chk in checks:
        status = "PASS" if chk.passed else "FAIL"
        print(
            f"{chk.stage:<40} {chk.adv_cases:>9d} {chk.total_ms:>10.2f} "
            f"{chk.max_ms_per_item:>12.4f} {status:>8}"
        )
    print(sep)


def run_benchmark(
    *,
    count: int = DEFAULT_COUNT,
    leads_count: int = DEFAULT_LEADS_COUNT,
    redos_limit_ms: float = DEFAULT_REDOS_LIMIT_MS,
) -> int:
    """Execute all throughput and anti-ReDoS benchmarks and return process exit code."""
    posts = build_synthetic_posts(count)
    adv_posts = build_adversarial_posts()
    leads = build_synthetic_leads(leads_count)

    def _stage_payment(p: SamplePost) -> None:
        detect_legal_docs_requirement(p.text)
        detect_kzt_payment_extended(p.text)
        detect_crypto_payment_extended(p.text, source_key=p.source_key)

    def _stage_heuristics(p: SamplePost) -> None:
        analyze_order_heuristics(p.text, stack=p.stack, budget_usd=p.budget_usd)

    def _stage_budget(p: SamplePost) -> None:
        parse_budget_insight(p.text)

    def _stage_contacts(p: SamplePost) -> None:
        extract_all_contacts(p.text, fallback_url="https://example.com/post")

    def _stage_prefilter(p: SamplePost) -> None:
        prefilter_post(p.text, source_type=p.source_type, title=p.title)

    def _stage_non_dev(p: SamplePost) -> None:
        detect_non_dev_or_news(p.text, title=p.title)

    def _stage_scam_guard(p: SamplePost) -> None:
        assess_order_risk(p.text, title=p.title, budget_usd=p.budget_usd)

    def _stage_docs_shield(p: SamplePost) -> None:
        inspect_docs_and_kyc(p.text, title=p.title, source_key=p.source_key, strict_platform_wall=True)

    def _stage_direct_contact(p: SamplePost) -> None:
        verify_direct_contact(p.text, source_type=p.source_type, source_key=p.source_key)

    def _stage_us_usd_policy(p: SamplePost) -> None:
        inspect_us_usd_order(p.text, title=p.title, source_key=p.source_key)

    def _stage_us_rate_normalizer(p: SamplePost) -> None:
        parse_us_rate(p.text, title=p.title)

    def _stage_us_client_vetting(p: SamplePost) -> None:
        vet_us_client(p.text, title=p.title)

    def _stage_us_timezone_overlap(p: SamplePost) -> None:
        analyze_us_timezone_overlap(p.text, title=p.title)

    def _stage_us_scoring_and_card_calc(p: SamplePost) -> None:
        evaluate_us_usd_card_order(p.text, title=p.title)
        gross = p.budget_usd if (p.budget_usd is not None and p.budget_usd > 0.0) else 500.0
        compare_usd_card_payouts(gross, target_currency="USD_CARD")

    from ai_swarm_niche_scorer import evaluate_ai_swarm_fit
    from us_freelance_gig_filter import check_freelance_gig_only
    from us_kz_card_payout_guard import inspect_kz_card_payout

    def _stage_us_kz_card_payout_guard(p: SamplePost) -> None:
        inspect_kz_card_payout(p.text, title=p.title, source_key=p.source_key, budget_usd=p.budget_usd)

    def _stage_ai_swarm_niche_scorer(p: SamplePost) -> None:
        evaluate_ai_swarm_fit(p.text, title=p.title, tags=p.stack, budget_usd=p.budget_usd, source_key=p.source_key)

    def _stage_us_freelance_gig_filter(p: SamplePost) -> None:
        check_freelance_gig_only(p.text, title=p.title, source_key=p.source_key, tags=p.stack)

    per_post_stages: list[tuple[str, Callable[[SamplePost], object]]] = [
        ("payment_policy (3 checks)", _stage_payment),
        ("docs_and_kyc_shield.inspect", _stage_docs_shield),
        ("direct_contact_verifier.verify", _stage_direct_contact),
        ("order_heuristics", _stage_heuristics),
        ("budget_intelligence", _stage_budget),
        ("contact_extractor", _stage_contacts),
        ("llm_filter.prefilter_post", _stage_prefilter),
        ("non_dev_filter.detect_non_dev_or_news", _stage_non_dev),
        ("scam_guard.assess_order_risk", _stage_scam_guard),
        ("us_usd_policy", _stage_us_usd_policy),
        ("us_rate_normalizer", _stage_us_rate_normalizer),
        ("us_client_vetting", _stage_us_client_vetting),
        ("us_timezone_overlap", _stage_us_timezone_overlap),
        ("us_scoring_and_card_calc", _stage_us_scoring_and_card_calc),
        ("us_kz_card_payout_guard", _stage_us_kz_card_payout_guard),
        ("ai_swarm_niche_scorer", _stage_ai_swarm_niche_scorer),
        ("us_freelance_gig_filter", _stage_us_freelance_gig_filter),
    ]

    throughput_results: list[StageResult] = [
        _run_stage(name, posts, fn) for name, fn in per_post_stages
    ]

    # Stage 10: cross-source deduplication on mixed leads.
    t0 = time.perf_counter()
    deduped, removed = deduplicate_leads(leads, threshold=0.68)
    dedup_ms = (time.perf_counter() - t0) * 1000.0
    throughput_results.append(
        StageResult(stage="dedup_engine.deduplicate", items=len(leads), total_ms=dedup_ms)
    )

    redos_checks: list[RedosCheckResult] = [
        _run_redos_check(name, adv_posts, fn, redos_limit_ms) for name, fn in per_post_stages
    ]

    # Also check deduplicate_leads with adversarial lead text payloads.
    adv_leads = [
        Lead(
            chat_id="adv_bench",
            message_id=50_000 + i,
            text=p.text,
            title=p.title,
            source_type=p.source_type,
        )
        for i, p in enumerate(adv_posts)
    ]
    t_adv0 = time.perf_counter()
    deduplicate_leads(adv_leads, threshold=0.68)
    adv_dedup_total_ms = (time.perf_counter() - t_adv0) * 1000.0
    adv_dedup_per_item = adv_dedup_total_ms / max(1, len(adv_leads))
    redos_checks.append(
        RedosCheckResult(
            stage="dedup_engine.deduplicate",
            adv_cases=len(adv_leads),
            max_ms_per_item=adv_dedup_per_item,
            total_ms=adv_dedup_total_ms,
            passed=(adv_dedup_per_item <= redos_limit_ms),
        )
    )

    _print_throughput_table(throughput_results)
    print(f"dedup_engine summary: input={len(leads)} unique={len(deduped)} removed={removed}")
    _print_redos_table(redos_checks, redos_limit_ms)

    all_passed = all(chk.passed for chk in redos_checks)
    if all_passed:
        print("\nResult: OK (all stages within anti-ReDoS latency budget).")
        return 0

    failed = [chk.stage for chk in redos_checks if not chk.passed]
    print(f"\nResult: FAIL (exceeded {redos_limit_ms:.1f} ms/item: {', '.join(failed)})")
    return 1


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark tg-scout deterministic filtering pipeline and anti-ReDoS safety."
    )
    parser.add_argument(
        "--count",
        type=int,
        default=DEFAULT_COUNT,
        help=f"Number of synthetic posts per per-post stage (default: {DEFAULT_COUNT}).",
    )
    parser.add_argument(
        "--leads",
        type=int,
        default=DEFAULT_LEADS_COUNT,
        help=f"Number of synthetic leads for deduplication benchmark (default: {DEFAULT_LEADS_COUNT}).",
    )
    parser.add_argument(
        "--redos-limit-ms",
        type=float,
        default=DEFAULT_REDOS_LIMIT_MS,
        help=f"Fail if any adversarial ReDoS check exceeds this ms/item (default: {DEFAULT_REDOS_LIMIT_MS}).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    return run_benchmark(
        count=max(1, args.count),
        leads_count=max(1, args.leads),
        redos_limit_ms=max(0.1, args.redos_limit_ms),
    )


if __name__ == "__main__":
    sys.exit(main())
