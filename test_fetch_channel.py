import unittest
from unittest.mock import patch, MagicMock
import urllib.error
import urllib.parse

import fetch_channel


class TestFetchChannel(unittest.TestCase):

    def test_clean_html(self):
        self.assertEqual(fetch_channel.clean_html("<b>Hello</b><br>world"), "Hello \nworld")
        self.assertEqual(fetch_channel.clean_html("&amp; &lt; &gt;"), "& < >")
        self.assertEqual(fetch_channel.clean_html("   space   "), "space")
        self.assertEqual(fetch_channel.clean_html("line1<br/><br>line2"), "line1\nline2")

    def test_extract_mentions_and_links(self):
        html = (
            '<div>@tester and <a href="https://t.me/test_chan">link</a> '
            'and <a href="https://www.telegram.me/s/other_chan">other</a></div>'
        )
        res = fetch_channel.extract_mentions_and_links(html, "me")
        self.assertEqual(res, ["other_chan", "test_chan", "tester"])

    def test_parse_subscribers(self):
        html = '<span class="counter_value">12.3K</span><span class="counter_type">subscribers</span>'
        self.assertEqual(fetch_channel.parse_subscribers(html), "12.3K")
        html_extra = '<div class="tgme_page_extra">100 members</div>'
        self.assertEqual(fetch_channel.parse_subscribers(html_extra), "100 members")
        self.assertEqual(fetch_channel.parse_subscribers("<div>100 members</div>"), "")

    @patch("urllib.request.urlopen")
    @patch("urllib.parse.urlparse")
    def test_invalid_scheme(self, mock_urlparse, mock_urlopen):
        mock_urlparse.return_value = urllib.parse.ParseResult(
            scheme="file", netloc="", path="/etc/passwd", params="", query="", fragment=""
        )
        res = fetch_channel.check_channel("test_chan")
        self.assertEqual(res["status"], "error")
        self.assertIn("invalid url scheme", res["error"])
        self.assertIn("file", res["error"])
        mock_urlopen.assert_not_called()

    @patch("urllib.request.urlopen")
    def test_oversized_response(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.geturl.return_value = "https://t.me/s/test"
        mock_resp.read.return_value = b"a" * fetch_channel.MAX_RESPONSE_BYTES
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = fetch_channel.check_channel("test")
        self.assertEqual(res["status"], "error")
        self.assertEqual(res["error"], "response too large")
        mock_resp.read.assert_called_once_with(fetch_channel.MAX_RESPONSE_BYTES)

    @patch("urllib.request.urlopen")
    def test_http_error(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.HTTPError("url", 404, "Not Found", {}, None)
        res = fetch_channel.check_channel("test")
        self.assertEqual(res["status"], "http_error")
        self.assertEqual(res["code"], 404)

    @patch("urllib.request.urlopen")
    def test_generic_exception(self, mock_urlopen):
        mock_urlopen.side_effect = Exception("Fail")
        res = fetch_channel.check_channel("test")
        self.assertEqual(res["status"], "error")
        self.assertEqual(res["error"], "Fail")

    @patch("urllib.request.urlopen")
    def test_successful_channel_parsing(self, mock_urlopen):
        html = '''
            <div class="tgme_channel_info_header_title"><span>Test Channel</span></div>
            <div class="tgme_channel_info_counter">
                <span class="counter_value">5.4K</span>
                <span class="counter_type">subscribers</span>
            </div>
            <div class="tgme_channel_history">
                <div class="tgme_widget_message_wrap">
                    <div data-post="test/42"></div>
                    <time datetime="2023-01-01T12:00:00+00:00"></time>
                    <div class="tgme_widget_message_text">Hello world</div>
                </div>
            </div>
        '''
        mock_resp = MagicMock()
        mock_resp.geturl.return_value = "https://t.me/s/test"
        mock_resp.read.return_value = html.encode("utf-8")
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = fetch_channel.check_channel("test")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["title"], "Test Channel")
        self.assertEqual(res["subscribers"], "5.4K")
        self.assertEqual(res["post_count_in_page"], 1)
        self.assertEqual(res["last_date"], "2023-01-01T12:00:00+00:00")
        self.assertEqual(res["recent_posts"][0]["id"], "test/42")
        self.assertEqual(res["recent_posts"][0]["text"], "Hello world")

    @patch("urllib.request.urlopen")
    def test_no_s_feed_parsing(self, mock_urlopen):
        html = '<div class="tgme_page_title"><span>User Profile</span></div><div class="tgme_page_extra">@user</div>'
        mock_resp = MagicMock()
        mock_resp.geturl.return_value = "https://t.me/test"
        mock_resp.read.return_value = html.encode("utf-8")
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = fetch_channel.check_channel("test")
        self.assertEqual(res["status"], "no_s_feed")
        self.assertEqual(res["kind"], "user_or_no_preview")
        self.assertEqual(res["title"], "User Profile")

    def test_ignore_handles_filtering(self):
        html = "https://t.me/s/login, https://t.me/s/test_user, https://t.me/self_chan, @durov, @SELF_CHAN"
        mentions = fetch_channel.extract_mentions_and_links(html, "self_chan")
        self.assertEqual(mentions, ["test_user"])

    @patch("urllib.request.urlopen")
    def test_empty_content_handles_gracefully(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.geturl.return_value = "https://t.me/s/test"
        mock_resp.read.return_value = b""
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = fetch_channel.check_channel("test")
        self.assertEqual(res["status"], "no_s_feed")
        self.assertEqual(res["kind"], "unknown")

    @patch("urllib.request.urlopen")
    def test_mentions_extraction_from_desc(self, mock_urlopen):
        html = '''
            <div class="tgme_channel_info_header_title"><span>Test</span></div>
            <div class="tgme_channel_info_description">Check @channel_a and @channel_b and @test</div>
            <div class="tgme_channel_history"></div>
        '''
        mock_resp = MagicMock()
        mock_resp.geturl.return_value = "https://t.me/s/test"
        mock_resp.read.return_value = html.encode("utf-8")
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = fetch_channel.check_channel("test")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["mentions"], ["channel_a", "channel_b"])

    @patch("urllib.request.urlopen")
    def test_username_normalization_and_max_posts(self, mock_urlopen):
        posts_html = "".join(
            f'<div class="tgme_widget_message_wrap">'
            f'<time datetime="2023-01-0{i}T00:00:00+00:00"></time>'
            f'<div class="tgme_widget_message_text">Post {i}</div></div>'
            for i in range(1, 5)
        )
        html = f'<div class="tgme_channel_history">{posts_html}</div>'
        mock_resp = MagicMock()
        mock_resp.geturl.return_value = "https://t.me/s/mychan"
        mock_resp.read.return_value = html.encode("utf-8")
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = fetch_channel.check_channel("https://t.me/s/mychan/123?foo=bar", max_posts=2)
        self.assertEqual(res["username"], "mychan")
        self.assertEqual(res["post_count_in_page"], 4)
        self.assertEqual(len(res["recent_posts"]), 2)
        self.assertEqual(res["recent_posts"][0]["text"], "Post 3")
        self.assertEqual(res["recent_posts"][1]["text"], "Post 4")
        self.assertEqual(res["last_date"], "2023-01-04T00:00:00+00:00")

    @patch("urllib.request.urlopen")
    def test_no_s_feed_group_kind(self, mock_urlopen):
        html = '<div class="tgme_page_title"><span>Group</span></div><div class="tgme_page_extra">1 234 members</div>'
        mock_resp = MagicMock()
        mock_resp.geturl.return_value = "https://t.me/groupchat"
        mock_resp.read.return_value = html.encode("utf-8")
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = fetch_channel.check_channel("groupchat")
        self.assertEqual(res["status"], "no_s_feed")
        self.assertEqual(res["kind"], "chat_or_group")


if __name__ == "__main__":
    unittest.main()
