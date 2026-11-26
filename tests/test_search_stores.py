"""Metadata-only storefront search against minimized public-response fixtures."""
from __future__ import annotations

import unittest
from threading import Event
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from comic_manage.scrape_http import ScrapeError
from comic_manage.search_stores import search_store
from comic_manage.sources import Cancelled


def card(identity="RJ300123", title="春の旅", author="森野", publisher="季節社", *, kind="マンガ", url=None):
    detail = url or f"/home/work/=/product_id/{identity}.html?tracking=abc"
    return f"""<li data-list_item_product_id="{identity}" class="search_result_img_box_inner">
        <dl class="work_img_main">
          <dd><div class="work_category"><a>{kind}</a></div></dd>
          <dd class="work_name"><a href="{detail}">{title}</a></dd>
          <dd class="maker_name">
            <a href="/home/circle/profile/=/maker_id/RG12345.html">{publisher}</a>
            <span class="author"><a href="/home/fsr/=/keyword_creater/name">{author}</a></span>
          </dd>
          <img src="https://images.example.invalid/ignored.jpg">
        </dl>
      </li>"""


def search_page(*cards, total=None):
    count = len(cards) if total is None else total
    listing = f"<ul id='search_result_img_box'>{''.join(cards)}</ul>" if cards else ""
    return f"""<!doctype html><title>検索結果 | DLsite</title>
       <div id="search_result_list" class="loading_display_open">{listing}</div>
       <div data-vue-component="search-result-tracking" data-search-result-count="{count}"></div>""".encode()


class StoreSearchTests(unittest.TestCase):
    @patch("comic_manage.search_stores.request_source")
    def test_dlsite_public_cards_dedupe_and_keep_authors_distinct_from_circle(self, transport):
        first = search_page(card("RJ300123"), card("RJ300124", author="別人"), card("RJ300125", kind="アドベンチャー"))
        alternate = search_page(card("RJ300123", title="Spring Journey"))
        transport.side_effect = [first, alternate, search_page()]
        rows = search_store("dlsite", "春の旅", ["森野"], {})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], {"url": "https://www.dlsite.com/home/work/=/product_id/RJ300123.html",
                                   "title": "春の旅", "authors": ["森野"], "publisher": "季節社",
                                   "titles": ["Spring Journey"], "searchComplete": True})
        self.assertEqual(rows[1]["authors"], ["別人"])
        self.assertEqual(transport.call_count, 3)
        for args, kwargs in transport.call_args_list:
            url = urlsplit(args[0])
            self.assertEqual(url.netloc, "www.dlsite.com")
            self.assertIn(unquote(url.path).split("/")[1], {"home", "maniax", "girls"})
            self.assertTrue(unquote(url.path).endswith("/keyword/春の旅"))
            self.assertEqual(kwargs["accept"], "text/html")
            self.assertNotIn("headers", kwargs)

    @patch("comic_manage.search_stores.request_source")
    def test_dlsite_rejects_nonmatching_identity_and_untrusted_anchors(self, transport):
        transport.return_value = search_page(
            card("RJ300123", url="https://other.invalid/home/work/=/product_id/RJ300123.html"),
            card("RJ300124", url="https://www.dlsite.com/home/work/=/product_id/RJ666666.html"),
            card("RJ300125", url="https://www.dlsite.com/home/cart/=/product_id/RJ300125.html"),
        )
        self.assertEqual(search_store("dlsite", "春の旅", [], {}), [])

    @patch("comic_manage.search_stores.request_source")
    def test_dlsite_marks_unseen_pages_and_partial_access_incomplete(self, transport):
        transport.side_effect = [search_page(card(), total=99),
                                 ScrapeError("blocked", "SCRAPE_RESTRICTED"), search_page()]
        rows = search_store("dlsite", "春の旅", [], {})
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["searchComplete"])

    @patch("comic_manage.search_stores.request_source")
    def test_dlsite_block_or_malformed_page_is_not_an_empty_search(self, transport):
        for payload, code in [(b"<title>Verify you are human</title>", "SCRAPE_BLOCKED"),
                              (b"<title>Placeholder</title><a href='https://www.dlsite.com/'>ad</a>", "SCRAPE_RESPONSE")]:
            transport.return_value = payload
            with self.assertRaises(ScrapeError) as exc:
                search_store("dlsite", "春の旅", [], {})
            self.assertEqual(exc.exception.code, code)

    @patch("comic_manage.search_stores.request_source")
    def test_retired_provider_does_not_make_network_requests(self, transport):
        with self.assertRaises(ScrapeError) as error:
            search_store("dmm", "春の旅", [], {})
        self.assertEqual(error.exception.code, "SCRAPE_PROVIDER")
        transport.assert_not_called()

    @patch("comic_manage.search_stores.request_source")
    def test_input_is_bounded_and_cancel_is_checked_before_network(self, transport):
        event = Event()
        event.set()
        with self.assertRaises(Cancelled):
            search_store("dlsite", "春の旅", [], {}, event)
        for title in ("", "a" * 241, "line\nother", "\ud834"):
            with self.assertRaises(ScrapeError):
                search_store("dlsite", title, [], {})
        transport.assert_not_called()
