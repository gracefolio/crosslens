"""AI와 인터넷 없이 서버, 보고서, 로고 기능의 규칙을 확인한다."""
import base64
import copy
import io
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pptx import Presentation

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent  # noqa: E402
import brand  # noqa: E402
import news  # noqa: E402
import report  # noqa: E402
import server  # noqa: E402

A = {a["id"]: a for a in agent.load("articles")}


def event(id, aid, change="신규", issues=(), before=""):
    return {"id": id, "company": A[aid]["title"][:4], "docs": [{**A[aid], "url": f"https://example.com/{aid}"}], "log": [],
            "title": A[aid]["title"], "prev_id": None, "prev_url": None, "change": change, "before": before, "after": "이번 상태" if before else "",
            "issues": list(issues), "facts": [{"text": f"사실 {id}", "source_id": aid, "quotes": ["근거"]}],
            "status": "확인 필요" if issues else "확인됨", "included": not issues, "published": "2026-12-22"}


TREND = lambda id, head, *ids: {"id": id, "headline": head, "now": "지금 일어난 일", "why": "", "next": "", "event_ids": list(ids)}
VIEW = lambda change, action="": {"impact": True, "change": change, "action": action, "job_ids": [], "link": "직접"}
RESULT = {"created": "2026-12-29T10:00:00", "article_count": 3,
          "brief": {"summary": "한 줄 요약", "trends": [TREND("T1", "묶음 하나", "E1"), TREND("T2", "묶음 둘", "E1", "E2")], "also": []},
          "insights": {"인사(HR)": {"lens": {"T1": VIEW("인사 해석", "인사 행동하기")}, "picks": []}, "마케팅": {"lens": {"T1": VIEW("마케팅 해석")}, "picks": []}}, "events": [
    event("E1", "A01", "후속", before="지난 상태"), event("E2", "A09"),
    event("E3", "A10", issues=[{"type": "날짜 없음", "detail": "기사 발행일이 없음"}])]}


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "OUTPUT", tmp_path)
    monkeypatch.setattr(report, "OUTPUT", tmp_path)
    monkeypatch.setattr(report, "to_image", lambda page: None)  # 그림 변환은 아래에서 따로 확인한다
    monkeypatch.setattr(agent, "run", lambda *a, **k: copy.deepcopy(RESULT))
    client = TestClient(server.app)
    lines = client.post("/api/run", json={"mode": "demo"}).text.strip().split("\n")
    client.run_id = json.loads(lines[-1])["run_id"]
    return client


def export(api, format="text", **more):
    return api.post("/api/export", json={"run_id": api.run_id, "role": "인사(HR)", "format": format, **more})


def slides(data):
    return "\n".join(s.text_frame.text for p in Presentation(io.BytesIO(data)).slides for s in p.shapes if s.has_text_frame)


def make_logo():
    image = Image.new("RGB", (300, 100), "white")
    ImageDraw.Draw(image).rectangle((20, 20, 200, 80), fill="#F2C200")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize("format", ["ppt", "newsletter", "text"])
def test_only_chosen_events_are_exported(api, format):
    r = export(api, format, edits={"E2": {"included": False}, "E1": {"title": "고친 제목 <b>"}})
    raw = base64.b64decode(r.json()["file"])
    words = slides(raw) if format == "ppt" else raw.decode()
    assert ("고친 제목 &lt;b&gt;" if format == "newsletter" else "고친 제목 <b>") in words
    assert "인사 해석" in words and "인사 행동하기" in words and "마케팅 해석" not in words
    assert "묶음 하나" in words and "묶음 둘" not in words  # E2를 뺐으므로 E2에 기댄 트렌드도 빠진다
    assert A["A09"]["title"] not in words and A["A10"]["title"] not in words


def test_unverified_event_needs_confirmation(api):
    assert export(api, edits={"E3": {"included": True}}).status_code == 409
    assert export(api, edits={"E3": {"included": True, "confirmed": True}}).status_code == 200


def test_empty_report_is_refused(api):
    assert export(api, edits={i: {"included": False} for i in ("E1", "E2", "E3")}).status_code == 409


def test_edits_do_not_change_stored_result(api):
    export(api, edits={"E1": {"title": "바꿈"}})
    assert A["A01"]["title"] in export(api).json()["text"]


def test_logo_color_and_custom_ppt(api):
    r = api.post("/api/logo", files={"file": ("logo.png", make_logo())}).json()
    red, green, blue = brand.rgb(r["colors"][0])
    assert red > 220 and green > 170 and blue < 40
    raw = base64.b64decode(export(api, "ppt", design={"kind": "custom", "color": r["colors"][0], "logo": r["logo"],
                                                      "company": "테스트회사"}).json()["file"])
    pages = Presentation(io.BytesIO(raw)).slides
    assert all(any(s.shape_type == 13 for s in p.shapes) for p in pages) and "테스트회사" in slides(raw)


def test_bad_logo_and_color_are_refused(api):
    assert api.post("/api/logo", files={"file": ("a.png", b"not an image")}).status_code == 400
    assert export(api, design={"kind": "custom", "color": "red"}).status_code == 400


def test_white_text_is_readable_on_any_color():
    for c in ("#F2C200", "#FFFFFF", "#00FF88", "#123456"):
        assert 1.05 / (brand.luminance(brand.readable(c)) + .05) >= 4.5


def test_mock_original_opens(api):
    assert "체험용 가상 기사" in api.get("/mock/A01").text and api.get("/mock/none").status_code == 404


def test_news_parsing():
    xml = """<rss><channel><item><title><![CDATA[가 &amp; 나]]></title><link>https://www.newswire.co.kr/newsRead.php?no=12&amp;sourceType=rss</link>
    <description><![CDATA[<b>요약</b>]]></description><pubDate>Tue, 29 Dec 2026 00:12:10 +0900</pubDate></item>
    <item><title>x</title><link>https://evil.example/?no=1</link><pubDate>Tue, 29 Dec 2026 00:12:10 +0900</pubDate></item></channel></rss>"""
    assert news.parse_feed(xml) == [{"id": "N12", "title": "가 & 나", "media": "뉴스와이어", "published": "2026-12-29", "body": "요약",
                                     "url": "https://www.newswire.co.kr/newsRead.php?no=12", "lang": "ko", "is_mock": False}]
    page = '<section class="article_column">서울--본문이다.<br><div class="desc">사진</div> 둘째. 웹사이트: x 연락처 y</section><p>메뉴</p>'
    assert news.parse_article(page) == "서울--본문이다. 둘째."


def test_next_week_keeps_unchanged_events(api, tmp_path):
    export(api)
    export(api, "newsletter")
    [path] = tmp_path.glob("approved_*.json")
    saved = json.loads(path.read_text(encoding="utf-8"))["events"]
    assert {"P1", "P2", "P3"} <= {e["id"] for e in saved} and len(saved) == 5


def test_insight_is_made_once_per_role(api, monkeypatch):
    calls = []
    monkeypatch.setattr(agent, "lens", lambda b, e, role, c, t: calls.append(role) or {"lens": {}, "picks": []})
    for role in ("디자인", "디자인", "마케팅"):
        assert api.post("/api/insight", json={"run_id": api.run_id, "role": role}).status_code == 200
    assert calls == ["디자인"]
    assert api.post("/api/insight", json={"run_id": api.run_id, "role": "  "}).status_code == 400


def test_role_view_with_made_up_number_or_forced_link_is_dropped(monkeypatch):
    row = lambda id, change, action="": {"trend_id": id, "impact": "영향 있음", "change": change, "action": action, "job_ids": ["E2"]}
    monkeypatch.setattr(agent.llm, "ask_json", lambda *a: {"lens": [row("T1", "비용이 30% 줄어듭니다.", "예산표를 고칩니다."), row("T2", "광고 문구를 바꿔야 합니다.")],
                                                           "picks": [{"event_id": "E2", "changed": "산업 이슈는 직무 변화로 고를 수 없습니다.", "todo": ""}]})
    monkeypatch.setattr(agent, "judge", lambda items, role: [box.update(link="억지" if "광고" in text else "직접") for box, text, _ in items])
    monkeypatch.setattr(agent, "polish", lambda items, **k: None)
    got = agent.lens(RESULT["brief"], copy.deepcopy(RESULT["events"]), "마케팅")
    assert got["lens"]["T1"] | {"job_ids": []} == {"impact": True, "change": "", "action": "예산표를 고칩니다.", "job_ids": [], "link": "직접"}  # 사실에 없는 숫자가 든 문장만 뺀다
    assert not got["lens"]["T2"]["impact"] and got["lens"]["T2"]["change"] == "" and got["picks"] == []
    assert agent.lens(RESULT["brief"], RESULT["events"], "공통") == {"lens": {}, "picks": []}  # 직무를 고르지 않으면 AI를 부르지 않는다


def test_newsletter_is_saved_as_image(api, monkeypatch):
    monkeypatch.setattr(report, "to_image", lambda page: b"PNG")
    r = export(api, "newsletter").json()
    assert r["filename"].endswith(".png") and base64.b64decode(r["file"]) == b"PNG" and "<html" in r["text"]


def test_logo_margin_is_trimmed_and_light_logo_is_noticed():
    wide = brand.trim(Image.open(io.BytesIO(make_logo())).convert("RGBA"))
    assert abs(wide.width - 181) <= 2 and abs(wide.height - 61) <= 2
    white = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    ImageDraw.Draw(white).ellipse((20, 20, 160, 80), fill="white")
    assert brand.is_light(brand.trim(white)) and not brand.is_light(wide)


def test_rewriting_never_changes_numbers(monkeypatch):
    rows = [{"text": "가동률 95%가 인력 운영을 압박할 수 있습니다."}, {"text": "수출이 10% 늘어 영향을 줄 수 있습니다."}, {"text": "수출이 늘었습니다."}]
    monkeypatch.setattr(agent.llm, "ask_json", lambda *a: [{"n": 0, "text": "가동률이 95%입니다. 충원이 급합니다."}, {"n": 1, "text": "수출이 20% 늘었습니다."}])
    agent.polish([(r, "text") for r in rows])
    assert rows[0]["text"].startswith("가동률이 95%") and "10%" in rows[1]["text"] and rows[2]["text"] == "수출이 늘었습니다."


def test_page_never_mixes_old_and_new_files(api):
    page = api.get("/")
    assert page.headers["cache-control"] == "no-store" and all(f"/web/{f}?v=" in page.text for f in ("app.js", "style.css", "stream.js"))
    assert api.get("/api/art?main=%23E2002A&wide=1").content[:4] == b"\x89PNG" and api.get("/api/art?main=red").status_code == 400


def test_forgotten_run_is_restored_from_the_screen(api):
    """서버가 결과를 잊어도(다시 켜졌거나 다른 서버가 받았을 때) 화면이 보낸 결과로 이어서 쓴다."""
    state = {"result": copy.deepcopy(RESULT), "meta": server.RUNS[api.run_id]["meta"], "previous": None}
    server.RUNS.clear()
    body = {"run_id": "new-id", "role": "인사(HR)", "format": "text"}
    assert api.post("/api/export", json=body).status_code == 404
    assert "묶음 하나" in api.post("/api/export", json={**body, "state": state}).json()["text"]
