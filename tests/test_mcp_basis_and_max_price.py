"""판정 근거(출처·확인 수준·기준일)와 최대 매입가 역산."""

from dataclasses import replace
from decimal import Decimal

import pytest
import yaml

from jikgugom.compliance.rules_loader import load_ruleset
from jikgugom.margin.engine import MarginEngine
from jikgugom.snapshot import ROOT, SNAPSHOT
from mcp_server import basis
from mcp_server import service as s


# ── 판정 근거 ────────────────────────────────────────────────
def test_every_rule_id_the_engine_emits_has_basis():
    """엔진이 남길 수 있는 rule_id 가 근거 표에 빠짐없이 있어야 한다(새 규칙을 넣고 근거를 잊지 않게)."""
    import re
    src = (ROOT / "jikgugom/compliance/engine.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'"([A-Z_]{6,})"', src))
    emitted |= {kc.rule_id for kc in s._compliance._rules.kc_categories}   # 규칙 파일의 rule_id
    assert {"PROHIBITED_ITEM", "KC_REQUIRED", "PRICE_OUT_OF_RANGE", "IMPORT_FOOD"} <= emitted
    assert emitted <= set(basis.RULES), emitted - set(basis.RULES)
    assert {"KC_RADIO", "DUTY_FREE", "MARKET_PRICE"} <= set(basis.RULES)


def test_every_channel_has_fee_basis():
    assert {f"fee_{ch}" for ch in s._margin_cfg.channels} <= set(basis.MARGIN)


def test_verified_basis_always_carries_url():
    for key, e in {**basis.RULES, **basis.MARGIN}.items():
        if e["level"] == "verified":
            assert str(e.get("url", "")).startswith("https://"), key


def test_basis_file_is_part_of_snapshot():
    """근거 문구를 바꾸면 snapshot_id 도 바뀌어야 한다."""
    assert "config/rule_basis.yaml" in SNAPSHOT.files


def test_unknown_level_fails_fast(tmp_path, monkeypatch):
    bad = tmp_path / "rule_basis.yaml"
    bad.write_text(yaml.safe_dump({"rules": {"X": {"basis": "x", "level": "maybe"}}}), encoding="utf-8")
    monkeypatch.setattr(basis, "BASIS_FILE", bad)
    with pytest.raises(ValueError):
        basis._load()


@pytest.mark.parametrize("no, key", [
    ("2", "KC_REQUIRED"),          # 충전기 차단
    ("6", "KC_REQUIRED"),          # 보조배터리 주의
    ("7", "PRICE_OUT_OF_RANGE"),   # 면세 한도 초과
    ("1", "DUTY_FREE"),            # 걸리는 규칙 없음 → 면세 기준이 근거
])
def test_report_basis_matches_rule(no, key):
    r = s.sourcing_report(sample_no=no)
    keys = [b["key"] for b in r["basis"]]
    assert key in keys
    assert "근거(기준일 " + SNAPSHOT.date in r["text"]
    assert all(b["snapshot_date"] == SNAPSHOT.date and b["checked_at"] == SNAPSHOT.checked_at
               for b in r["basis"])


def test_radio_rule_gets_its_own_basis():
    r = s.check_compliance(title="Bluetooth Speaker", price_usd=30)
    keys = [b["key"] for b in r["basis"]]
    assert "KC_RADIO" in keys and "국립전파연구원" in r["text"]


def test_blocked_item_has_no_duty_free_or_margin_basis():
    r = s.sourcing_report(sample_no="2")
    assert [b["key"] for b in r["basis"]] == ["KC_REQUIRED"]


def test_margin_basis_reads_numbers_from_config():
    """환율·수수료 근거 문구의 숫자는 costs.yaml 값과 같아야 한다(값만 바꾸고 문구를 잊지 않게)."""
    q = s.quote_margin(sample_no="1", channel="coupang")
    fx = next(b for b in q["basis"] if b["key"] == "fx")
    fee = next(b for b in q["basis"] if b["key"] == "fee_coupang")
    assert f"{s._margin_cfg.fx_rate_krw_per_usd:,}원/USD" in fx["basis"]
    assert "11.88%" in fee["basis"]
    assert fx["level_ko"] == "공식 원문 확인"


def test_import_vat_basis_only_when_taxed():
    assert "import_vat" not in [b["key"] for b in s.quote_margin(sample_no="1")["basis"]]
    assert "import_vat" in [b["key"] for b in s.quote_margin(sample_no="7")["basis"]]


def test_estimate_level_is_shown_to_seller():
    """추정값은 추정이라고 그대로 보여 준다(공식 값처럼 보이게 하지 않음)."""
    assert "추정값" in s.quote_margin(sample_no="1", channel="coupang")["text"]


# ── 최대 매입가 ──────────────────────────────────────────────
def _margin_at(product_args, usd, sale, channel="naver"):
    p = replace(s.resolve_product(**product_args, require_price=False), price=Decimal(usd))
    c = s._compliance.evaluate(p)
    return MarginEngine(s._margin_cfg).profit_at(Decimal(sale), p, c, channel=channel).margin_rate


@pytest.mark.parametrize("args, sale, channel", [
    ({"sample_no": "1"}, 56900, "naver"),
    ({"sample_no": "1"}, 80000, "coupang"),
    ({"title": "Mechanical keyboard"}, 500000, "naver"),     # 면세 한도 초과 구간
    ({"title": "Desk lamp", "price_usd": 40}, 120000, "naver"),
])
def test_max_buy_price_is_the_highest_price_meeting_target(args, sale, channel):
    r = s.max_buy_price(sale_price_krw=sale, channel=channel, **args)
    top = Decimal(r["max_price_usd"])
    target = Decimal("0.25")
    assert _margin_at(args, top, sale, channel) >= target
    assert _margin_at(args, top + Decimal("0.01"), sale, channel) < target


def test_quote_and_max_price_agree():
    """권장 판매가로 역산하면 지금 가격이 상한 안에 들어와야 한다."""
    q = s.quote_margin(sample_no="3")
    r = s.max_buy_price(sale_price_krw=q["sale_price_krw"], sample_no="3")
    assert Decimal(r["max_price_usd"]) >= Decimal(r["current_price_usd"])
    assert Decimal(r["headroom_usd"]) >= 0


def test_duty_free_limit_caps_max_price():
    r = s.max_buy_price(sale_price_krw=360000, sample_no="1")
    limit = load_ruleset().duty_free_limit_usd
    assert Decimal(r["max_price_usd"]) == Decimal(limit) and r["duty_free_cap"]
    assert "면세 한도에 걸려" in r["text"]


def test_sale_price_too_low_says_impossible():
    r = s.max_buy_price(sale_price_krw=12000, title="Phone case")
    assert r["max_price_usd"] is None
    assert "목표 마진을 낼 수 없습니다" in r["text"]


def test_higher_target_margin_lowers_max_price():
    lo = s.max_buy_price(sale_price_krw=60000, sample_no="1", target_margin_pct=10)
    hi = s.max_buy_price(sale_price_krw=60000, sample_no="1", target_margin_pct=30)
    assert Decimal(lo["max_price_usd"]) > Decimal(hi["max_price_usd"])


def test_current_price_over_limit_is_flagged():
    r = s.max_buy_price(sale_price_krw=60000, title="블루투스 스피커", price_usd=49.99, channel="쿠팡")
    assert Decimal(r["headroom_usd"]) < 0 and "목표 마진을 못 맞춥니다" in r["text"]
    assert "전파인증" in r["text"]                 # 함께 볼 위험도 같이 보여 준다


def test_blocked_item_refuses_max_price():
    with pytest.raises(s.InputError):
        s.max_buy_price(sale_price_krw=50000, sample_no="2")


@pytest.mark.parametrize("kwargs", [
    {"sale_price_krw": 0, "sample_no": "1"},
    {"sale_price_krw": -5000, "sample_no": "1"},
    {"sale_price_krw": "abc", "sample_no": "1"},
    {"sale_price_krw": True, "sample_no": "1"},
    {"sale_price_krw": 10**12, "sample_no": "1"},
    {"sale_price_krw": 50000, "sample_no": "1", "target_margin_pct": 90},
    {"sale_price_krw": 50000, "sample_no": "1", "channel": "amazon"},
    {"sale_price_krw": 50000, "title": ""},
])
def test_max_buy_price_bad_input(kwargs):
    with pytest.raises(s.InputError):
        s.max_buy_price(**kwargs)


def test_sale_price_accepts_comma_and_won():
    a = s.max_buy_price(sale_price_krw="56,900원", sample_no="1")
    b = s.max_buy_price(sale_price_krw=56900, sample_no="1")
    assert a == b


@pytest.mark.parametrize("kwargs", [
    {"sale_price_krw": 56900, "sample_no": "1"},
    {"sale_price_krw": 500000, "title": "Mechanical keyboard", "channel": "coupang"},
    {"sale_price_krw": 12000, "title": "Phone case"},
])
def test_max_buy_price_rerun_is_identical(kwargs):
    runs = [s.max_buy_price(**kwargs) for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]


def test_report_with_low_market_price_tells_max_buy_price():
    base = s.sourcing_report(sample_no="1")["quote"]["sale_price_krw"]
    r = s.sourcing_report(sample_no="1", market_price_krw=base - 3000)
    mb = s.max_buy_price(sale_price_krw=base - 3000, sample_no="1")
    assert r["quote"]["max_buy_price_usd_at_market"] == mb["max_price_usd"]
    assert f"{mb['max_price_usd']}달러 이하" in r["text"]


def test_report_rejects_bad_market_price():
    with pytest.raises(s.InputError):
        s.sourcing_report(sample_no="1", market_price_krw="abc")


def test_mcp_tool_wraps_max_buy_price_errors():
    from mcp_server.server import max_buy_price
    out = max_buy_price(sale_price_krw=0, sample_no="1")
    assert "error" in out and "입력을 확인" in out["text"]
