"""출품용 샘플 상품 10개 — 심사위원이 "샘플 N번"으로 바로 돌려 볼 수 있게.

[Why] 상품 정보를 직접 찾지 않아도 추천·주의·비추천과 판정 근거를 모두 볼 수 있어야 한다.
      기존 jikgugom/samples.py 는 대시보드·파이프라인 데모 시드라 건드리지 않고 따로 둔다.
[How] 1차 소싱처 AliExpress(중국발, USD 표시) 기준. 번호와 기대 판정은 설계 문서
      테스트 시나리오(T1~T7)와 맞추며, 바꾸면 tests/test_mcp_service.py 의 기대값도 바꾼다.
      추천 2 (5, 9) · 주의 5 (1, 3, 6, 7, 10) · 비추천 3 (2, 4, 8)
      (1·3번 주방용품은 2026-12-01부터 식품 기구·용기 영업등록 주의, rules/food.yaml)
"""

from __future__ import annotations

from decimal import Decimal

from jikgugom.models import SourceProduct


def _p(no: int, title: str, desc: str, category: str, price: str, *,
       brand: str | None = None, hs: str | None = None) -> SourceProduct:
    return SourceProduct(
        source="aliexpress", source_id=f"SAMPLE-{no:02d}", title=title, description=desc,
        category_path=[category], price=Decimal(price), currency="USD", image_urls=[],
        brand=brand, hs_code=hs,
    )


SAMPLES: list[SourceProduct] = [
    _p(1, "Silicone Kitchen Utensil Set 12pcs", "Heat resistant silicone spatula and spoon set with holder",
       "Kitchen", "18.50", hs="3924.10"),
    _p(2, "USB-C Wall Charger 65W GaN", "3-port fast charger for laptop and phone",
       "Chargers", "22.00", hs="8504.40"),
    _p(3, "Stainless Steel Water Bottle 750ml", "Double wall vacuum insulated bottle",
       "Kitchen", "14.00", hs="9617.00"),
    _p(4, "Nike Air Running Shoes", "Lightweight breathable running shoes",
       "Shoes", "45.00", brand="Nike", hs="6404.11"),
    _p(5, "Aluminum Desk Phone Holder", "Adjustable phone stand for desk",
       "Accessories", "9.00", hs="3926.90"),
    _p(6, "Power Bank 20000mAh PD 22.5W", "Portable battery with USB-C fast charging",
       "Power Banks", "28.00", hs="8507.60"),
    _p(7, "Wired Mechanical Keyboard Aluminum Case", "Hot-swappable gasket mount 75% keyboard",
       "Keyboards", "165.00", hs="8471.60"),
    _p(8, "Whitening Face Cream FDA Approved", "Brightening cream for dark spots",
       "Beauty", "16.00", hs="3304.99"),
    _p(9, "Cotton Canvas Tote Bag", "Large reusable shopping bag with inner pocket",
       "Bags", "12.00", hs="4202.22"),
    _p(10, "Supreme Comfort Memory Foam Pillow", "Ergonomic cervical pillow for neck support",
       "Bedding", "24.00", hs="9404.90"),
]
