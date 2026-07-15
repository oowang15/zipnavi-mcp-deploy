"""clients.py 유닛 테스트 — 파서·게이트웨이 에러·DTD 방어·mock 픽스처 (네트워크 0)."""
import asyncio
import json

import pytest

from zipnavi.clients import (
    ApiError,
    RTMS_SERVICES,
    _amount,
    fetch_building_title,
    fetch_kakao_address,
    fetch_rtms_deals,
    normalize_deal,
    parse_building_response,
    parse_rtms_xml,
)
from zipnavi.config import Settings
from zipnavi.resolver import ResolvedAddress

MOCK_SETTINGS = Settings(mode="mock", data_go_kr_key="", kakao_rest_key="", port=8000)

RESOLVED = ResolvedAddress(
    sigungu_cd="11680", bjdong_cd="10100", plat_gb_cd="0",
    bun="0736", ji="0001", dong_name="역삼동", jibun_label="736-1",
    matched_address="서울 강남구 역삼동 736-1", source="kakao",
)

GATEWAY_XML = (
    '<OpenAPI_ServiceResponse><cmmMsgHeader>'
    '<errMsg>SERVICE ERROR</errMsg>'
    '<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>'
    '<returnReasonCode>30</returnReasonCode>'
    '</cmmMsgHeader></OpenAPI_ServiceResponse>'
)


# ── RTMS_SERVICES 라우팅 표 ───────────────────────────────────────

def test_rtms_services_complete():
    assert len(RTMS_SERVICES) == 8
    assert RTMS_SERVICES[("아파트", "매매")] == "AptTradeDev"
    assert RTMS_SERVICES[("아파트", "전월세")] == "AptRent"
    for (ptype, dtype) in RTMS_SERVICES:
        assert ptype in ("아파트", "연립다세대", "단독다가구", "오피스텔")
        assert dtype in ("매매", "전월세")


# ── 건축물대장 파서 ───────────────────────────────────────────────

def test_parse_building_single_dict_item():
    text = json.dumps({"response": {"header": {"resultCode": "00"},
                                    "body": {"items": {"item": {"bldNm": "단일동"}}}}})
    items = parse_building_response(text)
    assert items == [{"bldNm": "단일동"}]


def test_parse_building_empty_items_string():
    # 결과 0건이면 items가 빈 문자열로 오는 공공데이터 특성
    text = json.dumps({"response": {"header": {"resultCode": "00"},
                                    "body": {"items": ""}}})
    assert parse_building_response(text) == []


def test_parse_building_error_code():
    text = json.dumps({"response": {"header": {"resultCode": "99", "resultMsg": "ERR"},
                                    "body": {}}})
    with pytest.raises(ApiError):
        parse_building_response(text)


def test_parse_building_gateway_xml_service_key():
    # JSON을 요청해도 게이트웨이 에러는 XML로 온다 → 서비스 키 안내
    with pytest.raises(ApiError) as ei:
        parse_building_response(GATEWAY_XML)
    assert "서비스 키" in ei.value.user_message


# ── RTMS 파서 ─────────────────────────────────────────────────────

def test_parse_rtms_normal():
    xml = (
        '<response><header><resultCode>000</resultCode></header>'
        '<body><items><item><aptNm>행복타워</aptNm><dealAmount>82,500</dealAmount>'
        '<dealYear>2026</dealYear><dealMonth>6</dealMonth></item></items></body></response>'
    )
    items = parse_rtms_xml(xml)
    assert len(items) == 1
    assert items[0]["dealAmount"] == "82,500"


def test_parse_rtms_gateway_error():
    with pytest.raises(ApiError) as ei:
        parse_rtms_xml(GATEWAY_XML)
    assert "서비스 키" in ei.value.user_message


def test_parse_rtms_bad_result_code():
    xml = ('<response><header><resultCode>10</resultCode>'
           '<resultMsg>ERR</resultMsg></header><body/></response>')
    with pytest.raises(ApiError):
        parse_rtms_xml(xml)


def test_parse_rtms_rejects_dtd():
    # XXE·billion-laughs 방어 — DTD 선언 포함 XML은 파싱 자체를 거부
    evil = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">]>'
            '<response><header><resultCode>000</resultCode></header>'
            '<body><items/></body></response>')
    with pytest.raises(ApiError):
        parse_rtms_xml(evil)


def test_parse_rtms_malformed():
    with pytest.raises(ApiError):
        parse_rtms_xml("깨진 응답 <<<")


# ── 금액·거래 정규화 ─────────────────────────────────────────────

def test_amount_parsing():
    assert _amount("82,500") == 82500
    assert _amount(" 1,234 ") == 1234
    assert _amount("") is None
    assert _amount("협의") is None
    assert _amount(None) is None


def test_normalize_deal_trade():
    item = {"dealYear": "2026", "dealMonth": "6", "dealDay": "15",
            "aptNm": "행복타워", "excluUseAr": "84.98", "floor": "12",
            "umdNm": "역삼동", "jibun": "736-1", "dealAmount": "82,500"}
    d = normalize_deal(item, "매매")
    assert d is not None
    assert d["amount"] == 82500
    assert d["name"] == "행복타워"
    assert d["area"] == 84.98
    assert (d["year"], d["month"], d["day"]) == (2026, 6, 15)


def test_normalize_deal_rent_jeonse():
    item = {"dealYear": "2026", "dealMonth": "6", "aptNm": "행복타워",
            "excluUseAr": "84.98", "floor": "10", "umdNm": "역삼동",
            "jibun": "736-1", "deposit": "50,000", "monthlyRent": "0",
            "contractType": "신규"}
    d = normalize_deal(item, "전월세")
    assert d["deposit"] == 50000
    assert d["monthly"] == 0  # 전세
    assert d["contract_type"] == "신규"


def test_normalize_deal_missing_year_dropped():
    assert normalize_deal({"aptNm": "이상한건"}, "매매") is None


def test_normalize_deal_missing_amount_dropped():
    item = {"dealYear": "2026", "dealMonth": "6", "aptNm": "행복타워"}
    assert normalize_deal(item, "매매") is None


def test_normalize_deal_cancelled_dropped():
    # 해제신고(cdealType='O') 거래는 집계에서 제외 (감수 #11)
    item = {"dealYear": "2026", "dealMonth": "6", "dealDay": "15",
            "aptNm": "행복타워", "excluUseAr": "84.98", "floor": "12",
            "umdNm": "역삼동", "jibun": "736-1", "dealAmount": "82,500",
            "cdealType": "O"}
    assert normalize_deal(item, "매매") is None


def test_normalize_deal_blank_cancel_flag_kept():
    # cdealType이 공백/빈 값이면 정상 거래로 유지
    item = {"dealYear": "2026", "dealMonth": "6", "dealDay": "15",
            "aptNm": "행복타워", "excluUseAr": "84.98", "floor": "12",
            "umdNm": "역삼동", "jibun": "736-1", "dealAmount": "82,500",
            "cdealType": " "}
    assert normalize_deal(item, "매매") is not None


# ── mock 픽스처 경로 (HTTP 0회) ───────────────────────────────────

def test_fetch_building_mock():
    items = asyncio.run(fetch_building_title(RESOLVED, MOCK_SETTINGS))
    assert len(items) == 1
    assert items[0]["bldNm"] == "행복타워"
    assert items[0]["rserthqkDsgnApplyYn"] == "1"


def test_fetch_rtms_trade_mock():
    items = asyncio.run(fetch_rtms_deals("AptTradeDev", "11680", "202606", MOCK_SETTINGS))
    assert len(items) == 4
    assert all("dealAmount" in it for it in items)


def test_fetch_rtms_rent_mock():
    items = asyncio.run(fetch_rtms_deals("AptRent", "11680", "202606", MOCK_SETTINGS))
    assert len(items) == 2
    assert items[0]["deposit"] == "50,000"


def test_fetch_kakao_mock():
    data = asyncio.run(fetch_kakao_address("서울 강남구 역삼동 736-1", MOCK_SETTINGS))
    assert data["documents"][0]["address"]["b_code"] == "1168010100"


def test_live_without_key_raises_korean():
    live_nokey = Settings(mode="live", data_go_kr_key="", kakao_rest_key="", port=8000)

    with pytest.raises(ApiError) as ei:
        asyncio.run(fetch_kakao_address("역삼동", live_nokey))
    assert "설정" in ei.value.user_message

    with pytest.raises(ApiError):
        asyncio.run(fetch_building_title(RESOLVED, live_nokey))
