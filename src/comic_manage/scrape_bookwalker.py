"""Read Japanese BOOK☆WALKER's public manga listings and book metadata."""
from __future__ import annotations

import re
from urllib.parse import SplitResult, urlencode, urljoin, urlsplit

from .metadata import title_key
from .scrape_http import MAX_RESPONSE_BYTES, ScrapeError, request_source
from .scrape_storefronts import _BLOCKED, _Page, _date_fields, _genre, _request, _text, _unique
from .sources import check_cancel


BOOKWALKER_HOSTS = frozenset({"bookwalker.jp", "www.bookwalker.jp"})
_ORIGIN = "https://bookwalker.jp"
_BOOK_PATH = re.compile(r"^/de([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/?$", re.I)
_AUTHOR_ROLES = frozenset({"著", "著者", "原作", "文", "作", "脚本", "ストーリー", "著・イラスト", "作・画"})
_ARTIST_ROLES = frozenset({"作画", "漫画", "マンガ", "まんが", "絵", "画", "イラスト", "著・イラスト", "作・画"})
_RESULT_COUNT = re.compile(r"([0-9,]+)\s*[～〜]\s*([0-9,]+)件目\s*/\s*全([0-9,]+)件")
_MAX_CANDIDATES = 40


def bookwalker_identity(parsed: SplitResult) -> tuple[str, str]:
    """Resolve one ebook UUID and discard tracking and preview parameters."""
    if parsed.scheme == "https" and parsed.netloc.lower() in BOOKWALKER_HOSTS:
        if match := _BOOK_PATH.fullmatch(parsed.path):
            identity = match[1].lower()
            return f"{_ORIGIN}/de{identity}/", identity
    raise ScrapeError("请使用日本 BOOK☆WALKER 商店内的单册作品链接。", "SCRAPE_SOURCE")


def _has_class(node, class_name):
    return class_name in node.attrs.get("class", "").split()


def _tagged(parent, tag, class_name):
    return next((node for node in parent.nodes(tag) if _has_class(node, class_name)), None)


def _page(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
        raise ScrapeError("BOOK☆WALKER 返回的页面超过可读取范围。", "SCRAPE_RESPONSE")
    try:
        parser = _Page()
        parser.feed(raw.decode("utf-8-sig"))
        parser.close()
    except (ValueError, RecursionError):
        raise ScrapeError("BOOK☆WALKER 未返回可识别的公开页面。", "SCRAPE_RESPONSE") from None
    headings = [_text(node.text(), 800) for node in parser.root.nodes() if node.tag in {"title", "h1"}]
    if any(_BLOCKED.search(heading) for heading in headings):
        raise ScrapeError("BOOK☆WALKER 当前限制访问或要求年龄确认。", "SCRAPE_BLOCKED")
    return parser.root


def _definitions(node):
    """Read explicit DT/DD pairs, including lists with grouped pairs."""
    label = ""
    for child in node.nodes():
        if child.tag == "dt":
            label = _text(child.text(), 80).rstrip(":：").strip()
        elif child.tag == "dd" and label:
            yield label, child


def _credits(node):
    authors = []
    artists = []
    if node is not None:
        for label, child in _definitions(node):
            # Multiple authors can have separate links within a single credit.
            names = [item.text() for item in child.nodes("a")] or [child.text()]
            if label in _AUTHOR_ROLES:
                authors.extend(names)
            if label in _ARTIST_ROLES:
                artists.extend(names)
    return _unique(authors), _unique(artists)


def _card(card):
    heading = _tagged(card, "h2", "o-card-ttl")
    if heading is None:
        return None
    anchor = next(heading.nodes("a"), None)
    if anchor is None:
        return None
    href = anchor.attrs.get("href", "")
    try:
        url, identity = bookwalker_identity(urlsplit(urljoin(_ORIGIN, href)))
    except (ScrapeError, ValueError):
        return None
    if anchor.attrs.get("data-uuid", "").casefold() != identity:
        return None
    title_node = _tagged(anchor, "span", "o-card-ttl__text")
    title = _text(title_node.text(), 500) if title_node else ""
    if not title:
        return None
    authors, artists = _credits(_tagged(card, "dl", "o-card-book-author-info"))
    result = {"url": url, "title": title, "authors": _unique([*authors, *artists])}
    publisher = _tagged(card, "div", "a-card-publisher")
    if publisher is not None:
        link = next(publisher.nodes("a"), None)
        if link is not None and (name := _text(link.text(), 240)):
            result["publisher"] = name
    return identity, result


def _search_results(raw):
    root = _page(raw)
    # The secondary recommendations have a different layout and result count.
    heading = _tagged(root, "h1", "o-contents-section__title")
    count = _tagged(root, "p", "o-contents-section__search_count")
    span = _RESULT_COUNT.fullmatch(_text(count.text(), 100)) if count is not None else None
    if heading is None or span is None:
        raise ScrapeError("BOOK☆WALKER 未返回可核对的搜索列表。", "SCRAPE_RESPONSE")
    first, last, total = (int(part.replace(",", "")) for part in span.groups())
    listing = _tagged(root, "ul", "p-card-list")
    if total == 0 and listing is None and _tagged(root, "p", "o-notfound__headline") is not None:
        return [], True
    if listing is None or not 1 <= first <= last <= total:
        raise ScrapeError("BOOK☆WALKER 搜索列表格式无法识别。", "SCRAPE_RESPONSE")
    cards = [node for node in listing.nodes("li") if _has_class(node, "m-list-card")]
    results = dict(result for card in cards if (result := _card(card)))
    if not results:
        raise ScrapeError("BOOK☆WALKER 未返回可核对的作品资料。", "SCRAPE_RESPONSE")
    complete = first == 1 and last == total == len(cards) == len(results)
    return list(results.values()), complete


def _key(value):
    return "".join(char for char in title_key(value) if char.isalnum())


def search_bookwalker(title: str, authors: list[str], cancel=None) -> list[dict]:
    if (not isinstance(title, str) or not 1 <= len(title.strip()) <= 150
            or re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", title)):
        raise ScrapeError("请输入不超过 150 字的有效作品原名。", "SCRAPE_INPUT")
    # qcat limits the search to manga, np lists individual volumes, and detail
    # exposes the book's full credits. These are the public site's UI filters.
    query = urlencode({"qcat": 2, "np": 1, "detail": 1, "word": title.strip()})
    try:
        raw = request_source(f"{_ORIGIN}/search/?{query}", accept="text/html", cancel=cancel)
    except ScrapeError as error:
        if error.code == "SCRAPE_NOT_FOUND":
            # The site answers 404 when its search has no matching books.
            return []
        raise
    candidates, complete = _search_results(raw)
    check_cancel(cancel)
    title_match = _key(title)
    credit = {_key(name) for name in authors[:30] if isinstance(name, str)} - {""}

    def rank(candidate):
        candidate_title = _key(candidate["title"])
        common = credit & {_key(name) for name in candidate["authors"]}
        return candidate_title == title_match, bool(common), candidate_title.startswith(title_match)

    candidates.sort(key=rank, reverse=True)
    complete = complete and len(candidates) <= _MAX_CANDIDATES
    return [{**row, "searchComplete": complete} for row in candidates[:_MAX_CANDIDATES]]


def fetch_bookwalker(url: SplitResult, request) -> dict:
    source_url, identity = bookwalker_identity(url)
    root = _page(_request(request, source_url, accept="text/html"))
    canonical = next((node.attrs.get("href", "") for node in root.nodes("link")
                      if "canonical" in node.attrs.get("rel", "").split()), "")
    try:
        _, returned_id = bookwalker_identity(urlsplit(urljoin(_ORIGIN, canonical)))
    except (ScrapeError, ValueError):
        raise ScrapeError("BOOK☆WALKER 未返回可确认的作品链接。", "SCRAPE_RESPONSE") from None
    if returned_id != identity:
        raise ScrapeError("BOOK☆WALKER 返回了不同的作品编号。", "SCRAPE_RESPONSE")

    heading = _tagged(root, "h1", "t-c-product-main-data__title")
    title = _text(heading.text(), 500) if heading is not None else ""
    info = _tagged(root, "dl", "t-c-detail-about-information__data")
    if not title or info is None:
        raise ScrapeError("BOOK☆WALKER 未返回可识别的书目信息。", "SCRAPE_RESPONSE")
    details = {label: _text(value.text()) for label, value in _definitions(info)}
    if not (genre := _genre([details.get("カテゴリ", "")])):
        raise ScrapeError("BOOK☆WALKER 页面没有可识别的漫画或其他书籍分类。", "SCRAPE_RESPONSE")
    authors, artists = _credits(_tagged(root, "dl", "t-c-product-main-data__authors"))
    fields = {"title": title, "genre": genre, "authors": authors, "pencillers": artists}
    if publisher := details.get("出版社"):
        fields["publisher"] = publisher

    synopsis = next((node for node in root.nodes("div")
                     if node.attrs.get("id") == "detail-synopsis-about"), None)
    if synopsis is not None:
        summary = _tagged(synopsis, "p", "t-c-synopsis-accordion__text")
        if summary is not None and (content := _text(summary.text(), 8000)):
            fields["summary"] = content
    # Both dates can be present. Use the listed ebook release date first.
    for label in ("配信開始日", "底本発行日"):
        stamp = details.get(label, "")
        if match := re.fullmatch(r"([0-9]{4})/([0-9]{1,2})/([0-9]{1,2})", stamp):
            stamp = "{}年{}月{}日".format(*match.groups())
        parsed = _date_fields(stamp)
        if parsed:
            fields.update(parsed)
            break
    return {"provider": "bookwalker", "sourceUrl": source_url, "fields": fields, "warnings": []}
