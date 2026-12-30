import unittest
from unittest.mock import patch, MagicMock
import urllib.error

from us_discourse_orders_fetcher import is_client_hiring_topic, USDiscourseOrdersFetcher, DiscourseBoardSpec, parse_discourse_category_json
from alert_router import _default_http_sender
from us_hn_contract_fetcher import USHNContractFetcher

class TestWave2Hardening(unittest.TestCase):

    # --- Discourse Tests ---
    def test_discourse_reject_make_promo(self):
        body = "I build the parts a Make scenario can't do on its own... send me a message here with what fails and I'll tell you if I can help"
        is_hiring, reason = is_client_hiring_topic("Need help with Make", body)
        self.assertFalse(is_hiring)
        self.assertEqual(reason, "self_promo_body")

    def test_discourse_skip_high_reply_count(self):
        data = {"topic_list": {"topics": [{"id": 1, "title": "Hiring dev", "reply_count": 141, "posts_count": 142}]}}
        board = DiscourseBoardSpec("id", "name", "http://base.com", "http://json.url", "niche")
        items = parse_discourse_category_json(data, board=board, max_replies=60)
        self.assertEqual(len(items), 0)

    def test_discourse_allow_low_reply_count(self):
        data = {"topic_list": {"topics": [{"id": 1, "title": "Hiring dev", "reply_count": 3, "posts_count": 4}]}}
        board = DiscourseBoardSpec("id", "name", "http://base.com", "http://json.url", "niche")
        items = parse_discourse_category_json(data, board=board, max_replies=60)
        self.assertEqual(len(items), 1)

    def test_discourse_disable_reply_filter(self):
        data = {"topic_list": {"topics": [{"id": 1, "title": "Hiring dev", "reply_count": 500, "posts_count": 501}]}}
        board = DiscourseBoardSpec("id", "name", "http://base.com", "http://json.url", "niche")
        items = parse_discourse_category_json(data, board=board, max_replies=0)
        self.assertEqual(len(items), 1)

    def test_discourse_reject_file_url(self):
        fetcher = USDiscourseOrdersFetcher()
        with self.assertRaises(ValueError):
            fetcher._fetch_json_sync("file:///etc/passwd")

    # --- Alert Router Tests ---
    def test_alert_router_reject_file_url(self):
        code, err = _default_http_sender("file:///etc/passwd", b"", {}, 1)
        self.assertEqual(code, 0)
        self.assertIn("Unsupported", err)

    def test_alert_router_reject_ftp_url(self):
        code, err = _default_http_sender("ftp://evil.com", b"", {}, 1)
        self.assertEqual(code, 0)
        self.assertIn("Unsupported", err)

    def test_alert_router_valid_url_call(self):
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_open.return_value.__enter__.return_value = mock_resp
            code, err = _default_http_sender("https://hooks.slack.com/test", b"body", {}, 1)
            self.assertEqual(code, 200)

    # --- HN Contract Fetcher Tests ---
    def test_hn_fetcher_reject_file_url(self):
        fetcher = USHNContractFetcher()
        with self.assertRaises(ValueError):
            fetcher._fetch_json_sync("file:///etc/passwd")

    def test_hn_fetcher_reject_oversized_response(self):
        fetcher = USHNContractFetcher()
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.read.return_value = b"{" * (5 * 1024 * 1024)
            mock_resp.status = 200
            mock_open.return_value.__enter__.return_value = mock_resp
            with self.assertRaises(ValueError):
                fetcher._fetch_json_sync("https://hn.algolia.com/api/v1/search")

    def test_hn_fetcher_parse_valid_json(self):
        fetcher = USHNContractFetcher()
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.read.return_value = b'{"hits": []}'
            mock_resp.status = 200
            mock_open.return_value.__enter__.return_value = mock_resp
            data = fetcher._fetch_json_sync("https://hn.algolia.com/api/v1/search")
            self.assertEqual(data, {"hits": []})

    def test_discourse_meta_title_rejection(self):
        is_hiring, reason = is_client_hiring_topic("[Closed] Hiring dev", "")
        self.assertFalse(is_hiring)
        self.assertEqual(reason, "closed_or_meta")

    def test_discourse_pinned_rejection(self):
        is_hiring, reason = is_client_hiring_topic("Hiring", "", pinned=True)
        self.assertFalse(is_hiring)
        self.assertEqual(reason, "pinned")

    def test_alert_router_headers_merging(self):
        from alert_router import AlertChannel
        channel = AlertChannel(kind="webhook", url="https://api.test", headers={"X-Auth": "secret"})
        # Just verify object init logic
        self.assertEqual(channel.headers, {"X-Auth": "secret"})

    def test_hn_stack_tagging_logic(self):
        from us_hn_contract_fetcher import extract_stack_tags
        tags = extract_stack_tags("Looking for a python developer who knows aws")
        self.assertIn("python", tags)
        self.assertIn("aws", tags)
