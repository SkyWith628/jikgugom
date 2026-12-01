"""규칙 키워드 매칭 — 영어는 단어 경계, 한국어는 부분 문자열.

[Why] 부분 문자열 매칭은 "medicine cabinet"을 의약품으로, "Supreme quality"를 브랜드로 잡는다.
      반대로 카테고리 토큰 완전일치만 쓰면 "USB 충전기"처럼 제목에만 단서가 있는 상품을 놓친다.
[How] ASCII 용어는 앞뒤가 영숫자가 아닐 때만 일치. 한글 등 비ASCII 용어는 띄어쓰기가 일정하지
      않아("보조배터리"/"보조 배터리") 공백을 지운 문자열에서도 찾는다. 모두 소문자 비교.
"""

from __future__ import annotations

import re
from functools import lru_cache


@lru_cache(maxsize=2048)
def _ascii_pattern(term: str) -> re.Pattern[str]:
    body = r"[\s\-]*".join(re.escape(w) for w in term.split())
    return re.compile(rf"(?<![a-z0-9]){body}(?![a-z0-9])")


def normalize(text: str) -> str:
    return " ".join((text or "").lower().split())


def contains_term(hay: str, term: str) -> bool:
    """hay 는 normalize() 된 문자열이어야 한다."""
    t = normalize(term)
    if not t:
        return False
    if t.isascii():
        return _ascii_pattern(t).search(hay) is not None
    return t in hay or t.replace(" ", "") in hay.replace(" ", "")


def first_term(hay: str, terms) -> str | None:
    for term in terms:
        if contains_term(hay, term):
            return term
    return None
