# 직구곰 소싱 판정 MCP 서버 (Be My Agent 출품용)

기존 직구곰의 결정론 엔진(컴플라이언스·마진)을 원격 MCP 도구로 감싼다.
판정·계산·포맷은 서버가 끝내고, 빌더 에이전트는 결과 `text`를 그대로 전달한다.

| 도구 | 하는 일 |
| --- | --- |
| `list_samples` | 샘플 상품 10개와 예상 판정(추천 4, 주의 3, 비추천 3) |
| `sourcing_report` | 추천/주의/비추천 판정, 이유, 권장 판매가 |
| `quote_margin` | 원가 내역과 목표 마진 판매가 |
| `check_compliance` | 통관 유형, KC, 금지 품목, 상표권 위험 |
| `draft_listing` | 한국어 등록 초안(상품명, 태그 10개, 필수 고지). 서버는 LLM 없이 템플릿만 사용 |
| `validate_listing` | 다듬은 초안의 길이·태그·필수 고지·금지어·브랜드 확인 |

```bash
python -m mcp_server.server          # http://0.0.0.0:8000/mcp (PORT, HOST 환경변수)
python -m pytest tests/test_mcp_service.py -q
```

- 채널: `naver`(스마트스토어), `coupang`. 한국어 이름("쿠팡", "스마트스토어")도 받는다.
- 샘플 정의는 `mcp_server/samples.py`. 번호·판정을 바꾸면 기획서·시연 영상·테스트 기대값도 같이 바꾼다.
- 환율·세율·수수료는 `config/costs.yaml` 기준일 스냅샷(`service.SNAPSHOT_DATE`)으로 고정한다.
- 기존 부분과 이번 개선 부분의 구분: 커밋 `d5b46d3`(2026-11-25, 대회 시작 전) 이후 변경분이 이번 출품 작업이다.
