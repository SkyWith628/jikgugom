# 직구곰 (jikgugom)

해외 상품을 국내 쇼핑몰에 올려 파는 구매대행을 자동화하되, 돈과 법이 걸린 판단은 LLM에 맡기지 않은 프로젝트입니다.

![대시보드 — 소싱 상품과 발주 승인 큐](docs/images/demo-approval-queue.png)

## Overview

구매대행은 상품 하나를 잘못 올리면 바로 손해가 납니다. 주문과 발주 사이에 원가가 오르면 적자가 확정되고, KC 인증 대상 상품을 놓치면 법 문제가 됩니다. 그래서 소싱, 인증 필터, 마진 계산, 발주처럼 정답이 있는 구간은 일반 코드로 짜고, "이 상품이 팔릴까", "이 문의에 뭐라 답할까"처럼 판단이 필요한 구간에만 LLM을 썼습니다.

| | |
| --- | --- |
| 기간 | 2026.04 ~ 06 (본체), 2026.11 ~ (Be My Agent 공모전용 MCP 서버) |
| 팀 | 개인 |
| 결과 | pytest 311개, API 키 없이 전체 흐름이 도는 mock 모드, 관리자 대시보드 |

## Features

- **소싱 파이프라인**: AliExpress·Amazon 상품을 가져와 인증·금지 품목 필터 → 시장성 평가(LLM) → 마진 계산 → 한글 상세페이지(LLM) → 네이버·쿠팡 등록까지 이어집니다. 등록 전에는 사람이 승인합니다.
- **발주 가드**: 주문이 들어오면 현재 원가로 이익을 다시 계산해서, 적자나 품절이면 자동 발주하지 않고 승인 큐로 보냅니다.
- **중복 발주 방지**: 발주 기록에 DB UNIQUE 제약을 걸어 같은 주문은 한 번만 발주됩니다.
- **CS 응대**: 배송 문의는 자동으로 답하고, 환불처럼 민감한 문의는 사람에게 넘깁니다.
- **소싱 판정 MCP 서버**: 위 판정 엔진을 원격 MCP 도구 7개로 감싸, 에이전트가 숫자를 지어내지 않고 서버 결과를 그대로 전하게 했습니다. ([mcp_server](mcp_server/README.md))

## Tech Stack

| 영역 | 사용 기술 |
| --- | --- |
| Backend | Python, FastAPI, SQLAlchemy 2.0 (SQLite / PostgreSQL), APScheduler |
| AI | Gemini (REST 직접 호출), DeepL |
| Frontend | Next.js, TypeScript |
| Infra | Docker Compose, Render (MCP 서버), GitHub Actions |
| Auth | Google OAuth + 세션 JWT (관리자 화이트리스트) |

## Getting Started

API 키가 없으면 모든 외부 연동이 mock으로 동작합니다.

```bash
pip install -r requirements.txt
python -m jikgugom.demo       # 소싱 → 발주 가드 → CS 응대 한 번에 실행
python -m pytest -q           # 311 passed, 1 skipped
```

데모 출력 일부입니다.

```text
  [ready         ] B01 |   79,800원 |    시장성 87 | 무선 이어폰 Best Acme | awaiting approval
  [blocked       ] B02 |         — |         — | — | 충전기는 KC 안전인증 대상이라 인증 없이 팔 수 없음
  [blocked       ] B04 |         — |         — | — | 가품·라이선스 분쟁이 잦은 브랜드(Nike)라 판매 위험이 큼
  [review        ] B05 |   36,100원 |    시장성 40 | — | low market fit (40)
  ...
  Q: 환불하고 싶어요
     🧑 사람 (refund) → 문의 주셔서 감사합니다. 담당자가 확인 후 빠르게 연락드리겠습니다.
```

대시보드는 백엔드(`python -m uvicorn api.main:app --port 8000`)와 프론트(`npm --prefix dashboard run dev`)를 따로 띄웁니다. Docker 배포와 실제 API 연동은 [DEPLOY.md](DEPLOY.md)에 있습니다.

## Architecture

```mermaid
flowchart LR
    A[AliExpress / Amazon] --> B[인증·금지 품목 필터<br/>규칙]
    B -- 통과 --> E[시장성 평가<br/>LLM]
    B -- 차단 --> X[차단 사유 기록]
    E --> M[마진 계산<br/>규칙]
    M --> C[상세페이지 초안<br/>LLM]
    C --> P[사람 승인 후<br/>네이버·쿠팡 등록]
    P -. 주문 .-> G{발주 가드<br/>현재 원가로 재계산}
    G -- 이익·재고 OK --> F[발주 원장<br/>멱등 키]
    G -- 적자·품절 --> Q[승인 큐]
    F --> H[운영자 매입 확정]
```

외부 서비스(소싱처, 판매 채널, 저장소)는 모두 인터페이스 뒤에 두었습니다. 채널을 추가하거나 SQLite를 PostgreSQL로 바꿔도 나머지 코드는 그대로입니다. 자세한 설계는 [docs/DESIGN.md](docs/DESIGN.md)에 있습니다.

## Design Decisions

**1. 마진과 발주는 LLM에 맡기지 않았습니다.**
LLM에게 "이 주문 발주해도 될까"를 물으면 같은 입력에 다른 답이 나올 수 있고, 손해가 났을 때 원인을 추적할 수 없습니다. 마진은 YAML 비용표(환율·관세·수수료)로 계산하는 순수 함수로 두었습니다. 그 대가로 "이번엔 조금 손해 보더라도 팔자" 같은 유연한 판단은 사람이 승인 큐에서 해야 합니다.

**2. 싼 규칙 필터를 비싼 LLM 앞에 뒀습니다.**
KC 인증 대상, 라이선스 분쟁 브랜드는 규칙으로 먼저 거르고, 통과한 상품만 LLM으로 평가합니다. 토큰을 아끼고, 법적으로 팔 수 없는 상품에 LLM이 높은 점수를 주는 일도 막습니다. 규칙에 없는 새로운 위험은 못 잡는다는 한계가 있어서, 애매한 상품은 사람 검토로 보냅니다.

**3. Amazon 결제는 자동화하지 않았습니다.**
Amazon에는 제3자 구매 API가 없고, 브라우저로 결제를 자동화하면 약관 위반이고 사고가 나도 되돌릴 수 없습니다. 발주 의도 기록, 추적, 중복 방지는 자동으로 하고, 결제 버튼만 운영자가 누르는 반자동으로 정했습니다.

## Testing

- pytest 311개(1개 skip), 외부 API 없이 mock으로 돕니다.
- 설정은 시작할 때 검사합니다. 네이버 키를 반만 넣는 식의 잘못된 설정은 바로 에러로 멈추고, `GET /api/config`로 어떤 연동이 실제/mock인지 확인할 수 있습니다.
- MCP 서버는 배포 후, 그리고 매일 09:00 KST에 GitHub Actions가 심사 시나리오를 3번씩 호출해 결과가 같은지 확인합니다. ([bemyagent](bemyagent/README.md))

## Documentation

- [설계](docs/DESIGN.md) · [컴플라이언스 필터 명세](docs/COMPLIANCE_FILTER.md) · [배포](DEPLOY.md) · [MCP 서버](mcp_server/README.md)

## License

[MIT](LICENSE)
