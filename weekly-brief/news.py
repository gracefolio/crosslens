"""실제 뉴스를 가져온다. 출처: 뉴스와이어(산업별 보도자료 RSS). 상업적 사용은 뉴스와이어의 동의가 필요하다."""
import html
import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from email.utils import parsedate_to_datetime

import requests

from config import DATA

RSS = "https://api.newswire.co.kr/rss/industry/{}"
LIMIT = 12       # 한 번에 AI가 읽을 이번 기간 기사 수
PAST_LIMIT = 20  # 비교에 쓸 지난 기사 수


class NewsError(Exception):
    pass


def industries():
    return json.loads((DATA / "industries.json").read_text(encoding="utf-8"))


def names():
    return {i["id"]: i["name"] for g in industries() for i in g["items"]}


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def parse_feed(xml):
    """RSS 문서를 기사 목록으로 바꾼다."""
    rows = []
    for item in ET.fromstring(xml).iter("item"):
        link = item.findtext("link") or ""
        no = re.search(r"no=(\d+)", link)
        if not no or not link.startswith("https://www.newswire.co.kr/"):
            continue
        title = clean(item.findtext("title"))
        rows.append({"id": f"N{no[1]}", "title": title, "media": "뉴스와이어", "url": link.split("&")[0],
                     "published": str(parsedate_to_datetime(item.findtext("pubDate")).date()),
                     "body": clean(item.findtext("description")),
                     "lang": "ko" if re.search("[가-힣]", title) else "en", "is_mock": False})
    return rows


def parse_article(page):
    """기사 페이지에서 본문만 뽑는다. 사진 설명과 메뉴는 뺀다."""
    found = re.search(r'<section class="article_column">(.*?)</section>', page, re.S)
    if not found:
        return ""
    text = re.sub(r'<div class="(desc|column_desc)">.*?</div>|<(script|style).*?</\2>', " ", found[1], flags=re.S)
    return re.split(r" (?:웹사이트: |연락처 )", clean(text))[0][:6000]


def fetch_body(article):
    """원문 페이지의 본문을 가져온다. 실패하면 빈 글."""
    try:
        r = requests.get(article["url"], timeout=12)
        return parse_article(r.text) if r.ok else ""
    except requests.RequestException:
        return ""


def collect(ids, days, focus=(), exclude=(), today=None, limit=LIMIT):
    """산업별 기사를 모아 (이번 기간 기사, 지난 기사, 찾은 전체 수)로 나눈다."""
    items = {i["id"]: i for g in industries() for i in g["items"]}
    ids = [i for i in ids if i in items][:3]
    if not ids:
        raise NewsError("산업을 하나 이상 골라 주세요.")

    def feed(job):
        """산업 하나는 뉴스와이어 분류 여러 개로 이루어진다. words가 있으면 그 낱말이 나오는 자료만 쓴다."""
        number, need = job
        r = requests.get(RSS.format(number), timeout=12)
        r.raise_for_status()
        return [a for a in parse_feed(r.content) if not need or has(a, need)]

    def has(a, words):
        return any(w.lower() in (a["title"] + a["body"]).lower() for w in words)
    try:
        with ThreadPoolExecutor(6) as pool:
            rows = {a["id"]: a for part in pool.map(feed, [(f, items[i].get("words")) for i in ids for f in items[i]["feeds"]]) for a in part}
    except (requests.RequestException, ET.ParseError):
        raise NewsError("뉴스와이어에 연결하지 못했습니다. 잠시 뒤 다시 시도하거나 체험 데이터로 둘러보세요.") from None
    kept = sorted((a for a in rows.values() if not has(a, exclude)),
                  key=lambda a: a["published"], reverse=True)
    if focus:
        kept.sort(key=lambda a: not has(a, focus))  # 관심 키워드가 있는 기사를 앞으로
    since = str((today or date.today()) - timedelta(days=days))
    now = [a for a in kept if a["published"] > since]
    past = [a for a in kept if a["published"] <= since][:PAST_LIMIT]
    chosen = now[:limit]
    with ThreadPoolExecutor(3) as pool:
        for a, body in zip(chosen, pool.map(fetch_body, chosen)):
            a["snippet"], a["body"] = a["body"], body or a["body"]
    return chosen, past, len(now)
