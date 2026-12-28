import unittest
from unittest.mock import AsyncMock, MagicMock
import asyncio
import json
from contracts import BotConfig
from superteam_fetcher import SuperteamEarnFetcher, parse_superteam_listings
from tg_web_fetcher import TelegramWebFetcher, parse_tg_web_html
from bounty_boards_fetcher import JsonBoardFetcher, is_json_board_url, parse_remoteok_json, parse_remotive_json

def _make_mock_response(status, body_bytes, headers=None):
    resp = MagicMock()
    resp.status = status
    resp.headers = headers or {}
    resp.read = AsyncMock(return_value=body_bytes)
    resp.__aenter__.return_value = resp
    return resp

class TestFetchers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = BotConfig(tg_api_id=1, tg_api_hash="h")

    async def test_superteam_fetcher(self):
        fetcher = SuperteamEarnFetcher(self.cfg)
        session = MagicMock()
        session.get.return_value = _make_mock_response(200, b'[]', {'ETag': 'v1'})
        res = await fetcher.fetch(session, 'bounty')
        self.assertEqual(res.items, [])

        session.get.return_value = _make_mock_response(304, b'')
        res = await fetcher.fetch(session, 'bounty')
        self.assertEqual(res.items, [])

    async def test_tg_web_fetcher(self):
        fetcher = TelegramWebFetcher(self.cfg)
        session = MagicMock()
        html_data = b'<html></html>'
        session.get.return_value = _make_mock_response(200, html_data)
        res = await fetcher.fetch(session, 'zakazy_it')
        self.assertEqual(res.items, [])

        session.get.return_value = _make_mock_response(429, b'', {'Retry-After': '30'})
        res = await fetcher.fetch(session, 'zakazy_it')
        self.assertIn('429', res.error)

    async def test_json_boards(self):
        self.assertTrue(is_json_board_url('https://remoteok.com/api'))
        self.assertFalse(is_json_board_url('https://google.com'))
        
        fetcher = JsonBoardFetcher(self.cfg)
        session = MagicMock()
        session.get.return_value = _make_mock_response(200, b'[]')
        res = await fetcher.fetch_remoteok(session=session)
        self.assertEqual(res.items, [])

    def test_parsers(self):
        self.assertEqual(parse_remoteok_json([], limit=1), [])
        self.assertEqual(parse_remotive_json({}, limit=1), [])
        self.assertEqual(parse_superteam_listings([], target='bounty'), [])
        self.assertEqual(parse_tg_web_html('invalid', channel='test'), [])