"""resolver.py 유닛 테스트 — 주소 매핑·폴백·에러 UX (네트워크 0, MockTransport)."""
import asyncio

import httpx
import pytest

from zipnavi.config import Settings
from zipnavi.resolver import (
    AddressResolutionError,
    _pad4,
    from_juso_record,
    from_kakao_document,
    resolve_address,
)

MOCK_SETTINGS = Settings(mode="mock", data_go_kr_key="", kakao_rest_key="", port=8000)
LIVE_SETTINGS = Settings(
    mode="live", data_go_kr_key="k", kakao_rest_key="kk", port=8000, juso_confm_key="jj",
)
LIVE_NO_JUSO = Settings(mode="live", data_go_kr_key="k", kakao_rest_key="kk", port=8000)

KAKAO_DOC = {
    "address": {
        "address_name": "서울 강남구 역삼동 736-1",
        "region_3depth_name": "역삼동",
        "b_code": "1168010100",
        "mountain_yn": "N",
        "main_address_no": "736",
        "sub_address_no": "1",
    }
}

JUSO_REC = {
    "admCd": "1168010100",
    "lnbrMnnm": "736",
    "lnbrSlno": "1",
    "mtYn": "0",
    "emdNm": "역삼동",
    "jibunAddr": "서울특별시 강남구 역삼동 736-1 행복타워",
    "roadAddr": "서울특별시 강남구 테헤란로 100",
    "bdNm": "행복타워",
}


# ── _pad4 ─────────────────────────────────────────────────────────

def test_pad4():
    assert _pad4("736") == "0736"
    assert _pad4("1") == "0001"
    assert _pad4("") == "0000"      # 빈 번지 → 0
    assert _pad4(None) == "0000"
    assert _pad4("12345") is None   # 4자리 초과
    assert _pad4("칠삼육") is None   # 비숫자


# ── 카카오 문서 매핑 ─────────────────────────────────────────────

def test_from_kakao_document():
    r = from_kakao_document(KAKAO_DOC)
    assert r is not None
    assert r.sigungu_cd == "11680"
    assert r.bjdong_cd == "10100"
    assert r.bun == "0736"
    assert r.ji == "0001"
    assert r.plat_gb_cd == "0"
    assert r.jibun_label == "736-1"
    assert r.dong_name == "역삼동"
    assert r.source == "kakao"
    assert r.lawd_cd == "11680"


def test_from_kakao_mountain():
    doc = {"address": {**KAKAO_DOC["address"], "mountain_yn": "Y"}}
    r = from_kakao_document(doc)
    assert r.plat_gb_cd == "1"


def test_from_kakao_bad_bcode():
    doc = {"address": {**KAKAO_DOC["address"], "b_code": "123"}}
    assert from_kakao_document(doc) is None


# ── juso 레코드 매핑 ─────────────────────────────────────────────

def test_from_juso_record():
    r = from_juso_record(JUSO_REC)
    assert r is not None
    assert r.sigungu_cd == "11680"
    assert r.bjdong_cd == "10100"
    assert r.bun == "0736"
    assert r.ji == "0001"
    assert r.plat_gb_cd == "0"
    assert r.jibun_label == "736-1"
    assert r.source == "juso"


def test_from_juso_mountain():
    r = from_juso_record({**JUSO_REC, "mtYn": "1"})
    assert r.plat_gb_cd == "1"


# ── resolve_address (mock 모드 = 픽스처 경유) ────────────────────

def test_resolve_mock_fixture():
    r = asyncio.run(resolve_address("서울 강남구 역삼동 736-1", MOCK_SETTINGS))
    assert r.sigungu_cd == "11680"
    assert r.jibun_label == "736-1"
    assert r.source == "kakao"


def test_resolve_empty_query():
    with pytest.raises(AddressResolutionError) as ei:
        asyncio.run(resolve_address("   ", MOCK_SETTINGS))
    assert "주소" in str(ei.value)  # 한국어 안내문


# ── resolve_address (live 모드 = MockTransport, 네트워크 0) ──────

def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_resolve_kakao_empty_falls_back_to_juso():
    def handler(request: httpx.Request) -> httpx.Response:
        if "kakao" in request.url.host:
            return httpx.Response(200, json={"documents": []})
        return httpx.Response(200, json={
            "results": {"common": {"errorCode": "0"}, "juso": [JUSO_REC]},
        })

    async def run():
        async with _client(handler) as c:
            return await resolve_address("역삼동 736-1", LIVE_SETTINGS, client=c)

    r = asyncio.run(run())
    assert r.source == "juso"
    assert r.sigungu_cd == "11680"


def test_resolve_both_providers_down():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    async def run():
        async with _client(handler) as c:
            return await resolve_address("역삼동 736-1", LIVE_SETTINGS, client=c)

    with pytest.raises(AddressResolutionError) as ei:
        asyncio.run(run())
    msg = str(ei.value)
    assert "불안정" in msg  # SERVICE_UNSTABLE 한국어 안내문


def test_resolve_kakao_down_no_juso_key():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    async def run():
        async with _client(handler) as c:
            return await resolve_address("역삼동 736-1", LIVE_NO_JUSO, client=c)

    with pytest.raises(AddressResolutionError) as ei:
        asyncio.run(run())
    assert "불안정" in str(ei.value)


def test_resolve_no_match_anywhere():
    def handler(request: httpx.Request) -> httpx.Response:
        if "kakao" in request.url.host:
            return httpx.Response(200, json={"documents": []})
        return httpx.Response(200, json={
            "results": {"common": {"errorCode": "0"}, "juso": []},
        })

    async def run():
        async with _client(handler) as c:
            return await resolve_address("이상한 주소어쩌고", LIVE_SETTINGS, client=c)

    with pytest.raises(AddressResolutionError) as ei:
        asyncio.run(run())
    assert "찾지 못했" in str(ei.value)  # RESOLVE_GUIDE
