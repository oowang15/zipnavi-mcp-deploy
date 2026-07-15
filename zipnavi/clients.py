"""외부 API 클라이언트 — httpx async + 방어적 파싱.

대상 (docs/api-research.md):
  §1 건축물대장 표제부: BldRgstHubService/getBrTitleInfo (_type=json — 단, 게이트웨이
     에러는 JSON 요청에도 XML로 온다 → 텍스트가 '<'로 시작하면 XML 에러 파싱)
  §2 RTMS 실거래가: XML 전용 → ElementTree. dealAmount는 "82,500" 쉼표 문자열(만원).
  §3 카카오 로컬 주소검색 (헤더 KakaoAK) / juso.go.kr (confmKey)

mock 모드: HTTP 이전에 fixtures/로 단락 — 네트워크 0.
⚠️ 카카오 로컬 응답은 저장(캐시·채록) 금지 — mock 픽스처는 스키마 모사 가상 데이터.
"""

import asyncio
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

from .config import Settings

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"

BLDRGST_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
RTMS_BASE = "https://apis.data.go.kr/1613000"
KAKAO_ADDRESS_URL = "https://dapi.kakao.com/v2/local/search/address.json"
JUSO_URL = "https://business.juso.go.kr/addrlink/addrLinkApi.do"

_TIMEOUT = httpx.Timeout(2.0, connect=1.5)

# (주택유형, 거래유형) → RTMS 서비스명 (docs/api-research.md §2)
RTMS_SERVICES: dict[tuple[str, str], str] = {
    ("아파트", "매매"): "AptTradeDev",
    ("아파트", "전월세"): "AptRent",
    ("연립다세대", "매매"): "RHTrade",
    ("연립다세대", "전월세"): "RHRent",
    ("단독다가구", "매매"): "SHTrade",
    ("단독다가구", "전월세"): "SHRent",
    ("오피스텔", "매매"): "OffiTrade",
    ("오피스텔", "전월세"): "OffiRent",
}

CONNECT_FAIL_MSG = "외부 데이터 서비스에 연결하지 못했어요. 잠시 후 다시 시도해주세요."


class ApiError(Exception):
    """외부 API 실패 — user_message가 그대로 사용자 안내문, detail은 로그용."""

    def __init__(self, user_message: str, detail: str = ""):
        super().__init__(user_message)
        self.user_message = user_message
        self.detail = detail

    def __str__(self) -> str:
        return self.user_message


# ── 공유 AsyncClient (루프 가드 포함) ─────────────────────────────
# 테스트가 asyncio.run을 반복 호출하면 이전 루프에 묶인 클라이언트가 깨진다
# → 현재 러닝 루프가 바뀌면 재생성. 라이브 런타임은 단일 루프라 재사용된다.

_shared_client: httpx.AsyncClient | None = None
_client_loop: asyncio.AbstractEventLoop | None = None


def _get_shared() -> httpx.AsyncClient:
    global _shared_client, _client_loop
    loop = asyncio.get_running_loop()
    if _shared_client is None or _shared_client.is_closed or _client_loop is not loop:
        _shared_client = httpx.AsyncClient(timeout=_TIMEOUT)
        _client_loop = loop
    return _shared_client


async def _get(url: str, *, params: dict, headers: dict | None = None,
               client: httpx.AsyncClient | None = None) -> httpx.Response:
    """GET + 1회 재시도(타임아웃/전송오류/5xx). 최종 응답은 5xx라도 반환(호출측이 상태 처리)."""
    c = client or _get_shared()
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            resp = await c.get(url, params=params, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last_exc = e
            continue
        if resp.status_code >= 500 and attempt == 0:
            continue
        return resp
    raise ApiError(CONNECT_FAIL_MSG, detail=f"{type(last_exc).__name__}: {last_exc}")


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


# ── 주소 검색 ────────────────────────────────────────────────────

async def fetch_kakao_address(query: str, settings: Settings, client=None) -> dict:
    """카카오 로컬 주소검색. 반환 dict는 즉시 소비만 — 저장·캐시 금지 (약관)."""
    if settings.mode == "mock":
        return json.loads(_load_fixture("kakao_address.json"))
    if not settings.kakao_rest_key:
        raise ApiError(
            "주소 검색 설정이 아직 완료되지 않았어요. 관리자에게 문의해주세요.",
            detail="KAKAO_REST_KEY 미설정",
        )
    resp = await _get(
        KAKAO_ADDRESS_URL,
        params={"query": query, "analyze_type": "similar", "size": 5},
        headers={"Authorization": f"KakaoAK {settings.kakao_rest_key}"},
        client=client,
    )
    if resp.status_code in (401, 403):
        raise ApiError(
            "주소 검색 인증에 실패했어요. 잠시 후 다시 시도해주세요.",
            detail=f"kakao {resp.status_code}: {resp.text[:200]}",
        )
    if resp.status_code == 429:
        raise ApiError(
            "주소 검색 요청이 많아 잠시 제한되었어요. 잠시 후 다시 시도해주세요.",
            detail="kakao 429",
        )
    if resp.status_code != 200:
        raise ApiError(CONNECT_FAIL_MSG, detail=f"kakao {resp.status_code}")
    return resp.json()


async def fetch_juso_address(query: str, settings: Settings, client=None) -> dict:
    """juso.go.kr 주소검색 (폴백). errorCode '0'만 정상."""
    if settings.mode == "mock":
        return json.loads(_load_fixture("juso_address.json"))
    resp = await _get(
        JUSO_URL,
        params={
            "confmKey": settings.juso_confm_key,
            "currentPage": 1,
            "countPerPage": 5,
            "keyword": query,
            "resultType": "json",
        },
        client=client,
    )
    if resp.status_code != 200:
        raise ApiError(CONNECT_FAIL_MSG, detail=f"juso {resp.status_code}")
    payload = resp.json()
    common = (payload.get("results") or {}).get("common") or {}
    if str(common.get("errorCode")) != "0":
        raise ApiError(
            CONNECT_FAIL_MSG,
            detail=f"juso errorCode={common.get('errorCode')}: {common.get('errorMessage')}",
        )
    return payload


# ── data.go.kr 공통: XML 안전 파싱 + 게이트웨이 에러 ──────────────

def _safe_fromstring(text: str) -> ET.Element:
    """XXE·billion-laughs 방어 — DTD 선언이 있으면 파싱 자체를 거부한다.

    두 공격 모두 <!DOCTYPE ...> 내 엔티티 정의가 전제. 정상 data.go.kr 응답에는
    DTD가 없으므로 오탐 없이 차단된다 (defusedxml 의존성 없이 동일 효과).
    """
    upper = text[:4096].upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ET.ParseError("DTD declarations are not allowed")
    return ET.fromstring(text)


def _gateway_error_message(xml_text: str) -> ApiError:
    """data.go.kr 게이트웨이 에러 XML(OpenAPI_ServiceResponse) → 한국어 ApiError."""
    auth_msg = err_msg = ""
    try:
        root = _safe_fromstring(xml_text)
        auth_msg = (root.findtext(".//returnAuthMsg") or "").strip()
        err_msg = (root.findtext(".//errMsg") or "").strip()
    except ET.ParseError:
        pass
    detail = f"gateway: {auth_msg or err_msg or xml_text[:200]}"
    if "SERVICE_KEY" in auth_msg.upper() or "SERVICE KEY" in auth_msg.upper():
        return ApiError(
            "공공데이터포털 서비스 키 인증에 실패했어요. 관리자가 키 상태(활용신청 승인·트래픽)를 "
            "확인해야 해요. 잠시 후 다시 시도해주세요.",
            detail=detail,
        )
    return ApiError(
        "공공데이터 서비스가 일시적으로 응답하지 않아요. 잠시 후 다시 시도해주세요.",
        detail=detail,
    )


# ── 건축물대장 표제부 (T1) ────────────────────────────────────────

def parse_building_response(text: str) -> list[dict]:
    """대장 응답 텍스트 → 표제부 item 리스트. 게이트웨이 XML·에러코드는 ApiError."""
    stripped = text.lstrip()
    if stripped.startswith("<"):
        raise _gateway_error_message(stripped)
    payload = json.loads(stripped)
    response = payload.get("response") or {}
    header = response.get("header") or {}
    code = str(header.get("resultCode") or "").strip()
    if code not in ("00", "0", "000"):
        raise ApiError(
            "건축물대장 조회에 실패했어요. 잠시 후 다시 시도해주세요.",
            detail=f"resultCode={code}: {header.get('resultMsg')}",
        )
    body = response.get("body") or {}
    items = body.get("items")
    if not items:  # "" 또는 None — 결과 없음
        return []
    item = items.get("item") if isinstance(items, dict) else items
    if not item:
        return []
    if isinstance(item, dict):
        return [item]
    return list(item)


async def fetch_building_title(resolved, settings: Settings, client=None) -> list[dict]:
    """건축물대장 표제부 조회. resolved는 ResolvedAddress (순환 import 회피로 타입 미표기)."""
    if settings.mode == "mock":
        return parse_building_response(_load_fixture("bldrgst_title.json"))
    if not settings.data_go_kr_key:
        raise ApiError(
            "건축물대장 조회 설정이 아직 완료되지 않았어요. 관리자에게 문의해주세요.",
            detail="DATA_GO_KR_KEY 미설정",
        )
    resp = await _get(
        BLDRGST_URL,
        params={
            "serviceKey": settings.data_go_kr_key,
            "sigunguCd": resolved.sigungu_cd,
            "bjdongCd": resolved.bjdong_cd,
            "platGbCd": resolved.plat_gb_cd,
            "bun": resolved.bun,
            "ji": resolved.ji,
            "numOfRows": 30,
            "pageNo": 1,
            "_type": "json",
        },
        client=client,
    )
    if resp.status_code != 200:
        raise ApiError(CONNECT_FAIL_MSG, detail=f"bldrgst {resp.status_code}")
    return parse_building_response(resp.text)


# ── RTMS 실거래가 (T2) ───────────────────────────────────────────

def parse_rtms_xml(text: str) -> list[dict]:
    """RTMS XML → item dict 리스트. 게이트웨이 에러·에러코드는 ApiError."""
    try:
        root = _safe_fromstring(text.lstrip())
    except ET.ParseError as e:
        raise ApiError(
            "실거래가 서비스 응답을 해석하지 못했어요. 잠시 후 다시 시도해주세요.",
            detail=f"XML ParseError: {e}",
        ) from None
    if root.tag == "OpenAPI_ServiceResponse":
        raise _gateway_error_message(text)
    code = (root.findtext(".//resultCode") or "").strip()
    if code not in ("00", "000"):
        raise ApiError(
            "실거래가 조회에 실패했어요. 잠시 후 다시 시도해주세요.",
            detail=f"resultCode={code}: {root.findtext('.//resultMsg')}",
        )
    items = []
    for node in root.iter("item"):
        items.append({child.tag: (child.text or "").strip() for child in node})
    return items


async def fetch_rtms_deals(service: str, lawd_cd: str, deal_ymd: str,
                           settings: Settings, client=None) -> list[dict]:
    """RTMS 월 단위 조회. service는 RTMS_SERVICES 값 (예: 'AptTradeDev')."""
    if settings.mode == "mock":
        name = "rtms_apt_trade.xml" if "Trade" in service else "rtms_apt_rent.xml"
        return parse_rtms_xml(_load_fixture(name))
    if not settings.data_go_kr_key:
        raise ApiError(
            "실거래가 조회 설정이 아직 완료되지 않았어요. 관리자에게 문의해주세요.",
            detail="DATA_GO_KR_KEY 미설정",
        )
    url = f"{RTMS_BASE}/RTMSDataSvc{service}/getRTMSDataSvc{service}"
    resp = await _get(
        url,
        params={
            "serviceKey": settings.data_go_kr_key,
            "LAWD_CD": lawd_cd,
            "DEAL_YMD": deal_ymd,
            "numOfRows": 1000,
            "pageNo": 1,
        },
        client=client,
    )
    if resp.status_code != 200:
        raise ApiError(CONNECT_FAIL_MSG, detail=f"rtms {resp.status_code}")
    return parse_rtms_xml(resp.text)


def _amount(v) -> int | None:
    """'82,500' 만원 쉼표 문자열 → 82500. 파싱 불가는 None."""
    s = str(v or "").replace(",", "").strip()
    if not s:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def normalize_deal(item: dict, deal_type: str) -> dict | None:
    """RTMS item → 표시용 정규화 dict. 필수 필드 없으면 None(스킵)."""
    if str(item.get("cdealType") or "").strip():
        return None  # 해제신고된 거래(cdealType='O') — 집계에서 제외
    year = _amount(item.get("dealYear"))
    month = _amount(item.get("dealMonth"))
    if not year or not month:
        return None
    day = _amount(item.get("dealDay")) or 0

    name = ""
    for key in ("aptNm", "offiNm", "mhouseNm", "bldgNm", "houseType"):
        v = str(item.get(key) or "").strip()
        if v:
            name = v
            break

    area = None
    for key in ("excluUseAr", "totalFloorAr", "contractAr"):
        s = str(item.get(key) or "").replace(",", "").strip()
        if s:
            try:
                area = float(s)
                break
            except ValueError:
                pass

    base = {
        "year": year,
        "month": month,
        "day": day,
        "name": name,
        "area": area,
        "floor": str(item.get("floor") or "").strip(),
        "umd": str(item.get("umdNm") or "").strip(),
        "jibun": str(item.get("jibun") or "").strip(),
    }

    if deal_type == "매매":
        amount = _amount(item.get("dealAmount"))
        if amount is None:
            return None
        base["amount"] = amount
    else:  # 전월세
        deposit = _amount(item.get("deposit"))
        if deposit is None:
            return None
        base["deposit"] = deposit
        base["monthly"] = _amount(item.get("monthlyRent")) or 0
        base["contract_type"] = str(item.get("contractType") or "").strip()
    return base
