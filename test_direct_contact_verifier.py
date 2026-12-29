"""Comprehensive pytest test suite for direct_contact_verifier."""

from __future__ import annotations

import pytest

from direct_contact_verifier import (
    DirectContactReport,
    extract_outbound_urls,
    verify_direct_contact,
)


class TestDirectContactReportDefaults:
    """Verify DirectContactReport dataclass defaults and structure."""

    def test_defaults(self) -> None:
        report = DirectContactReport()
        assert report.has_direct_contact is False
        assert report.direct_channels == []
        assert report.best_contact == ""
        assert report.outbound_urls == []
        assert report.platform_wall_urls == []
        assert report.reachability_score == 0


class TestExtractOutboundUrls:
    """Verify URL extraction, normalization, and deduplication."""

    def test_plain_text_urls(self) -> None:
        text = (
            "Check https://example.com/docs and http://sub.example.org/path?a=1#top"
        )
        urls = extract_outbound_urls(text)
        assert urls == [
            "https://example.com/docs",
            "http://sub.example.org/path?a=1#top",
        ]

    def test_tme_and_wame_links(self) -> None:
        text = "Telegram: https://t.me/freelance_client, WA: https://wa.me/77011234567"
        urls = extract_outbound_urls(text)
        assert "https://t.me/freelance_client" in urls
        assert "https://wa.me/77011234567" in urls
        assert len(urls) == 2

    def test_deduplication_and_case_normalization(self) -> None:
        text = (
            "Visit HTTPS://Example.COM/page and https://example.com/page "
            "and http://EXAMPLE.com/other"
        )
        urls = extract_outbound_urls(
            text,
            extra_urls=[
                "https://example.com/page",
                "https://EXTRA.example.org/x",
                "https://extra.example.org/x",
            ],
        )
        assert urls == [
            "https://example.com/page",
            "http://example.com/other",
            "https://extra.example.org/x",
        ]

    @pytest.mark.parametrize(
        "punct",
        [".", ",", ";", ":", "!", "?", ")", "]", "}", '"', "'", "»", ">"],
    )
    def test_trailing_punctuation_stripped(self, punct: str) -> None:
        text = f"See https://example.com/item{punct} next"
        assert extract_outbound_urls(text) == ["https://example.com/item"]

    def test_invalid_and_oversized_urls_ignored(self) -> None:
        oversized = "https://example.com/" + "a" * 600
        text = "ftp://files.example.com/a http://localhost/test"
        urls = extract_outbound_urls(
            text,
            extra_urls=["", "not-a-url", "https://nodot/path", oversized],
        )
        assert urls == []

    def test_empty_text(self) -> None:
        assert extract_outbound_urls("") == []
        assert extract_outbound_urls("   ") == []


class TestVerifyDirectContactValid:
    """Verify valid direct contact channels and scoring."""

    def test_direct_telegram_at_username(self) -> None:
        report = verify_direct_contact("Нужен бот на Python, писать @ivan_dev")
        assert report.has_direct_contact is True
        assert "telegram_dm" in report.direct_channels
        assert "ivan_dev" in report.best_contact.lower()
        assert report.reachability_score == 95
        assert report.platform_wall_urls == []

    def test_direct_telegram_tme_url(self) -> None:
        report = verify_direct_contact("Проект под ключ, связь: https://t.me/alice_pm")
        assert report.has_direct_contact is True
        assert "telegram_dm" in report.direct_channels
        assert "alice_pm" in report.best_contact.lower()
        assert "https://t.me/alice_pm" in report.outbound_urls
        assert report.reachability_score == 95

    def test_kazakhstan_whatsapp_link(self) -> None:
        report = verify_direct_contact("Срочно нужен сайт: https://wa.me/77011234567")
        assert report.has_direct_contact is True
        assert "whatsapp_kz" in report.direct_channels
        assert "77011234567" in report.best_contact
        assert "https://wa.me/77011234567" in report.outbound_urls
        assert report.reachability_score == 90

    def test_kazakhstan_mobile_phone(self) -> None:
        report = verify_direct_contact("Звоните или пишите +7 707 123 45 67")
        assert report.has_direct_contact is True
        assert "phone_kz" in report.direct_channels
        digits = "".join(ch for ch in report.best_contact if ch.isdigit())
        assert "7071234567" in digits
        assert report.reachability_score == 75

    def test_direct_email(self) -> None:
        report = verify_direct_contact("Отправьте портфолио на client@acme-studio.com")
        assert report.has_direct_contact is True
        assert "direct_email" in report.direct_channels
        assert report.best_contact.lower() == "client@acme-studio.com"
        assert report.reachability_score == 70

    @pytest.mark.parametrize(
        "blocked_email",
        [
            "noreply@example.com",
            "no-reply@example.com",
            "donotreply@example.com",
            "do-not-reply@example.com",
            "support@example.com",
            "mailer-daemon@example.com",
        ],
    )
    def test_blocked_email_prefixes_rejected(self, blocked_email: str) -> None:
        report = verify_direct_contact(f"Писать на {blocked_email}")
        assert "direct_email" not in report.direct_channels
        assert report.has_direct_contact is False
        assert report.reachability_score == 0

    def test_github_bounty_issue_url(self) -> None:
        issue_url = "https://github.com/acme/project/issues/42"
        report = verify_direct_contact(
            "Fix memory leak bounty $500",
            url=issue_url,
            source_type="github",
        )
        assert report.has_direct_contact is True
        assert "github_pr_bounty" in report.direct_channels
        assert report.best_contact == issue_url
        assert issue_url in report.outbound_urls
        assert report.reachability_score == 85

    def test_github_issue_url_ignored_for_other_source_type(self) -> None:
        report = verify_direct_contact(
            "Check https://github.com/acme/project/issues/42",
            source_type="telegram",
        )
        assert "github_pr_bounty" not in report.direct_channels
        assert report.has_direct_contact is False

    def test_superteam_earn_url(self) -> None:
        st_url = "https://earn.superteam.fun/listings/bounty/build-dashboard"
        report = verify_direct_contact(
            "Solana bounty listing",
            url=st_url,
            source_type="superteam",
        )
        assert report.has_direct_contact is True
        assert "superteam_wallet" in report.direct_channels
        assert report.best_contact == st_url
        assert st_url in report.outbound_urls
        assert report.reachability_score == 80

    def test_superteam_url_ignored_for_other_source_type(self) -> None:
        report = verify_direct_contact(
            "See https://earn.superteam.fun/listings/bounty/build-dashboard",
            source_type="rss",
        )
        assert "superteam_wallet" not in report.direct_channels
        assert report.has_direct_contact is False

    def test_reddit_dm_with_url(self) -> None:
        reddit_url = "https://www.reddit.com/r/forhire/comments/abc123/hiring_dev/"
        report = verify_direct_contact(
            "[Hiring] Python dev",
            url=reddit_url,
            source_type="reddit",
        )
        assert report.has_direct_contact is True
        assert "reddit_dm" in report.direct_channels
        assert report.best_contact == reddit_url
        assert report.reachability_score == 60

    def test_reddit_dm_fallback_to_contact_field(self) -> None:
        report = verify_direct_contact(
            "[Hiring] Designer",
            contact="u/hiring_manager",
            source_type="reddit",
        )
        assert report.has_direct_contact is True
        assert "reddit_dm" in report.direct_channels
        assert report.best_contact == "u/hiring_manager"
        assert report.reachability_score == 60

    def test_multiple_channels_bonus_capped_at_100(self) -> None:
        report = verify_direct_contact(
            "TG: @lead_dev, WA: https://wa.me/77011234567, email: lead@acme.com"
        )
        assert report.has_direct_contact is True
        assert "telegram_dm" in report.direct_channels
        assert "whatsapp_kz" in report.direct_channels
        assert "direct_email" in report.direct_channels
        assert report.reachability_score == 100

    def test_contact_kwarg_and_extra_outbound_urls(self) -> None:
        report = verify_direct_contact(
            "Нужна верстка лендинга",
            contact="@markup_owner",
            outbound_urls=["https://example-brief.com/spec"],
        )
        assert report.has_direct_contact is True
        assert "telegram_dm" in report.direct_channels
        assert "https://example-brief.com/spec" in report.outbound_urls


class TestAggregatorBotAndPlatformWalls:
    """Verify KYC-walled platforms, aggregators, and bots are flagged."""

    @pytest.mark.parametrize(
        "wall_url",
        [
            "https://kwork.ru/projects/123456",
            "https://www.fl.ru/projects/5000000/task.html",
            "https://freelancehunt.com/project/python-bot/999.html",
            "https://intwork.top/vacancy/42",
            "https://finder.work/vacancies/88",
            "https://www.upwork.com/jobs/~01abcdef",
            "https://hh.kz/vacancy/12345",
            "https://hh.ru/vacancy/67890",
            "https://www.fiverr.com/users/someone",
            "https://freelance.ru/task/123",
            "https://career.habr.com/vacancies/1000",
            "https://app.deel.com/contracts/1",
            "https://boards.greenhouse.io/acme/jobs/1",
            "https://jobs.lever.co/acme/123",
            "https://my.solarstaff.com/task/1",
            "https://app.easystaff.io/order/2",
        ],
    )
    def test_platform_wall_urls_blocked(self, wall_url: str) -> None:
        report = verify_direct_contact("Нужен разработчик", url=wall_url)
        assert report.has_direct_contact is False
        assert report.direct_channels == []
        assert report.best_contact == ""
        assert report.reachability_score == 0
        assert wall_url.lower() in [u.lower() for u in report.platform_wall_urls]
        assert report.outbound_urls == []

    def test_bot_handle_rejected(self) -> None:
        report = verify_direct_contact("Откликнуться через @some_bot")
        assert report.has_direct_contact is False
        assert "telegram_dm" not in report.direct_channels
        assert report.reachability_score == 0

    def test_bot_text_only_rejected(self) -> None:
        report = verify_direct_contact("Нужен программист, контакт в боте")
        assert report.has_direct_contact is False
        assert report.direct_channels == []
        assert report.reachability_score == 0

    def test_platform_wall_with_direct_contact_separates_urls(self) -> None:
        report = verify_direct_contact(
            "Дубль с https://kwork.ru/projects/123, но лучше сразу @real_client "
            "или https://example.com/brief"
        )
        assert report.has_direct_contact is True
        assert "telegram_dm" in report.direct_channels
        assert "https://kwork.ru/projects/123" in report.platform_wall_urls
        assert "https://example.com/brief" in report.outbound_urls
        assert "https://kwork.ru/projects/123" not in report.outbound_urls


class TestSelfHandleIgnored:
    """Verify channel self-handles passed via source_key are ignored."""

    @pytest.mark.parametrize(
        "source_key",
        [
            "my_jobs_channel",
            "@my_jobs_channel",
            "https://t.me/my_jobs_channel",
            "t.me/my_jobs_channel",
            "tg:my_jobs_channel",
            "telegram:my_jobs_channel",
        ],
    )
    def test_self_handle_ignored(self, source_key: str) -> None:
        report = verify_direct_contact(
            "Вакансия в канале @my_jobs_channel, подробности тут",
            source_key=source_key,
        )
        assert report.has_direct_contact is False
        assert "telegram_dm" not in report.direct_channels

    def test_self_handle_ignored_but_client_handle_kept(self) -> None:
        report = verify_direct_contact(
            "Опубликовано @my_jobs_channel. Писать заказчику @actual_client",
            source_key="https://t.me/my_jobs_channel",
        )
        assert report.has_direct_contact is True
        assert "telegram_dm" in report.direct_channels
        assert "actual_client" in report.best_contact.lower()


class TestEdgeCases:
    """Verify empty, minimal, and boundary inputs."""

    @pytest.mark.parametrize("text", ["", "   ", "\n\t", "Нужен сайт"])
    def test_empty_or_minimal_text(self, text: str) -> None:
        report = verify_direct_contact(text)
        assert report == DirectContactReport()

    def test_very_long_text_bounded(self) -> None:
        long_text = ("x " * 5000) + " @should_be_truncated"
        report = verify_direct_contact(long_text)
        assert isinstance(report, DirectContactReport)
        assert report.has_direct_contact is False
