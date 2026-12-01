"""2026-12-01 알리 상품 20개(set3) 회귀 테스트 — 안전 12개, 위험 8개.

정답표는 측정 스레드가 서버 호출 전에 고정했다. 서버 91b65eb03389 에서 16/20(놓침 0, 오탐 4)이었고,
이 세트로 분류표·상표 목록을 넓혔으므로 이후 숫자는 독립 측정이 아니다(독립 검증은 set4).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_server import service as s

D = Path(__file__).parent / "data"
KEY = {it["no"]: it for it in json.loads((D / "aliexpress_set3_answer_key.json").read_text("utf-8"))["items"]}
INPUTS = {it["no"]: it for it in json.loads((D / "aliexpress_set3_inputs.json").read_text("utf-8"))["items"]}

RISK_RULES = {
    "KC_ELEC": {"KC_ELECTRIC", "KC_REQUIRED"}, "BATTERY": {"KC_ELECTRIC", "KC_REQUIRED"},
    "KC_KIDS": {"KC_KIDS", "KC_REQUIRED"}, "RADIO": {"KC_REQUIRED"},
    "FOOD": {"IMPORT_FOOD"}, "BRAND": {"COUNTERFEIT_BRAND", "BRAND_CHECK", "BRAND_AMBIGUOUS"},
}


def _args(no):
    it = INPUTS[no]
    return {k: it[k] for k in ("title", "price_usd", "brand") if it.get(k) is not None}


@pytest.mark.parametrize("no", sorted(KEY))
def test_set3_verdict_in_accept(no):
    assert s.sourcing_report(**_args(no))["verdict"] in KEY[no]["accept"]


@pytest.mark.parametrize("no", sorted(n for n, k in KEY.items() if k["risks"]))
def test_set3_every_risk_is_named(no):
    """위험이 둘 이상이어도(예: 캐릭터 머그 = 상표 + 식기) 모두 사유로 보여야 한다."""
    ids = {r["rule_id"] for r in s.check_compliance(**_args(no))["reasons"]}
    for tag in KEY[no]["risks"]:
        assert ids & RISK_RULES[tag], (tag, ids)
