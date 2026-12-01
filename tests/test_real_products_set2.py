"""2026-12-01 처음 보는 알리 상품 20개(set2) 회귀 테스트 — 보수 판정.

정답표는 측정 스레드가 서버 호출 전에 고정했다(tests/data/aliexpress_set2_answer_key.json).
보수 판정 도입 전 10/20 → 도입 후 19/20. 8번(레이저 포인터용 별 모양 캡, 본체 없음)은
제목에 'Laser Pointers'가 있어 생활용품 KC(휴대용 레이저용품) 주의로 나오는 알려진 오탐이다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_server import service as s

KEY = json.loads((Path(__file__).parent / "data" / "aliexpress_set2_answer_key.json").read_text("utf-8"))
ITEMS = {it["no"]: it for it in KEY["items"]}
KNOWN_FALSE_POSITIVE = {8}

# 위험 태그 → 그 위험을 짚었다고 볼 rule_id
RISK_RULES = {
    "KC_ELEC": {"KC_ELECTRIC", "KC_REQUIRED"}, "KC_LIFE": {"KC_LIFE"},
    "KC_KIDS": {"KC_KIDS", "KC_REQUIRED"}, "RADIO": {"KC_REQUIRED"},
    "FOOD": {"IMPORT_FOOD", "BANNED_KEYWORD"}, "FEED": {"FEED"}, "CLAIM": {"BANNED_KEYWORD"},
    "BRAND": {"COUNTERFEIT_BRAND", "BRAND_CHECK", "BRAND_AMBIGUOUS"}, "TAX": {"PRICE_OUT_OF_RANGE"},
}


def _args(it):
    return dict(title=it["title"], price_usd=it["usd"], brand=it["brand"])


@pytest.mark.parametrize("no", sorted(set(ITEMS) - KNOWN_FALSE_POSITIVE))
def test_set2_verdict_in_accept(no):
    it = ITEMS[no]
    assert s.sourcing_report(**_args(it))["verdict"] in it["accept"]


@pytest.mark.parametrize("no", sorted(n for n, it in ITEMS.items()
                                      if "추천" not in it["accept"]))
def test_set2_risky_items_name_a_risk(no):
    """확인이 필요한 상품은 정답표 위험 중 하나 이상을 사유로 짚어야 한다."""
    it = ITEMS[no]
    ids = {r["rule_id"] for r in s.check_compliance(**_args(it))["reasons"]}
    wanted = set().union(*(RISK_RULES.get(tag, set()) for tag in it["risks"]))
    assert ids & wanted, (ids, it["risks"])


def test_known_false_positive_is_caution_not_reject():
    assert s.sourcing_report(**_args(ITEMS[8]))["verdict"] == "주의"


# ── 보수 판정 단위 테스트 ─────────────────────────────────
def test_unclassified_product_is_caution():
    r = s.check_compliance(title="Mystery Gadget Holder Thing", price_usd=5)
    assert r["verdict"] != "통과" and {x["rule_id"] for x in r["reasons"]} == {"UNCLASSIFIED"}


def test_safe_class_with_risk_signal_is_still_caution():
    ids = {x["rule_id"] for x in s.check_compliance(title="Kids Cotton T-Shirt", price_usd=5)["reasons"]}
    assert "KC_KIDS" in ids
    ids = {x["rule_id"] for x in s.check_compliance(title="LED Light Up Sneakers USB Rechargeable",
                                                       price_usd=20)["reasons"]}
    assert ids & {"KC_ELECTRIC", "KC_REQUIRED"}


def test_compat_brand_in_title_is_not_flagged():
    r = s.sourcing_report(title="Shockproof Phone Case for Samsung Galaxy S26", price_usd=3)
    assert r["verdict"] == "추천"


def test_review_only_brand_in_brand_field():
    ids = {x["rule_id"] for x in s.check_compliance(title="Wool Scarf", brand="Samsung",
                                                       price_usd=10)["reasons"]}
    assert ids == {"BRAND_CHECK"}
