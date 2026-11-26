import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from comic_manage.scrape_bookwalker import bookwalker_identity, fetch_bookwalker, search_bookwalker
from comic_manage.scrape_http import ScrapeError


BOOK_ID = "12345678-1234-abcd-7890-123456789abc"
BOOK_URL = f"https://bookwalker.jp/de{BOOK_ID}/"
OTHER_ID = "22345678-1234-abcd-7890-123456789abc"


def card(identity=BOOK_ID, title="春の灯り（１）", writer="海野"):
    return f"""
      <li class="m-list-card">
        <h2 class="o-card-ttl"><a href="/de{identity}/" data-uuid="{identity}">
          <span class="a-tag-comic">マンガ</span><span class="o-card-ttl__text">{title}</span>
        </a></h2>
        <dl class="o-card-book-author-info">
          <dt>原作:</dt><dd><a href="/author/1/">{writer}</a></dd>
          <dt>作画:</dt><dd><a href="/author/2/">桜田</a></dd>
        </dl>
      </li>"""


def listing(*cards, count):
    return f"""<head><title>BOOK☆WALKER</title></head><body>
      <h1 class="o-contents-section__title">作品一覧</h1>
      <p class="o-contents-section__search_count">{count}</p>
      <ul class="p-card-list">{"".join(cards)}</ul>
    </body>""".encode()


def detail(canonical=BOOK_URL):
    return f"""<head><link rel="canonical" href="{canonical}"></head><body>
      <h1 class="t-c-product-main-data__title">春の灯り（１）</h1>
      <dl class="t-c-product-main-data__authors">
        <dt>原作</dt><dd><a href="/author/1/">海野</a></dd>
        <dt>作画</dt><dd><a href="/author/2/">桜田</a></dd>
        <dt>翻訳</dt><dd><a href="/author/3/">別の人</a></dd>
      </dl>
      <dl class="t-c-detail-about-information__data">
        <dt>出版社</dt><dd>春風社</dd>
        <dt>カテゴリ</dt><dd><a href="/category/2/">マンガ</a></dd>
        <dt>配信開始日</dt><dd>2024/2/29</dd>
        <dt>底本発行日</dt><dd>2024/2/25</dd>
      </dl>
      <div id="detail-synopsis-about">
        <p class="t-c-synopsis-accordion__text">街の灯りを巡る物語。</p>
      </div>
    </body>""".encode()


class BookwalkerTest(unittest.TestCase):
    def test_search_ranks_matching_credits_and_flags_incomplete_page(self):
        raw = listing(card(OTHER_ID, writer="別の人"), card(), count="1 ～2件目/全30件")
        with patch("comic_manage.scrape_bookwalker.request_source", return_value=raw) as request:
            rows = search_bookwalker("春の灯り（１）", ["海野"])
        self.assertEqual([row["url"] for row in rows], [BOOK_URL, f"https://bookwalker.jp/de{OTHER_ID}/"])
        self.assertEqual(rows[0]["authors"], ["海野", "桜田"])
        self.assertFalse(rows[0]["searchComplete"])
        called_url = urlsplit(request.call_args.args[0])
        self.assertEqual((called_url.netloc, called_url.path), ("bookwalker.jp", "/search/"))
        self.assertEqual(parse_qs(called_url.query), {"qcat": ["2"], "np": ["1"], "detail": ["1"], "word": ["春の灯り（１）"]})
        self.assertEqual(request.call_args.kwargs["accept"], "text/html")

    def test_search_http_not_found_is_no_match_but_access_errors_are_reported(self):
        for code in ("SCRAPE_NOT_FOUND", "SCRAPE_AUTH", "SCRAPE_RATE_LIMIT"):
            with self.subTest(code=code), patch("comic_manage.scrape_bookwalker.request_source",
                                                side_effect=ScrapeError("test", code)):
                if code == "SCRAPE_NOT_FOUND":
                    self.assertEqual(search_bookwalker("春の灯り", []), [])
                else:
                    with self.assertRaises(ScrapeError) as raised:
                        search_bookwalker("春の灯り", [])
                    self.assertEqual(raised.exception.code, code)

    def test_exact_book_metadata_and_credited_roles(self):
        alternate = BOOK_URL.replace("https://bookwalker.jp", "https://www.bookwalker.jp")
        request = Mock(return_value=detail())
        result = fetch_bookwalker(urlsplit(alternate + "?sample=1#other"), request)
        self.assertEqual(bookwalker_identity(urlsplit(alternate)), (BOOK_URL, BOOK_ID))
        request.assert_called_once_with(BOOK_URL, accept="text/html")
        self.assertEqual(result["fields"], {
            "title": "春の灯り（１）", "genre": "漫画", "authors": ["海野"], "pencillers": ["桜田"],
            "publisher": "春風社", "summary": "街の灯りを巡る物語。", "year": "2024", "month": "2", "day": "29",
        })

    def test_identity_and_access_challenges_fail_closed(self):
        with self.assertRaises(ScrapeError):
            bookwalker_identity(urlsplit(BOOK_URL.replace("bookwalker.jp", "bookwalker.jp.example")))
        with self.assertRaises(ScrapeError) as canonical_error:
            fetch_bookwalker(urlsplit(BOOK_URL), Mock(return_value=detail(BOOK_URL.replace(BOOK_ID, OTHER_ID))))
        self.assertEqual(canonical_error.exception.code, "SCRAPE_RESPONSE")
        with self.assertRaises(ScrapeError) as blocked:
            fetch_bookwalker(urlsplit(BOOK_URL), Mock(return_value="<title>年齢確認</title>".encode()))
        self.assertEqual(blocked.exception.code, "SCRAPE_BLOCKED")
