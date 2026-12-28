"""Read public metadata from a single Damai performance page, without login."""

import json
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import requests

DETAIL_URL = "https://detail.damai.cn/item.htm"
MAX_BYTES = 2 * 1024 * 1024


class PreviewError(Exception):
    """A message suitable for showing to the user."""


def item_number(value):
    """Accept a decimal ID or an official detail link. Discard tracking parameters."""
    value = str(value).strip()
    if re.fullmatch(r"[0-9]{1,20}", value):
        return value
    error = "请粘贴纯数字演出 ID 或大麦演出详情链接。"
    try:
        url = urlsplit(value)
        query = parse_qs(url.query, keep_blank_values=True, max_num_fields=64)
    except ValueError:
        raise ValueError(error) from None
    if url.scheme not in {"http", "https"} or url.netloc.lower() not in {
        "detail.damai.cn", "m.damai.cn"
    }:
        raise ValueError(error)
    ids = query.get("id", []) + query.get("itemId", [])
    if len(ids) != 1 or not re.fullmatch(r"[0-9]{1,20}", ids[0]):
        raise ValueError(error)
    return ids[0]


def _clean(value):
    return " ".join(value.split())[:240] if isinstance(value, str) else ""


class _Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.in_title = False
        self.title = []
        self.script = None
        self.event = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            self.meta[key] = _clean(attrs.get("content"))
        elif tag == "title":
            self.in_title = True
        elif tag == "script" and attrs.get("type") == "application/ld+json":
            self.script = []

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)
        elif self.in_title:
            self.title.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag != "script" or self.script is None:
            return
        raw = "".join(self.script)
        self.script = None
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            return
        nodes = obj if isinstance(obj, list) else [obj]
        if isinstance(obj, dict) and isinstance(obj.get("@graph"), list):
            nodes += obj["@graph"]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if any(_clean(t).endswith("Event") for t in types) and _clean(node.get("name")):
                self.event = node
                break


def parse_event(html):
    page = _Metadata()
    page.feed(html)
    page.close()
    title = _clean("".join(page.title))
    if re.search(r"登录|验证|访问受限|访问异常|页面不存在|已下架|安全检查", title):
        raise PreviewError("详情页需要验证或暂不可用，请在官方页面查看。")
    event = page.event
    name = _clean(event.get("name")) or page.meta.get("og:title") or title
    if not name or name in {"大麦", "大麦网", "大麦网官网"}:
        raise PreviewError("页面没有公开演出信息，可能需要在官方客户端查看。")
    venue = event.get("location")
    return {
        "name": name,
        "venue": _clean(venue.get("name") if isinstance(venue, dict) else venue),
        "date": _clean(event.get("startDate")),
        "description": page.meta.get("og:description") or page.meta.get("description", ""),
    }


def preview(value):
    number = item_number(value)
    url = f"{DETAIL_URL}?id={number}"
    try:
        with requests.get(url, timeout=(4, 8), allow_redirects=False, stream=True) as response:
            if response.status_code == 429:
                raise PreviewError("请求过于频繁，请稍后再试。")
            if 300 <= response.status_code < 400 or response.status_code in (401, 403):
                raise PreviewError("页面要求跳转或验证，请在官方页面查看。")
            if response.status_code != 200:
                raise PreviewError(f"详情页不可用（HTTP {response.status_code}），请核对演出 ID。")
            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" not in content_type:
                raise PreviewError("未收到演出网页，请在官方页面查看。")
            buf = bytearray()
            for block in response.iter_content(65536):
                if len(buf) + len(block) > MAX_BYTES:
                    raise PreviewError("详情页过大，已停止读取。")
                buf.extend(block)
            encoding = "gb18030" if "gb" in content_type else "utf-8"
            result = parse_event(buf.decode(encoding, errors="replace"))
    except requests.Timeout:
        raise PreviewError("读取详情页超时，请稍后再试。") from None
    except requests.RequestException:
        raise PreviewError("网络连接失败，请检查网络后重试。") from None
    return dict(result, item_id=number, url=url)
