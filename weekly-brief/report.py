"""담당자가 고른 소식만 모아 PPT, 뉴스레터, 텍스트로 만든다. 디자인 기준은 docs/DESIGN.md"""
import base64
import copy
import io
import json
import math
import os
import re
import subprocess
import tempfile
from datetime import datetime
from functools import lru_cache
from html import escape
from pathlib import Path

import brand
import symbols
from checks import echo, numbers
from PIL import Image, ImageChops, ImageDraw, ImageFilter
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from config import NO_ROLE, OUTPUT, SERVICE_NAME

LABEL = {"신규": "신규", "후속": "후속", "변화 없음": "변동 없음", "비교 불가": "비교 자료 없음"}
LANE = {"job": "직무 자료", "press": "국내 언론", "world": "해외 뉴스", "report": "리포트·통계", "release": "보도자료"}
TEXTS = ("headline", "now", "why", "next")  # 화면에서 고칠 수 있는 트렌드 문장
TITLE_EN = "Trend Report"  # 리포트 이름. 기간(3일~30일)과 상관없이 같고, 기간은 날짜로 따로 보여 준다
NOTICE = "산업 트렌드, 직무 인사이트, 실행 과제는 AI 분석 결과입니다. '검색 요약'은 원문 미대조 내용으로, 인용 전 원문 확인이 필요합니다."
INK, TEXT, GRAY, LINE, WHITE = "#11151C", "#2F3640", "#69717D", "#DDE1E6", "#FFFFFF"


def apply_edits(result, edits, role):
    """화면에서 고친 내용을 사본에 반영하고 보고서의 뼈대를 만든다: 트렌드(직무 관점 포함), 함께 볼 직무 이슈, 그 밖의 이슈.
    근거 문장과 출처는 화면에서 바꿀 수 없다."""
    result = copy.deepcopy(result)
    result["events"] = [e for e in result["events"] if e.get("job") in (None, role)]  # 다른 직무의 자료는 빼고 만든다
    for e in result["events"]:
        x = edits.get(e["id"]) or {}
        e["included"] = bool(x.get("included", e["included"]))
        e["confirmed"] = bool(x.get("confirmed"))
        e["title"] = str(x.get("title") or e["title"])[:120]
        for f, new in zip(e["facts"], x.get("facts") or []):
            if new and new != f["text"]:
                f.update(text=str(new)[:600], edited=True)
    chosen = {e["id"]: e for e in included(result)}
    brief, mine = result.get("brief") or {}, result["insights"].get(role) or {}  # 예전에 저장한 결과에는 트렌드가 없다
    fixed, lenses = edits.get("_trends") or {}, (edits.get("_lens") or {}).get(role) or {}
    result["trends"] = []
    for t in brief.get("trends", []):
        if not set(t["event_ids"]) <= set(chosen):
            continue  # 근거 이슈를 뺀 트렌드는 함께 뺀다
        new = {k: str(v)[:600] for k, v in (fixed.get(t["id"]) or {}).items() if k in TEXTS and (v or k in ("why", "next"))}
        lens = {"change": "", "action": "", "job_ids": [], "link": "", **(mine.get("lens") or {}).get(t["id"], {})}
        lens |= {k: str(v)[:400] for k, v in (lenses.get(t["id"]) or {}).items() if k in ("change", "action")}
        result["trends"].append({**t, **new, "lens": lens, "events": [chosen[i] for i in [*t["event_ids"], *lens["job_ids"]] if i in chosen]})
    result["summary"] = str(edits.get("_summary") or brief.get("summary") or "")[:300] if result["trends"] else ""
    result["picks"] = [{**p, "event": chosen[p["event_id"]]} for p in mine.get("picks", []) if p["event_id"] in chosen]
    order = [e["id"] for t in result["trends"] for e in t["events"]] + [p["event_id"] for p in result["picks"]]
    result["events"].sort(key=lambda e: (order.index(e["id"]) if e["id"] in order else 99, bool(e.get("background")), bool(e.get("job")), e["change"] != "후속", -len(e["facts"])))
    result["rest"] = [e for e in included(result) if e["id"] not in order]
    # 실행 과제: 트렌드에서 나온 것이 먼저, 그다음 직무 변화. 같은 일은 한 번만
    result["tasks"] = []
    for action, why in [(t["lens"]["action"], t["headline"]) for t in result["trends"]] + [(p["todo"], p["event"]["title"]) for p in result["picks"]]:
        if action and not any(alike(action, old["action"]) for old in result["tasks"]):
            result["tasks"].append({"action": action, "why": why})
    return result


def alike(a, b):
    """낱말이 60% 이상 겹치면 같은 과제로 본다"""
    a, b = set(a.split()), set(b.split())
    return len(a & b) >= .6 * min(len(a), len(b))


def included(result):
    return [e for e in result["events"] if e["included"]]


def blockers(result):
    """만들기를 막는 이유. 비어 있어야 보고서가 나온다."""
    if not included(result):
        return ["리포트에 포함할 이슈를 하나 이상 선택해 주세요."]
    return [f"'{e['title']}': {e['issues'][0]['detail']}. 제외하거나 원문 확인을 표시해 주세요."
            for e in included(result) if e["issues"] and not e["confirmed"]]


def flag(meta):
    if meta["mock"]:
        return "가상 데이터"
    return "언론·기관·기업 공개 자료" if meta.get("wide") else "뉴스와이어 보도자료"


def split(result):
    """트렌드와 직무 변화에 쓰지 않은 이슈를 (그 밖의 이슈, 배경 자료)로 나눈다."""
    return [e for e in result["rest"] if not e.get("background")], [e for e in result["rest"] if e.get("background")]


def view(role):
    return "산업 전반" if role == NO_ROLE else f"{role} 관점"


def angle(t):
    """트렌드에 붙는 직무 관점. 사실에서 바로 나온 것이 아니면 추론이라고 밝힌다."""
    x = t["lens"]
    return f"{x['change']} (추론)" if x["change"] and x.get("link") == "추론" else x["change"]


def merged(events):
    """여러 이슈를 하나처럼 다룬다. 출처 표시와 확인 방법을 한 번에 적을 때 쓴다."""
    return {"docs": list({d["id"]: d for e in events for d in e["docs"]}.values()), "facts": [f for e in events for f in e["facts"]]}


def sources(result):
    """겹치지 않는 출처 목록과 번호. 같은 자료를 여러 이슈가 써도 번호는 하나다."""
    docs = merged([e for t in result["trends"] for e in t["events"]] + [p["event"] for p in result["picks"]] + result["rest"])["docs"]
    return docs, {d["id"]: n for n, d in enumerate(docs, 1)}


def basis(e):
    """문장마다 무엇으로 확인했는지 센다. 한 문장이라도 원문을 대조하지 않았으면 '완료'라고 쓰지 않는다."""
    loose = sum(bool(f.get("summary")) for f in e["facts"])
    firm = len(e["facts"]) - loose
    if not loose:
        return "원문 대조" if firm else "원문 미확인"
    return f"원문 대조 {firm}문장, 검색 요약 {loose}문장" if firm else "검색 요약, 원문 확인 필요"


def compared(meta):
    """무엇과 비교했는지. 비교 범위의 한계를 숨기지 않는다."""
    if meta.get("compare"):
        return meta["compare"]
    return f"지난 보도자료 {meta['compared']}건" if meta.get("compared") else "비교 자료 없음"


def state(e):
    """이전 자료와 비교한 결과. '신규'는 모두에게 붙어 구분이 되지 않으므로 달라진 것만 표시한다."""
    return LABEL[e["change"]] if e["change"] in ("후속", "변화 없음") else ""


def tag(e, meta):
    lanes = [] if meta["mock"] else list(dict.fromkeys(LANE[d.get("lane") or "release"] for d in e["docs"]))
    return " · ".join(x for x in [*lanes, state(e)] if x) or "가상 기사"


def one_line(e):
    """목록에 쓸 한 줄. 말줄임표로 자르지 않는다."""
    if e["before"]:
        return f"{e['before']} → {e['after']}"
    line, first = e.get("line") or "", re.split(r"(?<=다\.)\s", e["facts"][0]["text"])[0] if e["facts"] else ""
        # 요약이 제목을 되풀이하면 첫 사실을 쓴다. 다만 새 숫자가 있거나 첫 사실이 한 줄에 들지 않으면 요약을 둔다
    return line if line and (not echo(line, [e["title"]]) or numbers(line) - numbers(e["title"]) or len(first) > 52) else first


def gist(e):
    """자리가 넉넉한 곳에 쓰는 내용. 요약이 제목을 되풀이하면 첫 사실을 온전히 쓴다."""
    line = one_line(e)
    return e["facts"][0]["text"] if e["facts"] and not e["before"] and echo(line, [e["title"]]) else line


def to_text(result, role, meta, design):
    (week, old), (docs, no) = split(result), sources(result)
    refs = lambda e: f"출처 {', '.join(f'[{no[d['id']]}]' for d in e['docs'])} {basis(e)}"
    lines = [f"{meta['industry']} {TITLE_EN}", f"{meta['period']} | {view(role)} | {flag(meta)}", f"비교 대상: {compared(meta)}", ""]
    if result["summary"]:
        lines += ["[핵심 요약]", result["summary"], ""]
    if result["trends"]:
        lines.append("[산업 트렌드]")
    for n, t in enumerate(result["trends"], 1):
        lines += [f"{n}. {t['headline']}", f"   {t['now']}"] + [f"   {k}: {t[v]}" for k, v in (("배경", "why"), ("전망", "next")) if t[v]]
        if role != NO_ROLE:
            lines += [f"   {role} 인사이트: {angle(t) or '해당 사항 없음'}"] + ([f"   실행 과제: {t['lens']['action']}"] if t["lens"]["action"] else [])
        lines += [f"   근거: {' / '.join(e['title'] for e in t['events'])}", f"   {refs(merged(t['events']))}", ""]
    if result["picks"]:
        lines.append(f"[{role} 이슈]")
    for n, p in enumerate(result["picks"], 1):
        lines += [f"{n}. {p['event']['title']}", f"   {p['changed']}"] + ([f"   실행 과제: {p['todo']}"] if p["todo"] else []) + [f"   {refs(p['event'])}", ""]
    for name, events in (("그 밖의 이슈", week), ("배경 자료", old)):
        if events:
            lines.append(f"[{name}]")
        for n, e in enumerate(events, 1):
            lines.append(f"{n}. {e['title']} ({tag(e, meta)})")
            if e["before"]:
                lines.append(f"   이전: {e['before']}\n   현재: {e['after']}")
            lines += [f"   - {f['text']}" for f in e["facts"]] + [f"   {refs(e)}", ""]
    lines += ["[출처]"] + [f"[{no[d['id']]}] {d['media']} {day(d)} {d['url']}" for d in docs]
    return "\n".join([*lines, "", NOTICE])


def save_baseline(result, previous, meta):
    """승인본 저장. 이번에 진전이 없던 지난 사건도 이어받아야 다음에 비교할 수 있다."""
    chosen = included(result)
    replaced = {e["prev_id"] for e in chosen}
    kept = [p for p in (previous or {}).get("events", []) if p["id"] not in replaced]
    # 같은 분석으로 여러 형식을 만들어도 승인본은 하나만 남긴다
    stamp = datetime.fromisoformat(result["created"]).strftime("%Y%m%d_%H%M%S")
    new = [{"id": f"{stamp}-{e['id']}", "company": e["company"], "title": e["title"],
            "stage": e["after"] or e["title"], "facts": [f["text"] for f in e["facts"]],
            "url": e["docs"][0]["url"], "published": e.get("published")} for e in chosen]
    OUTPUT.mkdir(exist_ok=True)
    path = OUTPUT / f"approved_{stamp}.json"
    before = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    events, versions = (new + kept)[:40], before.get("versions", [])
    if before and before["events"] != events:  # 내용을 고쳐 다시 승인하면 이전 판도 남긴다
        versions = [*versions, {"approved": before.get("approved"), "events": before["events"]}][-5:]
    path.write_text(json.dumps({"label": f"{meta['industry']} {meta['period']}", "is_mock": meta["mock"], "approved": datetime.now().isoformat(timespec="seconds"),
                                "events": events, "versions": versions, **{k: meta[k] for k in ("sample",) if meta.get(k)}}, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


# ── 공통 그래픽: 사각형과 사분원으로 만든 무늬. 표지와 뉴스레터 머리에 쓴다 ──────

def silk(d, w, h, zoom=1.0, dx=0.0, dy=0.0, lift=0.0):
    """회사 색이 비단처럼 흐르는 바탕. zoom, dx, dy를 바꾸면 렌즈 너머로 굴절된 모습이 된다."""
    ramp = [brand.rgb(c) for c in (d["deep"], brand.mix(d["deep"], d["main"], .55), d["main"], d["second"], d["tint"])]
    small = Image.new("RGB", (max(2, w // 10), max(2, h // 10)))
    sw, sh = small.size
    pixels = []
    for py in range(sh):
        for px in range(sw):
            x, y = (px / sw * w / h - .33) * zoom + .33 + dx, (py / sh - .5) * zoom + .5 + dy
            bend = y + .24 * math.sin(3.1 * x + 1.9 * y + .6) + .1 * math.sin(6.3 * x - 3.7 * y)
            t = .5 + .5 * math.sin(5.4 * bend + 1.7 * x - 1.1)
            t = min(.999, max(0, t ** 1.5 * .93 + lift)) * (len(ramp) - 1)
            a, b, k = ramp[int(t)], ramp[int(t) + 1], t % 1
            pixels.append(tuple(round(m + (n - m) * k) for m, n in zip(a, b)))
    small.putdata(pixels)
    return small.resize((w, h), Image.BICUBIC)


def art(d, w=1120, h=1500):
    """표지 그림. 같은 색이면 한 번 그린 것을 다시 쓴다."""
    return paint(*(d[k] for k in ("main", "deep", "second", "tint")), w, h)


@lru_cache(maxsize=24)
def paint(main, deep, second, tint, w, h):
    """표지 그림(PNG): 흐르는 바탕 위에 겹친 렌즈 두 개. 로고와 같은 둥근 사각 렌즈다."""
    d = {"main": main, "deep": deep, "second": second, "tint": tint}
    scale = 1 if h > w else .42  # 가로로 긴 그림은 물결을 넓게 편다
    image, unit = silk(d, w, h, scale), min(w, h)
    radius = unit * .32
    centers = [(w * .5 - radius * .42, h * .5 - radius * .62), (w * .5 + radius * .42, h * .5 + radius * .62)] if h > w else \
              [(w * .66 - radius * .6, h * .5), (w * .66 + radius * .6, h * .5)]

    def disc(cx, cy, r):
        mask = Image.new("L", (w * 2, h * 2))
        ImageDraw.Draw(mask).rounded_rectangle([v * 2 for v in (cx - r, cy - r, cx + r, cy + r)], r * 1.24, fill=255)
        return mask.resize((w, h), Image.LANCZOS)

    discs = [disc(*c, radius) for c in centers]
    for mask, view in zip(discs, ((.62, .16, -.2, .1), (.62, -.12, .24, .1))):
        image.paste(silk(d, w, h, view[0] * scale, *view[1:]), mask=mask)
    image.paste(silk(d, w, h, .45 * scale, .3, .1, .24), mask=ImageChops.darker(*discs))
    for (cx, cy), mask in zip(centers, discs):  # 유리 가장자리의 빛
        edge = ImageChops.subtract(mask, disc(cx, cy, radius * .985))
        glow = ImageChops.darker(edge.filter(ImageFilter.GaussianBlur(unit * .028)).point(lambda v: min(255, v * 3)), mask)
        image.paste("#FFFFFF", mask=glow.point(lambda v: int(v * .3)))
        image.paste("#FFFFFF", mask=ImageChops.subtract(mask, disc(cx, cy, radius - unit * .0025)).point(lambda v: int(v * .7)))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


# ── 뉴스레터: 메일에서도 깨지지 않도록 표와 인라인 스타일만 쓴다 ──────────────

def to_newsletter(result, role, meta, d):
    """3~5분 안에 읽는 브리핑: 핵심 요약, 산업 트렌드와 직무 관점, 함께 볼 직무 이슈, 나머지는 한 줄씩."""
    font = "font-family:Pretendard Variable,Pretendard,Noto Sans KR,Apple SD Gothic Neo,Malgun Gothic,sans-serif;letter-spacing:-.01em;word-break:keep-all;"
    data = lambda raw: "data:image/png;base64," + base64.b64encode(raw).decode()
    (week, old), side = split(result), "padding-left:48px;padding-right:48px;"
    own = f"<img src='{data(symbols.png(INK, d['main'], 112))}' alt='' width='28' height='28' style='vertical-align:middle;margin-right:9px'><img src='{data(symbols.wordmark(INK, d['main'], 160)[0])}' alt='{SERVICE_NAME}' height='27' style='vertical-align:middle'>"
    if d["logo"]:
        w, h = size_in(d["ratio"], 170, 40)
        chip = f"background:{d['main']};padding:8px 12px;" if d["logo_light"] else ""
        name = f"<span style='display:inline-block;{chip}'><img src='{data(d['logo'])}' alt='{escape(d['company'])}' width='{w:.0f}' height='{h:.0f}' style='display:block'></span>"
    else:
        name = f"<b style='font-size:18px;color:{INK}'>{escape(d['company'])}</b>" if d["company"] else own

    def p(value, size=16, ink=TEXT, more="", bold=False):
        return f"<p style='margin:0 0 6px;font-size:{size}px;line-height:1.65;color:{ink};{'font-weight:700;' if bold else ''}{more}'>{value}</p>"

    def section(title, body, more=""):
        return (f"<tr><td style='{side}padding-top:34px;padding-bottom:8px;{more}'><p style='margin:0 0 14px;padding-bottom:10px;border-bottom:2px solid {INK};font-size:19px;font-weight:700;color:{INK}'>{title}</p>{body}</td></tr>") if body else ""

    def links(e):
        found = ", ".join(dict.fromkeys(f"<a href='{escape(x['url'], True)}' style='color:{GRAY}'>{escape(x['media'])} {(x['published'] or '날짜 미확인')[5:].replace('-', '.')}</a>" for x in {x["media"]: x for x in e["docs"][:3]}.values()))
        return p(f"{found} · {basis(e)}", 13, GRAY)

    def lensbox(t):
        if role == NO_ROLE:
            return ""
        if not (t["lens"]["change"] or t["lens"]["action"]):
            return p(f"{escape(role)} 인사이트: 해당 사항 없음", 14, GRAY, "margin-top:10px;")
        todo = f"<b style='color:{d['main']}'>실행 과제</b>&nbsp; {escape(t['lens']['action'])}" if t["lens"]["action"] else ""
        return (f"<div style='margin:12px 0 8px;padding:14px 18px;background:{d['pale']};font-size:15px;line-height:1.65;color:{INK}'><b style='color:{d['main']}'>{escape(role)} 인사이트</b>"
                f"{'<br>' + escape(angle(t)) if t['lens']['change'] else ''}{'<br>' + todo if todo else ''}</div>")
    gap = f"margin-bottom:22px;padding-bottom:18px;border-bottom:1px solid {LINE}"
    trends = "".join(f"<div style='{gap}'>{p(f'<span style=color:{d['main']}>{n}</span>&nbsp; {escape(t['headline'])}', 21, INK, bold=True)}{p(escape(t['now']))}"
                     + "".join(p(f"<b style='color:{INK}'>{k}</b>&nbsp; {escape(t[v])}", 15) for k, v in (("배경", "why"), ("전망", "next")) if t[v])
                     + lensbox(t) + p("근거: " + escape(" / ".join(e["title"] for e in t["events"])), 13, GRAY, "margin-top:10px;") + links(merged(t["events"])) + "</div>" for n, t in enumerate(result["trends"], 1))
    picks = "".join(f"<div style='margin-bottom:18px'>{p(escape(x['event']['title']), 17, INK, bold=True)}{p(escape(x['changed']), 15)}"
                    + (p(f"<b style='color:{d['main']}'>실행 과제</b>&nbsp; {escape(x['todo'])}", 15) if x["todo"] else "") + links(x["event"]) + "</div>" for x in result["picks"])
    one = (f"<tr><td style='{side}padding-top:28px'><div style='padding:18px 22px;background:{d['pale']}'><p style='margin:0 0 4px;font-size:13px;font-weight:700;color:{d['main']}'>핵심 요약</p>"
           f"<p style='margin:0;font-size:21px;line-height:1.5;font-weight:700;color:{INK}'>{escape(result['summary'])}</p></div></td></tr>") if result["summary"] else ""
    brief = lambda events: "".join(f"<div style='margin-bottom:16px'>{p(escape(e['title']), 16, INK, bold=True)}{p(escape(gist(e)), 15)}{links(e)}</div>" for e in events)
    return (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            f"<link rel='stylesheet' href='https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css'>"
            f"<title>{escape(meta['industry'])} {TITLE_EN}</title></head><body style='margin:0;background:#fff'>"
            f"<table width='100%' cellpadding='0' cellspacing='0'><tr><td align='center'>"
            f"<table width='720' cellpadding='0' cellspacing='0' style='max-width:720px;width:100%;background:#fff;{font}'>"
            f"<tr><td style='{side}padding-top:28px;padding-bottom:24px'><table width='100%' cellpadding='0' cellspacing='0'><tr><td>{name}</td>"
            f"<td align='right' style='font-size:14px;color:{GRAY}'>{meta['period'].replace('-', '.')}</td></tr></table></td></tr>"
            f"<tr><td><img src='{data(art(d, 1440, 360))}' width='720' alt='' style='display:block;width:100%;height:auto'></td></tr>"
            f"<tr><td style='{side}padding-top:36px;padding-bottom:6px'><h1 style='margin:0;font-size:40px;line-height:1.24;letter-spacing:-.035em;color:{INK}'>{escape(meta['industry'])}</h1>"
            f"<img src='{data(symbols.label(TITLE_EN.upper(), INK, 120)[0])}' alt='{TITLE_EN}' height='26' style='display:block;margin:14px 0 0'>"
            f"<p style='margin:12px 0 0;font-size:19px;font-weight:600;color:{INK}'>{meta['period'].replace('-', '.').replace(' ~ ', ' – ')}</p>"
            f"<p style='margin:12px 0 0;font-size:16px;color:{GRAY}'>{escape(view(role))} · 트렌드 {len(result['trends'])}건 · 이슈 {len(included(result))}건</p></td></tr>"
            + one + section("산업 트렌드", trends) + section(f"{escape(role)} 이슈", picks) + section("그 밖의 이슈", brief(week)) + section("배경 자료", brief(old))
            + f"<tr><td style='{side}padding-top:24px;padding-bottom:30px;background:{d['deep']};font-size:13px;line-height:1.7;color:#fff'>"
            f"<img src='{data(symbols.png('#FFFFFF', '#FFFFFF', 96))}' alt='' width='20' height='20' style='vertical-align:middle;margin-right:7px'><img src='{data(symbols.wordmark('#FFFFFF', '#FFFFFF', 160)[0])}' alt='{SERVICE_NAME}' height='22' style='vertical-align:middle'><br>"
            f"자료: {flag(meta)} · 비교 대상: {compared(meta)}<br>{NOTICE}</td></tr></table></td></tr></table></body></html>")


def browser():
    """화면을 그림으로 바꿔 줄 크롬이나 엣지를 찾는다."""
    for name in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for folder in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            path = Path(os.environ.get(folder, "")) / name
            if path.is_file():
                return str(path)
    return None


def to_image(page, width=720):
    """뉴스레터를 PNG 한 장으로 바꾼다. 화면 없는 크롬으로 높이를 잰 뒤 그 크기로 찍는다. 실패하면 None."""
    exe = browser()
    if not exe:
        return None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        source, shot = Path(folder) / "page.html", Path(folder) / "page.png"
        measure = "<script>addEventListener('load',()=>document.fonts.ready.then(()=>{document.title='H'+Math.ceil(document.querySelector('table').getBoundingClientRect().height)}))</script>"
        source.write_text(page.replace("</head>", measure + "</head>"), encoding="utf-8")
        base = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--user-data-dir={folder}/profile",
                "--virtual-time-budget=6000"]
        try:
            dom = subprocess.run([*base, f"--window-size={width},1200", "--dump-dom", source.as_uri()], capture_output=True, timeout=40).stdout
            height = int(re.search(rb"<title>H(\d+)</title>", dom)[1])
            scale = min(2, 16000 / height)  # 크롬이 한 번에 찍을 수 있는 높이에 한도가 있다
            subprocess.run([*base, f"--window-size={width},{height}", f"--force-device-scale-factor={scale:.3f}", f"--screenshot={shot}", source.as_uri()],
                           capture_output=True, timeout=40)
            return shot.read_bytes()
        except (OSError, subprocess.TimeoutExpired, TypeError):
            return None


# ── PPT ──────────────────────────────────────────────────────────────
LEFT, WIDE = 0.7, 11.933  # 좌우 여백 0.7인치


def color(value):
    return RGBColor.from_string(value.lstrip("#"))


def size_in(ratio, max_w, max_h):
    """비율을 지키며 상자 안에 들어가는 크기"""
    w = min(max_w, max_h * ratio)
    return w, w / ratio


def height_of(values, w, size, gap=7):
    """글이 차지할 높이(인치)를 어림한다. 한글은 글자 크기만큼, 영문과 숫자는 그 절반쯤의 너비로 본다."""
    total = 0
    for v in values:
        units = sum(.97 if ord(c) > 0x1100 else .56 for c in v)
        total += math.ceil(units * size / 72 / w * 1.09) * size * 1.42 / 72 + gap / 72
    return total


def fit(values, w, h, sizes):
    """상자에 들어가는 가장 큰 글자 크기를 고른다."""
    values = values if isinstance(values, list) else [values]
    return next((s for s in sizes if height_of(values, w, s) <= h), sizes[-1])


def text(slide, x, y, w, h, value, size=14, fill=TEXT, bold=False, link=None, align=None, gap=7, bottom=False):
    frame = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    if bottom:
        frame.vertical_anchor = MSO_ANCHOR.BOTTOM
    for i, line in enumerate(value if isinstance(value, list) else [value]):
        p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        p.space_after, p.line_spacing = Pt(gap), 1.18
        p._p.get_or_add_pPr().set("eaLnBrk", "0")  # 한글을 낱말 단위로 줄바꿈
        if align:
            p.alignment = align
        run = p.add_run()
        run.text = line
        run.font.size, run.font.bold, run.font.name = Pt(size), bold, "맑은 고딕"
        props = run._r.get_or_add_rPr()
        props.set("lang", "ko-KR")  # 한국어 줄바꿈 규칙을 쓰게 한다
        props.append(props.makeelement(qn("a:ea"), {"typeface": "맑은 고딕"}))  # 한글에도 같은 글꼴
        if link:
            run.hyperlink.address = link
        else:
            run.font.color.rgb = color(fill)


def box(slide, x, y, w, h, fill, shape=MSO_SHAPE.RECTANGLE, turn=0):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    s.fill.solid()
    s.fill.fore_color.rgb = color(fill)
    s.line.fill.background()
    s.shadow.inherit = False
    s.rotation = turn


def rule(slide, x, y, w, fill=LINE, thick=0.01):
    box(slide, x, y, w, thick, fill)


def service(slide, d, x, y, h=.26, size=12, right=False):
    """CrossLens 로고(심볼과 글씨). x는 왼쪽 끝, right면 오른쪽 끝."""
    word, ratio = symbols.wordmark(INK, d["main"], 160)
    tall = size * 1.55 / 72
    w = h * 1.25 + tall * ratio
    left = x - w if right else x
    slide.shapes.add_picture(io.BytesIO(symbols.png(INK, d["main"])), Inches(left), Inches(y), Inches(h), Inches(h))
    slide.shapes.add_picture(io.BytesIO(word), Inches(left + h * 1.25), Inches(y + h / 2 - tall * .52), Inches(tall * ratio), Inches(tall))


def mark(slide, d, x, y, max_w, max_h, right=False):
    """보고서 주인의 로고. 없으면 회사 이름, 그것도 없으면 CrossLens 로고. 밝은 로고는 회사 색 위에 올린다."""
    if not d["logo"]:
        if d["company"]:
            text(slide, x - (4 if right else 0), y, 4 if right else 6, max_h, d["company"], 12 if right else 18, INK, True, align=PP_ALIGN.RIGHT if right else None)
        else:
            service(slide, d, x, y + .04, *((.28, 13) if right else (.46, 22)), right)
        return
    w, h = size_in(d["ratio"], max_w, max_h)
    left, top = (x - w if right else x), y + (max_h - h) / 2
    if d["logo_light"]:
        side, high = h * .55, h * .4
        left += -side if right else side
        box(slide, left - side, top - high, w + side * 2, h + high * 2, d["main"])
    slide.shapes.add_picture(io.BytesIO(d["logo"]), Inches(left), Inches(top), Inches(w), Inches(h))


def short(value, w, h, size):
    """칸을 넘치면 글자를 줄이지 않고 뒤 문장부터 뺀다. 한 문장이 칸보다 길 때만 글자를 줄인다."""
    lines = re.split(r"(?<=[.])\s+", value)
    while len(lines) > 1 and height_of([" ".join(lines)], w, size, 0) > h:
        lines.pop()
    value = " ".join(lines)
    return value, fit(value, w, h, [size, size - 1, size - 2, size - 3])


def even(items, limit):
    """한 장에 limit개까지. 여러 장이면 고르게 나눠 거의 빈 장이 생기지 않게 한다."""
    pages = max(1, math.ceil(len(items) / limit))
    each = math.ceil(len(items) / pages)
    return [items[i:i + each] for i in range(0, len(items), each)]


def bars(slide, d, x, y, w, h, figures):
    """같은 조사에서 나온 비율만 막대로 비교한다. PowerPoint에서 고칠 수 있는 실제 차트다."""
    data = CategoryChartData()
    rows = [(f["label"], float(re.search(r"[\d.]+", f["value"])[0]) / 100) for f in figures][::-1]
    data.categories = [name for name, _ in rows]
    data.add_series("비율", [v for _, v in rows])
    chart = slide.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(x), Inches(y), Inches(w), Inches(h), data).chart
    chart.has_legend = chart.has_title = False
    chart.font.size, chart.font.name, chart.font.color.rgb = Pt(12), "맑은 고딕", color(TEXT)
    chart.value_axis.visible = chart.value_axis.has_major_gridlines = False
    chart.value_axis.minimum_scale, chart.value_axis.maximum_scale = 0, 1.1
    chart.category_axis.format.line.color.rgb = color(LINE)
    plot = chart.plots[0]
    plot.gap_width, plot.has_data_labels = 55, True
    plot.data_labels.number_format, plot.data_labels.number_format_is_linked = "0.#%" if any(v * 100 % 1 for _, v in rows) else "0%", False
    plot.series[0].format.fill.solid()
    plot.series[0].format.fill.fore_color.rgb = color(d["main"])


def day(doc):
    return (doc["published"] or "날짜 미확인").replace("-", ".")


# 글자 크기(pt)는 여기서만 정한다. 넘치면 글자가 아니라 문장을 줄인다.
TITLE, BODY, TABLE, NOTE, SOURCE = 28, 16, 13, 12, 11


def to_pptx(result, role, meta, d):
    """표지, 주요 트렌드, 트렌드 한 장씩, 함께 볼 직무 이슈, 그 밖의 이슈, 배경 자료, 실행 과제, 출처."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    (week, old), (docs, no), period = split(result), sources(result), meta["period"].replace("-", ".")
    trends, show = result["trends"], role != NO_ROLE
    refs = lambda e: "출처 " + " ".join(f"[{no[x['id']]}]" for x in e["docs"])
    dates = lambda e: max((x["published"] or "" for x in e["docs"]), default="").replace("-", ".") or "날짜 미확인"

    def page(title=None, note=""):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        mark(s, d, LEFT + WIDE, .4, 1.5, .42, right=True)
        if title:
            text(s, LEFT, .72, 9.6, .6, title, TITLE, INK, True)
            text(s, LEFT, 1.32, 9.6, .3, note, NOTE, GRAY)
        text(s, LEFT, 7.03, 7.6, .25, f"{meta['industry']} {TITLE_EN}  |  {period}  |  자료: {flag(meta)}", 9, GRAY)
        if d["logo"] or d["company"]:
            service(s, d, LEFT + WIDE - .5, 6.99, .2, 9, right=True)
        text(s, LEFT + WIDE - .5, 7.03, .5, .25, str(len(prs.slides)), 9, GRAY, align=PP_ALIGN.RIGHT)
        return s

    def table(s, y, columns, rows, bottom=6.8):
        """제목 줄이 있는 표. columns: [(이름, 너비)], rows: 줄마다 칸별 글(굵게 쓸 칸은 튜플)."""
        x = LEFT
        for name, w in columns:
            text(s, x, y, w - .2, .3, name, NOTE, d["main"], True)
            x += w
        y += .34
        rule(s, LEFT, y, WIDE, INK, .02)
        plain = lambda v: v[0] if isinstance(v, tuple) else v
        tall = lambda size: [max(height_of([plain(v)], w - .25, size, 0) for v, (_, w) in zip(r, columns)) + .34 for r in rows]
        room = bottom - y
        size = next((n for n in (TABLE + 1, TABLE, TABLE - 1) if sum(tall(n)) <= room), TABLE - 1)  # 한 표 안에서는 글자 크기가 하나다
        need = tall(size)
        need = [h * room / sum(need) for h in need] if sum(need) > room else [h + min(.35, (room - sum(need)) / len(rows)) for h in need]
        for r, h in zip(rows, need):
            x = LEFT
            for v, (_, w) in zip(r, columns):
                text(s, x, y + .15, w - .25, h - .2, short(plain(v), w - .25, h - .16, size)[0], size, INK if isinstance(v, tuple) else TEXT, isinstance(v, tuple))
                x += w
            y += h
            rule(s, LEFT, y, WIDE)

    # 1. 표지: 왼쪽은 흰 바탕의 큰 제목, 오른쪽은 회사 색으로 그린 그림
    cover = prs.slides.add_slide(prs.slide_layouts[6])
    cover.shapes.add_picture(io.BytesIO(art(d)), Inches(7.733), 0, Inches(5.6), Inches(7.5))
    mark(cover, d, LEFT, .75 if d["logo_light"] else .65, *((1.9, .42) if d["logo_light"] else (2.8, .75)))
    text(cover, LEFT, 2.3, 6.5, 2, meta["industry"], fit(meta["industry"], 6.5, 2, [66, 54, 42, 32]), INK, True, bottom=True)
    word, ratio = symbols.label(TITLE_EN.upper(), INK, 160)
    cover.shapes.add_picture(io.BytesIO(word), Inches(LEFT), Inches(4.42), Inches(.4 * ratio), Inches(.4))
    text(cover, LEFT, 5.02, 6.5, .4, period.replace(" ~ ", " – "), 18, INK, True)
    rule(cover, LEFT, 5.8, 6.3)
    about = [("직무", role, 1.75) if show else ("범위", "산업 전반", 1.75), ("자료", "가상 데이터" if meta["mock"] else "공개 자료", 1.1)]
    if d["logo"] and d["company"]:
        about.insert(0, ("회사", d["company"], 1.3))
    x = 0
    for name, value, w in about:
        text(cover, LEFT + x, 6.0, w, .3, name, 10, GRAY)
        text(cover, LEFT + x, 6.28, w, .5, value, fit(value, w, .3, [12, 11, 10]), INK, True)
        x += w
    if d["logo"] or d["company"]:
        service(cover, d, LEFT, 6.92, .24, 11)

    # 2. 주요 트렌드: 한 줄 결론과 트렌드. 바쁜 사람은 이 장만 봐도 된다
    if trends:
        s, top = page("주요 트렌드", f"출처 {len(docs)}건 종합  |  비교 대상: {compared(meta)}"), 1.78
        if result["summary"]:
            box(s, LEFT, top, WIDE, .86, d["pale"])
            text(s, LEFT + .28, top + .12, 3, .25, "핵심 요약", SOURCE, d["main"], True)
            text(s, LEFT + .28, top + .37, WIDE - .56, .42, result["summary"], fit(result["summary"], WIDE - .56, .4, [19, 17, 15, 13]), INK, True)
            top += 1.08
        w, foot = (WIDE - .45 * (len(trends) - 1)) / len(trends), 1.3 if show else 0
        for i, t in enumerate(trends):
            x = LEFT + i * (w + .45)
            rule(s, x, top, w, INK, .02)
            text(s, x, top + .13, .6, .3, f"{i + 1:02}", 13, d["main"], True)
            hs = fit(t["headline"], w, .72, [18, 17, 16, 15] if len(trends) > 1 else [24, 22])
            text(s, x, top + .44, w, .75, t["headline"], hs, INK, True)
            y = top + .44 + height_of([t["headline"]], w, hs) + .06
            room = 6.8 - foot - y - (.14 if show else 0)
            text(s, x, y, w, room, *short(t["now"], w, room, 13 if len(trends) > 1 else BODY))
            if show:
                has, by = bool(t["lens"]["change"] or t["lens"]["action"]), 6.8 - foot
                box(s, x, by, w, foot, d["pale"]) if has else rule(s, x, by, w)
                text(s, x + .2, by + .13, w - .4, .25, f"{role} 인사이트" + (" (추론)" if has and t["lens"].get("link") == "추론" else ""), SOURCE, d["main"] if has else GRAY, True)
                value = t["lens"]["change"] or t["lens"]["action"] or "해당 사항 없음"
                text(s, x + .2, by + .4, w - .4, foot - .48, *short(value, w - .4, foot - .5, 12), INK if has else GRAY)

    # 3. 트렌드 한 장씩: 왼쪽은 현황·배경·전망, 오른쪽은 직무 관점과 근거
    lw, px = 7.55, 8.85
    pw, tx = 13.333 - px - .4 - .7, px + .4

    def side(s, parts, events):
        """오른쪽 칸: 위에서부터 parts [(이름, 글, 최대 높이)], 근거 이슈, 맨 아래 출처."""
        one = merged(events)
        end, y = 6.72 - .36 - .23 * len(one["docs"][:4]), 1.25
        box(s, px, 1.05, 13.333 - px, 5.8, d["pale"])
        for name, value, room in parts:
            value, size = short(value, pw, room, 14)
            text(s, tx, y, pw, .3, name, NOTE, d["main"], True)
            text(s, tx, y + .28, pw, room, value, size, INK)
            y += .46 + height_of([value], pw, size, 0)
        if len(events) > 1 or parts:
            text(s, tx, y, pw, .3, "근거 이슈", NOTE, d["main"], True)
            y += .3
            for e in events:
                tall = height_of([e["title"]], pw, 12, 0)
                if y + tall > end - .12:
                    break
                text(s, tx, y, pw, tall, e["title"], 12, INK)
                y += tall + .1
        rule(s, tx, end, pw, d["tint"])
        text(s, tx, end + .1, pw, .25, basis(one), 10, GRAY)
        for i, doc in enumerate(one["docs"][:4]):
            text(s, tx, end + .36 + i * .23, pw, .23, f"[{no[doc['id']]}] {doc['media'][:24]} {day(doc)}", 10, link=doc["url"])

    for n, t in enumerate(trends, 1):
        s = page()
        text(s, LEFT, .5, 7, .3, f"트렌드 {n:02}", NOTE, d["main"], True)
        ts = fit(t["headline"], lw, 1.05, [TITLE, 24])
        text(s, LEFT, .95, lw, 1.05, t["headline"], ts, INK, True)
        y = .95 + height_of([t["headline"]], lw, ts) + .2
        for name, value, most in (("현황", t["now"], 2.3), ("배경", t["why"], 1.35), ("전망", t["next"], 1.35)):
            room = min(most, 6.8 - y - .3)
            if not value or room < .5:
                continue
            value, size = short(value, lw - 1.15, room, BODY)
            rule(s, LEFT, y, lw)
            text(s, LEFT, y + .17, 1, .3, name, NOTE, d["main"], True)
            text(s, LEFT + 1.15, y + .15, lw - 1.15, room, value, size)
            y += max(.62, height_of([value], lw - 1.15, size) + .3)
        rule(s, LEFT, y, lw)
        x = t["lens"]
        parts = [(f"{role} 인사이트" + (" (추론)" if x["change"] and x.get("link") == "추론" else ""), x["change"] or ("" if x["action"] else "해당 사항 없음"), 2.0), ("실행 과제", x["action"], 1.1)] if show else []
        side(s, [part for part in parts if part[1]], t["events"])

    # 상세형: 고른 이슈도 한 장씩. 왼쪽은 사실과 핵심 숫자, 오른쪽은 어느 트렌드의 근거인지와 출처
    home = {e["id"]: t["headline"] for t in trends for e in t["events"]}
    for e in [e for e in included(result) if not e.get("background")] if d.get("full") else []:
        s = page()
        text(s, LEFT, .5, 7, .3, tag(e, meta), NOTE, d["main"], True)
        ts = fit(e["title"], lw, 1.05, [TITLE, 24])
        text(s, LEFT, .95, lw, 1.05, e["title"], ts, INK, True)
        y = .95 + height_of([e["title"]], lw, ts) + .2
        if e["before"]:
            rule(s, LEFT, y, lw)
            text(s, LEFT, y + .14, 3.3, .3, "이전", SOURCE, GRAY)
            text(s, LEFT, y + .4, 3.3, .75, *short(e["before"], 3.3, .75, BODY), GRAY)
            text(s, LEFT + 3.45, y + .42, .5, .4, "→", 18, d["main"], True)
            text(s, LEFT + 4.1, y + .14, 3.4, .3, "현재", SOURCE, d["main"])
            text(s, LEFT + 4.1, y + .4, 3.4, .75, *short(e["after"], 3.4, .75, BODY), d["main"], True)
            y += 1.35
        big = [f for f in e.get("figures") or [] if len(re.sub(r"\D", "", f["value"])) > 1]
        if e.get("comparable"):
            bars(s, d, LEFT - .1, y, lw, 1.9, big)
            y += 2.0
        elif big:
            rule(s, LEFT, y, lw)
            for i, f in enumerate(big[:2]):
                text(s, LEFT + i * 3.8, y + .14, 3.65, .6, f["value"], fit(f["value"], 3.65, .75, [30, 26, 22]), d["main"], True)
                text(s, LEFT + i * 3.8, y + .76, 3.65, .3, f["label"], NOTE, GRAY)
            y += 1.25
        for f in [f["text"] for f in e["facts"]] or ["원문에서 확인된 내용이 없습니다."]:
            tall = height_of([f], lw, BODY) + .32
            if y + tall > 6.85 and f != e["facts"][0]["text"]:
                break  # 넘치는 사실은 빼고, 전체는 화면과 텍스트 보고서에 남는다
            rule(s, LEFT, y, lw)
            text(s, LEFT, y + .15, lw, tall, f, BODY)
            y += tall
        side(s, [("관련 트렌드", home[e["id"]], 1.6)] if e["id"] in home else [], [e])

    # 4. 함께 볼 직무 이슈: 산업 트렌드와 별개로 이 직무가 알아 둘 업계 소식과 제도 변화
    if result["picks"]:
        s = page(f"{role} 이슈", "업계 소식과 제도 변화  |  최근 30일")
        table(s, 1.85, [("이슈", 3.3), ("내용", 4.9), ("실행 과제", 3.733)],
              [[(p["event"]["title"],), f"{p['changed']} ({dates(p['event'])[5:]}) {refs(p['event']).replace('출처 ', '')}", p["todo"] or "참고"] for p in result["picks"]],
              bottom=min(6.8, 2.2 + 1.7 * len(result["picks"])))

    # 5. 그 밖의 이슈: 한 장에 모은다
    for part in even(week, 5) if week else []:
        s = page("그 밖의 이슈", "트렌드 외 주요 이슈")
        table(s, 1.85, [("이슈", 3.9), ("내용", 5.7), ("자료", 2.333)],
              [[(e["title"],), gist(e), f"{tag(e, meta)} · {dates(e)[5:]} {refs(e).replace('출처 ', '')}"] for e in part], bottom=min(6.8, 2.2 + 1.2 * len(part)))

    # 6. 배경 자료: 기간 밖의 통계와 보고서. 큰 숫자와 발행일을 함께 보여준다
    for part in even(old, 3) if old else []:
        s = page("배경 자료", f"{period[:10]} 이전 발행 통계·보고서")
        w = (WIDE - .45 * (max(2, len(part)) - 1)) / max(2, len(part))
        for i, e in enumerate(part):
            x, big = LEFT + i * (w + .45), (e.get("figures") or [None])[0]
            rule(s, x, 1.95, w, INK, .02)
            text(s, x, 2.12, w, .3, f"{e['docs'][0]['media'] if len(e['docs'][0]['media']) < 23 else e['docs'][0]['media'].split('(')[0][:22].rsplit(' ', 1)[0]}, {dates(e)}", NOTE, d["main"], True)
            if big:
                text(s, x, 2.5, w, .7, big["value"], fit(big["value"], w, .85, [36, 30, 26]), INK, True)
                text(s, x, 3.2, w, .3, big["label"], NOTE, GRAY)
            text(s, x, 3.65, w, .95, e["title"], fit(e["title"], w, .95, [18, 16, 15]), INK, True)
            y = 4.6
            for f in e["facts"]:
                tall = height_of([f["text"]], w, TABLE)
                if y + tall > 6.55 and y > 4.6:
                    break
                text(s, x, y, w, tall, f["text"], TABLE)
                y += tall + .05
            text(s, x, 6.6, w, .25, f"{basis(e)}  {refs(e)}", 10, GRAY)

    # 7. 실행 과제: 앞에서 나온 실행 과제을 한 장에 모은다
    if len(result["tasks"]) > 1:
        s = page(f"{role} 실행 과제", "AI 제안  |  회사 상황에 맞게 조정 필요")
        table(s, 1.85, [("실행 과제", 6.6), ("근거", 5.333)], [[(t["action"],), t["why"]] for t in result["tasks"][:5]], bottom=min(6.8, 2.2 + .95 * len(result["tasks"][:5])))

    # 8. 출처: 번호가 본문과 같다
    for part in even(docs, 16):
        s = page(f"출처 {len(docs)}건", "제목 선택 시 원문 연결")
        rule(s, LEFT, 1.8, WIDE, INK, .02)
        high = min(.43, 4.8 / len(part))
        for row, doc in enumerate(part):
            y, title = 1.8 + row * high, doc.get("original_title") or doc["title"]
            text(s, LEFT, y + high / 2 - .1, .5, .25, f"[{no[doc['id']]}]", 10, GRAY)
            text(s, LEFT + .55, y + high / 2 - .1, 7.9, .25, title, fit(title, 7.9, .32, [10, 9, 8]), link=doc["url"])
            text(s, LEFT + 8.6, y + high / 2 - .1, 3.333, .25, f"{doc['media']} {day(doc)}", fit(f"{doc['media']} {day(doc)}", 3.333, .32, [10, 9, 8]), GRAY, align=PP_ALIGN.RIGHT)
            rule(s, LEFT, y + high, WIDE)
        text(s, LEFT, 6.72, WIDE, .25, NOTICE, 9, GRAY)
    # 링크 색도 보고서 색에 맞춘다
    for rel in prs.slide_masters[0].part.rels.values():
        if rel.reltype.endswith("/theme"):
            rel.target_part._blob = re.sub(rb"(<a:(?:fol)?hlink><a:srgbClr val=\")[0-9A-Fa-f]{6}", rb"\g<1>" + d["main"][1:].encode(), rel.target_part.blob, flags=re.I)
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()
