import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio
import aiohttp
from us_rss_boards_fetcher import (
    parse_us_rss_xml,
    parse_4dayweek_payload,
    USRSSBoardsFetcher,
    SOURCE_RSS
)

class TestUSRSSBoardsFetcher(unittest.IsolatedAsyncioTestCase):

    def test_parse_atom_valid(self):
        xml = '''<feed xmlns="http://www.w3.org/2005/Atom">
            <title>Test Feed</title>
            <entry>
                <title>Senior Dev</title>
                <summary>Looking for senior dev.</summary>
                <published>2099-10-01T12:00:00Z</published>
                <link href="http://example.com/1"/>
            </entry>
        </feed>'''
        items = parse_us_rss_xml(xml, board_name="test", max_age_hours=999999, worldwide_only=False)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Senior Dev")

    def test_parse_rss_2_0_valid(self):
        xml = '''<rss version="2.0"><channel>
            <title>RSS Test</title>
            <item>
                <title>React Dev</title>
                <description>Remote role.</description>
                <pubDate>Wed, 01 Oct 2099 12:00:00 GMT</pubDate>
            </item>
        </channel></rss>'''
        items = parse_us_rss_xml(xml, board_name="test", max_age_hours=999999, worldwide_only=False)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "React Dev")

    def test_parse_malformed_xml_resilience(self):
        xml = "<rss><channel><item>Invalid RSS"
        with self.assertRaises(ValueError):
            parse_us_rss_xml(xml, board_name="fail")

    def test_crypto_exclusion(self):
        xml = '''<rss><channel><item>
            <title>Crypto Trading Bot</title>
            <description>Exciting web3 opportunity!</description>
        </item></channel></rss>'''
        items = parse_us_rss_xml(xml, board_name="test", exclude_crypto=True, worldwide_only=False)
        self.assertEqual(len(items), 0)

    def test_worldwide_only_filter(self):
        xml = '''<rss><channel><item>
            <title>Dev</title>
            <description>Must be located in the US only</description>
        </item></channel></rss>'''
        items = parse_us_rss_xml(xml, board_name="test", worldwide_only=True)
        self.assertEqual(len(items), 0)

    def test_parse_4dayweek_payload(self):
        data = {"jobs": [{"title": "Lead Dev", "is_remote": True, "posted": "2099-10-01"}]}
        items = parse_4dayweek_payload(data, max_age_hours=999999, worldwide_only=False)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Lead Dev")

    def test_4dayweek_filters(self):
        data = {"jobs": [{"title": "Office Worker", "is_remote": False}]}
        items = parse_4dayweek_payload(data, worldwide_only=True)
        self.assertEqual(len(items), 0)

    async def test_fetch_all_mocked(self):
        fetcher = USRSSBoardsFetcher()
        with patch.object(fetcher, 'fetch_board', new_callable=AsyncMock) as mock_board:
            mock_board.return_value = MagicMock(items=[])
            results = await fetcher.fetch_all(boards=[("b1", "http://u1")], include_4dayweek=False)
            self.assertEqual(len(results), 1)

    def test_empty_xml_input(self):
        self.assertEqual(parse_us_rss_xml("", board_name="test"), [])

    def test_budget_hint_extraction(self):
        xml = '''<rss><channel><item>
            <title>Dev</title>
            <description>Paying $100k - $120k</description>
        </item></channel></rss>'''
        items = parse_us_rss_xml(xml, board_name="test", max_age_hours=999999, worldwide_only=False)
        self.assertEqual(items[0].budget_hint, "$100k - $120k")

    def test_max_age_cutoff(self):
        xml = '''<rss><channel><item>
            <title>Old Job</title>
            <pubDate>Mon, 01 Jan 2000 00:00:00 GMT</pubDate>
        </item></channel></rss>'''
        items = parse_us_rss_xml(xml, board_name="test", max_age_hours=1)
        self.assertEqual(len(items), 0)

    def test_direct_contact_extraction(self):
        xml = '''<rss><channel><item>
            <title>Dev</title>
            <description>Contact me at test@example.com</description>
        </item></channel></rss>'''
        items = parse_us_rss_xml(xml, board_name="test", max_age_hours=999999, worldwide_only=False)
        self.assertEqual(items[0].contact, "test@example.com")

    def test_duplicate_id_deduplication(self):
        xml = '''<rss><channel><item>
            <title>Dev</title>
            <guid>same-id</guid>
        </item><item>
            <title>Dev 2</title>
            <guid>same-id</guid>
        </item></channel></rss>'''
        items = parse_us_rss_xml(xml, board_name="test", max_age_hours=999999, worldwide_only=False)
        self.assertEqual(len(items), 2)

    def test_category_extraction(self):
        xml = '''<feed xmlns="http://www.w3.org/2005/Atom">
            <entry>
                <title>Dev</title>
                <category term="Python" />
                <category term="Django" />
            </entry>
        </feed>'''
        items = parse_us_rss_xml(xml, board_name="test", worldwide_only=False)
        self.assertIn("Python", items[0].tags)
        self.assertIn("Django", items[0].tags)

    def test_invalid_json_4dayweek(self):
        items = parse_4dayweek_payload("{not json}")  # type: ignore
        self.assertEqual(items, [])