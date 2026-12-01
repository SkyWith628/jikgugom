"""MCP 소싱 판정 서비스 — 판정 규칙, 입력 오류 처리, 재실행 일관성."""

import asyncio

import pytest

from mcp_server import service as s


@pytest.mark.parametrize("no, expected", [("1", s.RECOMMEND), ("2", s.REJECT), ("4", s.REJECT)])
def test_sample_verdicts(no, expected):
    assert s.sourcing_report(sample_no=no)["verdict"] == expected


def test_sample_no_accepts_korean_suffix():
    assert s.sourcing_report(sample_no="2번")["verdict"] == s.REJECT


def test_market_price_above_quote_turns_caution():
    base = s.sourcing_report(sample_no="1")
    r = s.sourcing_report(sample_no="1", market_price_krw=base["quote"]["sale_price_krw"] - 1)
    assert r["verdict"] == s.CAUTION
    assert any("시장가" in x for x in r["reasons"])


def test_custom_product_quote_has_full_breakdown():
    q = s.quote_margin(title="Bluetooth Speaker", price_usd=49.99, category="Speakers")
    assert q["sale_price_krw"] > q["breakdown"]["최종원가"]
    assert set(q["breakdown"]) >= {"상품원가", "해외배송", "관세", "수입부가세", "최종원가"}


@pytest.mark.parametrize("kwargs", [
    {"sample_no": "99"},
    {"title": "", "price_usd": 10},
    {"title": "X", "price_usd": -10},
    {"title": "X", "price_usd": "abc"},
    {"title": "X", "price_usd": 10, "channel": "amazon"},
    {"title": "X", "price_usd": 10, "target_margin_pct": 90},
])
def test_bad_input_raises_friendly_error(kwargs):
    with pytest.raises(s.InputError):
        s.sourcing_report(**kwargs)


@pytest.mark.parametrize("kwargs", [
    {"sample_no": "1"}, {"sample_no": "2"}, {"sample_no": "4"},
    {"title": "Bluetooth Speaker", "price_usd": 49.99, "category": "Speakers"},
])
def test_rerun_is_identical(kwargs):
    """심사 기준 '테스트 시나리오 재실행 시 결과 일관성' — 3회 연속 같은 결과."""
    runs = [s.sourcing_report(**kwargs) for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]


def test_mcp_server_exposes_tools():
    from mcp_server.server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == {"list_samples", "sourcing_report", "quote_margin",
                     "check_compliance", "draft_listing"}


def test_mcp_tool_returns_error_text_instead_of_raising():
    from mcp_server.server import sourcing_report
    out = sourcing_report(sample_no="99")
    assert "error" in out and "입력을 확인" in out["text"]
