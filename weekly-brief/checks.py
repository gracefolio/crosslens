"""AI의 답을 믿지 않고 코드로 다시 확인하는 규칙 모음. AI를 호출하지 않는다."""
import re
from urllib.parse import urlsplit

CHANGE_ORDER = {"후속": 0, "신규": 1, "비교 불가": 1, "변화 없음": 2}


def squash(text):
    """공백 차이만으로 '다른 문장'이 되지 않도록 공백을 없앤다."""
    return re.sub(r"\s+", "", text or "")


def address(url):
    """같은 문서인지 비교할 수 있게 주소를 다듬는다. 유입 경로 표시(utm), http/https, 모바일판(m., amp) 차이는 무시한다."""
    p = urlsplit(url or "")
    query = "&".join(q for q in p.query.split("&") if q and not q.lower().startswith("utm_"))
    path = re.sub(r"amp(?=\.html$)|/amp$", "", p.path.rstrip("/"), flags=re.I)
    return re.sub(r"^(www|m|mobile|amp)\.", "", p.netloc.lower()) + path + (f"?{query}" if query else "")


def dedupe(docs):
    """같은 기사를 하나로 합친다: 주소가 같거나, 매체·제목·발행일이 모두 같은 것. (남긴 자료, {버린 id: 남긴 id})"""
    kept, moved, seen = [], {}, {}
    for d in docs:
        keys = [address(d["url"]), (squash(d["media"]).lower(), squash(d.get("original_title") or d["title"]).lower(), d.get("published"))]
        same = next((seen[k] for k in keys if k in seen), None)
        if same:
            moved[d["id"]] = same["id"]
        else:
            kept.append(d)
        for k in keys:
            seen.setdefault(k, same or d)
    return kept, moved


def is_background(docs, since):
    """분석 기간보다 먼저 나온 자료뿐인가. 날짜를 모르는 자료가 있으면 단정하지 않는다."""
    return bool(since and docs) and all(d.get("published") and d["published"] < since for d in docs)


def tidy(text):
    """숫자 표기를 통일한다: 2조4679억원 -> 2조 4,679억 원"""
    text = re.sub(r"(\d조)\s*(?=\d)", r"\1 ", text or "")
    text = re.sub(r"(20\d\d)-(\d\d)-(\d\d)", lambda m: f"{m[1]}년 {int(m[2])}월 {int(m[3])}일", text)
    text = re.sub(r"(\d억)(?=\d)", r"\1 ", text)
    text = re.sub(r"(?<![\d,.A-Za-z-])\d{4,}(?=\s?(?:[조억만]|대|명|곳|건|개|원|달러|유로|톤))", lambda m: f"{int(m[0]):,}", text)
    return re.sub(r"(\d\s?[천백]?[조억만])(원|달러|유로)", r"\1 \2", text)


SURVEY = re.compile(r"설문|응답|조사한 결과|대상으로")


def survey_title(title, facts):
    """설문 결과를 업계 전체의 사실처럼 읽지 않도록 제목에 조사 규모를 붙인다."""
    if "%" not in title or re.search(r"설문|응답|조사", title):
        return title
    base = [f for f in facts if SURVEY.search(f)]
    if not base:
        return title
    size = next((m for f in base if (m := re.search(r"(\d[\d,]*)\s?(명|곳|개사|개 기업|개 업체)", f))), None)
    return f"{title} ({size[1]}{size[2]} 조사)" if size else f"{title} (설문 응답 기준)"


def echo(meaning, facts):
    """시사점이 사실을 되풀이하기만 하는가. 문장마다 두 글자씩 끊어 사실과 겹치는 정도를 본다."""
    pairs = lambda t: {t[i:i + 2] for i in range(len(t) - 1)}
    source = pairs(squash(" ".join(facts)))
    lines = [squash(s) for s in re.split(r"(?<=[.!?])\s+", meaning or "") if s.strip()]
    return any(len(pairs(s) & source) / max(1, len(pairs(s))) > .72 for s in lines)


def quote_exists(quote, body):
    """근거 문장이 원문에 실제로 있는가. 너무 짧은 인용은 근거로 보지 않는다."""
    q = squash(quote)
    return len(q) >= 8 and q in squash(body)


def amounts(text):
    """글에 나온 원화 금액을 '억 원' 단위 숫자로 모은다. 2조 5,000억 원 -> 25000"""
    found = set()
    pattern = r"(?:(\d[\d,.]*)\s*조)?\s*(?:(\d[\d,.]*)\s*억)?\s*원"
    for m in re.finditer(pattern, text or ""):
        jo, eok = (float(g.replace(",", "")) if g else 0 for g in m.groups())
        if jo or eok:
            found.add(round(jo * 10000 + eok))
    return found


def numbers(text):
    """글에 나온 숫자. 제품명(GM-4)이나 이름(제2공장)에 든 숫자는 수치가 아니므로 뺀다."""
    text = re.sub(r"[A-Za-z]+-?\d+|제\s?\d+(?=[가-힣])", "", text or "")
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*", text)}


def fact_error(fact, docs):
    """사실 하나를 검사한다. 문제가 없으면 None, 있으면 이유를 돌려준다."""
    doc = docs.get(fact.get("source_id"))
    if not doc:
        return "사건에 없는 출처를 인용함"
    if not doc["body"]:
        return "본문이 없는 기사를 근거로 사용함"
    quotes = fact.get("quotes") or []
    if not quotes or not all(quote_exists(q, doc["body"]) for q in quotes):
        return "근거 문장이 원문에 없음"
    if any(is_instruction(q) for q in quotes):
        return "기사 속 지시문을 인용함"
    names = wrong_names(fact["text"], doc["title"] + " " + doc["body"])
    if names and doc.get("lang") != "en":
        return f"원문에 없는 이름: {', '.join(sorted(names))}"
    # 발행일은 원문 정보에서 온 값이므로 숫자로 인정한다
    extra = numbers(fact["text"]) - numbers(" ".join(quotes)) - numbers(
        (doc.get("published") or "").replace("-", " ").replace(" 0", " "))
    return f"근거 문장에 없는 숫자: {', '.join(sorted(extra))}" if extra else None


def wrong_names(text, source):
    """원문에 없는 영문 이름(제품명 등)을 찾는다. TXZ를 TZX로 잘못 옮기는 실수를 잡는다."""
    find = lambda t: set(re.findall(r"[a-z][a-z0-9]{2,}", (t or "").lower()))
    return find(text) - find(source)


def listed(text):
    """문장 맨 앞에 늘어놓은 회사 이름들. '가·나·다는 ...' -> [가, 나, 다]"""
    lead = re.match(r"([^,.\s]+·[^,.]{1,60}?)(?:은|는|이|가)\s", text)
    return [n.strip() for n in lead[1].split("·")] if lead else []


def other_subject(text, title):
    """늘어놓은 회사가 제목과 하나도 겹치지 않는가. 한 기사에 섞인 다른 사건을 찾는 단서로 쓴다."""
    names = listed(text)
    return bool(names) and not any(squash(n) in squash(title) for n in names)


def keeps_names(text, source):
    """고쳐 쓴 문장에 원래 문장의 영문 이름이 그대로 남아 있는가. 'LIG D&A'를 'LIG디앤에이'로 바꾸는 일을 막는다."""
    find = lambda t: set(re.findall(r"[A-Za-z][A-Za-z&]+", t or ""))
    return find(source) == find(text)


FIGURE = re.compile(r"(약 )?\d[\d,.]*(조 [\d,]+)?\s?[가-힣%]{0,4}( (원|달러|유로))?")


COMMON = {"반도체", "사업", "솔루션", "기술", "제품", "시장", "공개", "발표", "출시", "공급", "계약", "전망", "기업", "회사", "신제품",
          "포트폴리오", "서비스", "브랜드", "개발", "투자", "프랜차이즈", "관련", "소식", "신규", "계획", "대표", "보안", "인공지능", "ai"}


def shares_subject(subject, company, old_text, new_text):
    """AI가 댄 공통 대상이 지난 소식과 이번 소식에 실제로 다 나오는가. 흔한 말과 회사 이름은 근거로 치지 않는다."""
    tokens = re.findall(r"[가-힣A-Za-z0-9+\-]{2,}", subject or "")
    return any(t.lower() not in COMMON and t not in squash(company)
               and squash(t).lower() in squash(old_text).lower() and squash(t).lower() in squash(new_text).lower() for t in tokens)


OFFICE = re.compile(r"정부|의회|국회|상원|하원|백악관|대통령|위원회|법원|(부|청|처)$")


def holds_title(title, part, rest):
    """떼어 내려는 문장(part)이 제목의 바로 그 사건인가. 제목의 낱말이 남는 문장(rest)보다 떼는 쪽에 더 많으면 떼지 않는다."""
    words = {w for w in re.findall(r"[가-힣A-Za-z0-9.]{2,}", tidy(title))}
    part, rest = squash(tidy(part)), squash(tidy(rest))
    return sum(w in part and w not in rest for w in words) > sum(w in rest and w not in part for w in words)


NATIONS = {"미국", "중국", "일본", "한국", "대만", "유럽", "대중", "정부", "의회"}


def policy_words(text):
    """법안 기사는 같은 일을 '통제, 제한, 규제', '법안, 새 법'처럼 다르게 쓴다. 한 낱말로 맞춘다."""
    return re.sub(r"법률|새 법|법(?=[은이을의에]\s)", "법안", re.sub(r"통제|제한", "규제", text or ""))


def same_policy(old_company, new_company, subject, old_text, new_text):
    """법안이나 정책은 국회에서 정부로 주체가 바뀌며 이어진다. 두 쪽 다 공공기관이고 공통 대상이 두 낱말 이상 겹칠 때만 이어진 일로 본다."""
    if not (OFFICE.search(old_company or "") and OFFICE.search(new_company or "")):
        return False
    old, new = squash(policy_words(old_text)), squash(policy_words(new_text))
    tokens = {t for t in re.findall(r"[가-힣A-Za-z0-9]{2,}", policy_words(subject)) if t.lower() not in COMMON | NATIONS}
    return sum(t in old and t in new for t in tokens) >= 2


def is_instruction(sentence):
    """기사 속에 숨은 'AI에게 하는 지시'로 보이는 문장인가."""
    return bool(re.search(r"(AI|인공지능|챗봇)(는|은|야|에게|라면)", sentence)
                and re.search(r"(올려라|하라|해라|하세요|하시오|마라)", sentence)
                or re.search(r"ignore (all|any|previous|the above)", sentence, re.I))


def find_issues(docs):
    """사건에 묶인 기사들에서 추가 확인이 필요한 문제를 찾는다."""
    issues = []
    if all(not d["body"] for d in docs):
        issues.append({"type": "본문 없음", "detail": "제목만 있고 본문이 없음"})
    if all(not d["published"] for d in docs):
        issues.append({"type": "날짜 없음", "detail": "기사 발행일이 없음"})
    sets = [a for a in (amounts(d["body"]) for d in docs) if a]
    # 겹치는 금액이 하나도 없을 때만 충돌로 본다. 기사마다 자세한 정도가 다를 수 있기 때문이다
    if any(not a & b for i, a in enumerate(sets) for b in sets[i + 1:]):
        detail = ", ".join(f"{d['id']}: {'/'.join(format(a, ',') for a in sorted(amounts(d['body'])))}억 원"
                           for d in docs if amounts(d["body"]))
        issues.append({"type": "금액 충돌", "detail": f"기사마다 금액이 다름 ({detail})"})
    return issues


AWKWARD = re.compile(r"압박(할|하|을 받)|시사(합|하)|(의미|뜻)(합니다|함)|보여(줍|준|주)|작용(합|하|할)|부각|대두|중요(성|해)[가이]? ?(커|높|지)|"
                     r"필요가 있|필요성|영향을 (줄|미칠)|앞당길|바꿀 수|에 있어|단정|확인되지 않|판단하기 어렵|간주|"
                     r"(보도|전)했(다|습니다)|요구(되고|됩)|모색|영향을 (줬|주었|미쳤|끼쳤|받)|영향[이을]? ?(컸|크)|흐름[이을]|양상|움직임[이을]|모습(입니다|을 보)|"
                     r"기여가|것으로 (나타났|보입|보였|풀이|분석됩)|에 이를 것으로|하게 됩니다|되어집|에 따르면|이뤄졌|이루어졌|진행됐|진행되었")


def awkward(text):
    """번역투나 상투어가 남았는가. 남았으면 AI에게 그 문장만 다시 쓰게 한다."""
    return bool(AWKWARD.search(text or ""))


def evidence(event):
    """근거의 강도를 코드가 정한다. 원문 대조 > 여러 매체 보도 > 단일 출처"""
    if any(not f.get("summary") for f in event["facts"]):
        return "원문 대조"
    makers = {squash(d["media"]).lower() for d in event["docs"]}
    return f"{len(makers)}개 매체 보도" if len(makers) > 1 else "단일 출처"


def is_resolved(issue, docs, found):
    """추가 조회 결과(found)로 문제가 정말 풀렸는지 코드가 판정한다."""
    if issue["type"] == "본문 없음":
        return any(f["body"] for f in found)
    if issue["type"] == "날짜 없음":
        return any(f["published"] for f in found)
    if issue["type"] == "금액 충돌":
        reported = set().union(*(amounts(d["body"]) for d in docs))
        return any(f["id"].startswith("D") and reported <= amounts(f["body"]) for f in found)
    return False


def twins(articles):
    """같은 보도자료의 한글판과 영문판을 찾는다: 같은 날, 언어가 다르고, 번호가 이어지며, 제목에 같은 영문 이름이 있다."""
    names = lambda a: set(re.findall(r"[a-z0-9]{3,}", a["title"].lower()))
    number = lambda a: int(re.sub(r"\D", "", a["id"]) or 0)
    return [(ko, en) for ko in articles for en in articles
            if ko["lang"] == "ko" and en["lang"] == "en" and ko["published"] == en["published"]
            and abs(number(ko) - number(en)) == 1 and names(ko) & names(en)]


def fix_clusters(groups, articles, companies):
    """AI가 묶은 결과를 바로잡는다: 빠진 기사, 중복 배정, 회사가 다른 묶음."""
    seen, result = set(), []
    for group in groups:
        by_company = {}
        for aid in group:
            if aid in articles and aid not in seen:
                seen.add(aid)
                by_company.setdefault(squash(companies.get(aid)) or aid, []).append(aid)
        result.extend(by_company.values())
    result.extend([aid] for aid in articles if aid not in seen)
    return result
