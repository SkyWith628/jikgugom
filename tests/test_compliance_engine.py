"""컴플라이언스 엔진 테스트 — COMPLIANCE_FILTER.md §6 엣지 케이스 고정."""

from __future__ import annotations

from decimal import Decimal

import pytest

from jikgugom.compliance import ComplianceEngine, CustomsType, Verdict
from tests.fakes import make_source_product


@pytest.fixture(scope="module")
def engine() -> ComplianceEngine:
    return ComplianceEngine()  # 실제 rules/*.yaml 로드


def test_pass_normal_item(engine):
    p = make_source_product(
        title="Stainless Steel Water Bottle", description="500ml insulated",
        category_path=["Home", "Kitchen"], price=Decimal("12.00"), brand="Acme",
        hs_code="9617.00",
    )
    r = engine.evaluate(p)
    assert r.verdict is Verdict.PASS and r.reasons == []
    assert r.customs_type is CustomsType.LIST


def test_block_prohibited_keyword_short_circuits(engine):
    p = make_source_product(title="Prescription medicine refill",
                            category_path=["Health"], hs_code="3004.90")
    r = engine.evaluate(p)
    assert r.verdict is Verdict.BLOCK
    assert r.reasons[0].rule_id == "PROHIBITED_ITEM"
    assert len(r.reasons) == 1  # 단락: 사유 1건만


def test_block_prohibited_category(engine):
    p = make_source_product(title="Folding knife", category_path=["Weapons"])
    r = engine.evaluate(p)
    assert r.verdict is Verdict.BLOCK
    assert r.customs_type is CustomsType.PROHIBITED


def test_block_kc_required_charger(engine):
    p = make_source_product(category_path=["Electronics", "Chargers"])  # KC=block
    r = engine.evaluate(p)
    assert r.verdict is Verdict.BLOCK
    assert r.requires_kc is True
    assert r.reasons[0].rule_id == "KC_REQUIRED"


def test_block_banned_keyword_case_insensitive(engine):
    p = make_source_product(title="Pain relief patch FDA approved",
                            category_path=["Home"], hs_code="3005.10")
    r = engine.evaluate(p)
    assert r.verdict is Verdict.BLOCK
    assert r.reasons[0].rule_id == "BANNED_KEYWORD"


def test_block_counterfeit_brand(engine):
    p = make_source_product(title="Running shoes", brand="Nike",
                            category_path=["Shoes"], hs_code="6404.11")
    r = engine.evaluate(p)
    assert r.verdict is Verdict.BLOCK
    assert r.reasons[0].rule_id == "COUNTERFEIT_BRAND"


def test_review_power_bank(engine):
    p = make_source_product(title="20000mAh Power Bank",
                            category_path=["Electronics", "Power Banks"])  # KC=review
    r = engine.evaluate(p)
    assert r.verdict is Verdict.REVIEW
    assert any(x.rule_id == "KC_REQUIRED" for x in r.reasons)
    assert r.requires_kc is True


def test_review_hs_undetermined_when_taxed(engine):
    """면세 한도 초과(과세)면 HS 미상은 관세율을 몰라 원가 확정 불가 → REVIEW."""
    p = make_source_product(title="Novelty gadget thing", price=Decimal("400.00"),
                            category_path=["Misc"], hs_code=None, brand="Acme")
    r = engine.evaluate(p)
    assert r.verdict is Verdict.REVIEW
    assert any(x.rule_id == "HS_UNDETERMINED" for x in r.reasons)


def test_hs_undetermined_ignored_when_duty_free(engine):
    """면세 한도 이하면 관부가세 0 → HS를 몰라도 원가가 같으므로 검토하지 않는다."""
    p = make_source_product(title="Novelty gadget thing",
                            category_path=["Misc"], hs_code=None, brand="Acme")
    r = engine.evaluate(p)
    assert r.verdict is Verdict.PASS
    assert r.customs_type is CustomsType.LIST


def test_hs_undetermined_still_reviewed_for_import_requirement_items(engine):
    """목록통관 배제 품목(건강기능식품 등)은 면세여도 수입요건 확인을 위해 검토."""
    p = make_source_product(title="Mystery herbal blend", category_path=["Health", "Vitamins"],
                            hs_code=None, brand="Acme", price=Decimal("20"))
    r = engine.evaluate(p)
    assert r.verdict is Verdict.REVIEW
    assert any(x.rule_id == "HS_UNDETERMINED" for x in r.reasons)


def test_kc_still_applies_when_duty_free_and_hs_unknown(engine):
    """면세·HS 미상이어도 KC 판정은 그대로."""
    p = make_source_product(title="Portable power bank 10000mAh", category_path=["Misc"],
                            hs_code=None, price=Decimal("15"))
    r = engine.evaluate(p)
    assert r.verdict is not Verdict.PASS
    assert r.requires_kc is True


def test_review_over_clearance_limit(engine):
    p = make_source_product(title="Premium headphones",
                            category_path=["Headphones"], price=Decimal("350.00"))
    r = engine.evaluate(p)
    assert r.verdict is Verdict.REVIEW
    assert r.customs_type is CustomsType.GENERAL
    assert any(x.rule_id == "PRICE_OUT_OF_RANGE" for x in r.reasons)


def test_empty_inputs_do_not_crash(engine):
    p = make_source_product(title="", description="", brand=None,
                            category_path=[], hs_code=None, price=Decimal("5"))
    r = engine.evaluate(p)
    assert r.verdict in (Verdict.PASS, Verdict.REVIEW)  # 크래시 없이 판정


def test_result_invariant_block_requires_reason():
    """엔진 버그 가드: BLOCK/REVIEW인데 사유가 비면 즉시 예외."""
    from jikgugom.compliance.models import ComplianceResult

    with pytest.raises(ValueError):
        ComplianceResult(verdict=Verdict.BLOCK, reasons=[])
