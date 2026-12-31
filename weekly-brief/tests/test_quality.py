"""12-30 외부 검토에서 지적된 문제가 다시 생기지 않는지 확인한다. AI와 인터넷을 쓰지 않는다."""
import base64
import copy
import io
import json

import pytest
from pptx import Presentation

import agent
import brand
import checks
import report
import server
import symbols


def doc(id, day="2026-12-28", **more):
    return {"id": id, "title": f"기사 {id}", "media": "가일보", "url": f"https://a.kr/{id}", "published": day, "body": "본문", "facts": [], "company": "가",
            "lang": "ko", "kind": "언론", "lane": "press", "summary": True, "is_mock": False, **more}


def event(id, *docs, facts=("계약 금액은 3,729억 원입니다.",), **more):
    return {"id": id, "company": "가", "docs": list(docs), "log": [], "title": f"이슈 {id}", "prev_id": None, "prev_url": None, "change": "비교 불가", "before": "",
            "after": "", "issues": [], "status": "확인됨", "included": True, "published": docs[0]["published"],
            "facts": [{"text": t, "source_id": docs[0]["id"], "quotes": [], "summary": True} for t in facts], **more}


META = {"mock": False, "wide": True, "industry": "방위산업", "period": "2026-12-24 ~ 2026-12-30", "compared": 0}


def result(count, old=0):
    events = [event(f"E{n}", doc(f"W{n}")) for n in range(1, count + 1)] + [event(f"B{n}", doc(f"R{n}", "2026-10-02")) for n in range(1, old + 1)]
    brief = {"summary": "한 줄", "trends": [{"id": "T1", "headline": "결론", "now": "지금 일어난 일입니다.", "why": "배경입니다.", "next": "", "event_ids": ["E1"]}], "also": []}
    return agent.arrange({"created": "2026-12-30T10:00:00", "article_count": count, "events": events, "brief": brief,
                          "insights": {"공통": {"lens": {}, "picks": []}}}, "2026-12-24")


def pages(data):
    return ["\n".join(s.text_frame.text for s in p.shapes if s.has_text_frame) for p in Presentation(io.BytesIO(data)).slides]


def make(r, **design):
    return report.to_pptx(report.apply_edits(r, {}, "공통"), "공통", META, brand.design(design))


# 1-1 기간
def test_older_material_is_background_not_this_week():
    r = result(2, old=1)
    assert [e["background"] for e in r["events"]] == [False, False, True]
    week, old = report.split(report.apply_edits(r, {}, "공통"))
    assert len(week) == 1 and len(old) == 1  # E1은 트렌드의 근거라 '그 밖의 이슈'에 다시 나오지 않는다
    found = pages(make(r))
    assert any(p.count("배경 자료") and "2026.10.02" in p for p in found) and "이슈 B1" not in next(p for p in found if "그 밖의 이슈" in p)
    assert not checks.is_background([doc("a", None), doc("b", "2026-10-02")], "2026-12-24")  # 날짜를 모르면 단정하지 않는다


# 1-2 비교 자료
def test_nothing_is_called_new_without_comparison():
    text = report.to_text(report.apply_edits(result(2), {}, "공통"), "공통", META, {})
    assert "비교 자료 없음" in text and "신규" not in text


# 1-3 같은 기사
def test_same_article_is_counted_once():
    a = doc("W1", url="https://m.g.com/article/1", original_title="K방산 수주")
    same = [doc("W2", url="https://www.g.com/article/1"), doc("W3", url="https://g.com/other", original_title="K방산  수주")]
    kept, moved = checks.dedupe([a, *same, doc("W4", media="나일보")])
    assert [d["id"] for d in kept] == ["W1", "W4"] and moved == {"W2": "W1", "W3": "W1"}
    assert checks.address("https://a.kr/news/articleViewAmp.html?idxno=1") == checks.address("https://a.kr/news/articleView.html?idxno=1")
    r = agent.arrange({"events": [event("E1", a, *same, doc("W4", media="나일보"))], "insights": {}}, "2026-12-24")
    assert r["events"][0]["evidence"] == "2개 매체 보도" and len(r["events"][0]["docs"]) == 2


# 1-4 대조 범위
def test_checked_and_summary_sentences_are_told_apart():
    e = event("E1", doc("W1"), facts=("하나", "둘"))
    e["facts"][0]["summary"] = False
    assert report.basis(e) == "원문 대조 1문장, 검색 요약 1문장"
    e["facts"][0]["summary"] = True
    assert "원문 확인 필요" in report.basis(e)


# 1-5 조사 대상
def test_survey_title_names_its_sample():
    facts = ["기업 150곳을 조사한 결과 80%가 납기를 미뤘습니다."]
    title = checks.survey_title("미 방산업체 80%, 납기 지연", facts)
    assert title == "미 방산업체 80%, 납기 지연 (150곳 조사)" == checks.survey_title(title, facts)
    assert checks.survey_title("매출 7.7% 증가", ["매출이 7.7% 늘었습니다."]) == "매출 7.7% 증가"


# 1-6, 1-7 섞인 사건과 겹치는 문장
def refined(e, monkeypatch, **answer):
    row = {"event_id": e["id"], "facts": [], "apart": [], "line": "", "figures": [], "comparable": False, **answer}
    monkeypatch.setattr(agent.llm, "ask_json", lambda *a: [row])
    return agent.refine([e])


def test_other_event_is_split_and_repeats_are_merged(monkeypatch):
    e = event("E1", doc("W1"), facts=("가사는 12월 24일 계약했습니다.", "가사의 계약 금액은 5억 원입니다.", "나사는 협의체를 만들었습니다."))
    first, second = refined(e, monkeypatch, facts=[{"text": "가사는 12월 24일 5억 원 계약을 맺었습니다.", "of": [0, 1]}],
                            apart=[{"title": "나사, 협의체 출범", "line": "", "of": [2]}])
    assert [f["text"] for f in first["facts"]] == ["가사는 12월 24일 5억 원 계약을 맺었습니다."]
    assert second["title"] == "나사, 협의체 출범" and [f["text"] for f in second["facts"]] == ["나사는 협의체를 만들었습니다."]


@pytest.mark.parametrize("given, want", [("무인 3사, 협의체 출범", "무인 3사, 협의체 출범"), ("무인 5사, 협의체 출범", "나사 등, 협의체 구성")])
def test_company_count_in_split_title_is_verified(monkeypatch, given, want):
    e = event("E1", doc("W1"), facts=("가사는 계약했습니다.", "나사·다사·NC 에이아이는 협의체를 만들었습니다."), title="가사 계약")
    assert checks.other_subject(e["facts"][1]["text"], e["title"]) and not checks.other_subject("세계 100대 무기·서비스 기업은 늘었습니다.", "가사")
    assert refined(e, monkeypatch, facts=[{"text": "", "of": [0]}], apart=[{"title": given, "line": "협의체 구성", "of": [1]}])[1]["title"] == want


@pytest.mark.parametrize("text", ["가사는 12월 24일 6억 원 계약을 맺었습니다.", "가사는 계약을 맺었습니다."])
def test_merge_that_changes_or_loses_numbers_is_refused(monkeypatch, text):
    e = event("E1", doc("W1"), facts=("가사는 12월 24일 계약했습니다.", "가사의 계약 금액은 5억 원입니다."))
    old = [f["text"] for f in e["facts"]]
    assert [f["text"] for f in refined(e, monkeypatch, facts=[{"text": text, "of": [0, 1]}])[0]["facts"]] == old


def test_forgotten_fact_and_made_up_figure(monkeypatch):
    e = event("E1", doc("W1"), facts=("금액은 5억 원입니다.", "기간은 3년입니다."))
    got = refined(e, monkeypatch, facts=[{"text": "금액은 5억 원입니다.", "of": [0, 7]}], line="9억 원 계약",
                  figures=[{"value": "5억 원", "label": "금액"}, {"value": "50억 원", "label": "금액"}])[0]
    assert len(got["facts"]) == 2 and "line" not in got and [f["value"] for f in got["figures"]] == ["5억 원"]


# 2 트렌드와 직무 관점
def test_trend_needs_this_week_basis_and_only_known_numbers(monkeypatch):
    fact = "미국 국방 조달액은 늘었고 조달업체 수는 줄었습니다."
    assert checks.echo("미국 국방 조달액은 늘었고 조달업체 수는 줄었습니다.", [fact]) and not checks.echo("장기 계약은 납기 여유를 먼저 따져야 합니다.", [fact])
    trend = lambda ids, now: {"headline": "제목", "now": now, "why": "원인은 5,000억 원입니다.", "next": "", "event_ids": ids}
    monkeypatch.setattr(agent.llm, "ask_json", lambda *a: {"summary": "요약", "also": ["E2", "E9"], "trends": [
        trend(["B1"], "계약 금액은 3,729억 원입니다."), trend(["E1", "B1"], "계약 금액은 3,729억 원입니다. 이익은 99억 원입니다.")]})
    monkeypatch.setattr(agent, "polish", lambda items, **k: None)
    got = agent.trends(result(2, old=1)["events"])
    assert [t["event_ids"] for t in got["trends"]] == [["E1", "B1"]]  # 배경 자료만으로는 트렌드를 만들지 않는다
    assert got["trends"][0]["now"] == "계약 금액은 3,729억 원입니다." and got["trends"][0]["why"] == ""  # 근거에 없는 숫자가 든 문장은 뺀다
    assert got["also"] == ["E2"] and got["summary"] == "요약"


def test_report_starts_with_trends_and_drops_one_whose_basis_is_excluded():
    text = report.to_text(report.apply_edits(result(3), {"_trends": {"T1": {"headline": "고친 결론"}}}, "공통"), "공통", META, {})
    assert text.index("[핵심 요약]") < text.index("고친 결론") < text.index("[그 밖의 이슈]")
    assert "결론" not in report.to_text(report.apply_edits(result(3), {"E1": {"included": False}}, "공통"), "공통", META, {})


def test_company_name_spelling_is_kept(monkeypatch):
    row = {"t": "LIG D&A가 수주해 영향을 줄 수 있습니다."}
    monkeypatch.setattr(agent.llm, "ask_json", lambda *a: [{"n": 0, "text": "LIG디앤에이가 수주했습니다."}])
    agent.polish([(row, "t")])
    assert "LIG D&A" in row["t"]


# 3 보고서
@pytest.mark.parametrize("count, old, most", [(1, 0, 6), (8, 3, 10), (16, 3, 14)])
def test_deck_is_short_and_never_cut_with_dots(count, old, most):
    found = pages(make(result(count, old)))
    assert len(found) <= most and "…" not in "".join(found)
    assert len(pages(make(result(count, old), full=True))) == len(found) + count  # 상세형은 고른 이슈를 한 장씩 더한다


def test_number_style_is_one():
    assert checks.tidy("3729억원, 2조4679억 원, 3792대, 2030년, 7,660억달러") == "3,729억 원, 2조 4,679억 원, 3,792대, 2030년, 7,660억 달러"


def test_chart_only_for_comparable_values():
    r = result(1)
    r["events"][0] |= {"figures": [{"value": v, "label": f"항목 {v}"} for v in ("90%", "약 80%", "32%")], "comparable": True}
    charts = lambda r: [s.chart for p in Presentation(io.BytesIO(make(r, full=True))).slides for s in p.shapes if s.has_chart]
    [chart] = charts(r)
    assert list(chart.plots[0].series[0].values) == [.32, .8, .9]
    r["events"][0]["comparable"] = False
    assert not charts(r)


def test_every_logo_draws_and_service_logo_is_on_every_page():
    assert all(symbols.png("#000000", "#2148D8", 16, k)[:4] == b"\x89PNG" and "<svg" in symbols.svg(k) for k in symbols.SHAPES)
    slides = Presentation(io.BytesIO(make(result(4, 1)))).slides
    assert all(sum(s.shape_type == 13 for s in p.shapes) >= 2 for p in slides)  # 심볼과 로고 글씨 그림
    assert symbols.wordmark("#11151C", "#2148D8")[0][:4] == b"\x89PNG"


# 비교 기준과 승인
@pytest.fixture
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "OUTPUT", tmp_path)
    monkeypatch.setattr(report, "OUTPUT", tmp_path)
    return tmp_path


def test_automatic_comparison_uses_only_an_earlier_report(folder):
    for stamp, label in (("20261216_090000", "방위산업 2026-12-10 ~ 2026-12-16"), ("20261230_090000", "방위산업 2026-12-24 ~ 2026-12-30"),
                         ("20261215_090000", "제약 2026-12-09 ~ 2026-12-15")):
        (folder / f"approved_{stamp}.json").write_text(json.dumps({"label": label, "is_mock": False, "events": []}), encoding="utf-8")
    assert server.last_report("방위산업", "2026-12-24") == "approved_20261216_090000" and server.last_report("조선", "2026-12-24") is None


def test_changed_approval_keeps_the_earlier_version(folder):
    r = report.apply_edits(result(2), {}, "공통")
    path = report.save_baseline(r, None, META)
    report.save_baseline(r, None, META)
    assert json.loads(path.read_text(encoding="utf-8"))["versions"] == []
    changed = copy.deepcopy(r)
    changed["events"][0]["title"] = "고친 제목"
    report.save_baseline(changed, None, META)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved["versions"]) == 1 and saved["events"][0]["title"] == "고친 제목"


def test_bill_moving_from_congress_to_president_is_a_follow_up():
    """12-30 실제 자료에서 놓쳤던 후속 소식"""
    old = "미 의회, 대중 반도체 수출 규제 법안 통과 상원은 중국의 첨단 AI 칩 접근을 제한하는 법안을 통과시켰습니다. 수출 통제와 관련해 상무부의 권한을 강화합니다."
    signed = "대통령은 중국의 첨단 컴퓨팅 칩 접근을 제한하는 법안에 서명하겠다고 밝혔습니다."
    allies = "미국 의회가 통과시킨 새 법은 동맹국에 150일 안에 수출 제한을 맞추도록 요구합니다."
    assert checks.same_policy("미국 의회", "미국 정부", "중국 첨단 칩 수출 제한 법안", old, signed)
    assert checks.same_policy("미국 의회", "미국 의회", "미국 반도체 수출통제 법안", old, allies)
    assert not checks.same_policy("ASML", "미국 정부", "중국 첨단 칩 수출 제한 법안", old, signed)
    assert not checks.same_policy("미국 의회", "경기도청", "미국 반도체 수출통제 법안", old, "경기도가 배관 시험운전을 점검했습니다.")


def test_nearly_same_tasks_are_listed_once():
    import report
    a = "대전·보은 생산 실적과 수출 계약 납기를 연결해 공급 지연 가능 구간을 산출합니다."
    assert report.alike(a, "대전·보은 생산 현황과 수출 계약 납기를 대조해 공급 차질 구간을 산출합니다.")
    assert not report.alike(a, "개발·양산 계약별 기간과 납품 조건을 비교해 수주 우선순위 기준을 정합니다.")


def test_main_story_is_not_split_away_from_its_own_title():
    """12-30 시험에서 같은 제목의 이슈가 둘로 나뉜 사례"""
    total = "한화에어로스페이스·한화시스템·현대로템·LIG D&A가 12월 공시한 국내 방산사업 계약 9건의 합산 규모는 약 2조 4,679억 원입니다."
    lig = "LIG D&A는 12월 24일 해양정보함-Ⅲ 정보수집체계 개발 계약 2,179억 원과 현궁 4-2차 양산 계약 1,088억 원을 공시했습니다."
    assert checks.holds_title("방산 4사, 12월 국내 계약 2조 4,679억 원", total, lig)
    assert not checks.holds_title("LIG D&A, 해양정보함 개발·현궁 양산 계약", total, lig)
    ours, other = "한화시스템은 초거대 AI 기반 지휘통제체계 기술 개발 사업을 수주했습니다.", "현대로템·대한항공·NC AI는 다영역 무인체계 AI 얼라이언스를 출범했습니다."
    assert not checks.holds_title("한화시스템, 국방 AI 지휘통제 기술개발 수주", other, ours)


def test_forced_view_is_judged_apart_and_inference_is_marked(monkeypatch):
    boxes = [{"link": ""} for _ in range(3)]
    monkeypatch.setattr(agent.llm, "ask_json", lambda *a: [{"n": 0, "link": "직접"}, {"n": 1, "link": "억지"}])
    agent.judge([(b, "주장", ["사실"]) for b in boxes], "인사(HR)")
    assert [b["link"] for b in boxes] == ["직접", "억지", "추론"]  # 심사가 빠진 것은 추론으로 둔다


def test_job_news_joins_same_story_and_adds_the_rest(monkeypatch):
    doc = lambda n: {"id": n, "title": f"소식 {n}", "url": f"https://a.kr/{n}", "media": "m", "published": "2026-12-08", "body": "b", "facts": ["사실입니다."], "company": "c", "lang": "ko", "lane": "job", "scope": "공통", "summary": True, "is_mock": False}
    events = [{"id": "E1", "title": "기존", "docs": [], "log": [], "facts": [{"text": "사실"}], "published": "2026-12-29"}]
    monkeypatch.setattr(agent, "cluster", lambda docs, c, wide: [["E1", "J2"]])
    monkeypatch.setattr(agent, "polish", lambda items: None)
    new = agent.add_jobs(events, [doc("a"), doc("b")], "인사(HR)")
    assert [e["id"] for e in new] == ["J3"] or [e["id"] for e in new] == ["J2"] or len(new) == 1
    assert len(events) == 2 and events[1]["job"] == "인사(HR)" and len(events[0]["docs"]) == 1


def test_single_source_trend_gets_other_media_and_keeps_its_text():
    r = result(2)
    doc2 = {**doc("X1", media="나일보"), "url": "https://b.kr/1"}
    calls = []
    added = agent.reinforce(r["events"], r["brief"], "2026-12-24", find=lambda title, facts, have, since, today: calls.append(have) or [doc2, {**doc2, "url": "https://a.kr/W1"}])
    assert added == 1 and calls == [["가일보"]]  # 이미 있는 주소는 다시 붙이지 않는다
    assert [d["media"] for d in r["events"][0]["docs"]] == ["가일보", "나일보"] and r["events"][0]["evidence"] == "2개 매체 보도"
    assert r["brief"]["trends"][0]["now"] == "지금 일어난 일입니다." and agent.reinforce(r["events"], r["brief"], "2026-12-24", find=lambda *a: pytest.fail("두 매체면 더 찾지 않는다")) == 0
