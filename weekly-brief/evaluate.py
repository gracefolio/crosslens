"""정답표로 채점한다. 3번을 동시에 실행하고 모두 기록한다.

실행: python evaluate.py
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import agent
from config import OUTPUT


def score(result, answer):
    got = {frozenset(d["id"] for d in e["docs"] if d["id"].startswith("A")): e for e in result["events"]}
    wrong, counts = [], {"통합": 0, "변화 분류": 0, "확인 상태": 0}
    for a in answer:
        e = got.get(frozenset(a["articles"]))
        if not e:
            wrong.append(f"{a['id']}: 통합 불일치")
            continue
        counts["통합"] += 1
        for name, ok, value in (
                ("변화 분류", e["change"] == a["change"] and e["prev_id"] == a["prev"], e["change"]),
                ("확인 상태", e["status"] == a["status"], f"{e['status']} {e['log'][-2:]}")):
            counts[name] += ok
            if not ok:
                wrong.append(f"{a['id']}: {name} → {value}")
    return {"점수": counts, "전체": len(answer), "틀린 항목": wrong}


def once(_):
    try:
        result = agent.run(agent.load("articles"), agent.load("previous"), agent.load("official"))
        return {**score(result, agent.load("answer_key")), "결과": result}
    except agent.llm.LLMError as e:
        return {"실행 실패": str(e)}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with ThreadPoolExecutor(3) as pool:
        runs = list(pool.map(once, range(3)))
    OUTPUT.mkdir(exist_ok=True)
    path = OUTPUT / f"eval_{datetime.now():%m%d_%H%M%S}.json"
    path.write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
    for n, r in enumerate(runs, 1):
        print(n, {k: v for k, v in r.items() if k != "결과"})
    print("기록:", path.name)
