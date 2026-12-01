"""판정 근거 — 어떤 규칙에 걸렸는지와 그 규칙의 출처·확인 수준을 붙인다.

[What] rule_id(엔진이 남긴 사유 코드) → 근거 설명, 출처 URL, 확인 수준, 셀러가 확인할 곳.
[Why]  "KC 대상이라 비추천"만으로는 셀러가 결과를 믿고 반박할 수 없다. 무슨 기준이었고,
       그 기준을 어디서 얼마나 확인했는지(공식 원문인지, 추정인지)까지 보여 준다.
[How]  표는 config/rule_basis.yaml. 숫자(환율·수수료)는 costs.yaml 값을 그대로 읽어 붙여서
       규칙 값과 근거 문구가 어긋나지 않게 한다. 기준일·확인일은 스냅샷 매니페스트 값.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import yaml

from jikgugom.margin.config import MarginConfig
from jikgugom.snapshot import SNAPSHOT

BASIS_FILE = Path(__file__).resolve().parents[1] / "config" / "rule_basis.yaml"

LEVEL_KO = {
    "verified": "공식 원문 확인",
    "secondary": "비공식 자료 2곳 이상 일치",
    "estimate": "추정값",
    "internal": "직구곰 자체 기준",
}


def _load() -> dict:
    with BASIS_FILE.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    for section in ("rules", "margin"):
        for key, entry in (raw.get(section) or {}).items():
            if entry.get("level") not in LEVEL_KO:
                raise ValueError(f"rule_basis.yaml {section}.{key}: level 은 {sorted(LEVEL_KO)} 중 하나")
    return raw


_RAW = _load()
RULES: dict[str, dict] = _RAW.get("rules") or {}
MARGIN: dict[str, dict] = _RAW.get("margin") or {}


def basis_key(rule_id: str, message: str = "") -> str:
    """엔진 rule_id 를 근거 표의 키로. 전파인증은 KC 규칙 체인을 같이 쓰지만 근거가 달라 따로 둔다."""
    if rule_id == "KC_REQUIRED" and "전파" in message:
        return "KC_RADIO"
    return rule_id


def _entry(key: str, src: dict) -> dict:
    e = src[key]
    return {"key": key, "basis": e["basis"], "level": e["level"], "level_ko": LEVEL_KO[e["level"]],
            "url": e.get("url"), "check": e.get("check"),
            "snapshot_date": SNAPSHOT.date, "checked_at": SNAPSHOT.checked_at}


def for_rules(keys: list[str]) -> list[dict]:
    """근거 키 목록 → 근거 목록. 순서는 처음 나온 순서, 중복은 한 번만."""
    seen: list[str] = []
    for k in keys:
        if k not in seen:
            seen.append(k)
    return [_entry(k, RULES) for k in seen]


def _pct(rate: Decimal) -> str:
    return f"{(rate * 100).normalize():f}%"


def for_margin(cfg: MarginConfig, channel: str, *, taxed: bool) -> list[dict]:
    """판매가 계산에 쓴 값의 근거. 숫자는 설정값에서 읽는다."""
    fees = cfg.channel_fees(channel)
    out = [_entry("fx", MARGIN)]
    out[0]["basis"] = f"환율 {cfg.fx_rate_krw_per_usd:,}원/USD, {out[0]['basis']}"
    fee = _entry(f"fee_{channel}", MARGIN)
    fee["basis"] = f"수수료 {_pct(fees.sales_fee_rate + fees.payment_fee_rate)}, {fee['basis']}"
    out.append(fee)
    if taxed:
        out.append(_entry("import_vat", MARGIN))
    return out


def line(b: dict) -> str:
    """사람이 읽는 한 줄. 예: '면세 기준 ...(공식 원문 확인, 출처 https://...)'"""
    tail = [b["level_ko"]]
    if b.get("url"):
        tail.append(f"출처 {b['url']}")
    if b.get("check"):
        tail.append(f"확인처 {b['check']}")
    return f"{b['basis']} ({', '.join(tail)})"


def header() -> str:
    return f"[판정 근거] 기준일 {SNAPSHOT.date}, 규칙 값 확인일 {SNAPSHOT.checked_at}"
