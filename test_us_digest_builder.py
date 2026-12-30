from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from contracts import Lead, SOURCE_RSS
import us_digest_builder as builder
from us_digest_builder import (
    USOrderCard,
    _extract_field,
    _extract_stack,
    _format_net_usd,
    _is_safe_http_url,
    build_us_order_cards,
    export_us_digest_html,
    render_us_digest_html_page,
    render_us_digest_markdown,
    render_us_digest_telegram_html,
)


def _make_verdict(
    *,
    allowed: bool = True,
    detected_card_rails: tuple[str, ...] = ("wise",),
    confidence: float = 0.87,
    us_signals: tuple[str, ...] = ("us_est",),
) -> SimpleNamespace:
    return SimpleNamespace(
        allowed=allowed,
        detected_card_rails=detected_card_rails,
        confidence=confidence,
        us_signals=us_signals,
    )


def _make_insight(
    min_usd: float | None = 3000.0,
    max_usd: float | None = 5000.0,
) -> SimpleNamespace:
    return SimpleNamespace(min_usd=min_usd, max_usd=max_usd)


def _make_payout(
    *,
    display_name: str = "Wise USD",
    net_usd: float | None = 3920.5,
    net_kzt: float | None = 1979852.5,
) -> SimpleNamespace:
    return SimpleNamespace(
        display_name=display_name,
        net_usd=net_usd,
        net_kzt=net_kzt,
    )


def _make_card(
    *,
    title: str = "Senior Python Engineer",
    company: str = "US Tech Firm",
    source_key: str = "weworkremotely",
    url: str = "https://example.com/jobs/123",
    contact: str = "@hiring_manager",
    rate_badge: str = "$3,000-$5,000/mo",
    estimated_usd: float | None = 4000.0,
    best_rail: str = "Wise USD",
    net_usd_on_card: float | None = 3920.5,
    net_kzt_on_card: float | None = 1979852.5,
    tz_badge: str = "🇺🇸 US Timezone",
    policy_badge: str = "✅ US USD",
    trust_score: int = 87,
    relevance_score: int = 87,
    stack: tuple[str, ...] = ("Python", "FastAPI"),
    pitch_preview: str = "Looking for a senior Python contractor...",
) -> USOrderCard:
    return USOrderCard(
        title=title,
        company=company,
        source_key=source_key,
        url=url,
        contact=contact,
        rate_badge=rate_badge,
        estimated_usd=estimated_usd,
        best_rail=best_rail,
        net_usd_on_card=net_usd_on_card,
        net_kzt_on_card=net_kzt_on_card,
        tz_badge=tz_badge,
        policy_badge=policy_badge,
        trust_score=trust_score,
        relevance_score=relevance_score,
        stack=stack,
        pitch_preview=pitch_preview,
    )


class TestHelpersAndNormalization(unittest.TestCase):
    def test_extract_field_from_dict_and_object(self) -> None:
        self.assertEqual(_extract_field({"title": "Backend"}, "title"), "Backend")
        self.assertEqual(_extract_field({"title": None}, "title", "fallback"), "fallback")
        self.assertEqual(_extract_field({}, "missing", "default"), "default")

        obj = SimpleNamespace(title="Frontend", contact=None)
        self.assertEqual(_extract_field(obj, "title"), "Frontend")
        self.assertEqual(_extract_field(obj, "contact", "N/A"), "N/A")
        self.assertEqual(_extract_field(obj, "absent", "x"), "x")

    def test_extract_stack_handles_list_tuple_set_str_none_and_scalar(self) -> None:
        self.assertEqual(_extract_stack({"stack": ["Python", " Go ", ""]}), ("Python", "Go"))
        self.assertEqual(_extract_stack({"stack": ("Rust", "SQL")}), ("Rust", "SQL"))
        self.assertEqual(set(_extract_stack({"stack": {"Docker", "K8s", " "}})), {"Docker", "K8s"})
        self.assertEqual(_extract_stack({"stack": "React, TypeScript, , Node"}), ("React", "TypeScript", "Node"))
        self.assertEqual(_extract_stack({"stack": None}), ())
        self.assertEqual(_extract_stack({"stack": 42}), ("42",))
        self.assertEqual(_extract_stack(SimpleNamespace(stack=["FastAPI", "Postgres"])), ("FastAPI", "Postgres"))

    def test_is_safe_http_url_allows_http_https_and_blocks_dangerous_schemes(self) -> None:
        self.assertTrue(_is_safe_http_url("https://example.com/job"))
        self.assertTrue(_is_safe_http_url("http://example.com/job"))
        self.assertTrue(_is_safe_http_url("  HTTPS://Example.com/path?a=1 "))

        self.assertFalse(_is_safe_http_url("javascript:alert(1)"))
        self.assertFalse(_is_safe_http_url("JAVASCRIPT:alert(1)"))
        self.assertFalse(_is_safe_http_url("data:text/html,<script>alert(1)</script>"))
        self.assertFalse(_is_safe_http_url("vbscript:msgbox(1)"))
        self.assertFalse(_is_safe_http_url("ftp://example.com/file"))
        self.assertFalse(_is_safe_http_url(""))
        self.assertFalse(_is_safe_http_url("   "))

    def test_format_net_usd_none_and_numeric(self) -> None:
        self.assertEqual(_format_net_usd(None), "N/A")
        self.assertEqual(_format_net_usd(0.0), "$0.00")
        self.assertEqual(_format_net_usd(1234.5), "$1,234.50")
        self.assertEqual(_format_net_usd(1234567.891), "$1,234,567.89")


class TestBuildUSOrderCards(unittest.TestCase):
    def test_build_cards_from_contracts_lead_maps_msg_link_and_stack_list(self) -> None:
        lead = Lead(
            chat_id="remotejobs",
            message_id=101,
            title="US Remote Python Dev",
            text="Hiring senior Python developer in US timezone, paid in USD to card via Wise.",
            msg_link="https://t.me/remotejobs/101",
            contact="@recruiter_us",
            stack=["Python", "FastAPI", "PostgreSQL"],
            source_type=SOURCE_RSS,
            source_key="remotejobs",
        )
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()) as mock_inspect,
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight(3000.0, 5000.0)),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout()),
        ):
            cards = builder.build_us_order_cards([lead])

        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card.url, "https://t.me/remotejobs/101")
        self.assertEqual(card.stack, ("Python", "FastAPI", "PostgreSQL"))
        for item in card.stack:
            self.assertNotIn("[", item)
            self.assertNotIn("]", item)
            self.assertNotIn("'", item)
        self.assertEqual(card.contact, "@recruiter_us")
        self.assertEqual(card.tz_badge, "🇺🇸 US Timezone")
        self.assertEqual(card.trust_score, 87)
        self.assertEqual(card.relevance_score, 87)
        mock_inspect.assert_called_once()
        self.assertEqual(mock_inspect.call_args.kwargs["url"], "https://t.me/remotejobs/101")

    def test_build_cards_from_dict_prefers_url_over_msg_link(self) -> None:
        lead_dict = {
            "title": "Go Engineer",
            "text": "Remote Go role paid in USD.",
            "url": "https://jobs.example.com/go",
            "msg_link": "https://t.me/fallback/1",
            "source_key": "rss_feed",
            "stack": "Go, gRPC",
            "contact": "jobs@example.com",
        }
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight(2000.0, 4000.0)),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$2k-$4k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout()),
        ):
            cards = build_us_order_cards([lead_dict])

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].url, "https://jobs.example.com/go")
        self.assertEqual(cards[0].stack, ("Go", "gRPC"))
        self.assertEqual(cards[0].contact, "jobs@example.com")

    def test_build_cards_skips_disallowed_leads(self) -> None:
        leads = [
            {"title": "Rejected", "text": "Local RUB only", "url": "https://example.com/1"},
            {"title": "Accepted", "text": "US USD contract", "url": "https://example.com/2"},
        ]
        verdicts = [_make_verdict(allowed=False), _make_verdict(allowed=True)]
        with (
            patch.object(builder.policy, "inspect_us_usd_order", side_effect=verdicts),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight()),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout()),
        ):
            cards = build_us_order_cards(leads)

        self.assertEqual([c.title for c in cards], ["Accepted"])

    def test_build_cards_respects_max_cards_limit(self) -> None:
        leads = [
            {"title": f"Job {i}", "text": "US USD contract", "url": f"https://example.com/{i}"}
            for i in range(5)
        ]
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight()),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout()),
        ):
            cards = build_us_order_cards(leads, max_cards=2)

        self.assertEqual(len(cards), 2)
        self.assertEqual([c.title for c in cards], ["Job 0", "Job 1"])

    def test_build_cards_uses_default_gross_1000_when_rate_missing(self) -> None:
        lead = {"title": "No Rate", "text": "US USD task", "url": "https://example.com/no-rate"}
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight(None, None)),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="Negotiable"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout(net_usd=980.0)) as mock_calc,
        ):
            cards = build_us_order_cards([lead])

        self.assertEqual(cards[0].estimated_usd, 1000.0)
        self.assertEqual(mock_calc.call_args.args[0], 1000.0)

    def test_build_cards_averages_min_and_max_usd_and_uses_detected_rail(self) -> None:
        lead = {"title": "Range Role", "text": "Pay $4k-$6k via payoneer", "url": "https://example.com/r"}
        with (
            patch.object(
                builder.policy,
                "inspect_us_usd_order",
                return_value=_make_verdict(detected_card_rails=("payoneer", "wise")),
            ),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight(4000.0, 6000.0)),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$4k-$6k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout(display_name="Payoneer")) as mock_calc,
        ):
            cards = build_us_order_cards([lead])

        self.assertEqual(cards[0].estimated_usd, 5000.0)
        self.assertEqual(cards[0].best_rail, "Payoneer")
        self.assertEqual(mock_calc.call_args.args, (5000.0, "payoneer"))

    def test_build_cards_falls_back_to_paysend_and_global_tz(self) -> None:
        lead = {"title": "Global Role", "text": "USD contractor anywhere", "url": "https://example.com/g"}
        with (
            patch.object(
                builder.policy,
                "inspect_us_usd_order",
                return_value=_make_verdict(detected_card_rails=(), us_signals=("global_remote",)),
            ),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight()),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout(display_name="Paysend")) as mock_calc,
        ):
            cards = build_us_order_cards([lead])

        self.assertEqual(mock_calc.call_args.args[1], "paysend")
        self.assertEqual(cards[0].tz_badge, "🌐 Global")

    def test_build_cards_truncates_pitch_preview_and_passes_usd_kzt_rate(self) -> None:
        long_text = "A" * 150
        lead = {"title": "Long", "text": long_text, "url": "https://example.com/long"}
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight()),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout()) as mock_calc,
        ):
            cards = build_us_order_cards([lead], usd_kzt_rate=520.25)

        self.assertEqual(cards[0].pitch_preview, ("A" * 100) + "...")
        self.assertEqual(mock_calc.call_args.kwargs["usd_kzt_rate"], 520.25)


class TestRenderersAndSecurity(unittest.TestCase):
    def _build_mock_scan_report(self, lead: Lead) -> SimpleNamespace:
        return SimpleNamespace(matched=[SimpleNamespace(lead=lead)])

    def test_render_telegram_html_accepts_card_list(self) -> None:
        card = _make_card()
        out = render_us_digest_telegram_html([card], title="Custom Digest")
        self.assertIn("<b>Custom Digest</b>", out)
        self.assertIn("<b>Senior Python Engineer</b>", out)
        self.assertIn("<code>$3,920.50</code>", out)
        self.assertIn('<a href="https://example.com/jobs/123">View Order</a>', out)

    def test_render_telegram_html_accepts_mock_scan_report_with_matched(self) -> None:
        lead = Lead(
            chat_id="remotejobs",
            message_id=1,
            title="Lead From Report",
            text="US USD role",
            msg_link="https://t.me/remotejobs/1",
            source_type=SOURCE_RSS,
        )
        report = self._build_mock_scan_report(lead)
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight()),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout(net_usd=3900.0)),
        ):
            out = render_us_digest_telegram_html(report)

        self.assertIn("Lead From Report", out)
        self.assertIn("https://t.me/remotejobs/1", out)
        self.assertIn("$3,900.00", out)

    def test_render_markdown_accepts_card_list_and_mock_scan_report(self) -> None:
        card = _make_card()
        md_from_list = render_us_digest_markdown([card])
        self.assertIn("### Senior Python Engineer", md_from_list)
        self.assertIn("[Link](https://example.com/jobs/123) - Contact: @hiring_manager", md_from_list)
        self.assertIn("$3,920.50", md_from_list)

        lead = Lead(
            chat_id="remotejobs",
            message_id=2,
            title="MD Report Lead",
            text="US USD role",
            msg_link="https://t.me/remotejobs/2",
            contact="@boss",
            source_type=SOURCE_RSS,
        )
        report = self._build_mock_scan_report(lead)
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight()),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout()),
        ):
            md_from_report = render_us_digest_markdown(report)

        self.assertIn("### MD Report Lead", md_from_report)
        self.assertIn("[Link](https://t.me/remotejobs/2) - Contact: @boss", md_from_report)

    def test_render_html_page_accepts_card_list_and_mock_scan_report(self) -> None:
        card = _make_card()
        html_from_list = render_us_digest_html_page([card], title="Report Page")
        self.assertIn("<h1>Report Page</h1>", html_from_list)
        self.assertIn("<h2>Senior Python Engineer</h2>", html_from_list)
        self.assertIn("<a href='https://example.com/jobs/123'>Details</a>", html_from_list)
        self.assertIn("<b>Net: $3,920.50</b>", html_from_list)

        lead = Lead(
            chat_id="remotejobs",
            message_id=3,
            title="HTML Report Lead",
            text="US USD role",
            msg_link="https://t.me/remotejobs/3",
            source_type=SOURCE_RSS,
        )
        report = self._build_mock_scan_report(lead)
        with (
            patch.object(builder.policy, "inspect_us_usd_order", return_value=_make_verdict()),
            patch.object(builder.policy, "format_us_usd_badge", return_value="✅ US USD"),
            patch.object(builder.rate_parser, "parse_us_rate", return_value=_make_insight()),
            patch.object(builder.rate_parser, "format_us_rate_badge", return_value="$3k-$5k"),
            patch.object(builder.calculator, "calculate_rail_payout", return_value=_make_payout()),
        ):
            html_from_report = render_us_digest_html_page(report)

        self.assertIn("<h2>HTML Report Lead</h2>", html_from_report)
        self.assertIn("<a href='https://t.me/remotejobs/3'>Details</a>", html_from_report)

    def test_renderers_handle_none_net_usd_without_type_error(self) -> None:
        card = _make_card(net_usd_on_card=None, net_kzt_on_card=None)
        tg_out = render_us_digest_telegram_html([card])
        md_out = render_us_digest_markdown([card])
        page_out = render_us_digest_html_page([card])

        self.assertIn("<code>N/A</code>", tg_out)
        self.assertIn("Payout: N/A", md_out)
        self.assertIn("<b>Net: N/A</b>", page_out)

    def test_xss_escaped_in_telegram_html_and_html_page(self) -> None:
        payload = "<script>alert(1)</script>"
        card = _make_card(
            title=f"Role {payload}",
            policy_badge=f"Badge {payload}",
            tz_badge=f"TZ {payload}",
            rate_badge=f"Rate {payload}",
            best_rail=f"Rail {payload}",
            contact=f"Contact {payload}",
        )
        escaped = "&lt;script&gt;alert(1)&lt;/script&gt;"

        tg_out = render_us_digest_telegram_html([card], title=f"Digest {payload}")
        self.assertNotIn(payload, tg_out)
        self.assertIn(f"Digest {escaped}", tg_out)
        self.assertIn(f"Role {escaped}", tg_out)
        self.assertIn(f"Badge {escaped}", tg_out)
        self.assertIn(f"TZ {escaped}", tg_out)
        self.assertIn(f"Rate {escaped}", tg_out)
        self.assertIn(f"Rail {escaped}", tg_out)

        page_out = render_us_digest_html_page([card], title=f"Page {payload}")
        self.assertNotIn(payload, page_out)
        self.assertIn(f"Page {escaped}", page_out)
        self.assertIn(f"Role {escaped}", page_out)
        self.assertIn(f"Badge {escaped}", page_out)
        self.assertIn(f"TZ {escaped}", page_out)
        self.assertIn(f"Rate {escaped}", page_out)
        self.assertIn(f"Rail {escaped}", page_out)
        self.assertIn(f"Contact {escaped}", page_out)

    def test_javascript_and_data_urls_blocked_in_all_renderers(self) -> None:
        for bad_url in ("javascript:alert(1)", "JAVASCRIPT:alert(1)", "data:text/html,<script>alert(1)</script>"):
            card = _make_card(url=bad_url, contact="@safe_user")
            tg_out = render_us_digest_telegram_html([card])
            md_out = render_us_digest_markdown([card])
            page_out = render_us_digest_html_page([card])

            self.assertNotIn("<a href=", tg_out)
            self.assertNotIn("javascript:", tg_out.lower())
            self.assertNotIn("[Link](", md_out)
            self.assertIn("Contact: @safe_user", md_out)
            self.assertNotIn("<a href=", page_out)
            self.assertNotIn("javascript:", page_out.lower())

    def test_export_us_digest_html_creates_nested_dirs_and_writes_utf8(self) -> None:
        card = _make_card(title="Инженер Python 🇺🇸")
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "nested" / "reports" / "us_digest.html"
            result_path = export_us_digest_html(target, [card])
            self.assertEqual(result_path, target)
            self.assertTrue(target.exists())
            content = target.read_text(encoding="utf-8")
            self.assertIn("Инженер Python 🇺🇸", content)
            self.assertIn("<html>", content)
            self.assertIn("</html>", content)


if __name__ == "__main__":
    unittest.main()
