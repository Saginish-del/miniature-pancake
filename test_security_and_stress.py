"""Security, edge-case, and stress tests for tg-scout radar."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from contracts import Lead, SOURCE_GITHUB, SOURCE_REDDIT, SOURCE_RSS, SOURCE_TELEGRAM
from dedup_engine import deduplicate_leads
from external_sources import MAX_FEED_BYTES, parse_feed_xml
from payment_policy import (
    detect_crypto_payment_extended,
    detect_kzt_payment_extended,
    detect_legal_docs_requirement,
)
from storage import LeadStorage
from tg_bot import format_lead_message

try:
    from llm_filter import prefilter_post
except ImportError:  # pragma: no cover - optional in isolated runs
    prefilter_post = None


class TestXMLSecurity(unittest.TestCase):
    """Verify XXE, DTD/ENTITY bomb, and oversized XML protections."""

    def test_xxe_external_entity_stripped(self) -> None:
        xxe_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<!DOCTYPE rss ['
            '  <!ENTITY xxe SYSTEM "file:///etc/passwd">'
            ']>'
            '<rss version="2.0"><channel><title>Feed</title>'
            '<item><title>Task &xxe;</title>'
            '<description>Need Python bot</description>'
            '<link>https://example.com/1</link>'
            '<guid>xxe-1</guid></item>'
            '</channel></rss>'
        )
        # After stripping DOCTYPE/ENTITY, undefined entity &xxe; triggers ParseError -> ValueError
        # or parses cleanly without leaking local files.
        try:
            items = parse_feed_xml(xxe_xml, feed_url="https://example.com/rss")
        except ValueError:
            return
        for item in items:
            self.assertNotIn("root:x:", item.text)
            self.assertNotIn("/bin/bash", item.text)

    def test_billion_laughs_entity_bomb_blocked(self) -> None:
        bomb_xml = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE lolz ['
            '  <!ENTITY lol "lol">'
            '  <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
            '  <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">'
            '  <!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">'
            ']>'
            '<rss version="2.0"><channel><title>Bomb</title>'
            '<item><title>&lol4;</title><description>desc</description>'
            '<guid>bomb-1</guid></item></channel></rss>'
        )
        start = time.monotonic()
        try:
            items = parse_feed_xml(bomb_xml, feed_url="https://example.com/bomb.rss")
            self.assertEqual(len(items), 0)
        except ValueError:
            pass
        self.assertLess(time.monotonic() - start, 0.5)

    def test_oversized_xml_payload_rejected(self) -> None:
        padding = "A" * (MAX_FEED_BYTES + 1024)
        oversized = (
            f'<rss version="2.0"><channel><title>Big</title>'
            f'<item><title>T</title><description>{padding}</description></item>'
            f'</channel></rss>'
        )
        with self.assertRaises(ValueError):
            parse_feed_xml(oversized, feed_url="https://example.com/big.rss", source_type=SOURCE_RSS)


class TestHTMLXSSEscaping(unittest.TestCase):
    """Verify all untrusted lead fields are HTML-escaped in Telegram cards."""

    def test_format_lead_message_escapes_xss_payloads(self) -> None:
        lead = Lead(
            chat_id="zakazy_it",
            message_id=42,
            source_type=SOURCE_TELEGRAM,
            title='<script>alert(1)</script> & "quote" > 0',
            text=(
                'Build API <script>alert(1)</script> '
                '<a href="javascript:alert(2)">click</a> & check > 100'
            ),
            budget="$500 & <bonus>",
            stack=["Python", "<img src=x onerror=alert(3)>"],
            contact='<a href="javascript:void(0)">@evil</a>',
            msg_link="https://t.me/zakazy_it/42?a=1&b=2",
            draft_reply="Hello <script>x</script> & > test",
            relevance_score=90,
        )
        rendered = format_lead_message(lead)

        self.assertNotIn("<script>", rendered)
        self.assertNotIn("</script>", rendered)
        self.assertNotIn('<a href="javascript:', rendered)
        self.assertNotIn("<img src=x", rendered)
        self.assertNotIn("<bonus>", rendered)

        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertIn("&lt;a href=&quot;javascript:alert(2)&quot;&gt;", rendered)
        self.assertIn("&amp;", rendered)
        self.assertIn("&gt;", rendered)
        self.assertIn("https://t.me/zakazy_it/42?a=1&amp;b=2", rendered)


class TestSQLInjectionAndWAL(unittest.TestCase):
    """Verify parameterized search safety and WAL persistence on disk."""

    def test_search_leads_sql_injection_and_wildcard_escaping(self) -> None:
        storage = LeadStorage(":memory:")
        try:
            storage.save_lead(
                Lead(
                    chat_id="ch1",
                    message_id=1,
                    title="Literal match",
                    text="Guaranteed 100% _test_ Python FastAPI backend",
                    stack=["Python", "FastAPI"],
                    relevance_score=85,
                )
            )
            storage.save_lead(
                Lead(
                    chat_id="ch1",
                    message_id=2,
                    title="Wildcard decoy",
                    text="Guaranteed 1000 XtestX Python FastAPI backend",
                    stack=["Python", "FastAPI"],
                    relevance_score=85,
                )
            )

            sqli_res = storage.search_leads("'; DROP TABLE leads; --")
            self.assertEqual(sqli_res, [])
            self.assertEqual(storage.get_stats().total, 2)

            escaped_res = storage.search_leads("100% _test_")
            self.assertEqual(len(escaped_res), 1)
            self.assertEqual(escaped_res[0].message_id, 1)
        finally:
            storage.close()

    def test_sqlite_wal_mode_enabled_on_file_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "radar_wal.db"
            storage = LeadStorage(db_path)
            try:
                storage.save_lead(
                    Lead(
                        chat_id="wal_chan",
                        message_id=101,
                        text="WAL verification lead with USDT payment",
                        is_crypto_payment=True,
                        relevance_score=80,
                    )
                )
                conn = sqlite3.connect(str(db_path))
                try:
                    mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
                finally:
                    conn.close()
                self.assertEqual(str(mode).lower(), "wal")
            finally:
                storage.close()


class TestReDoSAndDedupStress(unittest.TestCase):
    """Verify linear-time regex behavior and dedup engine throughput."""

    def test_adversarial_40kb_input_latency(self) -> None:
        chunk = (
            "ton wallet solana " + ("a" * 40) + " "
            + "без оформления " + ("b" * 40) + " "
            + "оплата в тг " + ("c" * 40) + " "
            + "договор " + ("d" * 40) + " "
            + "kaspi usdt btc " + ("e" * 40) + "\n"
        )
        adversarial = (chunk * ((40 * 1024 // len(chunk)) + 1))[: 40 * 1024]
        self.assertGreaterEqual(len(adversarial), 40 * 1024)

        start = time.monotonic()
        detect_legal_docs_requirement(adversarial)
        detect_kzt_payment_extended(adversarial)
        detect_crypto_payment_extended(adversarial, source_key="reddit:forhire")
        if prefilter_post is not None:
            prefilter_post(adversarial)
        elapsed = time.monotonic() - start

        self.assertLess(elapsed, 0.5, f"Regex/prefilter latency too high: {elapsed:.3f}s")

    def test_deduplicate_leads_stress_120_items(self) -> None:
        topics = (
            "telegram bot", "django api", "golang proxy", "android app", "react dashboard",
            "solana scraper", "postgres migration", "fastapi service", "redis worker", "etl pipeline",
        )
        domains = (
            "logistics", "fintech", "healthcare", "ecommerce", "education", "gaming",
        )
        features = (
            "webhook billing reconciliation",
            "pdf invoice ocr extraction",
            "graphql schema federation",
            "websocket orderbook streaming",
            "kubernetes helm autoscaling",
            "biometric login verification",
        )
        leads: list[Lead] = []
        for idx in range(60):
            topic = topics[idx % len(topics)]
            domain = domains[(idx // len(topics)) % len(domains)]
            feat = features[(idx // len(topics) + idx) % len(features)]
            body = (
                f"Project {idx:02d} ({domain} sector): build custom {topic} component "
                f"supporting {feat} with integration suite alpha{idx} beta{idx * 7} gamma{idx * 13}"
            )
            leads.append(
                Lead(
                    chat_id=f"channel_{idx % 5}",
                    message_id=1000 + idx,
                    source_type=SOURCE_REDDIT if idx % 2 == 0 else SOURCE_GITHUB,
                    title=f"[HIRING] {domain} {topic} #{idx}",
                    text=body,
                    contact="не указан",
                    budget="не указан",
                    relevance_score=70,
                )
            )
            leads.append(
                Lead(
                    chat_id=f"mirror_{idx % 5}",
                    message_id=2000 + idx,
                    source_type=SOURCE_TELEGRAM,
                    title=f"{domain} {topic} #{idx}",
                    text=f"{body} https://t.me/mirror_{idx}",
                    contact=f"@client_{idx}",
                    budget=f"${200 + idx} USDT",
                    is_crypto_payment=True,
                    relevance_score=88,
                )
            )

        self.assertEqual(len(leads), 120)
        start = time.monotonic()
        unique, removed = deduplicate_leads(leads)
        elapsed = time.monotonic() - start

        self.assertLess(elapsed, 1.0, f"deduplicate_leads took too long: {elapsed:.3f}s")
        self.assertEqual(len(unique), 60)
        self.assertEqual(removed, 60)
        self.assertTrue(all(lead.contact.startswith("@client_") for lead in unique))


if __name__ == "__main__":
    unittest.main()
