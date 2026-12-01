"""F3 등록 초안 — 결정론 템플릿 + 검증.

[Why] 심사 기간에는 같은 입력에 같은 초안이 나와야 한다. 그래서 서버는 LLM/번역 API 를
      부르지 않는다(키가 있어도). 문장을 다듬는 건 빌더 LLM 몫이고, 다듬은 결과는
      validate_listing 으로 글자 수·태그 수·필수 고지·금지어를 다시 확인한다.
[How] 상품명: 구문 사전 → 단어 사전 순으로 치환(모르는 단어는 원문 유지).
      태그: 상품명 단어 + 카테고리 + 고정 보충어로 정확히 10개.
      상세: 상품 소개 + 원문 + 필수 고지 문구(고정 템플릿).
"""

from __future__ import annotations

import html
import re

from jikgugom.compliance.engine import ComplianceEngine
from jikgugom.compliance.matching import first_term, normalize
from jikgugom.compliance.models import ComplianceResult, CustomsType
from jikgugom.content.tools import GLOSSARY
from jikgugom.models import SourceProduct

TITLE_MAX = 50          # 네이버·쿠팡 공통 권장 상품명 길이(검색 노출용, 보수적)
TAG_COUNT = 10
TAG_MAX = 15

# 여러 단어를 한 번에 옮겨야 자연스러운 구문 (긴 것부터 매칭)
PHRASES: dict[str, str] = {
    "kitchen utensil set": "주방 조리도구 세트", "water bottle": "물병", "phone holder": "휴대폰 거치대",
    "phone stand": "휴대폰 거치대", "wall charger": "충전기", "power bank": "보조배터리",
    "running shoes": "러닝화", "mechanical keyboard": "기계식 키보드", "tote bag": "토트백",
    "memory foam pillow": "메모리폼 베개", "face cream": "페이스 크림", "bluetooth speaker": "블루투스 스피커",
    "wireless earbuds": "무선 이어폰", "stainless steel": "스테인리스", "fast charging": "고속 충전",
}
WORDS: dict[str, str] = {
    **GLOSSARY,
    "silicone": "실리콘", "kitchen": "주방", "utensil": "조리도구", "set": "세트", "aluminum": "알루미늄",
    "desk": "책상용", "holder": "거치대", "keyboard": "키보드", "wired": "유선", "case": "케이스",
    "canvas": "캔버스", "comfort": "컴포트", "pillow": "베개", "speaker": "스피커", "lamp": "램프",
    "portable": "휴대용", "adjustable": "각도조절", "bluetooth": "블루투스", "whitening": "미백",
    "bag": "가방", "bottle": "물병", "shoes": "신발", "air": "에어",
}
CATEGORY_KO: dict[str, str] = {
    "Kitchen": "주방용품", "Chargers": "충전기", "Shoes": "신발", "Accessories": "액세서리",
    "Power Banks": "보조배터리", "Keyboards": "키보드", "Beauty": "뷰티", "Bags": "가방",
    "Bedding": "침구", "Headphones": "이어폰", "Speakers": "스피커",
}
FILLER_TAGS = ["해외직구", "구매대행", "해외배송", "직구추천", "생활용품", "선물추천",
               "인기상품", "가성비", "신상품", "데일리"]

# 구매대행 상세페이지 고정 고지 문구. validate_listing 이 key 문구 포함 여부를 확인한다.
REQUIRED_NOTICES: list[tuple[str, str]] = [
    ("해외구매대행", "본 상품은 해외구매대행 상품으로, 주문 후 해외 판매처에서 구매해 국제배송으로 보내 드립니다."),
    ("개인통관고유부호", "통관을 위해 받는 분의 개인통관고유부호가 필요합니다."),
    ("배송 기간", "해외 배송 특성상 배송 기간이 국내 상품보다 길 수 있습니다."),
    ("반품", "단순 변심 반품·교환 시 왕복 국제배송비가 발생할 수 있습니다."),
    ("A/S", "국내 정식 A/S가 제공되지 않을 수 있습니다."),
]
_NUMBERISH = re.compile(r"^[\d.%a-z-]*\d[\d.%a-z-]*$")   # 12pcs, 65w, 750ml 같은 규격 토큰


def translate_title(title: str) -> str:
    text = " ".join(title.split())
    for en in sorted(PHRASES, key=len, reverse=True):
        text = re.sub(rf"(?i)(?<![a-z]){re.escape(en)}(?![a-z])", PHRASES[en], text)
    out = []
    for tok in text.split():
        key = tok.lower().strip(".,!?()[]")
        out.append(WORDS.get(key, tok))
    return " ".join(out)


# 제목 맨 앞 영문 대문자 토큰 중 브랜드가 아닌 흔한 약어(규격·소재·기능)
_ACRONYMS = {"USB", "LED", "LEDS", "PVC", "UV", "EU", "US", "UK", "TPE", "TPU", "PU", "ABS", "PD", "GAN",
             "RGB", "HD", "DIY", "AC", "DC", "TV", "PC", "IP", "NFC", "GPS", "LCD", "OLED", "TWS", "MAX",
             "PRO", "NEW", "XL", "XXL", "XS", "BPA", "EVA", "PP", "PE", "PET", "PPSU", "CNC", "RC", "OEM",
             "MINI", "SUPER", "HOT", "SALE", "FREE", "SET", "KIT", "BOX", "A4", "A5", "B5"}


def _leading_caps_brand(title: str) -> list[str]:
    """제목 맨 앞의 영문 대문자 단어(HOMEFISH, WEST BIKING 등)는 보통 판매자 브랜드다."""
    out: list[str] = []
    for tok in (title or "").split():
        w = tok.strip(".,!?()[]【】")
        if len(w) >= 2 and w.isascii() and w.isalpha() and w.isupper() and w not in _ACRONYMS:
            out.append(w)
        else:
            break
    return [" ".join(out)] if out else []


def unverified_brand_terms(product: SourceProduct, rules) -> list[str]:
    """등록 초안에서 뺄 브랜드명: brand 필드, 상표 위험 목록 전체, 초안 전용 목록, 제목 맨 앞 대문자 브랜드.

    [Why] 직구곰은 셀러가 정품·상표 사용 권리를 가졌는지 모른다. 확인 안 된 브랜드명이 상품명에 들어가면
          상표권 침해 소지가 있어, 초안에서는 빼고 셀러 확인 사항으로 알린다. 판정에는 영향 없음.
    """
    terms: list[str] = []
    if product.brand:
        terms.append(product.brand)
    for b in rules.counterfeit_brands:
        terms.extend(b.terms)
    terms.extend(rules.listing_only_brands)
    terms.extend(_leading_caps_brand(product.title))
    return [t for t in dict.fromkeys(t.strip() for t in terms) if t]


def _strip_terms(text: str, terms: list[str]) -> tuple[str, list[str]]:
    removed: list[str] = []
    for t in sorted(terms, key=len, reverse=True):
        if t.isascii():
            body = r"[\s\-]*".join(re.escape(w) for w in t.split())
            pat = re.compile(rf"(?i)(?<![a-z0-9]){body}(?:'s)?(?![a-z0-9])")
        else:
            pat = re.compile(re.escape(t))
        if pat.search(text):
            removed.append(t)
            text = pat.sub(" ", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,-/|")
    return text, removed


def _title(product: SourceProduct, brand_terms: list[str]) -> tuple[str, list[str]]:
    core, removed = _strip_terms(translate_title(product.title), brand_terms)
    if not core:
        core = next((CATEGORY_KO[c] for c in product.category_path if c in CATEGORY_KO), "해외 상품")
    if len(core) <= TITLE_MAX:
        return core, removed
    return core[:TITLE_MAX].rsplit(" ", 1)[0].rstrip(), removed


def _tags(title_ko: str, product: SourceProduct) -> list[str]:
    seen: dict[str, None] = {}
    for c in product.category_path:
        if c in CATEGORY_KO:
            seen.setdefault(CATEGORY_KO[c], None)
    for w in title_ko.split():
        w = w.strip(".,()[]")
        if len(w) < 2 or len(w) > TAG_MAX or not re.search(r"[가-힣]", w):
            continue   # 영어 원문·규격 토큰(12pcs, 65W)은 태그로 쓰지 않는다
        seen.setdefault(w, None)
    for f in FILLER_TAGS:
        if len(seen) >= TAG_COUNT:
            break
        seen.setdefault(f, None)
    return list(seen)[:TAG_COUNT]


def build_listing(product: SourceProduct, c: ComplianceResult, *, sale_price_krw: int,
                  channel: str, brand_terms: list[str] | None = None) -> dict:
    brand_terms = brand_terms or []
    title_ko, removed = _title(product, brand_terms)
    tags = _tags(title_ko, product)
    notices = [n for _, n in REQUIRED_NOTICES]
    if c.customs_type is CustomsType.GENERAL:
        notices.append("판매가에 관세·부가세가 포함되어 있어 받으실 때 추가로 내실 세금은 없습니다.")
    desc_ko = translate_title(product.description) if product.description else ""
    desc_ko, removed_d = _strip_terms(desc_ko, brand_terms)
    source_text = product.title + (f". {product.description}" if product.description else "")
    source_text, removed_s = _strip_terms(source_text, brand_terms)
    removed = list(dict.fromkeys([*removed, *removed_d, *removed_s]))
    if re.search(r"[A-Za-z]{3,}", re.sub(r"\b[\w.%-]*\d[\w.%-]*\b", "", desc_ko)):
        desc_ko = ""   # 사전에 없는 영어 단어가 섞이면 어색하므로 소개 문장은 빼고 원문만 둔다
    parts = [f"<h3>{html.escape(title_ko)}</h3>"]
    if desc_ko:
        parts.append(f"<p>{html.escape(desc_ko)}</p>")
    parts.append(f"<p class=\"source\">원문: {html.escape(source_text)}</p>")
    parts.append("<h4>구매 전 확인해 주세요</h4>")
    parts.append("<ul>" + "".join(f"<li>{html.escape(n)}</li>" for n in notices) + "</ul>")
    parts.append("<p class=\"tags\">" + " ".join(f"#{t}" for t in tags) + "</p>")

    seller_warnings = [r.message for r in c.reasons]   # 셀러용(상세페이지에 넣지 않음)
    if c.requires_kc:
        seller_warnings.append("등록 전에 KC 인증번호 확보 필요")
    if removed:
        seller_warnings.append(
            f"상품명·설명에서 브랜드명({', '.join(removed)})을 뺐습니다. "
            "정품이고 상표 사용 권리를 확인한 경우에만 직접 넣으세요")
    return {"title_ko": title_ko, "tags": tags, "description_html": "\n".join(parts),
            "notices": notices, "seller_warnings": seller_warnings, "removed_brands": removed,
            "price_krw": sale_price_krw, "channel": channel}


def validate_listing(engine: ComplianceEngine, *, title: str, tags: list[str] | None,
                     description: str) -> dict:
    """LLM 이 다듬은 초안을 등록 전에 규칙으로 다시 확인. 통과 못 하면 problems 에 이유."""
    rules = engine._rules
    problems: list[str] = []
    title = (title or "").strip()
    tags = [t.strip().lstrip("#") for t in (tags or []) if t and t.strip()]
    desc = description or ""

    if not title:
        problems.append("상품명이 비어 있습니다.")
    elif len(title) > TITLE_MAX:
        problems.append(f"상품명이 {len(title)}자입니다. {TITLE_MAX}자 이하로 줄여 주세요.")
    if len(tags) != TAG_COUNT:
        problems.append(f"태그가 {len(tags)}개입니다. 정확히 {TAG_COUNT}개여야 합니다.")
    if len(set(tags)) != len(tags):
        problems.append("중복 태그가 있습니다.")
    long_tags = [t for t in tags if len(t) > TAG_MAX]
    if long_tags:
        problems.append(f"{TAG_MAX}자를 넘는 태그: {', '.join(long_tags)}")
    missing = [key for key, _ in REQUIRED_NOTICES if key not in desc]
    if missing:
        problems.append("필수 고지 문구가 빠졌습니다: " + ", ".join(missing))

    full = f"{title} {desc} {' '.join(tags)}"
    for bp in rules.banned_patterns:
        if bp.regex.search(full):
            problems.append(f"금지 표현: {bp.message}")
    hay = normalize(f"{title} {' '.join(tags)}")
    for brand in rules.counterfeit_brands:
        if not brand.ambiguous and first_term(hay, brand.terms):
            problems.append(f"상표권 위험 브랜드명 사용: {brand.name}")

    ok = not problems
    lines = ["[등록 초안 검증] " + ("통과" if ok else f"수정 필요 {len(problems)}건")]
    lines += [f"- {p}" for p in problems] or [f"- 상품명 {len(title)}자, 태그 {len(tags)}개, 필수 고지 포함"]
    return {"ok": ok, "problems": problems, "title_length": len(title), "tag_count": len(tags),
            "text": "\n".join(lines)}
