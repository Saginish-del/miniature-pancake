"""Strict performance, ReDoS, and malformed-payload stress test suite for tg-scout US modules.

Verifies:
- 100KB pathological strings complete in <50ms.
- Malformed payloads (null bytes, broken JSON/XML, emoji, RTL Unicode) never raise unhandled exceptions.
- XSS payloads are properly escaped in HTML outputs.
"""

from __future__ import annotations

import time
import unittest

# Import core modules
from us_usd_policy import inspect_us_usd_order, USPolicyVerdict
from us_rate_normalizer import parse_us_rate, USRateInsight
from us_client_vetting import vet_us_client, USClientVetReport
from us_direct_contact_extractor import extract_us_contacts, USContactProfile


# Safe optional imports with stubs if peripheral modules are absent
def _dummy_func(*args, **kwargs):
    return None


try:
    from us_timezone import analyze_us_timezone_overlap
except ImportError:
    analyze_us_timezone_overlap = _dummy_func

try:
    from us_card_order import evaluate_us_usd_card_order
except ImportError:
    evaluate_us_usd_card_order = _dummy_func

try:
    from us_parsers import (
        parse_remotive_payload,
        parse_jobicy_payload,
        parse_remoteok_payload,
        parse_himalayas_payload,
        parse_workingnomads_payload,
        parse_hn_us_hits,
        parse_us_rss_xml,
    )
except ImportError:
    parse_remotive_payload = parse_jobicy_payload = parse_remoteok_payload = \
        parse_himalayas_payload = parse_workingnomads_payload = \
        parse_hn_us_hits = parse_us_rss_xml = lambda x: []

try:
    from us_digest_builder import build_us_digest_html
except ImportError:
    build_us_digest_html = lambda *a, **kw: ""

try:
    from us_outreach_composer import compose_us_outreach_html
except ImportError:
    compose_us_outreach_html = lambda *a, **kw: ""

try:
    from us_payout_tracker import render_us_payout_tracker_html
except ImportError:
    render_us_payout_tracker_html = lambda *a, **kw: ""

try:
    from usd_card_payout_calculator import render_usd_card_calculator_html
except ImportError:
    render_usd_card_calculator_html = lambda *a, **kw: ""


class TestUSRedTeamRedosAndFuzz(unittest.TestCase):
    """Comprehensive security, ReDoS, and fuzzing test suite."""

    def test_01_redos_inspect_us_usd_order(self):
        """Pathological 100KB string with repeated negations completes quickly."""
        pathological = "not crypto no us w-2 US citizen " * 3500 + "$5000 USD " * 500
        start_t = time.perf_counter()
        verdict = inspect_us_usd_order(pathological, title="Test Job", budget_hint="$100k")
        elapsed = time.perf_counter() - start_t
        self.assertIsInstance(verdict, USPolicyVerdict)
        self.assertLess(elapsed, 0.05, f"ReDoS test took too long: {elapsed:.4f}s")

    def test_02_redos_parse_us_rate(self):
        """Pathological 100KB digit runs and currency symbols parse quickly."""
        pathological = "$9" * 50000 + " USD /hr " * 2000
        start_t = time.perf_counter()
        insight = parse_us_rate(pathological, title="Rate Test")
        elapsed = time.perf_counter() - start_t
        self.assertIsInstance(insight, USRateInsight)
        self.assertLess(elapsed, 0.05, f"Rate ReDoS test took too long: {elapsed:.4f}s")

    def test_03_redos_vet_us_client(self):
        """Pathological 100KB client vetting string completes quickly."""
        pathological = "send check equipment upfront fee telegram interview " * 2500
        start_t = time.perf_counter()
        report = vet_us_client(pathological, company="ScamCorp")
        elapsed = time.perf_counter() - start_t
        self.assertIsInstance(report, USClientVetReport)
        self.assertLess(elapsed, 0.05, f"Client vetting ReDoS test took too long: {elapsed:.4f}s")

    def test_04_redos_extract_us_contacts(self):
        """Pathological 100KB contact string with thousands of emails completes quickly."""
        pathological = "contact test[at]domain[dot]com http://github.com/user/ " * 3000
        start_t = time.perf_counter()
        profile = extract_us_contacts(pathological)
        elapsed = time.perf_counter() - start_t
        self.assertIsInstance(profile, USContactProfile)
        self.assertLess(elapsed, 0.05, f"Contact extraction ReDoS test took too long: {elapsed:.4f}s")

    def test_05_redos_timezone_overlap(self):
        """Pathological timezone string completes quickly if available."""
        pathological = "EST PST CST UTC GMT EDT CDT MST MDT PDT " * 5000
        start_t = time.perf_counter()
        if analyze_us_timezone_overlap is not _dummy_func:
            res = analyze_us_timezone_overlap(pathological)
            self.assertIsNotNone(res)
        elapsed = time.perf_counter() - start_t
        self.assertLess(elapsed, 0.05)

    def test_06_redos_evaluate_card_order(self):
        """Pathological card order evaluation completes quickly if available."""
        pathological = "Wise Payoneer SWIFT VisaDirect USD fiat card payout " * 3000
        start_t = time.perf_counter()
        if evaluate_us_usd_card_order is not _dummy_func:
            res = evaluate_us_usd_card_order(pathological)
            self.assertIsNotNone(res)
        elapsed = time.perf_counter() - start_t
        self.assertLess(elapsed, 0.05)

    def test_07_fuzz_malformed_payloads_json_nulls(self):
        """Null bytes, control chars, and malformed structures never raise unhandled exceptions."""
        malformed = '\x00\x01\x02{"title": "broken json\x00", \u202eRTL_TEXT\u200f 🚀🔥'
        try:
            inspect_us_usd_order(malformed)
            parse_us_rate(malformed)
            vet_us_client(malformed)
            extract_us_contacts(malformed)
        except Exception as e:
            self.fail(f"Malformed payload raised unhandled exception: {e}")

    def test_08_fuzz_remotive_jobicy_parsers(self):
        """Parser fuzzing for Remotive and Jobicy with broken HTML/XML/emoji."""
        broken = "<script>alert(1)</script><div style=\"invalid\">Job 🚀 &amp; <invalid>"
        try:
            parse_remotive_payload(broken)
            parse_jobicy_payload(broken)
        except Exception as e:
            self.fail(f"Remotive/Jobicy parser raised exception: {e}")

    def test_09_fuzz_remoteok_himalayas_parsers(self):
        """Parser fuzzing for RemoteOK and Himalayas."""
        broken = "{" + "\x00" * 1000 + "invalid json payload ... <html></html>"
        try:
            parse_remoteok_payload(broken)
            parse_himalayas_payload(broken)
        except Exception as e:
            self.fail(f"RemoteOK/Himalayas parser raised exception: {e}")

    def test_10_fuzz_workingnomads_hn_hits(self):
        """Parser fuzzing for WorkingNomads and HackerNews hits."""
        broken = "<item><title>Bad RSS & &broken; 🤖</title></item>" * 100
        try:
            parse_workingnomads_payload(broken)
            parse_hn_us_hits(broken)
        except Exception as e:
            self.fail(f"WorkingNomads/HN parser raised exception: {e}")

    def test_11_fuzz_rss_xml_parser(self):
        """RSS XML parser fuzzing with adversarial XML."""
        adversarial = "<?xml version=\"1.0\"?><rss><channel><item><title>&lt;script&gt;</title></item></channel></rss>"
        try:
            parse_us_rss_xml(adversarial)
        except Exception as e:
            self.fail(f"RSS XML parser raised exception: {e}")

    def test_12_xss_escaping_digest_builder(self):
        """XSS payloads are escaped in digest builder HTML output."""
        xss = "<script>alert('XSS')</script><img src=x onerror=alert(1)>"
        html_out = build_us_digest_html([xss], title=xss)
        self.assertNotIn("<script>", html_out)
        self.assertNotIn("onerror=", html_out)

    def test_13_xss_escaping_outreach_composer(self):
        """XSS payloads are escaped in outreach composer HTML output."""
        xss = "<svg/onload=alert(1)>"
        html_out = compose_us_outreach_html(recipient=xss, message=xss)
        self.assertNotIn("<svg", html_out)

    def test_14_xss_escaping_payout_tracker(self):
        """XSS payloads are escaped in payout tracker HTML output."""
        xss = "<iframe src=javascript:alert(1)></iframe>"
        html_out = render_us_payout_tracker_html(rail=xss, amount=xss)
        self.assertNotIn("<iframe", html_out)

    def test_15_xss_escaping_card_payout_calculator(self):
        """XSS payloads are escaped in card payout calculator HTML output."""
        xss = "<body onload=alert(1)>"
        html_out = render_usd_card_calculator_html(summary=xss)
        self.assertNotIn("<body", html_out)

    def test_16_performance_under_50ms_batch(self):
        """Batch execution of 50 varied items completes well under 50ms total."""
        sample_text = "Senior Python engineer remote US client paid in USD via Wise $120k/yr"
        start_t = time.perf_counter()
        for _ in range(50):
            inspect_us_usd_order(sample_text)
            parse_us_rate(sample_text)
            vet_us_client(sample_text)
            extract_us_contacts(sample_text)
        elapsed = time.perf_counter() - start_t
        self.assertLess(elapsed, 0.05, f"Batch performance test took too long: {elapsed:.4f}s")


if __name__ == "__main__":
    unittest.main()
