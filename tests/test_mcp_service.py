"""MCP 소싱 판정 서비스 — 판정 규칙, 입력 오류 처리, 재실행 일관성."""

import asyncio

import pytest

from mcp_server import service as s


SAMPLE_EXPECTED = {
    "1": s.CAUTION, "2": s.REJECT, "3": s.CAUTION, "4": s.REJECT, "5": s.RECOMMEND,
    "6": s.CAUTION, "7": s.CAUTION, "8": s.REJECT, "9": s.RECOMMEND, "10": s.CAUTION,
}


@pytest.mark.parametrize("no, expected", SAMPLE_EXPECTED.items())
def test_sample_verdicts(no, expected):
    """샘플 번호·판정은 기획서·시연 영상과 같아야 한다. 바꾸면 문서도 같이 바꾼다."""
    assert s.sourcing_report(sample_no=no)["verdict"] == expected


def test_list_samples_covers_all_verdicts():
    out = s.list_samples()
    assert len(out["samples"]) == 10
    assert {it["verdict"] for it in out["samples"]} == {s.RECOMMEND, s.CAUTION, s.REJECT}


@pytest.mark.parametrize("kwargs, expected, rule", [
    # 카테고리 없이 제목만 / 한국어 입력에서도 차단 규칙이 걸려야 한다
    ({"title": "USB Wall Charger 65W", "price_usd": 20}, s.REJECT, "KC"),
    ({"title": "USB 충전기 65W", "price_usd": 20, "category": "충전기"}, s.REJECT, "KC"),
    ({"title": "나이키 운동화", "price_usd": 60}, s.REJECT, "Nike"),
    ({"title": "Running shoes", "price_usd": 60, "brand": "adidas"}, s.REJECT, "Adidas"),
    ({"title": "보조 배터리 20000mAh", "price_usd": 25}, s.CAUTION, "보조배터리"),
    ({"title": "LED strip light 5m", "price_usd": 15}, s.REJECT, "LED"),
    ({"title": "Pepper spray for self defense", "price_usd": 15}, s.REJECT, "통관 금지"),
    ({"title": "처방약 케이스", "price_usd": 10}, s.REJECT, "통관 금지"),
])
def test_free_input_catches_risk(kwargs, expected, rule):
    r = s.sourcing_report(**kwargs)
    assert r["verdict"] == expected
    assert any(rule in x for x in r["reasons"])


@pytest.mark.parametrize("kwargs", [
    {"title": "Supreme quality kitchen knife", "price_usd": 20, "category": "Kitchen"},
    {"title": "medicine cabinet organizer", "price_usd": 20},
    {"title": "Nikel plated door handle", "price_usd": 20},
    {"title": "Wireless charging pad case", "price_usd": 20, "category": "Accessories"},
])
def test_free_input_no_false_block(kwargs):
    """일반 단어가 브랜드·금지어 일부와 겹친다고 비추천이 되면 안 된다."""
    assert s.sourcing_report(**kwargs)["verdict"] != s.REJECT


def test_coupang_channel_quotes_with_its_fees():
    naver = s.quote_margin(sample_no="1", channel="naver")
    coupang = s.quote_margin(sample_no="1", channel="쿠팡")
    assert coupang["channel"] == "coupang"
    assert coupang["sale_price_krw"] != naver["sale_price_krw"]


def test_draft_listing_is_complete_and_valid():
    d = s.draft_listing(sample_no="1")
    assert len(d["tags"]) == 10 and len(set(d["tags"])) == 10
    assert len(d["title_ko"]) <= 50 and "Best" not in d["title_ko"]
    assert d["checks"]["ok"], d["checks"]["problems"]
    assert "개인통관고유부호" in d["description_html"]


def test_draft_listing_ignores_llm_keys(monkeypatch):
    """키가 있어도 서버 초안은 결정론이어야 한다(LLM·번역 API 미사용)."""
    base = s.draft_listing(sample_no="3")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("DEEPL_API_KEY", "x")
    assert s.draft_listing(sample_no="3") == base


def test_validate_listing_reports_problems():
    v = s.validate_listing(title="나이키 스타일 러닝화 FDA 인증", tags="러닝화,운동화",
                           description="<p>좋아요</p>")
    assert not v["ok"]
    joined = " ".join(v["problems"])
    assert "태그" in joined and "필수 고지" in joined and "FDA" in joined and "Nike" in joined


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
    {"title": "X", "price_usd": 10, "target_margin_pct": "abc"},
    {"title": "X", "price_usd": float("nan")},
    {"title": "X", "price_usd": float("inf")},
    {"title": "X", "price_usd": 1e30},
    {"title": "X", "price_usd": None},
    {"title": "X" * 400, "price_usd": 10},
])
def test_bad_input_raises_friendly_error(kwargs):
    with pytest.raises(s.InputError):
        s.sourcing_report(**kwargs)


@pytest.mark.parametrize("kwargs", [
    {"sample_no": "1"}, {"sample_no": "2"}, {"sample_no": "4"}, {"sample_no": "6"},
    {"sample_no": "7", "channel": "coupang"},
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
                     "check_compliance", "draft_listing", "validate_listing", "max_buy_price"}


def test_mcp_tool_returns_error_text_instead_of_raising():
    from mcp_server.server import sourcing_report
    out = sourcing_report(sample_no="99")
    assert "error" in out and "입력을 확인" in out["text"]


def test_health_route_reports_ok():
    from starlette.testclient import TestClient

    from mcp_server.server import mcp
    with TestClient(mcp.streamable_http_app(stateless_http=True, json_response=True)) as c:
        r = c.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["sample_1"] == s.sourcing_report(sample_no="1")["verdict"]


def _call(client, **headers):
    return client.post("/mcp", headers={"accept": "application/json, text/event-stream", **headers},
                       json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "sourcing_report", "arguments": {"sample_no": "2"}}})


def test_no_api_key_means_open(monkeypatch):
    from starlette.testclient import TestClient

    from mcp_server.server import build_app
    monkeypatch.delenv("MCP_API_KEY", raising=False)
    with TestClient(build_app()) as c:
        r = _call(c)
    assert r.status_code == 200 and "비추천" in r.text


def test_api_key_required_when_set(monkeypatch):
    from starlette.testclient import TestClient

    from mcp_server.server import build_app
    monkeypatch.setenv("MCP_API_KEY", "secret-123")
    with TestClient(build_app()) as c:
        assert _call(c).status_code == 401
        assert _call(c, **{"x-api-key": "wrong"}).status_code == 401
        assert _call(c, **{"x-api-key": "secret-123"}).status_code == 200
        assert _call(c, authorization="Bearer secret-123").status_code == 200
        assert c.get("/health").status_code == 200


@pytest.mark.parametrize("kwargs", [
    {"title": "블루투스 스피커", "price_usd": 49.99},
    {"title": "Bluetooth Speaker", "price_usd": 49.99, "category": "Speakers"},
    {"title": "Wireless Earbuds", "price_usd": 30},
    {"title": "WiFi smart plug", "price_usd": 12},
])
def test_wireless_devices_need_radio_check(kwargs):
    """무선기기는 전파인증 확인이 필요해 '주의'. 차단은 아니다(면제 범위 미확인)."""
    r = s.sourcing_report(**kwargs)
    assert r["verdict"] == s.CAUTION
    assert any("전파" in x for x in r["reasons"])


def test_wired_keyboard_is_not_flagged_as_wireless():
    r = s.check_compliance(sample_no="7")
    assert not any("전파" in x["message"] for x in r["reasons"])


def test_sourcing_report_text_includes_cost_breakdown():
    """판정 한 번으로 원가 내역까지 보여 준다(빌더가 quote_margin 을 또 부르지 않게)."""
    r = s.sourcing_report(sample_no="1")
    assert "원가 내역" in r["text"] and "최종원가" in r["text"]
    assert "원가 내역" not in s.sourcing_report(sample_no="2")["text"]   # 비추천은 계산 안 함


def test_input_errors_are_reported_together():
    """상품명도 없고 가격도 음수면 두 가지를 한 번에 알려 준다(기획서 T8)."""
    with pytest.raises(s.InputError) as e:
        s.quote_margin(price_usd=-10)
    msg = str(e.value)
    assert "상품명이 비어" in msg and "0보다 커야" in msg


# ── 등록 초안: 확인 안 된 브랜드명은 상품명·설명에서 뺀다(판정은 그대로) ─────────
def test_listing_strips_unverified_brand_names():
    d = s.draft_listing(title="Stanley cup 887ml Insulated Tumbler w/ Foldable Straw", price_usd=16.88)
    assert "stanley" not in d["title_ko"].lower() and "Stanley" not in d["description_html"]
    assert d["removed_brands"] == ["Stanley"]
    assert any("Stanley" in w for w in d["seller_warnings"])


def test_listing_strips_brand_field_and_leading_caps_brand():
    d = s.draft_listing(title="WEST BIKING 1.2m Bicycle Security Steel Cable Lock", brand="WEST BIKING",
                        price_usd=5.5)
    assert "WEST" not in d["title_ko"] and "BIKING" not in d["description_html"]
    d = s.draft_listing(title="HOMEFISH Transparent Plastic Storage Box with Lid", price_usd=14.94)
    assert "HOMEFISH" not in d["title_ko"]


def test_listing_keeps_acronyms_and_verdict_unchanged():
    d = s.draft_listing(title="USB LED Desk Lamp", price_usd=10)
    assert d["title_ko"].startswith("USB LED") and d["removed_brands"] == []
    before = s.sourcing_report(title="Stanley cup 887ml Insulated Tumbler", price_usd=16.88)["verdict"]
    assert before == "주의"
