"""직구곰 소싱 판정 MCP 서버 (Streamable HTTP).

실행:  python -m mcp_server.server            # 기본 0.0.0.0:8000/mcp, 헬스체크 /health
도구는 service.py 의 순수 함수를 그대로 노출한다. 판정·계산은 서버가 끝내고,
에이전트는 반환된 text 를 숫자와 판정을 바꾸지 않고 사용자에게 전달한다.
"""

from __future__ import annotations

import hmac
import os

from mcp.server.mcpserver import MCPServer
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_server import service
from mcp_server.service import InputError

INSTRUCTIONS = (
    "해외구매대행 셀러용 소싱 판정 도구입니다. 도구가 돌려준 text 의 숫자와 판정(추천/주의/비추천)을 "
    "바꾸거나 다시 계산하지 말고 그대로 전달하세요. 첫 대화에서는 list_samples 로 샘플을 보여 주세요."
)

mcp = MCPServer(name="jikgugom-sourcing", instructions=INSTRUCTIONS)


def _safe(fn, **kwargs) -> dict:
    try:
        return fn(**kwargs)
    except InputError as e:
        return {"error": str(e), "text": f"입력을 확인해 주세요: {e}"}


@mcp.tool(description="샘플 상품 목록과 각 상품의 예상 판정을 보여 줍니다. 처음 사용할 때 먼저 부르세요.")
def list_samples() -> dict:
    return service.list_samples()


@mcp.tool(description=(
    "소싱 리포트: 상품을 팔아도 되는지(추천/주의/비추천)와 이유, 권장 판매가를 판정합니다. "
    "sample_no(샘플 번호) 또는 title+price_usd(+category, brand)로 상품을 지정하세요. "
    "channel 은 naver(스마트스토어) 또는 coupang. market_price_krw 를 주면 시장가와 비교합니다."))
def sourcing_report(sample_no: str | None = None, title: str | None = None,
                    price_usd: float | None = None, category: str | None = None,
                    brand: str | None = None, channel: str = "naver",
                    target_margin_pct: float | None = None,
                    market_price_krw: int | None = None) -> dict:
    return _safe(service.sourcing_report, sample_no=sample_no, title=title, price_usd=price_usd,
                 category=category, brand=brand, channel=channel,
                 target_margin_pct=target_margin_pct, market_price_krw=market_price_krw)


@mcp.tool(description="판매가·마진 계산: 원가 내역(상품원가, 배송, 관세, 부가세, 반품충당)과 목표 마진을 맞추는 판매가.")
def quote_margin(sample_no: str | None = None, title: str | None = None,
                 price_usd: float | None = None, category: str | None = None,
                 brand: str | None = None, channel: str = "naver",
                 target_margin_pct: float | None = None) -> dict:
    return _safe(service.quote_margin, sample_no=sample_no, title=title, price_usd=price_usd,
                 category=category, brand=brand, channel=channel,
                 target_margin_pct=target_margin_pct)


@mcp.tool(description="통관·판매 위험 판정: 통관 유형, KC 인증, 수입 금지 품목, 상표권 위험 브랜드를 규칙으로 판정하고 근거를 보여 줍니다.")
def check_compliance(sample_no: str | None = None, title: str | None = None,
                     price_usd: float | None = None, category: str | None = None,
                     brand: str | None = None) -> dict:
    return _safe(service.check_compliance, sample_no=sample_no, title=title,
                 price_usd=price_usd, category=category, brand=brand)


@mcp.tool(description=(
    "상품 등록 초안: 한국어 상품명(50자 이내), 검색 태그 10개, 상세 설명 HTML, 구매대행 필수 고지 문구, "
    "판매가를 만듭니다. 판매 차단 품목은 만들지 않습니다. 문장을 다듬었다면 validate_listing 으로 다시 확인하세요."))
def draft_listing(sample_no: str | None = None, title: str | None = None,
                  price_usd: float | None = None, category: str | None = None,
                  brand: str | None = None, channel: str = "naver") -> dict:
    return _safe(service.draft_listing, sample_no=sample_no, title=title, price_usd=price_usd,
                 category=category, brand=brand, channel=channel)


@mcp.tool(description=(
    "등록 초안 검증: 상품명 길이(50자 이내), 태그 정확히 10개, 구매대행 필수 고지 문구 포함, "
    "금지 표현·상표권 위험 브랜드 사용 여부를 확인합니다. tags 는 목록 또는 쉼표로 구분한 문자열."))
def validate_listing(title: str, tags: list[str] | str | None = None,
                     description: str = "") -> dict:
    return _safe(service.validate_listing, title=title, tags=tags, description=description)


@mcp.tool(description=(
    "최대 매입가 역산: 정해진 판매가(sale_price_krw, 원)로 팔면서 목표 마진을 지키려면 현지 가격이 "
    "몇 달러 이하여야 하는지 계산합니다. 면세 한도를 넘으면 관부가세까지 넣어 계산합니다. "
    "상품은 sample_no 또는 title(+category, brand)로 지정하고, price_usd 를 주면 지금 가격과 비교합니다. "
    "target_margin_pct 를 빼면 기본 25%."))
def max_buy_price(sale_price_krw: int, sample_no: str | None = None, title: str | None = None,
                  price_usd: float | None = None, category: str | None = None,
                  brand: str | None = None, channel: str = "naver",
                  target_margin_pct: float | None = None) -> dict:
    return _safe(service.max_buy_price, sale_price_krw=sale_price_krw, sample_no=sample_no,
                 title=title, price_usd=price_usd, category=category, brand=brand,
                 channel=channel, target_margin_pct=target_margin_pct)


@mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health(_: Request) -> JSONResponse:
    """업타임 모니터·Render 헬스체크용. 규칙·설정이 로드돼 판정이 실제로 도는지까지 확인한다."""
    report = service.sourcing_report(sample_no="1")
    return JSONResponse({"status": "ok", "snapshot_date": service.SNAPSHOT_DATE,
                         "snapshot_id": service.SNAPSHOT_ID,
                         "sample_1": report["verdict"]})


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class ApiKeyMiddleware:
    """MCP_API_KEY 가 설정돼 있으면 /mcp 호출에 키를 요구한다(/health 는 제외).

    운영사무국 안내: 빌더는 '인증 없음' 또는 'API 키 헤더'로 원격 MCP 를 연결한다.
    키는 X-API-Key 또는 Authorization: Bearer <키> 로 받는다. 비워 두면 인증 없음.
    """

    def __init__(self, app, api_key: str) -> None:
        self.app = app
        self._key = api_key

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "") != "/health":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            given = headers.get("x-api-key") or headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(given, self._key):
                resp = JSONResponse({"error": "invalid or missing API key"}, status_code=401)
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_app():
    app = mcp.streamable_http_app(stateless_http=_flag("MCP_STATELESS", True),
                                  json_response=_flag("MCP_JSON_RESPONSE", True),
                                  host=os.getenv("HOST", "0.0.0.0"))
    key = os.getenv("MCP_API_KEY", "").strip()
    return ApiKeyMiddleware(app, key) if key else app


def main() -> None:
    # 도구가 모두 순수 함수라 세션 상태가 필요 없다. 무상태 모드면 서버가 재시작돼도
    # 클라이언트(빌더)의 세션이 끊기지 않고, 응답도 SSE 대신 JSON 한 번으로 끝난다.
    import uvicorn

    uvicorn.run(build_app(), host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8000")),
                proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
