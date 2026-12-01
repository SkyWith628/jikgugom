"""심사 시나리오를 MCP 서버에 직접 호출해 도구 결과를 확인한다.

사용:  python bemyagent/run_scenarios.py [MCP_URL] [--repeat N] [--dump out.md]
기본 MCP_URL 은 http://localhost:8000/mcp. MCP_API_KEY 환경변수가 있으면 X-API-Key 로 보낸다.
--repeat N: 같은 호출을 N번 반복해 결과가 바이트 단위로 같은지 확인(재실행 일관성).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent


def call(url: str, tool: str, args: dict) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": args}}).encode()
    headers = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
    if os.getenv("MCP_API_KEY"):
        headers["x-api-key"] = os.environ["MCP_API_KEY"]
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read().decode()
    res = json.loads(raw)["result"]
    text = res["content"][0]["text"] if res.get("content") else ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # 서버에 없는 도구(예: 아직 배포 전인 새 도구)나 서버 오류는 JSON 이 아닌 글로 온다.
        # 스크립트를 죽이지 말고 그 시나리오만 실패로 남긴다.
        return {"error": text or "빈 응답", "text": f"도구 오류: {text or '빈 응답'}",
                "is_error": bool(res.get("isError"))}


def check(expect: dict, results: list[dict]) -> list[str]:
    problems = []
    first = results[0] if results else {}
    joined = "\n".join(r.get("text", "") for r in results)
    if "verdict" in expect and first.get("verdict") != expect["verdict"]:
        problems.append(f"판정 {first.get('verdict')!r} != 기대 {expect['verdict']!r}")
    for s in expect.get("text_contains", []):
        if s not in joined:
            problems.append(f"text 에 {s!r} 없음")
    if "error_contains" in expect and expect["error_contains"] not in first.get("error", ""):
        problems.append(f"오류 메시지에 {expect['error_contains']!r} 없음: {first.get('error')!r}")
    if "ok" in expect and first.get("ok") != expect["ok"]:
        problems.append(f"ok {first.get('ok')!r} != 기대 {expect['ok']!r}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default="http://localhost:8000/mcp")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--dump")
    a = ap.parse_args()

    scenarios = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    failed = 0
    out = []
    for sc in scenarios:
        results, digests = [], set()
        for c in sc["calls"]:
            res = call(a.url, c["tool"], c["args"])
            results.append(res)
            for _ in range(a.repeat - 1):
                again = call(a.url, c["tool"], c["args"])
                digests.add(hashlib.sha256(json.dumps(again, sort_keys=True).encode()).hexdigest())
            digests.add(hashlib.sha256(json.dumps(res, sort_keys=True).encode()).hexdigest())
        problems = check(sc["expect"], results)
        if len(digests) > len(sc["calls"]):
            problems.append("반복 호출 결과가 다름")
        failed += bool(problems)
        mark = "OK " if not problems else "FAIL"
        print(f"[{mark}] {sc['id']:4} {sc['utterance'] or '(빈 입력)'}" + ("" if not problems else " → " + "; ".join(problems)))
        out.append(f"### {sc['id']} · {sc['utterance'] or '(빈 입력)'}\n")
        for c, r in zip(sc["calls"], results):
            out.append(f"`{c['tool']}({json.dumps(c['args'], ensure_ascii=False)})`\n\n```\n{r.get('text', '')}\n```\n")
        if not sc["calls"]:
            out.append("(도구 호출 없음)\n")
    print(f"\n{len(scenarios) - failed}/{len(scenarios)} 통과" + (f", 각 호출 {a.repeat}회 반복" if a.repeat > 1 else ""))
    if a.dump:
        Path(a.dump).write_text("\n".join(out), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
