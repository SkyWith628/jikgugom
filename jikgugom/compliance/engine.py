"""컴플라이언스 엔진 — 룰 체인 + 단락 평가로 PASS/BLOCK/REVIEW 판정.

[What] SourceProduct → ComplianceResult (통관·인증 적합성).
[Why]  돈 직결 구간이라 LLM이 아닌 결정론 규칙으로 — 재현·감사 가능.
[How]  치명적 BLOCK은 단락 평가(즉시 종료), REVIEW/PASS는 사유 전체 수집.
       사기탐지·KYC 필터의 표준 패턴.
"""

from __future__ import annotations

from decimal import Decimal

from jikgugom.compliance.hs_classifier import HSClassifier
from jikgugom.compliance.matching import contains_term, first_term, normalize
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
        self._hs = hs or HSClassifier(self._rules.hs_map, keywords=self._rules.hs_keywords)

    def evaluate(self, product: SourceProduct) -> ComplianceResult:
        text = f"{product.title or ''} {product.description or ''}"
        path = product.category_path or []
        # 키워드 매칭용 문자열: 제목·설명·카테고리(사용자가 한국어로 적은 카테고리 포함)
        hay = normalize(" ".join([text, *path]))
        hay_prohibited = hay
        for phrase in self._rules.prohibited_exceptions:   # "medicine cabinet" 같은 오탐 구절 제거
            hay_prohibited = hay_prohibited.replace(phrase, " ")
        hs_code, hs_verdict = self._hs.classify(product)

        # ── 1. 통관 금지 (단락 BLOCK) ─────────────────────────
        for cat in self._rules.prohibited_categories:
            if cat in path:
                return self._block("PROHIBITED_ITEM",
                                   f"통관 금지 카테고리({cat})", hs_code,
                                   CustomsType.PROHIBITED)
        for kw in self._rules.prohibited_keywords:
            if contains_term(hay_prohibited, kw):
                return self._block("PROHIBITED_ITEM",
                                   f"통관 금지 품목으로 보임(키워드: {kw})", hs_code,
                                   CustomsType.PROHIBITED)

        # ── 2. 금지어 정규식 (단락 BLOCK) ─────────────────────
        for bp in self._rules.banned_patterns:
            if bp.regex.search(text):
                return self._block("BANNED_KEYWORD", bp.message, hs_code,
                                   self._customs_type(product))

        # ── 3. 짝퉁 위험 브랜드 (BLOCK) ───────────────────────
        # 상표·KC 차단은 바로 끝내지 않고 다른 위험 사유도 함께 모은다(예: 캐릭터 머그 → 상표 + 식기).
        # 차단 사유는 목록 맨 앞에 둔다.
        reasons: list[Reason] = []
        blocks: list[Reason] = []
        brand_field = normalize(product.brand or "")
        title_hay = normalize(product.title or "")
        for brand in self._rules.counterfeit_brands:
            in_field = first_term(brand_field, brand.terms) is not None
            if brand.review_only:
                if in_field:
                    reasons.append(Reason(
                        "BRAND_CHECK",
                        f"{brand.name} 브랜드 상품이라 정품·병행수입 여부와 상표 사용 범위 확인 필요"))
                continue
            in_title = first_term(title_hay, brand.terms) is not None
            if in_field or (in_title and not brand.ambiguous):
                if not any(b.rule_id == "COUNTERFEIT_BRAND" for b in blocks):
                    blocks.append(Reason(
                        "COUNTERFEIT_BRAND",
                        f"가품·라이선스 분쟁이 잦은 브랜드({brand.name})라 판매 위험이 큼"))
                continue
            if in_title:   # 일반 단어와 겹치는 브랜드명이 제목에만 있음 → 사람 확인
                reasons.append(Reason(
                    "BRAND_AMBIGUOUS",
                    f"상품명에 브랜드명 {brand.name}과 같은 단어가 있음. 실제 그 브랜드 상품인지 확인 필요"))

        # ── 4. KC 인증·수입요건 (식품 영업등록 등) ─────────────
        requires_kc = False
        for kc in self._rules.kc_categories:
            if not (kc.match in path or first_term(hay, kc.keywords)):
                continue
            if kc.unless and first_term(hay, kc.unless):
                continue
            requires_kc = requires_kc or kc.requires_kc
            if kc.verdict == "block":
                blocks.append(Reason(kc.rule_id, kc.message))
            else:
                reasons.append(Reason(kc.rule_id, kc.message))

        if blocks:
            # KC 차단 사유가 이미 있으면 같은 KC 계열의 주의 사유는 겹치므로 뺀다
            if any(b.rule_id.startswith("KC") for b in blocks):
                reasons = [r for r in reasons if not r.rule_id.startswith("KC")]
            return ComplianceResult(Verdict.BLOCK, [*blocks, *reasons], requires_kc,
                                    self._customs_type(product), hs_code)

        # ── 5. 면세 한도 초과 (과세) → REVIEW ────────────────
        customs_type = self._customs_type(product)
        if self.to_usd(product.price, product.currency) is None:
            reasons.append(Reason(
                "CURRENCY_UNKNOWN",
                f"{product.currency} 환산 기준이 없어 과세로 계산함. 면세 여부 확인 필요",
            ))
        elif customs_type is CustomsType.GENERAL:
            limit = self.duty_free_limit_usd(self._ship_from(product), product.category_path)
            reasons.append(Reason(
                "PRICE_OUT_OF_RANGE",
                f"면세 한도 {limit}달러를 넘어 관세·부가세가 붙음",
            ))

        # ── 6. HS 미상 → REVIEW (세율이 원가에 영향을 줄 때만) ─
        # 면세 한도 이하면 관부가세가 0이라 HS를 몰라도 원가·판매가가 같다 → 검토 불필요.
        # 단 목록통관 배제 품목(식품·건강기능식품 등)은 수입요건 확인이 필요해 면세여도 검토.
        # KC·금지·브랜드 검사는 위 단계에서 HS와 무관하게 이미 수행됐다.
        requirement_check = any(tok in path for tok in self._rules.list_clearance_excluded)
        if hs_verdict is Verdict.REVIEW and (
                customs_type is CustomsType.GENERAL or requirement_check):
            reasons.append(Reason("HS_UNDETERMINED", "HS코드가 확실하지 않아 관세율 확인 필요"))

        # ── 7. 보수 판정: 안전 품목으로 분류되지 않으면 REVIEW ──
        # 키워드 규칙은 처음 보는 표현을 놓친다. 그래서 인증·수입요건이 없다고 확인된
        # 품목(의류·가방·비전동 액세서리 등)만 통과시키고, 나머지는 셀러 확인으로 돌린다.
        if not reasons and self._rules.require_safe_class and not self._is_safe_class(hay, path):
            reasons.append(Reason(
                "UNCLASSIFIED",
                "직구곰 안전 품목 분류표에 없는 상품이라 KC·전파인증·식품 수입요건 대상인지 확인 필요"))

        verdict = Verdict.REVIEW if reasons else Verdict.PASS
        return ComplianceResult(verdict, reasons, requires_kc, customs_type, hs_code)

    # ── helpers ──────────────────────────────────────────────
    def _is_safe_class(self, hay: str, path: list[str]) -> bool:
        for sc in self._rules.safe_categories:
            if sc.match in path or first_term(hay, sc.keywords):
                if sc.unless and first_term(hay, sc.unless):
                    continue
                return True
        return False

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
