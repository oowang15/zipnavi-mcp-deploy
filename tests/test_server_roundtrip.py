"""MCP 인메모리 왕복 테스트 — PlayMCP 등록 검증(initialize→tools/list→tools/call) 사전 재현.

mcp.shared.memory 하네스로 실서버 객체를 그대로 물려 네트워크 없이 왕복한다.
FastMCP 인스턴스를 직접 넘기면 하네스가 초기화까지 대신 수행한다.
"""
import asyncio
import json
import re

import mcp.types as types
from mcp.shared.memory import create_connected_server_and_client_session

import zipnavi.server
from zipnavi.formatting import DISCLAIMER_TEXT, MAX_RESPONSE_BYTES, MOCK_BANNER
from zipnavi.knowledge import CONTRACTOR_CHECK, list_checklist_stages, list_permit_types

SERVER = zipnavi.server.mcp

# PlayMCP 도구명 규칙
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _text(result: types.CallToolResult) -> str:
    """TextContent만 허용(PlayMCP 제약)하고 합쳐서 반환."""
    parts = []
    for block in result.content:
        assert isinstance(block, types.TextContent), f"TextContent 아님: {type(block)}"
        parts.append(block.text)
    joined = "\n".join(parts)
    assert len(joined.encode("utf-8")) <= MAX_RESPONSE_BYTES, "24KB 초과"
    return joined


async def _call(name: str, args: dict) -> types.CallToolResult:
    async with create_connected_server_and_client_session(SERVER) as client:
        return await client.call_tool(name, args)


# ── tools/list — PlayMCP 등록 심사 1차 관문 ──────────────────────

def test_tools_list_playmcp_rules():
    async def run():
        async with create_connected_server_and_client_session(SERVER) as client:
            return await client.list_tools()

    result = asyncio.run(run())
    tools = result.tools
    assert len(tools) == 5, f"도구 수 5개 아님: {[t.name for t in tools]}"
    for t in tools:
        assert NAME_RE.match(t.name), f"이름 규칙 위반: {t.name}"
        assert "kakao" not in t.name.lower(), f"금지어 'kakao' 포함: {t.name}"
        assert t.description and t.description.strip(), f"설명 없음: {t.name}"


# ── T1 건축물대장 ────────────────────────────────────────────────

def test_building_info_roundtrip():
    result = asyncio.run(_call(
        "zipnavi_get_building_info",
        {"address": "서울 강남구 역삼동 736-1"},
    ))
    assert not result.isError
    text = _text(result)
    assert "행복타워" in text
    assert DISCLAIMER_TEXT in text  # 면책 고지 필수


def test_building_info_json_format():
    result = asyncio.run(_call(
        "zipnavi_get_building_info",
        {"address": "서울 강남구 역삼동 736-1", "response_format": "json"},
    ))
    assert not result.isError
    parsed = json.loads(_text(result))
    assert "items" in parsed


# ── T2 실거래가 ──────────────────────────────────────────────────

def test_recent_deals_trade():
    result = asyncio.run(_call(
        "zipnavi_get_recent_deals",
        {"address": "서울 강남구 역삼동 736-1", "property_type": "아파트",
         "deal_type": "매매", "months": 3},
    ))
    assert not result.isError
    text = _text(result)
    assert "행복타워" in text
    assert "8억 2,500만원" in text  # dealAmount "82,500" 해석
    assert DISCLAIMER_TEXT in text


def test_recent_deals_rent():
    result = asyncio.run(_call(
        "zipnavi_get_recent_deals",
        {"address": "서울 강남구 역삼동 736-1", "property_type": "아파트",
         "deal_type": "전월세", "months": 3},
    ))
    assert not result.isError
    text = _text(result)
    assert "행복타워" in text


# ── T3 인허가 가이드 ─────────────────────────────────────────────

def test_permit_guide_known():
    ptype = list_permit_types()[0]
    result = asyncio.run(_call("zipnavi_get_permit_guide", {"project_type": ptype}))
    assert not result.isError
    text = _text(result)
    assert ptype in text or len(text) > 100


def test_permit_guide_unknown_is_guidance_not_error():
    # 미지원 유형 → isError 아닌 한국어 안내문 (에러 UX 원칙)
    result = asyncio.run(_call("zipnavi_get_permit_guide", {"project_type": "우주정거장"}))
    assert not result.isError
    text = _text(result)
    assert any("가" <= ch <= "힣" for ch in text)


# ── T4 체크리스트 ────────────────────────────────────────────────

def test_checklist_roundtrip():
    stage = list_checklist_stages()[0]
    result = asyncio.run(_call("zipnavi_renovation_checklist", {"stage": stage}))
    assert not result.isError
    assert "- [ ]" in _text(result)  # 체크박스 렌더링


# ── T5 업체 검증 ─────────────────────────────────────────────────

def test_contractor_check_roundtrip():
    result = asyncio.run(_call("zipnavi_check_contractor", {"business_name": "행복종합건설"}))
    assert not result.isError
    text = _text(result)
    assert CONTRACTOR_CHECK["title"] in text or "행복종합건설" in text


# ── 에러 UX — 주소 미해석도 정상 텍스트 안내 ─────────────────────

def test_unresolvable_address_returns_korean_guidance():
    # mock 픽스처는 어떤 주소든 역삼동으로 해석하므로 빈 주소로 안내문 경로 확인
    result = asyncio.run(_call("zipnavi_get_building_info", {"address": "   "}))
    assert not result.isError
    text = _text(result)
    assert any("가" <= ch <= "힣" for ch in text)


# ── 감수 회귀 — structuredContent 차단·별칭·범위 보정·mock 배너 ──

def test_no_structured_content_duplication():
    # mcp 1.26.0은 str 반환 도구에 structuredContent를 자동 복제(응답 이중화)
    # → structured_output=False로 차단 (감수 #1)
    r1 = asyncio.run(_call(
        "zipnavi_get_building_info", {"address": "서울 강남구 역삼동 736-1"},
    ))
    assert r1.structuredContent is None
    r3 = asyncio.run(_call(
        "zipnavi_get_permit_guide", {"project_type": list_permit_types()[0]},
    ))
    assert r3.structuredContent is None


def test_recent_deals_alias_villa_jeonse():
    # '빌라'→연립다세대, '전세'→전월세 별칭 정규화 (감수 #2)
    result = asyncio.run(_call(
        "zipnavi_get_recent_deals",
        {"address": "서울 강남구 역삼동 736-1", "property_type": "빌라",
         "deal_type": "전세", "months": 3},
    ))
    assert not result.isError
    assert "행복타워" in _text(result)


def test_recent_deals_unsupported_type_is_guidance():
    # 미해석 유형 → isError 아닌 지원 값 목록 안내 (감수 #2)
    result = asyncio.run(_call(
        "zipnavi_get_recent_deals",
        {"address": "서울 강남구 역삼동 736-1", "property_type": "우주선"},
    ))
    assert not result.isError
    assert "지원하지 않는" in _text(result)


def test_recent_deals_out_of_range_months_clamped():
    # months 범위 밖 값은 검증 에러 대신 1~24로 자동 보정 (감수 #2)
    result = asyncio.run(_call(
        "zipnavi_get_recent_deals",
        {"address": "서울 강남구 역삼동 736-1", "property_type": "아파트",
         "deal_type": "매매", "months": 36},
    ))
    assert not result.isError


def test_mock_mode_banner_in_markdown():
    # mock 응답을 실데이터로 오인하지 않도록 배너 명시 (감수 #6)
    result = asyncio.run(_call(
        "zipnavi_get_building_info", {"address": "서울 강남구 역삼동 736-1"},
    ))
    assert MOCK_BANNER in _text(result)
