"""웹 검색 결과를 코드로 거르는 규칙과, 일부가 실패해도 계속되는지를 확인한다."""
from datetime import date

import pytest

import agent
import checks
import llm
import news
import search
import server

ROW = {"title": "Chip news", "title_ko": "칩 소식", "publisher": "AP", "published": "2026-12-28", "url": "https://ap.com/a/1?utm_source=x",
       "company": "가", "kind": "언론", "facts": ["매출이 5% 늘었다고 발표했다."]}


@pytest.mark.parametrize("change, why", [
    ({}, None), ({"url": "https://ap.com/made-up"}, "실제로 있는지 확인하지 못한 주소"), ({"url": "javascript:alert(1)"}, "웹 주소가 아님"),
    ({"url": "http://127.0.0.1/a/b"}, "실제로 있는지 확인하지 못한 주소"),
    ({"url": "https://b.kr/news/articleList.html?x=1"}, "기사가 아닌 목록 페이지"), ({"published": ""}, "날짜를 알 수 없음"),
    ({"published": "2026-12-01"}, "기간 밖"), ({"published": "2027-01-05"}, "기간 밖"), ({"facts": []}, "내용 없음")])
def test_bad_search_results_are_dropped(change, why, monkeypatch):
    monkeypatch.setattr(search.requests, "get", lambda *a, **k: Page("Something else entirely"))
    known = {search.address(u) for u in ("http://www.ap.com/a/1/", "https://b.kr/news/articleList.html?x=1")}
    assert search.problem({**ROW, **change}, known, date(2026, 12, 22), date(2026, 12, 29)) == why


class Page:
    ok = True

    def __init__(self, title):
        self.data = f"<html><title>{title}</title>".encode()

    def iter_content(self, n):
        return iter([self.data])

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def test_same_article_under_another_address_is_kept(monkeypatch):
    monkeypatch.setattr(search.requests, "get", lambda *a, **k: Page("Chip news | AP"))
    assert search.problem({**ROW, "url": "https://ap.com/other/name"}, set(), date(2026, 12, 22), date(2026, 12, 29)) is None


def test_one_failed_lane_does_not_stop_the_rest(monkeypatch):
    def fake(prompt, system, schema):
        if "보고서와 통계" in prompt:
            raise llm.LLMError("느림")
        return [ROW], [ROW["url"]]
    monkeypatch.setattr(llm, "search", fake)
    seen = []
    docs, failed = search.collect("반도체", 3650, found=lambda *a: seen.append(a))
    assert len(docs) == 1 and docs[0]["id"] == "W01" and docs[0]["summary"]  # 두 갈래가 같은 기사를 찾으면 하나만
    assert len(failed) == 1 and len(seen) == 3


def test_summary_is_never_shown_as_checked_original(monkeypatch):
    doc = {**{k: ROW[k] for k in ("url", "published", "company", "kind", "facts")}, "id": "W01", "title": "칩 소식", "media": "AP",
           "body": ROW["facts"][0], "lang": "ko", "summary": True, "is_mock": False, "lane": "world"}
    monkeypatch.setattr(agent, "cluster", lambda a, c, w: [[x["id"] for x in a]])
    monkeypatch.setattr(agent, "compare", lambda e, p: {})
    monkeypatch.setattr(agent, "write_facts", lambda e: pytest.fail("요약만 있으면 원문 대조를 하지 않는다"))
    monkeypatch.setattr(agent, "trends", lambda *a: {"summary": "", "trends": [], "also": []})
    one = agent.run([doc], None, [])["events"][0]
    assert one["evidence"] == "단일 출처" and one["facts"][0]["summary"]
    two = agent.run([doc, {**doc, "id": "W02", "url": "https://b.com/2", "media": "BBC"}], None, [])["events"][0]
    assert two["evidence"] == "2개 매체 보도"


def test_without_openai_key_only_press_releases_are_used(monkeypatch):
    monkeypatch.setattr(llm, "can_search", lambda: False)
    monkeypatch.setattr(news, "collect", lambda *a, **k: ([{"title": "보도자료"}], [], 1))
    docs, *_, meta = server.prepare(server.RunRequest(industries=["semiconductor"]))
    assert len(docs) == 1 and not meta["wide"] and "OpenAI" in meta["failed"][0]


def test_old_article_with_todays_date_on_the_page_is_dropped(monkeypatch):
    """페이지 위쪽의 오늘 날짜를 발행일로 착각한 옛 기사 (12-30 시험에서 실제로 섞여 들어옴)"""
    from datetime import date
    page = '<meta property="article:published_time" content="2026-04-30T06:03:00+09:00"><p>발행일: 2026-12-30</p>'
    assert search.stamped(page) == "2026-04-30"
    assert search.stamped('{"datePublished":"2026-12-28T01:00:00Z"}') == "2026-12-28" and search.stamped("<p>2026-12-30</p>") is None
    real = {"https://a.kr/1": "2026-04-30", "https://a.kr/2": None, "https://a.kr/3": "2026-12-26"}
    monkeypatch.setattr(search, "true_date", real.get)
    docs = [{"url": u, "published": "2026-12-29"} for u in real]
    kept, late = search.fix_dates(docs, date(2026, 12, 23), date(2026, 12, 30))
    assert [(d["url"][-1], d["published"]) for d in kept] == [("2", "2026-12-29"), ("3", "2026-12-26")] and len(late) == 1


def test_story_keeps_only_confirmed_past_steps():
    from datetime import date
    row = lambda d, w, u: {"date": d, "what": w, "publisher": "p", "url": f"https://a.kr/{u}", "original_title": "t"}
    rows = [row("2026-12-28", "발표 연기", "2"), row("2026-01-29", "법 통과", "1"), row("2027-03-01", "가동", "1"), row("2026-05-01", "없는 주소", "9"), row("2026-12-29", "예정을 일어난 일로 씀", "3")]
    out = search.tidy_story(rows, ["https://a.kr/1", "https://a.kr/2", "https://a.kr/3"], {"https://a.kr/3": "2026-12-20"}, date(2026, 12, 30))
    assert [r["what"] for r in out] == ["법 통과", "발표 연기"]


def test_every_industry_has_unique_id_and_feed():
    items = [i for g in news.industries() for i in g["items"]]
    assert len({i["id"] for i in items}) == len(items) == len({i["name"] for i in items}) and all(i["feeds"] for i in items)
    from config import ROLE_NEWS, ROLES
    assert set(ROLE_NEWS) == set(ROLES) - {"공통"}


def test_job_news_marks_scope_and_survives_one_failure(monkeypatch):
    def lane(key, topic, *a):
        if key == "job_all":
            raise search.llm.LLMError("x")
        return [{"url": "https://a.kr/1", "lane": key, "title": "t"}], []
    monkeypatch.setattr(search, "lane", lane)
    rows = search.jobs("반도체", "인사·노무(HR)", 7)
    assert [(d["lane"], d["scope"]) for d in rows] == [("job", "업계")]
