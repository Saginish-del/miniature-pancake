from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import ParseResult

from contracts import BotConfig, ExternalItem, SOURCE_TG_WEB
from tg_web_fetcher import (
    TelegramWebFetcher,
    _MAX_BODY_BYTES,
    _parse_retry_after,
    parse_tg_web_html,
)


class _MockResponseCM:
    def __init__(self, resp: MagicMock) -> None:
        self._resp = resp

    async def __aenter__(self) -> MagicMock:
        return self._resp

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


def _make_mock_response(
    status: int,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> MagicMock:
    resp = MagicMock()
    resp.status = status
    resp.headers = dict(headers or {})
    content = MagicMock()

    def _iter_chunked(chunk_size: int):
        async def _gen():
            if body:
                for i in range(0, len(body), chunk_size):
                    yield body[i : i + chunk_size]

        return _gen()

    content.iter_chunked = _iter_chunked
    resp.content = content
    return resp


def _make_mock_session(resp: MagicMock) -> MagicMock:
    session = MagicMock()
    session.get = MagicMock(return_value=_MockResponseCM(resp))
    return session


class TestTgWebFetcher(unittest.TestCase):
    def test_parse_empty_html(self):
        items = parse_tg_web_html("", channel="testchannel")
        self.assertEqual(items, [])

    def test_parse_invalid_channel(self):
        items = parse_tg_web_html('<div data-post="test/1">hello</div>', channel="")
        self.assertEqual(items, [])

    def test_parse_valid_single_post(self):
        html = '''
        <div class="tgme_channel_info_header_title">Test Channel Title</div>
        <div class="tgme_widget_message_wrap" data-post="testchannel/123">
            <div class="tgme_widget_message_text">This is a long enough message for testing purposes.</div>
            <time datetime="2023-10-01T12:00:00Z"></time>
        </div>
        '''
        items = parse_tg_web_html(html, channel="testchannel", limit=10)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertIsInstance(item, ExternalItem)
        self.assertEqual(item.source_type, SOURCE_TG_WEB)
        self.assertEqual(item.external_id, "testchannel/123")
        self.assertEqual(item.chat_title, "Test Channel Title")
        self.assertIn("This is a long enough message", item.text)

    def test_parse_multiple_posts_order(self):
        html = '''
        <div class="tgme_widget_message_wrap" data-post="ch/10">
            <div class="tgme_widget_message_text">First message body text here to pass length check.</div>
            <time datetime="2023-10-01T10:00:00Z"></time>
        </div>
        <div class="tgme_widget_message_wrap" data-post="ch/15">
            <div class="tgme_widget_message_text">Second message body text here to pass length check.</div>
            <time datetime="2023-10-01T11:00:00Z"></time>
        </div>
        '''
        items = parse_tg_web_html(html, channel="ch")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].external_id, "ch/15")
        self.assertEqual(items[1].external_id, "ch/10")

    def test_parse_message_too_short(self):
        html = '''
        <div class="tgme_widget_message_wrap" data-post="ch/1">
            <div class="tgme_widget_message_text">Too short</div>
        </div>
        '''
        items = parse_tg_web_html(html, channel="ch")
        self.assertEqual(items, [])

    def test_parse_hidden_links_extraction(self):
        html = '''
        <div class="tgme_widget_message_wrap" data-post="ch/1">
            <div class="tgme_widget_message_text">Looking for freelancer to build python script. <a href="https://fl.ru/project/123">Project Link</a></div>
            <time datetime="2023-10-01T12:00:00Z"></time>
        </div>
        '''
        items = parse_tg_web_html(html, channel="ch")
        self.assertEqual(len(items), 1)
        self.assertIn("https://fl.ru/project/123", items[0].text)
        self.assertIn("url:https://fl.ru/project/123", items[0].tags)

    def test_parse_direct_contacts_telegram(self):
        html = '''
        <div class="tgme_widget_message_wrap" data-post="ch/1">
            <div class="tgme_widget_message_text">Contact our manager @ivanov_dev or visit t.me/petrov_lead for details. Long enough text.</div>
            <time datetime="2023-10-01T12:00:00Z"></time>
        </div>
        '''
        items = parse_tg_web_html(html, channel="ch")
        self.assertEqual(len(items), 1)
        self.assertIn("@ivanov_dev", items[0].contact)

    def test_parse_direct_contacts_whatsapp(self):
        html = '''
        <div class="tgme_widget_message_wrap" data-post="ch/1">
            <div class="tgme_widget_message_text">Write via WhatsApp wa.me/77011234567 for urgent order. Long text here.</div>
            <time datetime="2023-10-01T12:00:00Z"></time>
        </div>
        '''
        items = parse_tg_web_html(html, channel="ch")
        self.assertEqual(len(items), 1)
        self.assertIn("https://wa.me/77011234567", items[0].contact)

    def test_parse_direct_contacts_kz_phone(self):
        html = '''
        <div class="tgme_widget_message_wrap" data-post="ch/1">
            <div class="tgme_widget_message_text">Call us at +7 701 555 44 33 for immediate assistance. Sufficient length text.</div>
            <time datetime="2023-10-01T12:00:00Z"></time>
        </div>
        '''
        items = parse_tg_web_html(html, channel="ch")
        self.assertEqual(len(items), 1)
        self.assertIn("+7 701 555 44 33", items[0].contact)

    def test_parse_retry_after(self):
        self.assertEqual(_parse_retry_after(None), 30.0)
        self.assertEqual(_parse_retry_after("invalid"), 30.0)
        self.assertEqual(_parse_retry_after("-5"), 30.0)
        self.assertEqual(_parse_retry_after("10"), 10.0)
        self.assertEqual(_parse_retry_after("99999"), 300.0)


class TestTgWebFetcherAsync(unittest.IsolatedAsyncioTestCase):
    async def test_fetcher_success_200(self):
        config = BotConfig(tg_api_id=12345, tg_api_hash="test_hash", tg_web_limit=5)
        fetcher = TelegramWebFetcher(config, min_interval_sec=0.0)

        body = b"""
            <div class="tgme_widget_message_wrap" data-post="ch/1">
                <div class="tgme_widget_message_text">Hello world test message long enough.</div>
                <time datetime="2023-10-01T12:00:00Z"></time>
            </div>
        """
        mock_resp = _make_mock_response(200, body=body, headers={"ETag": "123"})
        mock_session = _make_mock_session(mock_resp)

        res = await fetcher.fetch(mock_session, "ch")
        self.assertEqual(res.error, "")
        self.assertEqual(len(res.items), 1)
        self.assertEqual(res.items[0].external_id, "ch/1")

    async def test_fetcher_not_modified_304(self):
        config = BotConfig(tg_api_id=12345, tg_api_hash="test_hash")
        fetcher = TelegramWebFetcher(config, min_interval_sec=0.0)

        mock_resp = _make_mock_response(304, headers={})
        mock_session = _make_mock_session(mock_resp)

        res = await fetcher.fetch(mock_session, "ch")
        self.assertEqual(res.error, "")
        self.assertEqual(res.items, [])

    async def test_fetcher_rate_limited_429(self):
        config = BotConfig(tg_api_id=12345, tg_api_hash="test_hash")
        fetcher = TelegramWebFetcher(config, min_interval_sec=0.0)

        mock_resp = _make_mock_response(429, headers={"Retry-After": "5"})
        mock_session = _make_mock_session(mock_resp)

        res = await fetcher.fetch(mock_session, "ch")
        self.assertIn("429", res.error)
        self.assertEqual(res.items, [])

    async def test_fetcher_not_found_404(self):
        config = BotConfig(tg_api_id=12345, tg_api_hash="test_hash")
        fetcher = TelegramWebFetcher(config, min_interval_sec=0.0)

        mock_resp = _make_mock_response(404, headers={})
        mock_session = _make_mock_session(mock_resp)

        res = await fetcher.fetch(mock_session, "missingch")
        self.assertIn("404", res.error)
        self.assertEqual(res.items, [])

    async def test_fetcher_invalid_url_scheme(self):
        config = BotConfig(tg_api_id=12345, tg_api_hash="test_hash")
        fetcher = TelegramWebFetcher(config, min_interval_sec=0.0)
        mock_session = MagicMock()
        bad_parsed = ParseResult(scheme="file", netloc="", path="/etc/passwd", params="", query="", fragment="")
        with patch("tg_web_fetcher.urlparse", return_value=bad_parsed):
            res = await fetcher.fetch(mock_session, "somechannel")
        self.assertIn("invalid URL scheme", res.error)

    async def test_fetcher_oversized_response(self):
        config = BotConfig(tg_api_id=12345, tg_api_hash="test_hash")
        fetcher = TelegramWebFetcher(config, min_interval_sec=0.0)

        oversized_body = b"a" * (_MAX_BODY_BYTES + 1)
        mock_resp = _make_mock_response(200, body=oversized_body, headers={})
        mock_session = _make_mock_session(mock_resp)

        res = await fetcher.fetch(mock_session, "ch")
        self.assertIn("response body exceeds", res.error)


if __name__ == "__main__":
    unittest.main()
