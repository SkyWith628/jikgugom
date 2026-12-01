"""컴플라이언스 엔진 — 룰 체인 + 단락 평가로 PASS/BLOCK/REVIEW 판정.

[What] SourceProduct → ComplianceResult (통관·인증 적합성).
[Why]  돈 직결 구간이라 LLM이 아닌 결정론 규칙으로 — 재현·감사 가능.
[How]  치명적 BLOCK은 단락 평가(즉시 종료), REVIEW/PASS는 사유 전체 수집.
       사기탐지·KYC 필터의 표준 패턴.
"""

from __future__ import annotations

from decimal import Decimal

from jikgugom.compliance.hs_classifier import HSClassifier
from jikgugom.compliance.models import (
    ComplianceResult,
    CustomsType,
    Reason,
    Verdict,
)
from jikgugom.compliance.rules_loader import RuleSet, load_ruleset
from jikgugom.models import SourceProduct


class ComplianceEngine:
    def __init__(self, rules: RuleSet | None = None, hs: HSClassifier | None = None) -> None:
        self._rules = rules or load_ruleset()
        self._hs = hs or HSClassifier(self._rules.hs_map)

    def evaluate(self, product: SourceProduct) -> ComplianceResult:
        text = f"{product.title or ''} {product.description or ''}"
        text_low = text.lower()
        path = product.category_path or []
        hs_code, hs_verdict = self._hs.classify(product)

        # ── 1. 통관 금지 (단락 BLOCK) ─────────────────────────
        for cat in self._rules.prohibited_categories:
            if cat in path:
                return self._block("PROHIBITED_ITEM",
                                   f"통관 금지 카테고리: {cat}", hs_code,
                                   CustomsType.PROHIBITED)
        for kw in self._rules.prohibited_keywords:
            if kw in text_low:
                return self._block("PROHIBITED_ITEM",
                                   f"통관 금지 품목 추정 키워드: {kw}", hs_code,
                                   CustomsType.PROHIBITED)

        # ── 2. 금지어 정규식 (단락 BLOCK) ─────────────────────
        for bp in self._rules.banned_patterns:
            if bp.regex.search(text):
                return self._block("BANNED_KEYWORD", bp.message, hs_code,
                                   self._customs_type(product))

        # ── 3. 짝퉁 위험 브랜드 (단락 BLOCK) ──────────────────
        brand_hay = f"{product.brand or ''} {product.title or ''}".lower()
        for brand in self._rules.counterfeit_brands:
            if brand.lower() in brand_hay:
                return self._block("COUNTERFEIT_BRAND",
                                   f"짝퉁/라이선스 위험 브랜드: {brand}", hs_code,
                                   self._customs_type(product))

        # ── 4. KC 인증 필요 ───────────────────────────────────
        reasons: list[Reason] = []
        requires_kc = False
        for kc in self._rules.kc_categories:
            if kc.match in path:
                requires_kc = True
                if kc.verdict == "block":
                    return self._block("KC_REQUIRED", kc.message, hs_code,
                                       self._customs_type(product), requires_kc=True)
                reasons.append(Reason("KC_REQUIRED", kc.message))

        # ── 5. 면세 한도 초과 (과세) → REVIEW ────────────────
        customs_type = self._customs_type(product)
        if self.to_usd(product.price, product.currency) is None:
            reasons.append(Reason(
                "CURRENCY_UNKNOWN",
                f"통화 {product.currency} 환산 기준 없음 — 과세로 가정, 면세 여부 확인 필요",
            ))
        elif customs_type is CustomsType.GENERAL:
            limit = self.duty_free_limit_usd(self._ship_from(product), product.category_path)
            reasons.append(Reason(
                "PRICE_OUT_OF_RANGE",
                f"면세 한도(USD {limit}) 초과 — 관세·부가세 전액 과세",
            ))

        # ── 6. HS 미상 → REVIEW ──────────────────────────────
        if hs_verdict is Verdict.REVIEW:
            reasons.append(Reason("HS_UNDETERMINED", "HS코드 분류 불확실 — 관세 산정 확인 필요"))

        verdict = Verdict.REVIEW if reasons else Verdict.PASS
        return ComplianceResult(verdict, reasons, requires_kc, customs_type, hs_code)

    # ── helpers ──────────────────────────────────────────────
    def to_usd(self, price, currency: str) -> Decimal | None:
        """가격을 USD로 환산. 환산 기준이 없는 통화면 None."""
        p = price if isinstance(price, Decimal) else Decimal(str(price))
        rate = self._rules.usd_per_unit.get((currency or "").upper())
        return None if rate is None else p * rate

    def duty_free_limit_usd(self, ship_from: str | None,
                            category_path: list[str] | None = None) -> Decimal:
        """면세 한도: 미국발 특송 + 목록통관 대상이면 200, 그 외(목록통관 배제 포함) 150."""
        path = category_path or []
        excluded = any(tok in path for tok in self._rules.list_clearance_excluded)
        if (ship_from or "").upper() == "US" and not excluded:
            return self._rules.us_express_duty_free_limit_usd
        return self._rules.duty_free_limit_usd

    def customs_type_for(self, price, currency: str, *, ship_from: str | None = None,
                         category_path: list[str] | None = None) -> CustomsType:
        """가격·통화(·발송국)로 과세 여부 산정. LIST=면세 한도 이하, GENERAL=과세.

        모니터 워커가 변동가에 재적용할 수 있게 공개. ship_from 미지정이면 보수적으로 USD 150.
        """
        usd = self.to_usd(price, currency)
        if usd is not None and usd <= self.duty_free_limit_usd(ship_from, category_path):
            return CustomsType.LIST
        return CustomsType.GENERAL

    def _ship_from(self, product: SourceProduct) -> str | None:
        attr = (product.attributes or {}).get("ship_from")
        if attr:
            return str(attr).upper()
        return self._rules.ship_from_by_source.get((product.source or "").lower())

    def _customs_type(self, product: SourceProduct) -> CustomsType:
        return self.customs_type_for(product.price, product.currency,
                                     ship_from=self._ship_from(product),
                                     category_path=product.category_path)

    @staticmethod
    def _block(rule_id: str, message: str, hs_code: str | None,
               customs_type: CustomsType, *, requires_kc: bool = False) -> ComplianceResult:
        return ComplianceResult(
            verdict=Verdict.BLOCK,
            reasons=[Reason(rule_id, message)],
            requires_kc=requires_kc,
            customs_type=customs_type,
            hs_code=hs_code,
        )
