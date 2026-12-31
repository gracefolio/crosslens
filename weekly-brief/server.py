"""웹 서버. 화면(web 폴더)의 요청을 받아 Agent와 보고서 기능을 실행한다.  실행: start_web.bat"""
import base64
import json
import os
import queue
import re
import subprocess
import threading
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

import requests
import uvicorn
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import agent
import brand
import llm
import news
import report
import search
import symbols
from config import BASE, BASE_URL, OUTPUT, PORT, ROLE_GROUPS, ROLES, SAMPLES, SERVICE_NAME, THEMES

app = FastAPI()
LAST = "result_live.json"
RUNS = {}  # 분석 결과를 잠시 기억한다. 서버를 끄면 사라진다.


class RunRequest(BaseModel):
    mode: str = "live"  # live: 실제 뉴스, demo: 가상 데이터, saved: 마지막 저장 결과
    industries: list[str] = []
    days: int = 7
    focus: str = ""
    exclude: str = ""
    baseline: str = "auto"
    role: str = "공통"
    company: str = ""
    saved_id: str = ""  # 분석 이력에서 고른 결과
    wide: bool = True  # 언론·해외·리포트까지 웹에서 찾을지


class InsightRequest(BaseModel):
    run_id: str
    role: str
    state: dict | None = None  # 화면이 가진 분석 결과. 서버가 잊었을 때 되살리는 데 쓴다


class StoryRequest(BaseModel):
    run_id: str
    event_id: str
    state: dict | None = None


class ExportRequest(BaseModel):
    run_id: str
    role: str
    format: str
    edits: dict = {}
    design: dict = {}
    state: dict | None = None


def clean_role(role):
    """목록에 없는 직무도 직접 입력할 수 있다."""
    role = " ".join(role.split())[:30]
    if not role:
        raise HTTPException(400, "직무를 골라 주세요.")
    return role


def words(value):
    return [w.strip() for w in value.split(",") if w.strip()]


def saved_baselines():
    rows = []
    for path in sorted(OUTPUT.glob("approved_*.json"), reverse=True)[:12]:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not data["is_mock"] and not data.get("sample"):
            rows.append({"id": path.stem, "label": data["label"]})
    return rows


def period_of(label):
    """승인본 이름 '방위산업 2026-12-24 ~ 2026-12-30'을 (산업, 끝나는 날)로 나눈다."""
    m = re.fullmatch(r"(.+) \d{4}-\d\d-\d\d ~ (\d{4}-\d\d-\d\d)", label)
    return (m[1], m[2]) if m else (label, "9999")


def last_report(industry, since):
    """같은 산업의 지난 승인 보고서. 이번 기간과 겹치는 것은 비교 기준이 될 수 없다."""
    return next((b["id"] for b in saved_baselines() if period_of(b["label"])[0] == industry and period_of(b["label"])[1] <= since), None)


def past_news(topic, days, focus, exclude):
    """바로 앞 기간의 국내외 언론을 검색해 비교 자료로 쓴다. 검색비가 더 들므로 사용자가 고를 때만 한다."""
    end = date.today() - timedelta(days=days)

    def one(key):
        try:
            return search.lane(key, topic, days, focus, exclude, today=end)[0]
        except llm.LLMError:
            return []
    with ThreadPoolExecutor(2) as pool:
        rows = [d for part in pool.map(one, ("press", "world")) for d in part]
    return [{**d, "id": f"B{n:02}"} for n, d in enumerate(rows, 1)]


def history():
    """지난 분석 목록. 가상 데이터 체험은 넣지 않는다."""
    rows = []
    for path in [*sorted(OUTPUT.glob("run_*.json"), reverse=True)[:12], OUTPUT / LAST, *sorted(SAMPLES.glob("run_*.json"), reverse=True)]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            made = data["result"]["created"]
            if not data["meta"]["mock"] and not data["meta"].get("sample") and all(r["created"] != made for r in rows):
                rows.append({"id": path.stem, "created": made, "industry": data["meta"]["industry"], "period": data["meta"]["period"], "role": data["meta"].get("role", "")})
        except (OSError, ValueError, KeyError):
            continue
    return sorted(rows, key=lambda r: r["created"], reverse=True)


def prepare(req, found=lambda *a: None):
    """요청에 맞는 기사, 비교 기준, 화면 표시 정보를 준비한다. found는 갈래별로 찾은 자료를 화면에 알린다."""
    if req.mode == "demo":
        docs = [{**a, "url": f"{BASE_URL}/mock/{a['id']}"} for a in agent.load("articles")]
        official = [{**d, "url": f"{BASE_URL}/mock/{d['id']}"} for d in agent.load("official")]
        meta = {"mock": True, "industry": "반도체", "period": "2026-12-21 ~ 2026-12-27", "found": len(docs),
                "compare": f"지난 승인 리포트(가상) {len(agent.load('previous')['events'])}건"}
        return docs, agent.load("previous"), official, [], meta
    days = min(max(req.days, 1), 60)
    names, focus, exclude = news.names(), words(req.focus), words(req.exclude)
    topic = ", ".join(names[i] for i in req.industries[:3] if i in names)
    wide, failed, web = req.wide and llm.can_search(), [], []
    role = clean_role(req.role)

    def job_news():
        try:
            rows = search.jobs(topic, role, days, focus, exclude)
            found("job", [d["title"] for d in rows], False)
            return rows
        except llm.LLMError as e:
            failed.append(f"직무 이슈: {e}")
            found("job", [], True)
            return []

    def releases():
        rows = news.collect(req.industries, days, focus, exclude, limit=6 if wide else news.LIMIT)
        found("release", [d["title"] for d in rows[0]], False)
        return rows
    since = str(date.today() - timedelta(days=days - 1))
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(releases)
        job = pool.submit(job_news) if wide and topic and role != "공통" else None
        older = pool.submit(past_news, topic, days, focus, exclude) if req.baseline == "search" and wide and topic else None
        if wide and topic:
            web, failed = search.collect(topic, days, focus, exclude, found)
        try:
            docs, past, total = first.result()
        except news.NewsError as e:
            if not web:
                raise
            docs, past, total = [], [], 0
            failed.append(f"기업 보도자료: {e}")
            found("release", [], True)
    if req.wide and not wide:
        failed.append("AI 사용 한도를 다 써서 기업 보도자료만 분석했습니다" if "openai" in llm.SPENT else "웹 검색에는 OpenAI 키가 필요해 기업 보도자료만 찾았습니다")
    news_before = older.result() if older else []
    jobs = job.result() if job else []
    docs = web + docs + jobs
    if not docs:
        raise news.NewsError(" / ".join(failed) or "이 기간에 나온 자료가 없습니다. 기간을 늘리거나 산업을 더 골라 주세요.")
    previous, industry = None, ", ".join(names[i] for i in req.industries[:3] if i in names)
    chosen = last_report(industry, since) or "" if req.baseline == "auto" else req.baseline
    if re.fullmatch(r"approved_\d{8}_\d{6}", chosen) and (OUTPUT / f"{chosen}.json").exists():
        previous, past = json.loads((OUTPUT / f"{chosen}.json").read_text(encoding="utf-8")), []
        compare = f"승인 리포트({period_of(previous['label'])[1].replace('-', '.')}까지) {len(previous['events'])}건"
    else:
        compare = (f"직전 {days}일 언론 {len(news_before)}건, " if news_before else "") + f"지난 보도자료 {len(past)}건" if past or news_before else ""
        past = news_before + past
        if req.baseline == "search" and not news_before:
            failed.append("직전 기간 언론을 찾지 못해 보도자료하고만 비교했습니다")
    meta = {"mock": False, "industry": industry, "compare": compare,
            "period": f"{since} ~ {date.today()}", "found": len(web) + total + len(jobs),
            "wide": bool(web), "failed": failed,
            "compared": len(past) or len((previous or {}).get("events", []))}
    return docs, previous, [], past, meta


def remember(result, meta, previous, saved=False):
    run_id = uuid.uuid4().hex
    RUNS[run_id] = {"result": result, "meta": meta, "previous": previous}
    while len(RUNS) > 20:
        RUNS.pop(next(iter(RUNS)))
    return {"run_id": run_id, "meta": {**meta, "saved": saved}, "result": result, "previous": previous}


def recall(run_id, state):
    """분석 결과를 찾는다. 화면이 결과를 함께 보냈으면 그것이 가장 최신이므로 그 내용을 쓴다.
    서버가 여러 대이거나 쉬었다 깨어나면 기억이 없을 수 있어, 화면이 가진 결과로 되살린다."""
    if state and isinstance(state.get("result"), dict) and isinstance(state.get("meta"), dict):
        RUNS[run_id] = {"result": state["result"], "meta": state["meta"], "previous": state.get("previous")}
        while len(RUNS) > 20:
            RUNS.pop(next(iter(RUNS)))
    return RUNS.get(run_id)


def keep(stored):
    """나중에 더한 직무와 타임라인도 분석 이력에 저장한다. 이력에 없는 결과(가상 데이터 등)는 저장하지 않는다."""
    path = OUTPUT / f"run_{datetime.fromisoformat(stored['result']['created']):%Y%m%d_%H%M%S}.json"
    if path.exists() and not stored["meta"]["mock"]:
        path.write_text(json.dumps({k: stored[k] for k in ("result", "meta", "previous")}, ensure_ascii=False), encoding="utf-8")


@app.get("/api/options")
def options():
    return {"industries": news.industries(), "roles": list(ROLES), "roleGroups": [{"name": g, "roles": list(r)} for g, r in ROLE_GROUPS.items()], "name": SERVICE_NAME, "symbol": symbols.svg(b="var(--c)"), "baselines": saved_baselines(), "history": history(),
            "themes": [{"id": k, "name": n, "color": c, "second": brand.companion(c, None)} for k, (n, c) in THEMES.items()]}


@app.post("/api/run")
def run(req: RunRequest):
    """진행 상황을 한 줄씩 보내고 마지막에 결과를 보낸다."""
    role, company = clean_role(req.role), " ".join(req.company.split())[:200]
    path = OUTPUT / ("result_demo.json" if req.mode == "demo" else LAST)
    if req.mode == "saved":
        if re.fullmatch(r"run_\d{8}_\d{6}", req.saved_id):
            path = next((p for p in (OUTPUT / f"{req.saved_id}.json", SAMPLES / f"{req.saved_id}.json") if p.exists()), path)
        if not path.exists():
            raise HTTPException(404, "저장된 결과가 없습니다.")
        data = json.loads(path.read_text(encoding="utf-8"))
        agent.arrange(data["result"], data["meta"]["period"][:10])  # 예전 결과도 지금 규칙으로 정리해 보여준다
        return {"type": "done", **remember(data["result"], data["meta"], data["previous"], True)}
    messages = queue.Queue()

    def work():
        try:
            messages.put({"type": "step", "name": "수집"})
            if req.mode == "live" and not llm.online():
                raise news.NewsError("인터넷 연결을 확인할 수 없습니다. 연결 상태를 확인한 뒤 다시 시도해 주세요.")
            docs, previous, official, past, meta = prepare(
                req, lambda lane, titles, fail: messages.put({"type": "found", "lane": lane, "titles": titles, "failed": fail}))
            result = agent.run(docs, previous, official, lambda t: messages.put({"type": "step", "name": t}), past,
                               role, company, meta["period"][:10], lambda step, text: messages.put({"type": "note", "name": step, "text": text}), meta["industry"])
            meta |= {"role": role, "company": company}
            OUTPUT.mkdir(exist_ok=True)
            saved = json.dumps({"result": result, "meta": meta, "previous": previous}, ensure_ascii=False)
            path.write_text(saved, encoding="utf-8")
            if not meta["mock"]:
                (OUTPUT / f"run_{datetime.fromisoformat(result['created']):%Y%m%d_%H%M%S}.json").write_text(saved, encoding="utf-8")
            messages.put({"type": "done", **remember(result, meta, previous)})
        except (news.NewsError, agent.llm.LLMError) as e:
            messages.put({"type": "error", "message": str(e), "has_saved": (OUTPUT / LAST).exists()})
        except Exception as e:  # 화면이 끝없이 기다리지 않도록 반드시 알린다
            messages.put({"type": "error", "message": f"예상하지 못한 문제가 생겼습니다 ({type(e).__name__}).",
                          "has_saved": (OUTPUT / LAST).exists()})
            raise

    def stream():
        threading.Thread(target=work, daemon=True).start()
        while True:
            message = messages.get()
            yield json.dumps(message, ensure_ascii=False) + "\n"
            if message["type"] in ("done", "error"):
                return
    return StreamingResponse(stream(), media_type="application/x-ndjson")


@app.post("/api/insight")
def insight(req: InsightRequest):
    """직무를 바꾸면 산업 뉴스는 그대로 두고 그 직무의 소식과 시사점만 새로 만든다. 한 번 만든 것은 기억해 둔다."""
    stored = recall(req.run_id, req.state)
    if not stored:
        raise HTTPException(404, "분석 결과가 만료되었습니다. 다시 분석해 주세요.")
    role, result, meta = clean_role(req.role), stored["result"], stored["meta"]
    start, end = (date.fromisoformat(d) for d in meta["period"].split(" ~ "))
    try:
        changed = not result.get("brief")
        if changed:  # 예전에 저장한 결과나 트렌드를 쓰지 못한 결과는 여기서 정리한다
            result["brief"] = agent.trends(result["events"], meta["industry"])
            agent.select(result["events"], result["brief"], meta.get("wide"))
            result["insights"] = {}
        if "lens" not in result["insights"].get(role, {}):
            changed = True
            if meta.get("wide") and not meta["mock"] and role != "공통" and llm.can_search() and not any(e.get("job") == role for e in result["events"]):
                try:
                    docs = search.jobs(meta["industry"], role, (end - start).days + 1, today=end)
                    agent.add_jobs(result["events"], docs, role)
                    result["job_docs"] = {**result.get("job_docs", {}), role: len(docs)}
                except llm.LLMError:
                    pass  # 직무 자료를 못 찾아도 산업 트렌드의 직무 관점은 쓸 수 있다
            result["insights"][role] = agent.lens(result["brief"], result["events"], role, meta.get("company", ""), end)
            agent.select_jobs(result["events"], result["insights"][role], role)
    except agent.llm.LLMError as e:
        raise HTTPException(503, str(e)) from None
    if changed:
        agent.arrange(result, meta["period"][:10])
        keep(stored)
    return {"insight": result["insights"][role], "events": result["events"], "job_docs": result.get("job_docs", {}), "brief": result["brief"]}


@app.post("/api/story")
def story(req: StoryRequest):
    """소식 하나의 경과를 찾는다. 한 번 찾은 것은 분석 결과와 함께 저장한다."""
    stored = recall(req.run_id, req.state)
    event = stored and next((e for e in stored["result"]["events"] if e["id"] == req.event_id), None)
    if not event:
        raise HTTPException(404, "분석 결과가 만료되었습니다. 다시 분석해 주세요.")
    if stored["meta"]["mock"] or not llm.can_search():
        raise HTTPException(400, "가상 데이터에서는 경과를 찾을 수 없습니다." if stored["meta"]["mock"] else "경과를 찾으려면 OpenAI 키가 필요합니다.")
    stories = stored["result"].setdefault("stories", {})
    if req.event_id not in stories:
        try:
            stories[req.event_id] = search.story(event["title"], [f["text"] for f in event["facts"]])
        except llm.LLMError as e:
            raise HTTPException(503, str(e)) from None
        keep(stored)
    return stories[req.event_id]


@app.post("/api/logo")
async def upload_logo(file: UploadFile):
    try:
        image = brand.open_logo(await file.read(brand.MAX_BYTES + 1))
    except brand.BrandError as e:
        raise HTTPException(400, str(e)) from None
    return {"logo": "data:image/png;base64," + base64.b64encode(brand.png(image)).decode(),
            "colors": brand.colors(image), "light": brand.is_light(image)}


@app.post("/api/export")
def export(req: ExportRequest):
    """'만들기' 버튼이 곧 담당자의 승인이다. 누른 순간의 내용으로만 만든다."""
    stored = recall(req.run_id, req.state)
    if not stored:
        raise HTTPException(404, "분석 결과가 만료되었습니다. 다시 분석해 주세요.")
    role = clean_role(req.role)
    if req.format not in ("ppt", "newsletter", "text"):
        raise HTTPException(400, "형식을 다시 골라 주세요.")
    result, meta = report.apply_edits(stored["result"], req.edits, role), stored["meta"]
    reasons = report.blockers(result)
    if reasons:
        raise HTTPException(409, reasons[0])
    try:
        design = brand.design(req.design)
    except brand.BrandError as e:
        raise HTTPException(400, str(e)) from None
    make, ext = {"ppt": (report.to_pptx, "pptx"), "newsletter": (report.to_newsletter, "png"),
                 "text": (report.to_text, "txt")}[req.format]
    data = make(result, role, meta, design)
    image = report.to_image(data) if req.format == "newsletter" else None
    if req.format == "newsletter" and not image:
        ext = "html"  # 크롬이나 엣지가 없으면 그림 대신 HTML로 준다
    report.save_baseline(result, stored["previous"], meta)
    raw = image or (data if isinstance(data, bytes) else data.encode("utf-8"))
    return {"filename": f"{meta['industry']}_TrendReport_{re.sub(r"[^0-9A-Za-z가-힣]+", "_", role).strip("_")}_{date.today()}.{ext}",
            "file": base64.b64encode(raw).decode(), "text": None if isinstance(data, bytes) else data,
            "count": len(report.included(result))}


@app.get("/mock/{doc_id}", response_class=HTMLResponse)
def mock_article(doc_id: str):
    """가상 기사의 '원문' 페이지. 실제 기사로 오해하지 않도록 크게 표시한다."""
    d = next((x for x in agent.load("articles") + agent.load("official") if x["id"] == doc_id), None)
    if not d:
        raise HTTPException(404)
    return (f"<!doctype html><html lang='ko'><meta charset='utf-8'><title>{escape(d['title'])}</title>"
            "<body style=\"max-width:680px;margin:0 auto;padding:40px 20px;font:18px/1.8 'Malgun Gothic',sans-serif\">"
            "<p style='background:#FFE9A8;padding:12px 16px'><b>체험용 가상 기사</b>입니다. 등장하는 기업과 내용은 모두 지어낸 것입니다.</p>"
            f"<p style='color:#666'>{escape(d['media'])} · {d['published'] or '발행일 없음'}</p><h1 style='line-height:1.4'>{escape(d['title'])}</h1>"
            f"<p>{escape(d['body']) or '본문이 없는 기사입니다. (제목만 있는 상황을 시험하기 위한 자료)'}</p></body></html>")


def page(name):
    """화면 파일 주소에 수정 시각을 붙인다. 파일이 바뀌면 주소도 바뀌어 브라우저가 옛것을 쓸 수 없다."""
    html = (BASE / "web" / name).read_text(encoding="utf-8").replace("<!--symbol-->", symbols.svg())
    html = re.sub(r'"/web/([\w.]+)"', lambda m: f'"/web/{m[1]}?v={(BASE / "web" / m[1]).stat().st_mtime_ns}"', html)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@app.get("/")
def index():
    return page("index.html")


@app.get("/guide")
def guide():
    """사용 방법 안내"""
    return page("guide.html")


@app.get("/api/art")
def cover_art(main: str = "#2148D8", second: str = "", wide: bool = False):
    """화면 미리보기에 쓰는 표지 그림. 보고서와 같은 함수로 그린다."""
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", main) or second and not re.fullmatch(r"#[0-9A-Fa-f]{6}", second):
        raise HTTPException(400, "색상 값이 올바르지 않습니다.")
    d = brand.design({"kind": "custom", "color": main})
    d["second"] = second or d["second"]
    return Response(report.art(d, *((720, 210) if wide else (560, 750))), media_type="image/png", headers={"Cache-Control": "max-age=600"})


@app.middleware("http")
async def always_fresh(request, call_next):
    """화면 파일을 고치면 브라우저가 옛 파일을 쓰지 않고 바로 새것을 받게 한다."""
    response = await call_next(request)
    if request.url.path.startswith("/web"):
        response.headers["Cache-Control"] = "no-cache"
    return response


app.mount("/web", StaticFiles(directory=BASE / "web", check_dir=False), name="web")

def open_browser():
    """크롬이 있으면 크롬으로, 없으면 기본 브라우저로 연다."""
    for folder in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        chrome = Path(os.environ.get(folder, "")) / "Google/Chrome/Application/chrome.exe"
        if chrome.is_file():
            subprocess.Popen([str(chrome), BASE_URL])
            return
    webbrowser.open(BASE_URL)


def is_running():
    try:
        return requests.get(f"http://127.0.0.1:{PORT}/api/options", timeout=2).ok
    except requests.RequestException:
        return False


if __name__ == "__main__":
    if is_running():
        print(f"{SERVICE_NAME}: 앱이 이미 켜져 있어서 화면만 열었습니다. 이 창은 닫아도 됩니다.")
        open_browser()
    else:
        print(f"{SERVICE_NAME}: 앱을 켰습니다. 쓰는 동안 이 창을 닫지 마세요.\n화면이 안 열리면 크롬 주소창에 입력하세요: {BASE_URL}")
        threading.Timer(1.5, open_browser).start()
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
