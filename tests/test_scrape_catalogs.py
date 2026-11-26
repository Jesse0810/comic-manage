import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from comic_manage.scrape_catalogs import catalog_identity, check_doujinshi_catalog, fetch_catalog, search_catalog
from comic_manage.scrape_http import ScrapeError
from comic_manage.sources import Cancelled


def payload(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


BOOK = {
    "id": 72, "type": 1, "name": "星空手帳 2", "name_cn": "星空手帐 2", "platform": "漫画",
    "date": "2024-02-29", "summary": "<p>星の観察日記。</p>", "series": False, "nsfw": False,
    "infobox": [
        {"key": "作者", "value": [{"k": "", "v": "小山 葵"}, {"k": "", "v": "雪村"}]},
        {"key": "出版社", "value": "星田書房"}, {"key": "作画", "value": "伊藤"},
        {"key": "页数", "value": "160ページ"},
        {"key": "别名", "value": [{"k": "英語", "v": "Starlit Journal 2"}]},
        {"key": "版本:XYZ", "value": [{"k": "出版社", "v": "XYZ Publishing"}]},
    ],
    "tags": [{"name": "日常", "count": 7}, {"name": "旅行", "count": 3}],
}


class BangumiTests(unittest.TestCase):
    def test_public_search_maps_credits_and_canonical_link(self):
        with patch("comic_manage.scrape_catalogs.request_source", return_value=payload({"data": [BOOK], "total": 1})) as request:
            candidates = search_catalog("bangumi", " 星空手帳 2 ", ["小山 葵"], {})
        request.assert_called_once_with("https://api.bgm.tv/v0/search/subjects?limit=16&offset=0",
                                        body={"keyword": "星空手帳 2", "filter": {"type": [1]}}, cancel=None)
        self.assertEqual(candidates, [{"url": "https://bgm.tv/subject/72", "title": "星空手帳 2",
                                       "titles": ["星空手帐 2", "Starlit Journal 2"], "authors": ["小山 葵", "雪村"],
                                       "publisher": "星田書房", "year": "2024", "pageCount": 160,
                                       "searchComplete": True}])

    def test_partial_lists_and_whole_series_stay_unconfirmed(self):
        series = {**BOOK, "id": 73, "name": "星空手帳", "series": True}
        with patch("comic_manage.scrape_catalogs.request_source", side_effect=[
            payload({"data": [BOOK], "total": 20}), payload({"data": [series], "total": 1}),
            payload({"data": [BOOK, BOOK], "total": 2}), payload({"data": [], "total": 0}),
        ]):
            self.assertFalse(search_catalog("bangumi", "星空手帳", [], {})[0]["searchComplete"])
            series_hit, = search_catalog("bangumi", "星空手帳", [], {})
            self.assertFalse(series_hit["searchComplete"])
            self.assertNotIn("pageCount", series_hit)
            duplicate_hit, = search_catalog("bangumi", "星空手帳", [], {})
            self.assertFalse(duplicate_hit["searchComplete"])
            self.assertEqual(search_catalog("bangumi", "星空手帳", [], {}), [])

    def test_detail_checks_book_identity_and_uses_verified_fields(self):
        link = urlsplit("https://bangumi.tv/subject/72/?campaign=1#info")
        request = Mock(return_value=payload(BOOK))
        result = fetch_catalog("bangumi", link, {}, request)
        self.assertEqual(result, {"provider": "bangumi", "sourceUrl": "https://bgm.tv/subject/72", "warnings": [],
                                  "fields": {"title": "星空手帳 2", "year": "2024", "month": "2", "day": "29",
                                             "authors": ["小山 葵", "雪村"], "pencillers": ["伊藤"],
                                             "publisher": "星田書房", "summary": "星の観察日記。", "genre": "漫画",
                                             "tags": ["日常", "旅行"]}})
        request.assert_called_once_with("https://api.bgm.tv/v0/subjects/72", accept="application/json")
        for invalid in ({**BOOK, "id": 73}, {**BOOK, "type": 2}, {**BOOK, "name": ""}):
            with self.subTest(invalid=invalid), self.assertRaises(ScrapeError):
                fetch_catalog("bangumi", link, {}, Mock(return_value=payload(invalid)))

    def test_untrusted_links_and_input_rejected(self):
        for raw in ("https://bgm.tv.other.test/subject/72", "https://bgm.tv:443/subject/72",
                    "https://bgm.tv/subject/72/episodes", "https://bgm.tv@localhost/subject/72"):
            with self.subTest(raw=raw), self.assertRaises(ScrapeError):
                catalog_identity("bangumi", urlsplit(raw))
        with patch("comic_manage.scrape_catalogs.request_source") as request:
            with self.assertRaises(ScrapeError):
                search_catalog("bangumi", "unsafe\x00title", [], {})
            request.assert_not_called()

    def test_search_cancelled_after_response(self):
        cancel = Event()
        cancel.set()
        with patch("comic_manage.scrape_catalogs.request_source", return_value=payload({"data": [BOOK], "total": 1})):
            with self.assertRaises(Cancelled):
                search_catalog("bangumi", "星空手帳", [], {}, cancel)


class DoujinshiTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.archive = Path(folder.name) / "metadata ? backup.sqlite".replace("?", "%")
        self.credentials = {"catalogPath": str(self.archive)}
        db = sqlite3.connect(self.archive)
        try:
            db.executescript("""
                CREATE TABLE author(id INTEGER PRIMARY KEY, name_jp TEXT, name_en TEXT);
                CREATE TABLE publisher(id INTEGER PRIMARY KEY, name_jp TEXT, name_en TEXT);
                CREATE TABLE genre(id INTEGER PRIMARY KEY, name_jp TEXT, name_en TEXT);
                CREATE TABLE type(id INTEGER PRIMARY KEY, name_jp TEXT, name_en TEXT);
                CREATE TABLE book_author(book_id INTEGER, author_id INTEGER, PRIMARY KEY (book_id, author_id));
                CREATE TABLE book(
                    id INTEGER PRIMARY KEY, name_jp TEXT, name_en TEXT, name_r TEXT, date_released TEXT,
                    data_pages INTEGER, data_age INTEGER, author_id INTEGER, author_name_jp TEXT,
                    author_name_en TEXT, circle_name_jp TEXT, circle_name_en TEXT, publisher_id INTEGER,
                    genre_id INTEGER, type_id INTEGER
                );
                CREATE VIRTUAL TABLE search_fts USING fts5(name_en, name_r, entity_type UNINDEXED, entity_id UNINDEXED);
                INSERT INTO author VALUES (1, '小山', 'Koyama'), (2, '雪村', 'Yukimura');
                INSERT INTO publisher VALUES (1, '星田書房', 'Hoshida Books');
                INSERT INTO genre VALUES (1, '漫画', 'Manga');
                INSERT INTO type VALUES (1, '同人誌', 'Doujinshi');
                INSERT INTO book VALUES
                    (72, '星空手帳', 'Starlit Journal', 'Hoshizora Techou', '2024-02-29', 160, 0,
                     1, '小山', 'Koyama', NULL, NULL, 1, 1, 1),
                    (73, '星空手帳', 'Night Notebook', 'Hoshizora Techou', NULL, 48, 0,
                     2, '雪村', 'Yukimura', '夕暮会', 'Sunset Circle', NULL, 1, 1);
                INSERT INTO book_author VALUES (72, 1), (72, 2);
                INSERT INTO search_fts VALUES ('Starlit Journal', 'Hoshizora Techou', 'book', 72),
                                             ('Night Notebook', 'Hoshizora Techou', 'book', 73),
                                             ('Starlit Journal', 'Hoshizora Techou', 'genre', 999);
            """)
        finally:
            db.close()

    def test_exact_japanese_title_and_translated_titles_search(self):
        check_doujinshi_catalog(str(self.archive))
        checksum = self.archive.read_bytes()
        with patch("comic_manage.scrape_catalogs.request_source") as network:
            matches = search_catalog("doujinshi", "星空手帳", ["小山"], self.credentials)
            self.assertEqual([row["url"] for row in matches], ["https://lexidou.moe/book/B72", "https://lexidou.moe/book/B73"])
            self.assertTrue(all(row["searchComplete"] for row in matches))
            self.assertEqual(matches[0]["authors"], ["小山 (Koyama)", "雪村 (Yukimura)"])
            self.assertEqual(matches[1]["publisher"], "夕暮会")
            match, = search_catalog("doujinshi", "Starlit Journal", ["Koyama"], self.credentials)
            self.assertEqual(match["pageCount"], 160)
            self.assertEqual(search_catalog("doujinshi", '" OR book:*', [], self.credentials), [])
            network.assert_not_called()
        self.assertEqual(self.archive.read_bytes(), checksum)

    def test_detail_comes_from_selected_archive(self):
        url = urlsplit("https://lexidou.moe/book/B72/?share=1")
        request = Mock()
        result = fetch_catalog("doujinshi", url, self.credentials, request)
        self.assertEqual(result["sourceUrl"], "https://lexidou.moe/book/B72")
        self.assertEqual(result["fields"], {"title": "星空手帳", "authors": ["小山", "雪村"], "publisher": "星田書房",
                                            "year": "2024", "month": "2", "day": "29", "genre": "漫画",
                                            "release_type": "同人发行"})
        self.assertTrue(result["warnings"])
        request.assert_not_called()
        invalid = urlsplit("https://lexidou.moe/book/B111")
        with self.assertRaises(ScrapeError) as error:
            fetch_catalog("doujinshi", invalid, self.credentials, request)
        self.assertEqual(error.exception.code, "SCRAPE_NOT_FOUND")

    def test_requires_real_schema_and_honors_cancellation(self):
        invalid = self.archive.parent / "invalid.sqlite"
        invalid.write_bytes(b"not SQLite")
        for value in (invalid, self.archive.parent / "missing.sqlite", "relative.sqlite", ""):
            with self.subTest(value=value), self.assertRaises(ScrapeError) as error:
                check_doujinshi_catalog(str(value))
            self.assertEqual(error.exception.code, "SCRAPE_ARCHIVE")
        cancel = Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            search_catalog("doujinshi", "星空手帳", [], self.credentials, cancel)
        for link in ("https://lexidou.moe.example/ book/B72", "https://lexidou.moe/book/72", "https://lexidou.moe/search"):
            with self.subTest(link=link), self.assertRaises(ScrapeError):
                catalog_identity("doujinshi", urlsplit(link))


if __name__ == "__main__":
    unittest.main()
