"""2026-12-01 알리익스프레스 실제 상품 20개 회귀 테스트.

측정 문서: https://claude.ai/artifact/FMsc9sBF7eLWu8tx7gWQ4F (판정 오류 목록)
입력은 측정 때와 같다: 한국어 번역 제목 그대로, price_usd = 원화/1380, brand 는 제목 맨 앞 브랜드만.
기대값은 공개 자료로 다시 판정한 결과(오류 8건 수정 후).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_server import service as s

DATA = json.loads((Path(__file__).parent / "data" / "aliexpress_real_20.json").read_text("utf-8"))
PRODUCTS = DATA["products"]

# 번호: (기대 판정, 반드시 걸려야 하는 rule_id 들)
EXPECTED = {
    1: ("비추천", {"KC_REQUIRED"}),                  # 충전기
    2: ("주의", {"KC_REQUIRED"}),                    # 보조배터리('외부 충전기' 표기에도 충전기로 오분류 안 함)
    3: ("비추천", {"COUNTERFEIT_BRAND"}),            # SONY 표기 보조배터리
    4: ("주의", {"KC_REQUIRED"}),                    # 블루투스 이어폰(전파)
    5: ("주의", {"KC_REQUIRED"}),                    # 블루투스 키보드(전파)
    6: ("주의", {"BRAND_AMBIGUOUS", "KC_REQUIRED"}), # '샤오미' 스마트워치
    7: ("주의", {"KC_REQUIRED"}),                    # LED 캠핑 랜턴
    8: ("주의", {"KC_REQUIRED"}),                    # RC카(어린이제품 + 2.4G 전파)
    9: ("주의", {"KC_REQUIRED"}),                    # 빌딩 블록
    10: ("비추천", {"COUNTERFEIT_BRAND"}),           # 디즈니 인형
    11: ("비추천", {"COUNTERFEIT_BRAND"}),           # 포켓몬 슬리브
    12: ("주의", {"IMPORT_FOOD"}),                   # 식품 등급 실리콘 조리도구
    13: ("주의", {"KC_ELECTRIC", "IMPORT_FOOD"}),    # 전기 주전자
    14: ("주의", {"KC_ELECTRIC"}),                   # 헤어드라이어 220V
    15: ("비추천", {"KC_REQUIRED"}),                 # 전기 담요
    16: ("추천", set()),                             # 티셔츠
    17: ("추천", set()),                             # 러닝화
    18: ("주의", {"IMPORT_FOOD"}),                   # 비타민C
    19: ("주의", {"IMPORT_FOOD"}),                   # 누가크래커
    20: ("주의", {"PRICE_OUT_OF_RANGE"}),            # 3D 프린터(면세 한도 초과)
}


def _args(row):
    _pid, title, krw, brand = row
    return dict(title=title, price_usd=round(krw / 1380, 2), brand=brand)


@pytest.mark.parametrize("no", sorted(EXPECTED))
def test_real_product_verdict(no):
    args = _args(PRODUCTS[no - 1])
    verdict, must = EXPECTED[no]
    assert s.sourcing_report(**args)["verdict"] == verdict
    ids = {r["rule_id"] for r in s.check_compliance(**args)["reasons"]}
    assert must <= ids
    if verdict == "비추천":   # 차단 사유가 맨 앞
        first = s.check_compliance(**args)["reasons"][0]["rule_id"]
        assert first in must


def test_power_bank_hs_not_charger():
    for no in (2, 3):
        assert s.check_compliance(**_args(PRODUCTS[no - 1]))["hs_code"] == "8507.60"


def test_rc_car_also_flags_radio():
    msgs = " ".join(r["message"] for r in s.check_compliance(**_args(PRODUCTS[7]))["reasons"])
    assert "전파" in msgs and "장난감" in msgs


def test_food_rules_do_not_mark_kc():
    assert s.check_compliance(**_args(PRODUCTS[18]))["requires_kc"] is False
