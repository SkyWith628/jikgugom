"""룰 로더 — rules/*.yaml 을 검증 로드해 RuleSet으로 캐시.

[What] 흩어진 YAML 규칙을 하나의 정규화된 RuleSet으로 합친다.
[Why]  규칙을 코드가 아닌 데이터로 둬, 규제·금지어 변경에 배포가 필요 없게.
[How]  시작 시 1회 로드 + fail-fast(잘못된 YAML이면 런타임이 아니라 기동에서 터짐).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import yaml

RULES_DIR = Path(__file__).parent / "rules"


@dataclass(frozen=True)
class BannedPattern:
    regex: re.Pattern[str]
    message: str


@dataclass(frozen=True)
class KcCategory:
    match: str
    verdict: str        # "block" | "review"
    message: str
    keywords: tuple[str, ...] = ()   # 제목·설명·카테고리 문자열에서 찾을 단서(영/한)
    unless: tuple[str, ...] = ()     # 이 단서가 있으면 이 규칙은 건너뜀(예: '보조배터리'면 충전기 규칙 제외)
    rule_id: str = "KC_REQUIRED"     # 판정 사유 id. KC_ 로 시작하면 requires_kc 로 표시

    @property
    def requires_kc(self) -> bool:
        return self.rule_id.startswith("KC")


@dataclass(frozen=True)
class Brand:
    name: str
    aliases: tuple[str, ...] = ()
    # 일반 단어와 겹치는 브랜드(예: Supreme). brand 필드에 있을 때만 차단하고,
    # 제목에만 나오면 '주의'로 낮춘다.
    ambiguous: bool = False
    # 정품 유통이 흔한 제조사 브랜드(예: Philips, DJI). brand 필드에 있을 때만 '주의'
    # (정품·병행수입 여부와 상표 사용 확인). 제목의 호환 표기("for iPhone")는 보지 않는다.
    review_only: bool = False

    @property
    def terms(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass
class RuleSet:
    prohibited_keywords: list[str] = field(default_factory=list)
    prohibited_categories: list[str] = field(default_factory=list)
    banned_patterns: list[BannedPattern] = field(default_factory=list)
    kc_categories: list[KcCategory] = field(default_factory=list)
    counterfeit_brands: list[Brand] = field(default_factory=list)
    duty_free_limit_usd: Decimal = Decimal("150")          # 소액물품 면세 한도 (일반)
    us_express_duty_free_limit_usd: Decimal = Decimal("200")  # 미국발 특송 + 목록통관 대상
    ship_from_by_source: dict[str, str] = field(default_factory=dict)
    list_clearance_excluded: list[str] = field(default_factory=list)
    usd_per_unit: dict[str, Decimal] = field(default_factory=lambda: {"USD": Decimal(1)})
    hs_map: dict[str, str] = field(default_factory=dict)
    hs_keywords: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)  # (HS, 단서들)
    prohibited_exceptions: list[str] = field(default_factory=list)  # 금지 키워드 오탐 예외 구절
    # 보수 판정: True 면 safe_categories 로 안전 품목임이 확인된 상품만 PASS, 나머지는 REVIEW(UNCLASSIFIED)
    # 등록 초안 상품명·설명에서 뺄 브랜드명(판정에는 쓰지 않음). brands.yaml listing_only
    listing_only_brands: list[str] = field(default_factory=list)
    require_safe_class: bool = False
    safe_categories: list[KcCategory] = field(default_factory=list)

    @property
    def list_clearance_limit_usd(self) -> Decimal:
        """하위호환: 예전 단일 한도 이름."""
        return self.duty_free_limit_usd


def _read(name: str) -> dict:
    path = RULES_DIR / name
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"rule file {name} must be a mapping, got {type(data).__name__}")
    return data


def _kc_categories(data: dict, name: str) -> list[KcCategory]:
    out: list[KcCategory] = []
    for i, item in enumerate(data.get("categories", [])):
        verdict = item.get("verdict")
        if verdict not in ("block", "review"):
            raise ValueError(f"{name}[{i}] verdict must be block/review")
        out.append(KcCategory(item["match"], verdict, item["message"],
                              tuple(item.get("keywords") or ()),
                              tuple(item.get("unless") or ()),
                              str(item.get("rule_id") or "KC_REQUIRED")))
    return out


def load_safe_categories(name: str = "safe_categories.yaml") -> list[KcCategory]:
    """보수 판정용 안전 품목 분류표. 형식은 kc 규칙과 같고 verdict 는 쓰지 않는다."""
    out: list[KcCategory] = []
    for i, item in enumerate(_read(name).get("categories", [])):
        if not item.get("match") or not item.get("keywords"):
            raise ValueError(f"{name}[{i}] needs match and keywords")
        out.append(KcCategory(item["match"], "review", item.get("note", ""),
                              tuple(item["keywords"]), tuple(item.get("unless") or ())))
    return out


def load_extra_kc_categories(name: str) -> list[KcCategory]:
    """기본 RuleSet 에 넣지 않는 추가 인증 규칙 파일(예: radio.yaml)을 읽는다."""
    return _kc_categories(_read(name), name)


def _usd_table(raw) -> dict[str, Decimal]:
    table = {"USD": Decimal(1)}
    for cur, rate in (raw or {}).items():
        d = Decimal(str(rate))
        if d <= 0:
            raise ValueError(f"customs.yaml usd_per_unit[{cur}] must be > 0")
        table[str(cur).upper()] = d
    return table


def load_ruleset(rules_dir: Path | None = None) -> RuleSet:
    """모든 룰 파일을 로드·검증해 RuleSet 반환. 잘못된 규칙은 즉시 예외(fail-fast)."""
    global RULES_DIR
    if rules_dir is not None:
        RULES_DIR = rules_dir

    prohibited = _read("prohibited.yaml")
    banned = _read("banned_keywords.yaml")
    kc = _read("kc_required.yaml")
    brands = _read("brands.yaml")
    customs = _read("customs.yaml")

    patterns: list[BannedPattern] = []
    for i, item in enumerate(banned.get("patterns", [])):
        try:
            patterns.append(
                BannedPattern(re.compile(item["pattern"]), item["message"])
            )
        except (re.error, KeyError, TypeError) as e:
            raise ValueError(f"banned_keywords.yaml[{i}] invalid: {e}") from e

    kc_categories = _kc_categories(kc, "kc_required.yaml")

    counterfeit: list[Brand] = []
    for i, item in enumerate(brands.get("counterfeit_risk", [])):
        if isinstance(item, str):
            counterfeit.append(Brand(item))
        elif isinstance(item, dict) and item.get("name"):
            counterfeit.append(Brand(item["name"], tuple(item.get("aliases") or ()),
                                     bool(item.get("ambiguous", False)),
                                     bool(item.get("review_only", False))))
        else:
            raise ValueError(f"brands.yaml counterfeit_risk[{i}] must be a name or {{name, aliases}}")

    hs_keywords: list[tuple[str, tuple[str, ...]]] = []
    for i, item in enumerate(customs.get("hs_keywords", []) or []):
        try:
            hs_keywords.append((str(item["hs"]), tuple(item["keywords"])))
        except (KeyError, TypeError) as e:
            raise ValueError(f"customs.yaml hs_keywords[{i}] invalid: {e}") from e

    return RuleSet(
        prohibited_keywords=[k.lower() for k in prohibited.get("keywords", [])],
        prohibited_categories=prohibited.get("categories", []),
        banned_patterns=patterns,
        kc_categories=kc_categories,
        counterfeit_brands=counterfeit,
        listing_only_brands=[str(b) for b in (brands.get("listing_only") or [])],
        duty_free_limit_usd=Decimal(str(
            customs.get("duty_free_limit_usd", customs.get("list_clearance_limit_usd", 150)))),
        us_express_duty_free_limit_usd=Decimal(str(
            customs.get("us_express_duty_free_limit_usd", 200))),
        ship_from_by_source={k.lower(): str(v).upper()
                             for k, v in (customs.get("ship_from_by_source") or {}).items()},
        list_clearance_excluded=list(customs.get("list_clearance_excluded_categories") or []),
        usd_per_unit=_usd_table(customs.get("usd_per_unit")),
        hs_map=customs.get("hs_map", {}),
        hs_keywords=hs_keywords,
        prohibited_exceptions=[e.lower() for e in prohibited.get("exceptions", []) or []],
    )
