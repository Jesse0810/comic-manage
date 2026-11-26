"""Read book metadata from the public Bangumi API and the LexiDou archive."""
from __future__ import annotations

import re
from urllib.parse import SplitResult

from .metadata import split_values, title_key, unique
from .scrape_doujinshi import DOUJINSHI_HOSTS, check_doujinshi_catalog, doujinshi_identity, fetch_doujinshi, search_doujinshi
from .scrape_http import ScrapeError, read_json, request_source
from .scrape_storefronts import _date_fields, _genre, _text
from .sources import check_cancel

BANGUMI_HOSTS = frozenset({"bgm.tv", "bangumi.tv", "chii.in"})
_BANGUMI_BOOK = re.compile(r"/subject/([1-9][0-9]{0,11})/?")
_BANGUMI_API = "https://api.bgm.tv/v0"
_MAX_CANDIDATES = 16


def catalog_identity(provider: str, url: SplitResult) -> tuple[str, str]:
    if provider == "doujinshi":
        return doujinshi_identity(url)
    if (provider != "bangumi" or url.scheme != "https" or url.hostname not in BANGUMI_HOSTS
            or url.netloc.lower() != url.hostname or not (match := _BANGUMI_BOOK.fullmatch(url.path))):
        raise ScrapeError("Bangumi 请填写具体的书籍条目链接。", "SCRAPE_URL")
    identity = match[1]
    return f"https://bgm.tv/subject/{identity}", identity


def _info(record: dict) -> dict[str, list[str]]:
    entries = record.get("infobox")
    if not isinstance(entries, list):
        return {}
    values = {}
    for item in entries[:100]:
        if not isinstance(item, dict) or not (key := _text(item.get("key"), 80)):
            continue
        raw = item.get("value")
        names = [entry.get("v") for entry in raw[:30] if isinstance(entry, dict)] if isinstance(raw, list) else [raw]
        values.setdefault(key, []).extend(name for entry in names if (name := _text(entry, 500)))
    return values


def _credits(info: dict[str, list[str]], keys: tuple[str, ...]) -> list[str]:
    return unique([name for key in keys for value in info.get(key, [])
                   for name in split_values(value.replace("、", ","))])[:30]


def _book(record) -> tuple[dict, dict]:
    if not isinstance(record, dict) or type(record.get("type")) is not int or record["type"] != 1:
        raise ScrapeError("Bangumi 返回的条目不是书籍。", "SCRAPE_RESPONSE")
    identity = record.get("id")
    title = _text(record.get("name"), 500)
    if type(identity) is not int or not 0 < identity < 10**12 or not title:
        raise ScrapeError("Bangumi 条目缺少可核对的书籍编号或标题。", "SCRAPE_RESPONSE")

    info = _info(record)
    dates = _date_fields(record.get("date"))
    fields = {"title": title, **dates}
    authors = _credits(info, ("作者", "著者", "漫画", "漫畫"))
    if authors:
        fields["authors"] = authors
    if artists := _credits(info, ("作画", "作畫", "繪畫", "绘画", "插画", "插畫", "イラスト")):
        fields["pencillers"] = artists
    if publishers := unique(info.get("出版社", []) + info.get("出版者", [])):
        fields["publisher"] = "、".join(publishers)[:500]
    if summary := _text(record.get("summary"), 8000):
        fields["summary"] = summary
    if genre := _genre([_text(record.get("platform"), 80)]):
        fields["genre"] = genre
    if record.get("nsfw") is True:
        fields["age_rating"] = "R18+"
    tags = record.get("tags")
    if isinstance(tags, list) and (names := unique([name for entry in tags[:24] if isinstance(entry, dict)
                                                    and (name := _text(entry.get("name"), 120))])):
        fields["tags"] = names

    aliases = unique([_text(record.get("name_cn"), 500), *info.get("别名", []), *info.get("別名", [])])
    result = {"url": f"https://bgm.tv/subject/{identity}", "title": title,
              "titles": [alias for alias in aliases if title_key(alias) != title_key(title)][:8],
              "authors": authors}
    if "publisher" in fields:
        result["publisher"] = fields["publisher"]
    if "year" in dates:
        result["year"] = dates["year"]
    if record.get("series") is not True:
        for value in info.get("页数", []) + info.get("頁數", []) + info.get("ページ数", []):
            if match := re.fullmatch(r"([1-9][0-9]{0,4})\s*(?:页|頁|ページ)?", value):
                result["pageCount"] = int(match[1])
                break
    return result, fields


def fetch_catalog(provider: str, url: SplitResult, credentials: dict, request, cancel=None) -> dict:
    if provider == "doujinshi":
        return fetch_doujinshi(url, credentials.get("catalogPath"), cancel)
    canonical, identity = catalog_identity(provider, url)
    data = read_json(request(f"{_BANGUMI_API}/subjects/{identity}", accept="application/json"))
    candidate, fields = _book(data)
    if candidate["url"] != canonical:
        raise ScrapeError("Bangumi 返回的书籍编号与所选条目不一致。", "SCRAPE_RESPONSE")
    warnings = []
    if data.get("series") is True:
        warnings.append("Bangumi 条目对应整个系列，请核对当前分卷的标题、出版日期和其他资料。")
    return {"provider": provider, "sourceUrl": canonical, "fields": fields, "warnings": warnings}


def search_catalog(provider: str, title: str, authors: list[str], credentials: dict, cancel=None) -> list[dict]:
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 300 or re.search(
        r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", title
    ):
        raise ScrapeError("请输入有效的作品原名。", "SCRAPE_INPUT")
    if provider == "doujinshi":
        return search_doujinshi(title.strip(), authors, credentials.get("catalogPath"), cancel)
    if provider != "bangumi":
        raise ScrapeError("不支持此书目来源。", "SCRAPE_PROVIDER")
    data = read_json(request_source(f"{_BANGUMI_API}/search/subjects?limit={_MAX_CANDIDATES}&offset=0",
                                   body={"keyword": title.strip(), "filter": {"type": [1]}}, cancel=cancel))
    entries, total = data.get("data"), data.get("total")
    if not isinstance(entries, list) or type(total) is not int or total < len(entries):
        raise ScrapeError("Bangumi 未返回可核对的书籍列表。", "SCRAPE_RESPONSE")
    found = {}
    complete = data.get("offset", 0) == 0 and total == len(entries) <= _MAX_CANDIDATES
    for item in entries[:_MAX_CANDIDATES]:
        check_cancel(cancel)
        try:
            candidate, _ = _book(item)
        except ScrapeError:
            complete = False
            continue
        candidate["searchComplete"] = item.get("series") is not True
        if candidate["url"] in found:
            complete = False
            continue
        found[candidate["url"]] = candidate
    if not found and not complete:
        raise ScrapeError("Bangumi 只返回了部分书籍结果，未找到可核对的候选。", "SCRAPE_RESPONSE")
    return [{**candidate, "searchComplete": complete and candidate["searchComplete"]} for candidate in found.values()]
