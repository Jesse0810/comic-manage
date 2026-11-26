"""Read a user-selected, metadata-only LexiDou SQLite snapshot."""
from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import SplitResult

from .metadata import title_key, unique
from .scrape_http import ScrapeError
from .scrape_storefronts import _date_fields, _genre, _text
from .sources import check_cancel

DOUJINSHI_HOSTS = frozenset({"lexidou.moe"})
_BOOK_PATH = re.compile(r"/book/B([1-9][0-9]{0,11})/?")
_BOOK_ORIGIN = "https://lexidou.moe/book/B"
_MAX_CANDIDATES = 16
_SCAN_LIMIT = 64
_QUERY_SECONDS = 6
_BOOKS = """SELECT b.id, b.name_jp, b.name_en, b.name_r, b.date_released, b.data_pages, b.data_age,
                  b.author_id, b.author_name_jp, b.author_name_en, b.circle_name_jp, b.circle_name_en,
                  p.name_jp AS publisher_jp, p.name_en AS publisher_en,
                  g.name_jp AS genre_jp, g.name_en AS genre_en,
                  t.name_jp AS type_jp, t.name_en AS type_en
           FROM book b
           LEFT JOIN publisher p ON p.id = b.publisher_id
           LEFT JOIN genre g ON g.id = b.genre_id
           LEFT JOIN type t ON t.id = b.type_id"""
_AUTHORS = """SELECT a.id, a.name_jp, a.name_en
             FROM book_author ba JOIN author a ON a.id = ba.author_id
             WHERE ba.book_id = ? ORDER BY a.id LIMIT 30"""


def doujinshi_identity(url: SplitResult) -> tuple[str, str]:
    if (url.scheme != "https" or url.hostname not in DOUJINSHI_HOSTS or url.netloc.lower() != url.hostname
            or not (match := _BOOK_PATH.fullmatch(url.path))):
        raise ScrapeError("Doujinshi 离线归档请使用 LexiDou 作品链接。", "SCRAPE_URL")
    return _BOOK_ORIGIN + match[1], match[1]


@contextmanager
def _catalog(filename: str, cancel=None):
    check_cancel(cancel)
    if not isinstance(filename, str) or not filename or len(filename) > 32767 or "\x00" in filename:
        raise ScrapeError("请先在刮削设置中选择 LexiDou 书目归档。", "SCRAPE_ARCHIVE")
    path = Path(filename)
    if not path.is_absolute() or path.suffix.lower() != ".sqlite":
        raise ScrapeError("请选择 LexiDou 的 .sqlite 书目归档。", "SCRAPE_ARCHIVE")

    deadline = time.monotonic() + _QUERY_SECONDS

    def interrupt():
        return bool(cancel and cancel.is_set()) or time.monotonic() > deadline

    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
            db.row_factory = sqlite3.Row
            db.set_progress_handler(interrupt, 2000)
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            schema = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='search_fts'").fetchone()
            if not schema or not re.search(r"\bUSING\s+fts5\s*\(", schema[0] or "", re.I):
                raise ScrapeError("SQLite 文件缺少 LexiDou 搜索索引。", "SCRAPE_ARCHIVE")
            db.execute("SELECT entity_id, entity_type FROM search_fts WHERE search_fts MATCH ? LIMIT 0", ('"catalog"',))
            db.execute(_BOOKS + " LIMIT 0")
            db.execute(_AUTHORS, (0,))
            yield db
            check_cancel(cancel)
    except (OSError, UnicodeError, ValueError, sqlite3.Error) as error:
        check_cancel(cancel)
        if isinstance(error, ScrapeError):
            raise
        if time.monotonic() > deadline:
            raise ScrapeError("归档搜索超时，请改用较完整的原名或检查归档磁盘。", "SCRAPE_ARCHIVE") from None
        raise ScrapeError("归档无法读取，请检查是否选择了完整的 LexiDou .sqlite 文件。", "SCRAPE_ARCHIVE") from None


def check_doujinshi_catalog(filename: str, cancel=None) -> None:
    with _catalog(filename, cancel):
        pass


def _credits(db: sqlite3.Connection, book: sqlite3.Row) -> tuple[list[str], list[str]]:
    sources = {row["id"]: (row["name_jp"], row["name_en"]) for row in db.execute(_AUTHORS, (book["id"],))}
    if book["author_id"] is not None:
        sources.setdefault(book["author_id"], (book["author_name_jp"], book["author_name_en"]))
    draft, search = [], []
    for name_jp, name_en in sources.values():
        japanese, english = _text(name_jp, 240), _text(name_en, 240)
        if name := japanese or english:
            draft.append(name)
            if japanese and english and title_key(japanese) != title_key(english):
                search.append(f"{japanese} ({english})" if len(japanese) + len(english) <= 237 else name)
            else:
                search.append(name)
    return unique(draft), unique(search)


def _describe(db: sqlite3.Connection, book: sqlite3.Row) -> tuple[dict, dict] | None:
    names = unique([_text(book[key], 500) for key in ("name_jp", "name_en", "name_r")])
    if not names:
        return None
    title, *titles = names
    authors, search_authors = _credits(db, book)
    dates = _date_fields(book["date_released"])
    fields = {"title": title, **dates}
    candidate = {"url": _BOOK_ORIGIN + str(book["id"]), "title": title, "titles": titles, "authors": search_authors}
    if authors:
        fields["authors"] = authors
    publisher = _text(book["publisher_jp"], 500) or _text(book["publisher_en"], 500)
    circle = _text(book["circle_name_jp"], 500) or _text(book["circle_name_en"], 500)
    if publisher or circle:
        fields["publisher"] = candidate["publisher"] = publisher or circle
    if content_type := _genre([_text(book["genre_jp"], 80), _text(book["genre_en"], 80)]):
        fields["genre"] = content_type
    if _text(book["type_jp"], 80) == "同人誌" or _text(book["type_en"], 80).lower() == "doujinshi":
        fields["release_type"] = "同人发行"
    if book["data_age"] == 1:
        fields["age_rating"] = "R18+"
    if "year" in dates:
        candidate["year"] = dates["year"]
    pages = book["data_pages"]
    if type(pages) is int and 0 < pages <= 100_000:
        candidate["pageCount"] = pages
    return candidate, fields


def fetch_doujinshi(url: SplitResult, filename: str, cancel=None) -> dict:
    canonical, identity = doujinshi_identity(url)
    with _catalog(filename, cancel) as db:
        book = db.execute(_BOOKS + " WHERE b.id = ?", (int(identity),)).fetchone()
        if book is None:
            raise ScrapeError("归档里没有这个作品编号。", "SCRAPE_NOT_FOUND")
        if not (described := _describe(db, book)):
            raise ScrapeError("归档作品缺少可核对的标题。", "SCRAPE_RESPONSE")
        _, fields = described
    return {"provider": "doujinshi", "sourceUrl": canonical, "fields": fields,
            "warnings": ["资料来自所选 LexiDou 离线归档，请核对出版版本与当前漫画是否一致。"]}


def search_doujinshi(title: str, authors: list[str], filename: str, cancel=None) -> list[dict]:
    query = '"' + title.replace('"', '""') + '"'
    with _catalog(filename, cancel) as db:
        # The snapshot's FTS5 index contains English titles and romanizations.
        # Keep a bounded exact search of the original Japanese title as well.
        ids = []
        if re.search(r"[\u2e80-\u9fff\U00020000-\U000323af]", title):
            ids.extend(row[0] for row in db.execute(
                "SELECT id FROM book WHERE name_jp = ? COLLATE NOCASE LIMIT ?", (title, _SCAN_LIMIT + 1)))
        hits = db.execute("""SELECT entity_id FROM search_fts
                             WHERE search_fts MATCH ? AND entity_type = 'book' LIMIT ?""", (query, _SCAN_LIMIT + 1))
        ids.extend(row[0] for row in hits)
        identities = [int(value) for value in ids if re.fullmatch(r"[1-9][0-9]{0,11}", str(value))]
        complete = len(identities) == len(ids)
        identities = list(dict.fromkeys(identities))
        complete = complete and len(identities) <= _SCAN_LIMIT

        candidates = []
        for identity in identities[:_SCAN_LIMIT]:
            check_cancel(cancel)
            book = db.execute(_BOOKS + " WHERE b.id = ?", (identity,)).fetchone()
            if book is not None and (described := _describe(db, book)):
                candidates.append(described[0])
            else:
                complete = False
        if not candidates and not complete:
            raise ScrapeError("归档只返回了部分书籍结果，未找到可核对的候选。", "SCRAPE_RESPONSE")

    title_normalized = title_key(title)
    author_keys = {title_key(value) for value in authors if isinstance(value, str)}

    def rank(candidate):
        exact = any(title_key(value) == title_normalized for value in [candidate["title"], *candidate["titles"]])
        credits = {title_key(part) for value in candidate["authors"] for part in re.split(r"\s+\(|\)$", value) if part}
        return exact, len(author_keys & credits)

    candidates.sort(key=rank, reverse=True)
    complete = complete and len(candidates) <= _MAX_CANDIDATES
    return [{**candidate, "searchComplete": complete} for candidate in candidates[:_MAX_CANDIDATES]]
