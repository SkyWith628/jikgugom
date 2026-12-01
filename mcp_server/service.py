"""소싱 판정 서비스 — MCP 도구가 부르는 순수 함수 계층.

[What] 기존 결정론 엔진(컴플라이언스·마진)을 감싸 "팔아도 되나, 얼마에 팔아야 남나"를 판정.
[Why]  MCP/빌더와 무관하게 테스트할 수 있어야 재실행 일관성을 증명할 수 있다.
       판정·계산·포맷은 전부 여기서 끝내고, 에이전트(LLM)는 결과를 전달만 한다.
[How]  입력: 샘플 번호 또는 사용자가 적은 상품 정보 → SourceProduct 로 정규화.
       출력: 구조화 dict + 사람이 읽는 text. 같은 입력이면 항상 같은 출력.
"""

from __future__ import annotations

import re
from dataclasses import replace
from decimal import Decimal, InvalidOperation

from jikgugom.compliance.engine import ComplianceEngine
from jikgugom.compliance.rules_loader import (load_extra_kc_categories, load_ruleset,
                                              load_safe_categories)
from jikgugom.compliance.models import ComplianceResult, CustomsType, Verdict
from jikgugom.margin.config import load_margin_config
from jikgugom.margin.engine import MarginEngine
from jikgugom.margin.models import MarginQuote
from jikgugom.models import SourceProduct
from mcp_server import basis, listing
from mcp_server.samples import SAMPLES
from jikgugom.snapshot import SNAPSHOT

# 심사 기간에 결과가 바뀌지 않도록 환율·세율·수수료는 기준일 스냅샷(config/snapshot.yaml)으로 고정한다.
# SNAPSHOT_ID 는 규칙 파일 내용 해시라, 값이 하나라도 바뀌면 id 가 달라진다.
SNAPSHOT_DATE = SNAPSHOT.date
SNAPSHOT_ID = SNAPSHOT.snapshot_id

RECOMMEND = "추천"
CAUTION = "주의"
REJECT = "비추천"


MAX_PRICE_USD = Decimal("10000")   # 구매대행 소싱 판정 범위. 이보다 비싼 입력은 오타로 본다.
MAX_TITLE_LEN = 300


class InputError(ValueError):
    """사용자 입력이 잘못됐을 때. message 는 그대로 사용자에게 보여 준다."""


def _mcp_ruleset():
    """기본 규칙 + 소싱 판정 전용 추가 규칙.

    radio.yaml(전파인증), kc_extended.yaml(전기·생활·어린이제품 KC 일반 신호, 사료),
    food.yaml(식품·식기·건강기능식품 수입요건). 그리고 보수 판정: safe_categories.yaml 의
    안전 품목으로 확인된 상품만 '추천', 분류되지 않으면 '주의'.
    """
    rules = load_ruleset()
    return replace(rules,
                   kc_categories=[*rules.kc_categories,
                                  *load_extra_kc_categories("radio.yaml"),
                                  *load_extra_kc_categories("kc_extended.yaml"),
                                  *load_extra_kc_categories("food.yaml")],
                   require_safe_class=True,
                   safe_categories=load_safe_categories())


_compliance = ComplianceEngine(_mcp_ruleset())
_margin_cfg = load_margin_config()


# ─────────────────────────────────────────────────────────────
# 입력 정규화
# ─────────────────────────────────────────────────────────────
def _samples() -> dict[str, SourceProduct]:
    return {f"{i}": p for i, p in enumerate(SAMPLES, start=1)}


def list_samples() -> dict:
    items = []
    for no, p in _samples().items():
        report = sourcing_report(sample_no=no)
        items.append({"sample_no": no, "title": p.title, "price_usd": str(p.price),
                      "category": p.category_path[-1], "verdict": report["verdict"]})
    lines = [f"샘플 상품 {len(items)}개 (기준일 {SNAPSHOT_DATE})"]
    lines += [f"{it['sample_no']}. {it['title']} (${it['price_usd']}, {it['category']}): {it['verdict']}"
              for it in items]
    counts = {v: sum(it["verdict"] == v for it in items) for v in (RECOMMEND, CAUTION, REJECT)}
    lines.append(" · ".join(f"{k} {n}개" for k, n in counts.items()))
    return {"snapshot_date": SNAPSHOT_DATE, "samples": items, "text": "\n".join(lines)}


def resolve_product(*, sample_no: str | int | None = None, title: str | None = None,
                    price_usd: str | float | None = None, category: str | None = None,
                    brand: str | None = None, description: str | None = None,
                    require_price: bool = True) -> SourceProduct:
    """require_price=False 면 가격 없이도 받는다(최대 매입가처럼 가격을 구하는 도구용, 가격은 1달러로 둠)."""
    if sample_no not in (None, ""):
        key = str(sample_no).strip().lstrip("#").removesuffix("번")
        samples = _samples()
        if key not in samples:
            raise InputError(f"샘플 {sample_no}번은 없습니다. 1~{len(samples)}번 중에서 골라 주세요.")
        return samples[key]

    # 상품명·가격 오류를 한 번에 모아 알려 준다(하나 고치고 다시 물으면 또 다른 오류가 나오지 않게).
    problems: list[str] = []
    if not title or not str(title).strip():
        problems.append("상품명이 비어 있습니다.")
    elif len(str(title)) > MAX_TITLE_LEN:
        problems.append(f"상품명이 너무 깁니다. {MAX_TITLE_LEN}자 이내로 알려 주세요.")
    price = None
    if (price_usd in (None, "") or isinstance(price_usd, bool)) and not require_price:
        price = Decimal("1")
    elif price_usd in (None, "") or isinstance(price_usd, bool):
        problems.append("가격(달러)이 없습니다.")
    else:
        try:
            price = Decimal(str(price_usd).strip().lstrip("$").replace(",", ""))
        except (InvalidOperation, TypeError, ValueError):
            price = None
        if price is None or not price.is_finite():
            problems.append("가격은 숫자(달러)로 알려 주세요.")
            price = None
        elif price <= 0:
            problems.append("가격은 0보다 커야 합니다.")
        elif price > MAX_PRICE_USD:
            problems.append(f"가격이 {MAX_PRICE_USD:,}달러를 넘습니다. 금액을 다시 확인해 주세요.")
    if problems:
        raise InputError(" ".join(problems) + " 예: 상품명 'Bluetooth Speaker', 가격 49.99달러")
    price = price.quantize(Decimal("0.01"))
    return SourceProduct(
        source="user", source_id="custom", title=str(title).strip(),
        description=(description or "").strip(),
        category_path=[c for c in [(category or "").strip()] if c],
        price=price, currency="USD", image_urls=[],
        brand=(brand or None),
    )


_CHANNEL_ALIASES = {"네이버": "naver", "스마트스토어": "naver", "네이버 스마트스토어": "naver",
                    "smartstore": "naver", "쿠팡": "coupang", "coupang wing": "coupang"}


_CHANNEL_KO = {"naver": "스마트스토어", "coupang": "쿠팡"}


def _ch(channel: str) -> str:
    return _CHANNEL_KO.get(channel, channel)


def normalize_channel(channel: str | None) -> str:
    key = (channel or "naver").strip().lower()
    return _CHANNEL_ALIASES.get(key, key)


# ─────────────────────────────────────────────────────────────
# 도구 본체
# ─────────────────────────────────────────────────────────────
_CUSTOMS_KO = {CustomsType.LIST: "면세 한도 이하(관부가세 없음)", CustomsType.GENERAL: "면세 한도 초과(관부가세 과세)",
               CustomsType.PROHIBITED: "통관 금지"}
_VERDICT_KO = {Verdict.PASS: "통과", Verdict.REVIEW: "주의", Verdict.BLOCK: "차단"}


def _compliance_dict(c: ComplianceResult) -> dict:
    return {
        "verdict": _VERDICT_KO[c.verdict],
        "customs_type": _CUSTOMS_KO[c.customs_type],
        "hs_code": c.hs_code,
        "requires_kc": c.requires_kc,
        "reasons": [{"rule_id": r.rule_id, "message": r.message} for r in c.reasons],
    }


def check_compliance(**product_args) -> dict:
    product = resolve_product(**product_args)
    c = _compliance.evaluate(product)
    d = _compliance_dict(c)
    d["basis"] = _rule_basis(c)
    lines = [f"[통관·판매 위험] {product.title}: {d['verdict']}, {d['customs_type']}"]
    lines += [f"- {r['message']}" for r in d["reasons"]] or ["- 걸리는 규칙 없음"]
    lines += _basis_lines(d["basis"])
    d["text"] = "\n".join(lines)
    return d


def _target_rate(target_margin_pct: float | None) -> Decimal:
    if target_margin_pct is None:
        return _margin_cfg.target_margin_rate
    try:
        rate = Decimal(str(target_margin_pct)) / 100
    except (InvalidOperation, TypeError, ValueError):
        raise InputError("목표 마진율은 0~60 사이 숫자(%)로 알려 주세요.") from None
    if not rate.is_finite() or not Decimal("0") <= rate < Decimal("0.6"):
        raise InputError("목표 마진율은 0~60% 사이로 알려 주세요.")
    return rate


def _channel(channel: str | None) -> str:
    channel = normalize_channel(channel)
    if channel not in _margin_cfg.channels:
        raise InputError("판매 채널은 스마트스토어와 쿠팡만 계산할 수 있습니다.")
    return channel


def _quote(product: SourceProduct, c: ComplianceResult, channel: str,
           target_margin_pct: float | None) -> MarginQuote:
    cfg = replace(_margin_cfg, target_margin_rate=_target_rate(target_margin_pct))
    return MarginEngine(cfg).quote(product, c, channel=_channel(channel))


def _rule_basis(c: ComplianceResult, *, market_price: bool = False) -> list[dict]:
    """판정에 쓰인 규칙의 근거. 걸린 규칙이 없고 면세 한도 이하면 면세 기준을 근거로 단다."""
    keys = [basis.basis_key(r.rule_id, r.message) for r in c.reasons]
    if c.verdict is not Verdict.BLOCK and c.customs_type is CustomsType.LIST:
        keys.append("DUTY_FREE")
    if market_price:
        keys.append("MARKET_PRICE")
    return basis.for_rules(keys)


def _basis_lines(items: list[dict]) -> list[str]:
    return ["- 근거(기준일 " + SNAPSHOT_DATE + ", 규칙 값 확인일 " + SNAPSHOT.checked_at + "):"] + \
        [f"  · {basis.line(b)}" for b in items]


def _quote_dict(q: MarginQuote) -> dict:
    b = q.breakdown
    return {
        "channel": q.channel,
        "sale_price_krw": int(q.sale_price_krw),
        "profit_krw": int(q.profit_krw),
        "effective_margin_pct": float(q.effective_margin_rate * 100),
        "fx_rate": str(q.fx_rate),
        "breakdown": {
            "상품원가": int(b.product_cost_krw), "해외배송": int(b.intl_shipping_krw),
            "관세": int(b.duty_krw), "수입부가세": int(b.import_vat_krw),
            "국내배송": int(b.domestic_shipping_krw), "반품충당": int(b.return_reserve_krw),
            "최종원가": int(b.final_cost_krw),
        },
    }


def quote_margin(*, channel: str = "naver", target_margin_pct: float | None = None,
                 **product_args) -> dict:
    product = resolve_product(**product_args)
    c = _compliance.evaluate(product)
    if c.customs_type is CustomsType.PROHIBITED:
        raise InputError("통관 금지 품목이라 판매가를 계산하지 않습니다.")
    d = _quote_dict(_quote(product, c, channel, target_margin_pct))
    d["snapshot_date"] = SNAPSHOT_DATE
    d["basis"] = basis.for_margin(_margin_cfg, d["channel"], taxed=c.customs_type is CustomsType.GENERAL)
    lines = [f"[판매가] {product.title} ({_ch(d['channel'])}, 기준일 {SNAPSHOT_DATE}, 환율 {d['fx_rate']}원/USD)",
             f"- 권장 판매가 {d['sale_price_krw']:,}원, 예상 이익 {d['profit_krw']:,}원"
             f"(마진 {d['effective_margin_pct']:.1f}%)"]
    lines += [f"- {k} {v:,}원" for k, v in d["breakdown"].items()]
    lines += _basis_lines(d["basis"])
    d["text"] = "\n".join(lines)
    return d


def sourcing_report(*, channel: str = "naver", target_margin_pct: float | None = None,
                    market_price_krw: int | None = None, **product_args) -> dict:
    """F4 — 판정 규칙(코드):
    차단 사유가 하나라도 있으면 비추천. 주의 사유가 있거나 권장 판매가가 시장가보다 높으면 주의.
    그 외 추천.
    """
    if market_price_krw is not None:
        market_price_krw = int(_sale_price(market_price_krw, "시장가"))
    product = resolve_product(**product_args)
    c = _compliance.evaluate(product)
    comp = _compliance_dict(c)
    reasons = [r["message"] for r in comp["reasons"]]
    quote = None
    market_reason = False

    if c.verdict is Verdict.BLOCK:
        verdict = REJECT
    else:
        quote = _quote_dict(_quote(product, c, channel, target_margin_pct))
        verdict = CAUTION if c.verdict is Verdict.REVIEW else RECOMMEND
        if market_price_krw is not None and quote["sale_price_krw"] > int(market_price_krw):
            verdict = CAUTION
            market_reason = True
            reasons.append(f"권장 판매가 {quote['sale_price_krw']:,}원이 시장가 "
                           f"{int(market_price_krw):,}원보다 높아 가격 경쟁이 어려움")
        if not reasons:
            reasons.append(f"걸리는 통관·판매 규칙 없음, {comp['customs_type']}")

    lines = [f"[소싱 리포트] {product.title}: {verdict} (기준일 {SNAPSHOT_DATE})"]
    lines += [f"- {r}" for r in reasons[:3]]
    if quote:
        lines.append(f"- 권장 판매가 {quote['sale_price_krw']:,}원, 예상 이익 {quote['profit_krw']:,}원"
                     f"(마진 {quote['effective_margin_pct']:.1f}%, {_ch(quote['channel'])})")
        lines.append("- 원가 내역(환율 " + quote["fx_rate"] + "원/USD): "
                     + ", ".join(f"{k} {v:,}원" for k, v in quote["breakdown"].items()))
    if market_reason:
        # 시장가에 맞춰 팔려면 얼마 이하로 사야 하는지 같이 알려 준다.
        mb = max_buy_price(sale_price_krw=market_price_krw, channel=channel,
                           target_margin_pct=target_margin_pct, **product_args)
        quote["max_buy_price_usd_at_market"] = mb["max_price_usd"]
        lines.append(f"- 시장가 {int(market_price_krw):,}원에 팔면서 마진을 지키려면 현지 가격 "
                     f"{mb['max_price_usd']}달러 이하로 사야 함" if mb["max_price_usd"] else
                     f"- 시장가 {int(market_price_krw):,}원으로는 공짜로 사도 배송비·수수료 때문에 목표 마진이 안 나옴")
    rule_basis = _rule_basis(c, market_price=market_reason)
    lines += _basis_lines(rule_basis)
    margin_basis = (basis.for_margin(_margin_cfg, quote["channel"],
                                     taxed=c.customs_type is CustomsType.GENERAL) if quote else [])
    return {"verdict": verdict, "reasons": reasons, "compliance": comp, "quote": quote,
            "basis": rule_basis + margin_basis,
            "snapshot_date": SNAPSHOT_DATE, "snapshot_id": SNAPSHOT_ID, "text": "\n".join(lines)}


def draft_listing(*, channel: str = "naver", **product_args) -> dict:
    """F3 — 등록 초안. 서버는 결정론 템플릿만 쓴다(LLM·번역 API 호출 없음).

    문장을 다듬는 건 빌더 에이전트 몫이고, 다듬은 결과는 validate_listing 으로 다시 확인한다.
    """
    product = resolve_product(**product_args)
    c = _compliance.evaluate(product)
    if c.verdict is Verdict.BLOCK:
        raise InputError("판매 차단 품목이라 등록 초안을 만들지 않습니다: "
                         + "; ".join(r.message for r in c.reasons))
    q = _quote(product, c, channel, None)
    d = listing.build_listing(product, c, sale_price_krw=int(q.sale_price_krw), channel=q.channel,
                              brand_terms=listing.unverified_brand_terms(product, _compliance._rules))
    d["snapshot_date"] = SNAPSHOT_DATE
    d["checks"] = listing.validate_listing(_compliance, title=d["title_ko"], tags=d["tags"],
                                           description=d["description_html"])
    lines = [f"[등록 초안] {product.title} ({_ch(q.channel)}, 기준일 {SNAPSHOT_DATE})",
             f"- 상품명({len(d['title_ko'])}자): {d['title_ko']}",
             f"- 판매가: {d['price_krw']:,}원",
             f"- 태그 {len(d['tags'])}개: " + ", ".join(d["tags"]),
             "- 필수 고지:"]
    lines += [f"  · {n}" for n in d["notices"]]
    if d["seller_warnings"]:
        lines.append("- 셀러 확인 사항(상세페이지에는 넣지 않음):")
        lines += [f"  · {w}" for w in d["seller_warnings"]]
    lines.append(f"- 검증: {'통과' if d['checks']['ok'] else '수정 필요'}")
    d["text"] = "\n".join(lines)
    return d


def validate_listing(*, title: str, tags: list[str] | None = None,
                     description: str = "") -> dict:
    """F3 보조 — 다듬은 초안의 상품명 길이, 태그 10개, 필수 고지, 금지어·브랜드를 확인."""
    if isinstance(tags, str):
        tags = [t for t in re.split(r"[,#\s]+", tags) if t]
    return listing.validate_listing(_compliance, title=title, tags=tags, description=description)


MAX_SALE_PRICE_KRW = 100_000_000


def _sale_price(sale_price_krw, label: str = "판매가") -> Decimal:
    try:
        v = Decimal(str(sale_price_krw).strip().replace(",", "").removesuffix("원"))
    except (InvalidOperation, TypeError, ValueError):
        v = None
    if v is None or isinstance(sale_price_krw, bool) or not v.is_finite() or v <= 0:
        raise InputError(f"{label}(원)는 0보다 큰 숫자로 알려 주세요. 예: 39,900원이면 39900")
    if v > MAX_SALE_PRICE_KRW:
        raise InputError(f"{label}가 {MAX_SALE_PRICE_KRW:,}원을 넘습니다. 금액을 다시 확인해 주세요.")
    return v.quantize(Decimal("1"))


def max_buy_price(*, sale_price_krw, channel: str = "naver", target_margin_pct: float | None = None,
                  **product_args) -> dict:
    """목표 마진을 지키면서 살 수 있는 현지 가격 상한(달러)을 역산한다.

    판매가가 정해져 있을 때(시장가에 맞춰 팔 때) "얼마 이하로 사야 하나"에 답한다.
    면세 한도를 넘는 순간 관부가세가 붙어 원가가 뛰므로 식 하나로 풀지 않고,
    센트 단위 이분 탐색으로 마진이 목표 이상인 가장 높은 가격을 찾는다.
    가격이 오를수록 원가는 줄지 않으므로(관부가세도 계단식으로만 늘어남) 탐색 결과는 항상 같다.
    """
    sale = _sale_price(sale_price_krw)
    rate = _target_rate(target_margin_pct)
    ch = _channel(channel)
    has_price = product_args.get("sample_no") not in (None, "") or product_args.get("price_usd") not in (None, "")
    product = resolve_product(**product_args, require_price=False)
    c0 = _compliance.evaluate(product)
    if c0.verdict is Verdict.BLOCK:
        raise InputError("판매 차단 품목이라 매입가를 계산하지 않습니다: "
                         + "; ".join(r.message for r in c0.reasons))

    engine = MarginEngine(_margin_cfg)

    def check(cents: int):
        p = replace(product, price=Decimal(cents) / 100)
        c = _compliance.evaluate(p)
        return engine.profit_at(sale, p, c, channel=ch), c

    lo, hi = 0, int(MAX_PRICE_USD * 100)        # lo = 조건을 만족하는 최대 센트(0 이면 없음)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if check(mid)[0].margin_rate >= rate:
            lo = mid
        else:
            hi = mid - 1

    pct = f"{(rate * 100).normalize():f}"
    head = f"[최대 매입가] {product.title} ({_ch(ch)} {int(sale):,}원 판매, 목표 마진 {pct}%, 기준일 {SNAPSHOT_DATE})"
    d = {"channel": ch, "sale_price_krw": int(sale), "target_margin_pct": float(rate * 100),
         "fx_rate": str(_margin_cfg.fx_rate_krw_per_usd), "snapshot_date": SNAPSHOT_DATE,
         "snapshot_id": SNAPSHOT_ID}

    if lo == 0:
        at_min, _ = check(1)
        d.update(max_price_usd=None, duty_free_cap=False)
        d["basis"] = basis.for_margin(_margin_cfg, ch, taxed=False)
        lines = [head,
                 f"- 이 판매가로는 목표 마진을 낼 수 없습니다. 상품을 거의 공짜로 사도 마진이 "
                 f"{at_min.margin_rate * 100:.1f}%입니다(배송비·수수료만으로 {int(at_min.final_cost_krw):,}원).",
                 "- 판매가를 올리거나 목표 마진을 낮춰 다시 계산해 보세요."]
        lines += _basis_lines(d["basis"])
        d["text"] = "\n".join(lines)
        return d

    best, c_best = check(lo)
    max_usd = (Decimal(lo) / 100).quantize(Decimal("0.01"))
    # 바로 위 1센트에서 면세 한도를 넘어 과세로 바뀌면, 상한을 정한 건 면세 한도다.
    over = replace(product, price=max_usd + Decimal("0.01"))
    cap = (c_best.customs_type is CustomsType.LIST
           and _compliance.evaluate(over).customs_type is CustomsType.GENERAL)
    d.update(max_price_usd=str(max_usd), max_price_krw=int((max_usd * _margin_cfg.fx_rate_krw_per_usd)
                                                           .quantize(Decimal("1"))),
             profit_krw=int(best.profit_krw), effective_margin_pct=float(best.margin_rate * 100),
             customs_type=_CUSTOMS_KO[c_best.customs_type], duty_free_cap=cap)
    d["basis"] = _rule_basis(c_best) + basis.for_margin(
        _margin_cfg, ch, taxed=c_best.customs_type is CustomsType.GENERAL)

    lines = [head,
             f"- 현지 가격 {max_usd}달러(약 {d['max_price_krw']:,}원) 이하로 사야 합니다. "
             f"이 가격이면 예상 이익 {d['profit_krw']:,}원(마진 {d['effective_margin_pct']:.1f}%), "
             f"{d['customs_type']}."]
    if cap:
        lines.append(f"- 상한은 면세 한도에 걸려 있습니다. {max_usd}달러를 넘으면 관부가세가 붙어 마진이 "
                     f"목표 아래로 떨어집니다.")
    if has_price:
        cur = product.price
        gap = (max_usd - cur).quantize(Decimal("0.01"))
        d["current_price_usd"] = str(cur)
        d["headroom_usd"] = str(gap)
        lines.append(f"- 지금 가격 {cur}달러는 상한보다 {gap}달러 낮아 목표 마진을 맞출 수 있습니다."
                     if gap >= 0 else
                     f"- 지금 가격 {cur}달러는 상한보다 {-gap}달러 높아 목표 마진을 못 맞춥니다.")
    risks = [r.message for r in c_best.reasons if r.rule_id != "PRICE_OUT_OF_RANGE"]
    if risks:
        lines.append("- 함께 볼 위험: " + "; ".join(risks))
    lines += _basis_lines(d["basis"])
    d["text"] = "\n".join(lines)
    return d
