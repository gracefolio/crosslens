"""OpenAI 연결 부분 테스트. 실제로 요금이 드는 호출은 하지 않는다."""
import json

import pytest

import agent
import llm


class Reply:
    def __init__(self, status, data):
        self.status_code, self.ok, self.data = status, status < 400, data

    def json(self):
        return self.data


@pytest.fixture
def openai(monkeypatch):
    sent, replies = [], []
    monkeypatch.setattr(llm, "SPENT", set())
    monkeypatch.setattr(llm, "read_key", lambda p: "test-key" if p == "openai" else "")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm.requests, "post", lambda url, json, **k: sent.append((url, json)) or replies.pop(0))
    return sent, replies


def message(value):
    return Reply(200, {"output": [{"type": "reasoning"}, {"type": "message", "content": [
        {"type": "output_text", "text": json.dumps({"result": value})}]}]})


def check_strict(schema):
    if schema["type"] == "object":
        assert schema["additionalProperties"] is False and set(schema["required"]) == set(schema["properties"])
        for v in schema["properties"].values():
            check_strict(v)
    if schema["type"] == "array":
        check_strict(schema["items"])


def test_openai_list_answer_is_unwrapped(openai):
    sent, replies = openai
    replies.append(message([{"id": "A", "ids": ["x"]}]))
    assert llm.ask_json("q", "s", agent.arr(agent.obj(id=agent.S, ids=agent.arr(agent.S)))) == [{"id": "A", "ids": ["x"]}]
    assert sent[0][0] == llm.OPENAI_URL
    check_strict(sent[0][1]["text"]["format"]["schema"])


def test_openai_tool_choice(openai):
    sent, replies = openai
    replies.append(Reply(200, {"output": [{"type": "function_call", "name": "hold", "arguments": '{"reason": "r"}'}]}))
    assert llm.choose_tool("q", "s", agent.TOOLS) == ("hold", {"reason": "r"})
    for t in sent[0][1]["tools"]:
        check_strict(t["parameters"])


def test_empty_credit_and_bad_key_stop_at_once(openai):
    sent, replies = openai
    replies += [Reply(429, {"error": {"code": "credit_balance_exhausted", "type": "insufficient_quota"}}), Reply(401, {})]
    with pytest.raises(llm.LLMError, match="충전"):
        llm.ask_json("q", "s", agent.S)
    llm.SPENT.clear()
    with pytest.raises(llm.LLMError, match="올바르지"):
        llm.ask_json("q", "s", agent.S)
    assert len(sent) == 2


def test_busy_server_is_retried(openai):
    sent, replies = openai
    replies += [Reply(429, {"error": {"code": "slow_down"}}), message("ok")]
    assert llm.ask_json("q", "s", agent.S) == "ok"


def test_spent_openai_falls_back_to_gemini(openai, monkeypatch):
    sent, replies = openai
    monkeypatch.setattr(llm, "read_key", lambda p: "test-key")
    replies += [Reply(429, {"error": {"code": "insufficient_quota"}}), Reply(200, {"candidates": [{"content": {"parts": [{"text": '"ok"'}]}}]})]
    assert llm.ask_json("q", "s", agent.S) == "ok" and "generativelanguage" in sent[1][0]
    assert not llm.can_search() and llm.pick()[0] == "gemini"  # 한도가 끝난 뒤에는 웹 검색 없이 Gemini로 계속한다
