"""배포된 MCP 서버 재현성 검증 — 시나리오를 N번씩 호출해 결과표(마크다운 + JSON)를 남긴다.

사용:
  python bemyagent/verify_deployment.py https://jikgugom-mcp.onrender.com/mcp
  python bemyagent/verify_deployment.py URL --repeat 3 --out bemyagent/reports
  python bemyagent/verify_deployment.py URL --wait-snapshot   # 배포가 이 커밋의 규칙으로 바뀔 때까지 기다림

[What] scenarios.json 의 T1~T8, E1~E13 을 배포 서버에 직접 호출한다(빌더 LLM 없이 도구만).
       시나리오마다 기대값 확인 + N번 호출 결과가 바이트 단위로 같은지 + 응답 시간을 잰다.
[Why]  심사 기준 "재실행 시 결과 일관성"의 증거. 결과표를 기획서·시연 영상에 그대로 쓴다.
[How]  호출·기대값 판정은 run_scenarios.py 를 재사용한다. 서버의 /health 로 기준일과
       snapshot_id(규칙 파일 해시)를 같이 찍어, 어떤 규칙 값으로 나온 결과인지 남긴다.
       종료 코드: 모두 통과 0, 하나라도 실패 1, 서버 접속 불가 2.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from run_scenarios import call, check  # noqa: E402

KST = timezone(timedelta(hours=9))


def health(mcp_url: str) -> dict:
    url = mcp_url.rstrip("/").removesuffix("/mcp") + "/health"
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode())


def local_snapshot_id() -> str | None:
    try:
        from jikgugom.snapshot import SNAPSHOT
        return SNAPSHOT.snapshot_id
    except Exception:
        return None


def wait_for_snapshot(mcp_url: str, want: str, timeout_s: int) -> dict:
    """배포가 끝나 서버의 snapshot_id 가 이 커밋의 값과 같아질 때까지 기다린다."""
    deadline = time.monotonic() + timeout_s
    last: dict = {}
    while time.monotonic() < deadline:
        try:
            last = health(mcp_url)
            if last.get("snapshot_id") == want:
                return last
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
        time.sleep(15)
    raise TimeoutError(f"{timeout_s}초 동안 서버 snapshot_id 가 {want} 로 바뀌지 않음 (마지막: {last})")


def digest(obj: dict) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def summarize(res: dict) -> str:
    if "error" in res:
        return "오류 안내: " + res["error"][:30]
    if "verdict" in res:
        return res["verdict"]
    if "ok" in res:
        return "검증 통과" if res["ok"] else f"수정 필요 {len(res.get('problems', []))}건"
    if "sale_price_krw" in res:
        return f"{res['sale_price_krw']:,}원 ({res.get('channel', '')})"
    if "samples" in res:
        return f"샘플 {len(res['samples'])}개"
    if "tags" in res:
        return f"태그 {len(res['tags'])}개"
    return (res.get("text") or "")[:40].replace("\n", " ")


def expect_label(expect: dict) -> str:
    if "verdict" in expect:
        return expect["verdict"]
    if "error_contains" in expect:
        return "오류 안내"
    if "ok" in expect:
        return "검증 " + ("통과" if expect["ok"] else "실패")
    if expect.get("text_contains"):
        return "포함: " + ", ".join(expect["text_contains"][:2])
    return "-"


def run(mcp_url: str, repeat: int) -> dict:
    scenarios = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    rows, all_times = [], []
    for sc in scenarios:
        first_results, problems, times = [], [], []
        consistent = True
        for c in sc["calls"]:
            seen = set()
            for k in range(repeat):
                t0 = time.perf_counter()
                res = call(mcp_url, c["tool"], c["args"])
                times.append((time.perf_counter() - t0) * 1000)
                seen.add(digest(res))
                if k == 0:
                    first_results.append(res)
            if len(seen) > 1:
                consistent = False
        all_times += times
        problems += check(sc["expect"], first_results)
        if not consistent:
            problems.append(f"{repeat}회 호출 결과가 다름")
        rows.append({
            "id": sc["id"], "utterance": sc["utterance"], "tools": [c["tool"] for c in sc["calls"]],
            "expect": expect_label(sc["expect"]),
            "actual": " / ".join(summarize(r) for r in first_results) or "(도구 호출 없음)",
            "consistent": consistent, "calls": len(times),
            "max_ms": round(max(times)) if times else 0,
            "digests": [digest(r)[:12] for r in first_results],
            "passed": not problems, "problems": problems,
        })
    return {"rows": rows, "times": all_times}


def render_md(meta: dict, rows: list[dict]) -> str:
    passed = sum(r["passed"] for r in rows)
    lat = meta["latency_ms"]
    lines = [
        f"# 배포 서버 재현성 검증 — {meta['run_at_kst']}",
        "",
        f"**{passed}/{len(rows)} 시나리오 통과**, 시나리오마다 같은 호출을 {meta['repeat']}번씩 "
        f"총 {meta['total_calls']}회 호출했고 "
        + ("모든 반복 결과가 같았다." if meta["all_consistent"] else "**반복 결과가 다른 시나리오가 있다.**"),
        "",
        f"- 서버: `{meta['url']}`",
        f"- 규칙 기준일 {meta['snapshot_date']}, snapshot_id `{meta['snapshot_id']}`"
        + (f" (이 커밋과 {'일치' if meta['snapshot_matches_local'] else '불일치'})"
           if meta["snapshot_matches_local"] is not None else ""),
        f"- 응답 시간: 중앙값 {lat['median']}ms, 최대 {lat['max']}ms (네트워크 포함)",
        "",
        "| ID | 발화 | 기대 | 실제 | 반복 일치 | 최대 응답 | 결과 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        utt = (r["utterance"] or "(빈 입력)").replace("|", "\\|")
        mark = "통과" if r["passed"] else "실패: " + "; ".join(r["problems"]).replace("|", "\\|")
        same = "-" if not r["calls"] else ("같음" if r["consistent"] else "다름")
        lines.append(f"| {r['id']} | {utt} | {r['expect']} | {r['actual'].replace('|', '/')} | "
                     f"{same} | {str(r['max_ms']) + 'ms' if r['calls'] else '-'} | {mark} |")
    lines += ["", "도구 호출이 없는 시나리오(E12 등)는 빌더 에이전트가 거절해야 하는 요청이라 서버 호출 없이 통과로 본다."]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default="https://jikgugom-mcp.onrender.com/mcp")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--out", default=str(HERE / "reports"), help="결과표 저장 폴더")
    ap.add_argument("--wait-snapshot", action="store_true",
                    help="서버 snapshot_id 가 이 커밋 값과 같아질 때까지 기다린 뒤 실행(배포 직후용)")
    ap.add_argument("--wait-timeout", type=int, default=900)
    a = ap.parse_args()

    local_id = local_snapshot_id()
    try:
        h = (wait_for_snapshot(a.url, local_id, a.wait_timeout)
             if a.wait_snapshot and local_id else health(a.url))
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        print(f"서버에 접속할 수 없음: {e}", file=sys.stderr)
        return 2

    result = run(a.url, a.repeat)
    rows = result["rows"]
    all_ms = result["times"]
    now = datetime.now(KST)
    meta = {
        "url": a.url, "repeat": a.repeat, "run_at_kst": now.strftime("%Y-%m-%d %H:%M KST"),
        "snapshot_date": h.get("snapshot_date"), "snapshot_id": h.get("snapshot_id"),
        "snapshot_matches_local": (h.get("snapshot_id") == local_id) if local_id else None,
        "total_calls": sum(r["calls"] for r in rows),
        "all_consistent": all(r["consistent"] for r in rows),
        "latency_ms": {"median": round(statistics.median(all_ms)) if all_ms else 0,
                       "max": round(max(all_ms, default=0))},
        "passed": sum(r["passed"] for r in rows), "total": len(rows),
    }
    md = render_md(meta, rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = "verify-" + now.strftime("%Y%m%d-%H%M")
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    (out / f"{stem}.json").write_text(json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    print(md)
    print(f"저장: {out / (stem + '.md')}")
    return 0 if meta["passed"] == meta["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
