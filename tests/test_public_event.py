import unittest
from unittest.mock import Mock, patch

import requests

import app
import public_event as public


def response(html="", status=200, content_type="text/html"):
    result = Mock()
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    result.status_code = status
    result.headers = {"Content-Type": content_type}
    result.iter_content.return_value = [html.encode()]
    return result


class PublicEventTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()

    def lookup(self, value):
        return self.client.post("/api/preview", json={"item_id": value})

    def test_accept_ids_and_mobile_links(self):
        self.assertEqual(public.item_number(" 123 "), "123")
        self.assertEqual(public.item_number("https://m.damai.cn/x?itemId=123"), "123")

    @patch("public_event.requests.get")
    def test_invalid_input_never_requests_a_page(self, get):
        for value in ["", "abc", "１２", "https://example.org/?id=7",
                      "https://detail.damai.cn/item.htm?id=1&id=2",
                      "https://detail.damai.cn/?id=1&itemId=2", "5" * 21]:
            with self.subTest(value=value):
                self.assertEqual(self.lookup(value).status_code, 400)
        self.assertEqual(self.client.post("/api/preview", json=[]).status_code, 400)
        get.assert_not_called()

    @patch("app.DamaiTicketBot")
    @patch("public_event.requests.get")
    def test_preview_does_not_launch_browser(self, get, bot):
        get.return_value = response(
            '<meta property="og:title" content="演出 &amp; 音乐">'
            '<meta name="description" content="简介">'
        )
        data = self.lookup("https://detail.damai.cn/item.htm?src=share&id=123").get_json()
        self.assertEqual(data["event"]["name"], "演出 & 音乐")
        self.assertEqual(data["event"]["description"], "简介")
        get.assert_called_once_with("https://detail.damai.cn/item.htm?id=123",
                                    timeout=(4, 8), allow_redirects=False, stream=True)
        bot.assert_not_called()

    def test_structured_event(self):
        item = public.parse_event('''<script type="application/ld+json">bad</script>
            <script type="application/ld+json">{"@graph":[{"@type":"MusicEvent",
            "name":"音乐会","location":{"name":"剧院"},"startDate":"2026-12-30"}]}</script>''')
        self.assertEqual((item["name"], item["venue"], item["date"]), ("音乐会", "剧院", "2026-12-30"))

    @patch("public_event.requests.get")
    def test_unavailable_content_stops_with_official_link(self, get):
        for page in [response(status=302), response(status=403), response(status=429),
                     response(status=404), response("<title>大麦网</title>"),
                     response("<title>安全验证</title>"), response(content_type="image/jpeg")]:
            get.return_value = page
            data = self.lookup("123").get_json()
            self.assertFalse(data["ok"])
            self.assertEqual(data["url"], "https://detail.damai.cn/item.htm?id=123")
        self.assertEqual(get.call_count, 7)

    @patch("public_event.requests.get", side_effect=requests.Timeout())
    def test_timeout(self, get):
        self.assertIn("超时", self.lookup("123").get_json()["error"])
        get.assert_called_once()

    @patch("public_event.MAX_BYTES", 8)
    @patch("public_event.requests.get")
    def test_size_limit(self, get):
        get.return_value = response("<title>演出</title>")
        self.assertIn("过大", self.lookup("123").get_json()["error"])

    @patch.object(app.login_event, "wait", return_value=False)
    def test_login_timeout_stops_task(self, wait):
        with self.assertRaises(TimeoutError):
            app._web_login_wait()
        self.assertFalse(app.waiting_login)
