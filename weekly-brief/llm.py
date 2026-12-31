"""AI에게 묻는 부분. OpenAI 키가 있으면 OpenAI를, 없으면 Gemini를 쓴다. 연결 확인: python llm.py"""
import json
import os
import sys
import time

import requests

from config import FAST, MODELS

OPENAI_URL = "https://api.openai.com/v1/responses"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
KEY_NAMES = {"openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


class LLMError(Exception):
    pass


class QuotaError(LLMError):
    """충전 금액이나 사용 한도를 다 썼다."""


SPENT = set()  # 한도를 다 쓴 AI 회사. 여기에 들면 다음 회사(Gemini)로 넘어간다


def read_key(provider):
    """윈도우에 등록된 키를 읽는다. 앱을 켠 뒤에 등록한 키도 찾는다. 값은 어디에도 출력하지 않는다."""
    name = KEY_NAMES[provider]
    value = os.environ.get(name, "")
    if not value and sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                value = winreg.QueryValueEx(k, name)[0]
        except OSError:
            pass
    return value.strip()


def pick():
    """쓸 AI 회사와 키를 고른다."""
    for provider in KEY_NAMES:
        if provider not in SPENT and (key := read_key(provider)):
            return provider, key
    raise LLMError("AI 키가 없습니다. 윈도우 환경 변수에 OPENAI_API_KEY를 등록해 주세요.")


def strict(schema):
    """답의 형식을 OpenAI가 요구하는 모양으로 바꾼다."""
    out = {**schema, "type": schema["type"].lower()}
    if "properties" in schema:
        out |= {"properties": {k: strict(v) for k, v in schema["properties"].items()}, "additionalProperties": False}
    if "items" in schema:
        out["items"] = strict(schema["items"])
    return out


def post(provider, key, build, timeout=None, tries=3, best=False):
    """모델마다 최대 3번(tries) 묻는다. build(모델)은 (주소, 보낼 내용)을 돌려준다."""
    header = {"Authorization": f"Bearer {key}"} if provider == "openai" else {"x-goog-api-key": key}
    reason = ""
    for model in (MODELS if best else FAST)[provider]:
        url, body = build(model)
        for attempt in range(tries):
            try:
                r = requests.post(url, json=body, timeout=timeout or (90 if provider == "openai" else 25), headers=header)
            except requests.RequestException as e:
                reason = type(e).__name__  # 주소나 키가 섞일 수 있는 원문은 남기지 않는다
                continue
            except UnicodeError:
                raise LLMError("AI 키에 한글이나 특수문자가 섞여 있습니다. 다시 등록해 주세요.") from None
            if r.ok:
                return r.json()
            reason = f"HTTP {r.status_code}"
            if r.status_code == 401:
                raise LLMError("AI 키가 올바르지 않습니다. 복사할 때 빠진 글자가 없는지 확인해 주세요.")
            try:
                error = r.json().get("error") or {}
                code = f"{error.get('code')} {error.get('type')}"
            except (ValueError, AttributeError):
                code = ""
            if any(w in code for w in ("credit_balance", "insufficient_quota", "spend_limit", "usage_limit")):
                raise QuotaError("AI 충전 금액이나 사용 한도를 다 썼습니다.")
            if r.status_code not in (429, 500, 502, 503):
                break
            if attempt < tries - 1:
                time.sleep(2 + attempt * 3)
    raise LLMError(f"AI 응답을 받지 못했습니다 ({reason}).")


def openai_body(model, prompt, system, **extra):
    # store=False: 보낸 내용을 OpenAI 대화 기록으로 저장하지 않게 한다
    return {"model": model, "instructions": system, "input": prompt, "store": False,
            "reasoning": {"effort": "low"}, **extra}


def gemini_body(prompt, system, config=None, **extra):
    return {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, **(config or {})}, **extra}


def answer_format(schema):
    # OpenAI는 목록만 단독으로 답하지 못하므로 result라는 이름으로 한 번 감싼다
    wrapped = {"type": "object", "properties": {"result": strict(schema)}, "required": ["result"], "additionalProperties": False}
    return {"format": {"type": "json_schema", "name": "answer", "schema": wrapped, "strict": True}}


def read_answer(data):
    texts = ["".join(c.get("text", "") for c in item["content"]) for item in data["output"] if item["type"] == "message"]
    return json.loads(texts[-1])["result"]


def online():
    """AI 서버에 닿는지 5초 안에 확인한다. 인터넷이 끊겼을 때 몇 분씩 기다리지 않게 한다."""
    try:
        requests.head("https://api.openai.com" if read_key("openai") else "https://generativelanguage.googleapis.com", timeout=5)
        return True
    except requests.RequestException:
        return False


def can_search():
    """웹 검색은 OpenAI 키가 있고 한도가 남았을 때만 쓸 수 있다."""
    return "openai" not in SPENT and bool(read_key("openai"))


def search(prompt, system, schema):
    """웹을 검색하고 답한다. 반환값: (답, 검색이 실제로 본 주소 목록). 검색 1회마다 약 1센트가 든다."""
    key = read_key("openai")
    if not key:
        raise LLMError("웹 검색에는 OPENAI_API_KEY가 필요합니다.")
    try:
        data = post("openai", key, lambda m: (OPENAI_URL, openai_body(
            m, prompt, system, text=answer_format(schema), tools=[{"type": "web_search", "search_context_size": "medium"}],
            tool_choice="required", max_tool_calls=4, include=["web_search_call.action.sources"])), timeout=80, tries=1)
    except QuotaError:
        SPENT.add("openai")
        raise
    try:
        urls = [s["url"] for item in data["output"] if item["type"] == "web_search_call"
                for s in (item.get("action") or {}).get("sources") or [] if s.get("url")]
        return read_answer(data), urls
    except (KeyError, IndexError, TypeError, ValueError):
        raise LLMError("검색 결과를 읽지 못했습니다.") from None


def fallback(work):
    """한도를 다 쓴 회사가 있으면 표시해 두고 다음 회사로 한 번 더 해 본다. OpenAI 한도가 끝나면 Gemini로 넘어간다."""
    def run(*args, **more):
        while True:
            provider, key = pick()
            try:
                return work(provider, key, *args, **more)
            except QuotaError:
                SPENT.add(provider)
                if not any(p not in SPENT and read_key(p) for p in KEY_NAMES):
                    raise
    return run


@fallback
def ask_json(provider, key, prompt, system, schema, best=False):
    """정해진 형식(schema)으로 답을 받는다. best: 글을 쓰는 단계라 좋은 모델을 쓴다."""
    try:
        if provider == "openai":
            return read_answer(post(provider, key, lambda m: (OPENAI_URL, openai_body(m, prompt, system, text=answer_format(schema))), best=best))
        data = post(provider, key, lambda m: (GEMINI_URL.format(m), gemini_body(
            prompt, system, {"responseMimeType": "application/json", "responseSchema": schema})), best=best)
        return json.loads("".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]))
    except (KeyError, IndexError, TypeError, ValueError):
        raise LLMError("AI가 약속한 형식으로 답하지 않았습니다.") from None


@fallback
def choose_tool(provider, key, prompt, system, tools):
    """AI가 도구 하나를 고르게 한다. 반환값: (도구 이름, 입력값)"""
    try:
        if provider == "openai":
            listed = [{"type": "function", "name": t["name"], "description": t["description"],
                       "parameters": strict(t["parameters"]), "strict": True} for t in tools]
            data = post(provider, key, lambda m: (OPENAI_URL, openai_body(m, prompt, system, tools=listed, tool_choice="required")))
            for item in data["output"]:
                if item["type"] == "function_call":
                    return item["name"], json.loads(item["arguments"])
        else:
            data = post(provider, key, lambda m: (GEMINI_URL.format(m), gemini_body(
                prompt, system, tools=[{"functionDeclarations": tools}], toolConfig={"functionCallingConfig": {"mode": "ANY"}})))
            for part in data["candidates"][0]["content"]["parts"]:
                if "functionCall" in part:
                    return part["functionCall"]["name"], part["functionCall"].get("args") or {}
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    raise LLMError("AI가 도구를 고르지 않았습니다.")


if __name__ == "__main__":
    try:
        print("사용할 AI:", pick()[0])
        print("연결 성공:", ask_json("한국어로 짧게 인사하세요.", "친절하게 답합니다.", {"type": "STRING"}))
    except LLMError as e:
        print("연결 실패:", e)
