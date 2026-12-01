"""소싱 판정 서비스 — MCP 도구가 부르는 순수 함수 계층.

[What] 기존 결정론 엔진(컴플라이언스·마진)을 감싸 "팔아도 되나, 얼마에 팔아야 남나"를 판정.
[Why]  MCP/빌더와 무관하게 테스트할 수 있어야 재실행 일관성을 증명할 수 있다.
       판정·계산·포맷은 전부 여기서 끝내고, 에이전트(LLM)는 결과를 전달만 한다.
[How]  입력: 샘플 번호 또는 사용자가 적은 상품 정보 → SourceProduct 로 정규화.
       출력: 구조화 dict + 사람이 읽는 text. 같은 입력이면 항상 같은 출력.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, InvalidOperation

from jikgugom.compliance.engine import ComplianceEngine
from jikgugom.compliance.models import ComplianceResult, CustomsType, Verdict
from jikgugom.margin.config import load_margin_config
from jikgugom.margin.engine import MarginEngine
from jikgugom.margin.models import MarginQuote
from jikgugom.models import SourceProduct
from jikgugom.samples import SAMPLE_CATALOG
from jikgugom.snapshot import SNAPSHOT

# 심사 기간에 결과가 바뀌지 않도록 환율·세율·수수료는 기준일 스냅샷(config/snapshot.yaml)으로 고정한다.
# SNAPSHOT_ID 는 규칙 파일 내용 해시라, 값이 하나라도 바뀌면 id 가 달라진다.
SNAPSHOT_DATE = SNAPSHOT.date
SNAPSHOT_ID = SNAPSHOT.snapshot_id

RECOMMEND = "추천"
CAUTION = "주의"
REJECT = "비추천"


class InputError(ValueError):
    """사용자 입력이 잘못됐을 때. message 는 그대로 사용자에게 보여 준다."""


_compliance = ComplianceEngine()
_margin_cfg = load_margin_config()


# ─────────────────────────────────────────────────────────────
# 입력 정규화
# ─────────────────────────────────────────────────────────────
def _samples() -> dict[str, SourceProduct]:
    return {f"{i}": p for i, p in enumerate(SAMPLE_CATALOG, start=1)}


def list_samples() -> dict:
    items = []
    for no, p in _samples().items():
        report = sourcing_report(sample_no=no)
        items.append({"sample_no": no, "title": p.title, "price_usd": str(p.price),
                      "category": p.category_path[-1], "verdict": report["verdict"]})
    lines = [f"샘플 상품 {len(items)}개 (기준일 {SNAPSHOT_DATE})"]
    lines += [f"{it['sample_no']}. {it['title']} | ${it['price_usd']} | {it['category']} → {it['verdict']}"
              for it in items]
    lines.append('예: "샘플 1번 소싱 판정해줘"')
    return {"snapshot_date": SNAPSHOT_DATE, "samples": items, "text": "\n".join(lines)}


def resolve_product(*, sample_no: str | int | None = None, title: str | None = None,
                    price_usd: str | float | None = None, category: str | None = None,
                    brand: str | None = None, description: str | None = None) -> SourceProduct:
    if sample_no not in (None, ""):
        key = str(sample_no).strip().lstrip("#").removesuffix("번")
        samples = _samples()
        if key not in samples:
            raise InputError(f"샘플 {sample_no}번은 없습니다. 1~{len(samples)}번 중에서 골라 주세요.")
        return samples[key]

    if not title or not str(title).strip():
        raise InputError("상품명이 비어 있습니다. 예: 상품명 'Bluetooth Speaker', 가격 49.99달러")
    try:
        price = Decimal(str(price_usd))
    except (InvalidOperation, TypeError):
        raise InputError("가격을 숫자(달러)로 알려 주세요. 예: 49.99") from None
    if price <= 0:
        raise InputError("가격은 0보다 커야 합니다. 예: 49.99")
    return SourceProduct(
        source="user", source_id="custom", title=str(title).strip(),
        description=(description or "").strip(),
        category_path=[c for c in [(category or "").strip()] if c],
        price=price, currency="USD", image_urls=[],
        brand=(brand or None),
    )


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
    lines = [f"[통관·판매 위험] {product.title} → {d['verdict']} ({d['customs_type']})"]
    lines += [f"- {r['message']} ({r['rule_id']})" for r in d["reasons"]] or ["- 걸리는 규칙 없음"]
    d["text"] = "\n".join(lines)
    return d


def _quote(product: SourceProduct, c: ComplianceResult, channel: str,
           target_margin_pct: float | None) -> MarginQuote:
    cfg = _margin_cfg
    if target_margin_pct is not None:
        rate = Decimal(str(target_margin_pct)) / 100
        if not Decimal("0") <= rate < Decimal("0.6"):
            raise InputError("목표 마진율은 0~60% 사이로 알려 주세요.")
        cfg = replace(cfg, target_margin_rate=rate)
    if channel not in cfg.channels:
        raise InputError(f"지원 채널은 {', '.join(cfg.channels)} 입니다.")
    return MarginEngine(cfg).quote(product, c, channel=channel)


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
    lines = [f"[판매가] {product.title} ({channel}, 기준일 {SNAPSHOT_DATE}, 환율 {d['fx_rate']}원/USD)",
             f"- 권장 판매가 {d['sale_price_krw']:,}원 → 예상 이익 {d['profit_krw']:,}원 "
             f"(마진 {d['effective_margin_pct']:.1f}%)"]
    lines += [f"- {k} {v:,}원" for k, v in d["breakdown"].items()]
    d["text"] = "\n".join(lines)
    return d


def sourcing_report(*, channel: str = "naver", target_margin_pct: float | None = None,
                    market_price_krw: int | None = None, **product_args) -> dict:
    """F4 — 판정 규칙(코드):
    차단 사유가 하나라도 있으면 비추천. 주의 사유가 있거나 권장 판매가가 시장가보다 높으면 주의.
    그 외 추천.
    """
    product = resolve_product(**product_args)
    c = _compliance.evaluate(product)
    comp = _compliance_dict(c)
    reasons = [r["message"] for r in comp["reasons"]]
    quote = None

    if c.verdict is Verdict.BLOCK:
        verdict = REJECT
    else:
        quote = _quote_dict(_quote(product, c, channel, target_margin_pct))
        verdict = CAUTION if c.verdict is Verdict.REVIEW else RECOMMEND
        if market_price_krw is not None and quote["sale_price_krw"] > int(market_price_krw):
            verdict = CAUTION
            reasons.append(f"권장 판매가 {quote['sale_price_krw']:,}원이 시장가 "
                           f"{int(market_price_krw):,}원보다 높음 — 가격 경쟁력 부족")
        if not reasons:
            reasons.append(f"걸리는 통관·판매 규칙 없음, {comp['customs_type']}")

    lines = [f"[소싱 리포트] {product.title} → {verdict}  (기준일 {SNAPSHOT_DATE})"]
    lines += [f"- {r}" for r in reasons[:3]]
    if quote:
        lines.append(f"- 권장 판매가 {quote['sale_price_krw']:,}원 / 예상 이익 {quote['profit_krw']:,}원 "
                     f"(마진 {quote['effective_margin_pct']:.1f}%, {channel})")
    return {"verdict": verdict, "reasons": reasons, "compliance": comp, "quote": quote,
            "snapshot_date": SNAPSHOT_DATE, "snapshot_id": SNAPSHOT_ID, "text": "\n".join(lines)}


def draft_listing(*, channel: str = "naver", **product_args) -> dict:
    """F3 — 등록 초안. 키가 없으면 템플릿 모드(결정론), 키가 있으면 번역·LLM 사용."""
    from jikgugom.content.agent import ContentAgent
    from jikgugom.models import ChannelCategory

    product = resolve_product(**product_args)
    c = _compliance.evaluate(product)
    if c.verdict is Verdict.BLOCK:
        raise InputError("판매 차단 품목이라 등록 초안을 만들지 않습니다: "
                         + "; ".join(r.message for r in c.reasons))
    q = _quote(product, c, channel, None)
    category = ChannelCategory("TBD", " > ".join(product.category_path) or "미분류", 0.0)
    draft = ContentAgent().build(product, q, category)
    d = {"title_ko": draft.title_ko, "description_html": draft.description_html,
         "price_krw": int(draft.price_krw), "channel": channel, "snapshot_date": SNAPSHOT_DATE}
    d["text"] = (f"[등록 초안] {channel}\n- 상품명: {d['title_ko']}\n- 판매가: {d['price_krw']:,}원\n"
                 f"- 상세 설명(HTML) {len(d['description_html'])}자 생성")
    return d
