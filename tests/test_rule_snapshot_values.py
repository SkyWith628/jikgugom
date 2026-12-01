"""2026-12-01 규칙 값 검증 반영 테스트 — 면세 한도 분기, 통화 환산, 어린이제품 KC, 관세율, 스냅샷 id."""

from __future__ import annotations

from decimal import Decimal

import pytest

from jikgugom.compliance import ComplianceEngine, CustomsType, Verdict
from jikgugom.compliance.models import ComplianceResult, Reason
from jikgugom.margin import MarginEngine
from jikgugom.margin.config import load_margin_config
from jikgugom.snapshot import load_snapshot
from tests.fakes import make_source_product


@pytest.fixture(scope="module")
def engine() -> ComplianceEngine:
    return ComplianceEngine()


def _bottle(**over):
    base = dict(title="Stainless Steel Water Bottle", description="insulated",
                category_path=["Home", "Kitchen"], hs_code="9617.00")
    base.update(over)
    return make_source_product(**base)


# ── 면세 한도: 미국발 특송 200, 그 외 150 ─────────────────────
def test_us_source_gets_200_limit(engine):
    r = engine.evaluate(_bottle(source="amazon", price=Decimal("180")))
    assert r.customs_type is CustomsType.LIST


def test_cn_source_keeps_150_limit(engine):
    r = engine.evaluate(_bottle(source="aliexpress", price=Decimal("180")))
    assert r.customs_type is CustomsType.GENERAL
    assert any("150" in x.message for x in r.reasons)


def test_ship_from_attribute_overrides_source(engine):
    r = engine.evaluate(_bottle(source="aliexpress", price=Decimal("180"),
                                attributes={"ship_from": "US"}))
    assert r.customs_type is CustomsType.LIST


def test_list_clearance_excluded_category_uses_150_even_from_us(engine):
    p = _bottle(source="amazon", price=Decimal("180"),
                category_path=["Health", "Health Supplements"], hs_code="2106.90")
    assert engine.evaluate(p).customs_type is CustomsType.GENERAL


def test_excluded_category_under_150_is_still_duty_free(engine):
    p = _bottle(source="amazon", price=Decimal("90"),
                category_path=["Health", "Health Supplements"], hs_code="2106.90")
    assert engine.evaluate(p).customs_type is CustomsType.LIST


def test_customs_type_for_defaults_to_150_without_ship_from(engine):
    assert engine.customs_type_for(Decimal("180"), "USD") is CustomsType.GENERAL
    assert engine.customs_type_for(Decimal("180"), "USD", ship_from="US") is CustomsType.LIST


# ── 통화 환산: USD 외 통화도 면세 판정 ────────────────────────
def test_cny_price_is_converted_not_forced_taxable(engine):
    r = engine.evaluate(_bottle(source="aliexpress", price=Decimal("100"), currency="CNY"))
    assert r.customs_type is CustomsType.LIST
    assert r.verdict is Verdict.PASS


def test_unknown_currency_flags_review(engine):
    r = engine.evaluate(_bottle(price=Decimal("10"), currency="XYZ"))
    assert r.customs_type is CustomsType.GENERAL
    assert r.verdict is Verdict.REVIEW
    assert any(x.rule_id == "CURRENCY_UNKNOWN" for x in r.reasons)


# ── 어린이제품 KC ──────────────────────────────────────────
def test_toys_require_kc_review(engine):
    p = make_source_product(title="Wooden Puzzle Blocks", description="for kids",
                            category_path=["Toys & Games", "Toys"], price=Decimal("15"),
                            hs_code="9503.00")
    r = engine.evaluate(p)
    assert r.verdict is Verdict.REVIEW
    assert r.requires_kc is True


# ── 관세율: 접두어 매칭, 과세가격은 버퍼 없이 ────────────────
def test_duty_rate_prefix_match():
    cfg = load_margin_config()
    assert cfg.duty_rate("6404.11") == Decimal("0.13")   # 운동화
    assert cfg.duty_rate("6109.10") == Decimal("0.13")   # 티셔츠
    assert cfg.duty_rate("4202.22") == Decimal("0.08")   # 핸드백
    assert cfg.duty_rate("9999.99") == cfg.default_duty_rate


def test_dutiable_value_excludes_fx_buffer():
    cfg = load_margin_config()
    p = make_source_product(price=Decimal("300"), hs_code="6109.10")
    comp =ComplianceResult(Verdict.REVIEW, [Reason("X", "x")],
                            customs_type=CustomsType.GENERAL, hs_code="6109.10")
    q = MarginEngine(cfg).quote(p, comp, fx_rate=Decimal("1400"))
    dutiable = Decimal("300") * Decimal("1400") + cfg.intl_shipping_krw
    assert abs(q.breakdown.duty_krw - dutiable * Decimal("0.13")) <= 1


def test_naver_fees_match_2025_reform():
    fees = load_margin_config().channel_fees("naver")
    assert fees.sales_fee_rate == Decimal("0.03")
    assert fees.payment_fee_rate == Decimal("0.0363")


# ── 스냅샷 id: 같은 파일이면 같은 id ──────────────────────────
def test_snapshot_id_is_deterministic():
    a, b = load_snapshot(), load_snapshot()
    assert a.snapshot_id == b.snapshot_id
    assert a.snapshot_id.startswith(a.date)
