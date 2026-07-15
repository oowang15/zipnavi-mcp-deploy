"""zipnavi MCP 서버 — 우리집 공사·인테리어 내비게이터.

PlayMCP 제약 준수 (docs/api-research.md §5):
- streamable-http + stateless_http=True + json_response=True
- 응답은 TextContent(마크다운)만, 24KB 가드 (formatting.clamp_response)
- 도구명 zipnavi_* ('kakao' 금지 규칙 회피), 5종 (허용 범위 3~10)
- 에러도 isError 대신 행동유도형 한국어 안내문으로 반환 (LLM이 다음 행동을 잡게)

기동: python -m zipnavi.server  (env: ZIPNAVI_MODE / DATA_GO_KR_KEY / KAKAO_REST_KEY ...)
"""

import asyncio
import sys
from datetime import date
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import __version__
from .clients import (
    ApiError,
    RTMS_SERVICES,
    fetch_building_title,
    fetch_rtms_deals,
    normalize_deal,
)
from .config import load_settings
from .knowledge import (
    CONTRACTOR_CHECK,
    find_checklist,
    find_permit_guide,
    list_checklist_stages,
    list_permit_types,
)
from .formatting import (
    DISCLAIMER_TEXT,
    MOCK_BANNER,
    MOCK_NOTICE_TEXT,
    clamp_response,
    error_unexpected,
    format_building_markdown,
    format_checklist,
    format_contractor_check,
    format_deals_markdown,
    format_permit_guide,
    no_building_message,
    no_deals_message,
    render_json,
    timeout_message,
    unknown_checklist_message,
    unknown_permit_message,
    unsupported_option_message,
)
from .resolver import AddressResolutionError, resolve_address

SETTINGS = load_settings()

_BUDGET_S = 2.6  # p99 3s 예산 내 총 데드라인
_RTMS_CONCURRENCY = 5

_PROPERTY_ALIASES = {
    "아파트": "아파트",
    "연립다세대": "연립다세대", "빌라": "연립다세대", "다세대": "연립다세대", "연립": "연립다세대",
    "단독다가구": "단독다가구", "단독": "단독다가구", "다가구": "단독다가구",
    "주택": "단독다가구", "단독주택": "단독다가구",
    "오피스텔": "오피스텔",
}
_DEAL_ALIASES = {
    "매매": "매매",
    "전월세": "전월세", "전세": "전월세", "월세": "전월세", "임대": "전월세", "임대차": "전월세",
}


def _norm_option(value) -> str:
    return str(value or "").strip().replace(" ", "")


def _mock_wrap(text: str) -> str:
    return MOCK_BANNER + text if SETTINGS.mode == "mock" else text


mcp = FastMCP(
    name="zipnavi_mcp",
    instructions=(
        "우리집 공사·인테리어 내비게이터. 한국의 건축물대장 조회(내진설계·연식·용도·주차·승강기 해설), "
        "부동산 실거래가 조회, 인테리어 인허가 가이드, 단계별 체크리스트, 시공업체 검증 가이드를 제공합니다. "
        "주소는 '서울 강남구 역삼동 736-1'처럼 시·군·구와 동(또는 도로명)을 포함한 전체 주소로 전달하세요."
    ),
    host="0.0.0.0",
    port=SETTINGS.port,
    stateless_http=True,
    json_response=True,
)

# 정적 지식 도구 (T3/T4/T5): 외부 세계와 상호작용 없음
_READONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
# 공공 API 조회 도구 (T1/T2): 읽기 전용이지만 외부 데이터 소스 접근
_READONLY_OPEN = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True)


@mcp.custom_route("/health", methods=["GET"])
async def health(_request: Request) -> JSONResponse:
    return JSONResponse(
        {"status": "ok", "service": "zipnavi", "version": __version__, "mode": SETTINGS.mode}
    )


# ── T1: 건축물대장 해설 ───────────────────────────────────────────

@mcp.tool(annotations=_READONLY_OPEN, structured_output=False)
async def zipnavi_get_building_info(
    address: Annotated[str, Field(
        description="조회할 주소. 시·군·구와 동(또는 도로명)을 포함한 전체 주소 "
                    "(예: '서울 강남구 역삼동 736-1', '서울 강남구 테헤란로 152')",
    )],
    response_format: str = "markdown",
) -> str:
    """주소 한 줄로 건축물대장 표제부를 조회해 스펙을 해설한다.

    내진설계 적용 여부, 사용승인일(연식), 용도, 구조, 층수, 면적, 세대수, 승강기,
    주차대수를 확인하고 공사·거래 관점의 해석 포인트를 함께 제공한다.

    사용 시점: 집·건물의 안전성(내진), 연식, 스펙이 궁금할 때. 인테리어·매매 전 건물 확인.
    사용하지 않을 때: 실거래 가격(zipnavi_get_recent_deals), 공사 인허가 절차
    (zipnavi_get_permit_guide), 위반건축물 여부(오픈API 미제공 — 이 도구가 확인 방법을 안내).
    """
    try:
        address = (address or "").strip()[:200]
        fmt = "json" if str(response_format).strip().lower() == "json" else "markdown"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _BUDGET_S
        try:
            resolved = await asyncio.wait_for(
                resolve_address(address, SETTINGS), timeout=deadline - loop.time()
            )
        except AddressResolutionError as e:
            return str(e)
        try:
            items = await asyncio.wait_for(
                fetch_building_title(resolved, SETTINGS),
                timeout=max(deadline - loop.time(), 0.1),
            )
        except ApiError as e:
            return e.user_message
        label = resolved.display_label
        if not items:
            return no_building_message(label)
        if fmt == "json":
            payload = {
                "address": label,
                "count": len(items),
                "items": items[:5],
                "disclaimer": DISCLAIMER_TEXT,
            }
            if SETTINGS.mode == "mock":
                payload["notice"] = MOCK_NOTICE_TEXT
            return render_json(payload)
        return clamp_response(_mock_wrap(format_building_markdown(items, label)))
    except (asyncio.TimeoutError, TimeoutError):
        return timeout_message()
    except Exception:
        return error_unexpected()


# ── T2: 실거래가 ─────────────────────────────────────────────────

def _recent_months(n: int, today: date | None = None) -> list[str]:
    """오늘 기준 최근 n개월의 'YYYYMM' 리스트 (당월 포함, 최신 먼저)."""
    t = today or date.today()
    out = []
    y, m = t.year, t.month
    for _ in range(n):
        out.append(f"{y}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


@mcp.tool(annotations=_READONLY_OPEN, structured_output=False)
async def zipnavi_get_recent_deals(
    address: Annotated[str, Field(
        description="조회 기준 주소. 시·군·구와 동을 포함한 전체 주소 (예: '서울 강남구 역삼동 736-1')",
    )],
    property_type: Annotated[str, Field(
        description="주택 유형 (지원: 아파트/연립다세대/단독다가구/오피스텔 — 빌라·다세대·단독·주택 등 별칭 허용)",
    )] = "아파트",
    deal_type: Annotated[str, Field(
        description="거래 유형 (지원: 매매/전월세 — 전세·월세·임대 별칭 허용)",
    )] = "매매",
    months: Annotated[int, Field(
        description="조회 기간(개월, 1~24 — 범위 밖 값은 자동 보정)",
    )] = 6,
    response_format: str = "markdown",
) -> str:
    """주소 주변의 부동산 실거래가(국토교통부 신고 자료)를 조회한다.

    같은 지번의 거래가 있으면 그 건물 기준으로, 없으면 같은 법정동 기준으로 좁혀서 보여준다.

    사용 시점: 시세 확인, 매매·전세 가격 비교, 인테리어 투자 대비 시세 판단.
    사용하지 않을 때: 호가·매물 검색(실거래 신고 자료만 제공), 건물 스펙(zipnavi_get_building_info).
    """
    try:
        address = (address or "").strip()[:200]
        fmt = "json" if str(response_format).strip().lower() == "json" else "markdown"
        try:
            months = max(1, min(int(months), 24))
        except (TypeError, ValueError):
            months = 6
        ptype = _PROPERTY_ALIASES.get(_norm_option(property_type))
        if ptype is None:
            return unsupported_option_message(
                "주택 유형", property_type, sorted(set(_PROPERTY_ALIASES.values()))
            )
        dtype = _DEAL_ALIASES.get(_norm_option(deal_type))
        if dtype is None:
            return unsupported_option_message(
                "거래 유형", deal_type, sorted(set(_DEAL_ALIASES.values()))
            )
        service = RTMS_SERVICES[(ptype, dtype)]

        loop = asyncio.get_running_loop()
        deadline = loop.time() + _BUDGET_S
        try:
            resolved = await asyncio.wait_for(
                resolve_address(address, SETTINGS), timeout=deadline - loop.time()
            )
        except AddressResolutionError as e:
            return str(e)
        label = resolved.display_label

        yms = _recent_months(months)
        sem = asyncio.Semaphore(_RTMS_CONCURRENCY)  # 호출 내부 생성 (루프 바인딩 회피)

        async def _one(ym: str):
            async with sem:
                return await fetch_rtms_deals(service, resolved.lawd_cd, ym, SETTINGS)

        tasks = [asyncio.create_task(_one(ym)) for ym in yms]
        done, pending = await asyncio.wait(tasks, timeout=max(deadline - loop.time(), 0.1))
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        results = []
        for t in tasks:
            if t in pending:  # ⚠️ t.exception() 금지 — 취소된 태스크는 CancelledError raise
                results.append(ApiError(
                    "공공데이터 응답이 늦어져 일부 월을 조회하지 못했어요. 잠시 후 다시 시도해주세요.",
                    detail="deadline exceeded",
                ))
            else:
                exc = t.exception()
                results.append(exc if exc is not None else t.result())
        items: list[dict] = []
        failures: list[BaseException] = []
        for r in results:
            if isinstance(r, BaseException):
                failures.append(r)
            else:
                items.extend(r)
        if failures and not items and len(failures) == len(yms):
            first = failures[0]
            if isinstance(first, ApiError):
                return first.user_message
            raise first
        partial = bool(failures)

        # 월별 mock 중복·신고 중복 제거
        seen: set = set()
        deals: list[dict] = []
        for item in items:
            key = tuple(sorted(item.items()))
            if key in seen:
                continue
            seen.add(key)
            d = normalize_deal(item, dtype)
            if d:
                deals.append(d)

        # 범위 좁히기: 같은 동 → 같은 지번
        scope_note = "시군구 전체 기준"
        if resolved.dong_name:
            dong_hits = [d for d in deals if d["umd"] == resolved.dong_name]
            if dong_hits:
                deals = dong_hits
                scope_note = f"{resolved.dong_name} 기준"
                jibun_hits = [d for d in deals if d["jibun"] == resolved.jibun_label]
                if jibun_hits:
                    deals = jibun_hits
                    scope_note = f"해당 지번({resolved.jibun_label}) 거래"

        deals.sort(key=lambda d: (d["year"], d["month"], d["day"]), reverse=True)
        if not deals:
            return no_deals_message(label, ptype, dtype, months, partial=partial)

        if fmt == "json":
            payload = {
                "address": label,
                "property_type": ptype,
                "deal_type": dtype,
                "months": months,
                "scope": scope_note,
                "count": len(deals),
                "deals": deals[:50],
                "partial": partial,
                "disclaimer": DISCLAIMER_TEXT,
            }
            if SETTINGS.mode == "mock":
                payload["notice"] = MOCK_NOTICE_TEXT
            return render_json(payload)
        return clamp_response(_mock_wrap(format_deals_markdown(
            deals,
            address_label=label,
            property_type=ptype,
            deal_type=dtype,
            months=months,
            scope_note=scope_note,
            partial=partial,
        )))
    except (asyncio.TimeoutError, TimeoutError):
        return timeout_message()
    except Exception:
        return error_unexpected()


# ── T3: 인허가 가이드 ────────────────────────────────────────────

@mcp.tool(annotations=_READONLY, structured_output=False)
async def zipnavi_get_permit_guide(
    project_type: Annotated[str, Field(
        description="공사 유형 또는 공사 내용 (예: '베란다 확장', '비내력벽 철거', '단순 인테리어', "
                    "'대수선', '증축', '용도변경', '철거', '상가 인테리어', '단독주택 리모델링')",
    )],
    response_format: str = "markdown",
) -> str:
    """공사 유형별 인허가 필요 여부·법적 근거·절차·주의사항을 안내한다.

    사용 시점: "베란다 확장에 허가 필요해?", "벽 철거해도 돼?" 같은 인허가 질문.
    사용하지 않을 때: 특정 건물의 스펙 확인(zipnavi_get_building_info),
    공사 진행 관리(zipnavi_renovation_checklist).
    """
    try:
        project_type = (project_type or "").strip()[:100]
        fmt = "json" if str(response_format).strip().lower() == "json" else "markdown"
        guide = find_permit_guide(project_type)
        if guide is None:
            return unknown_permit_message(project_type, list_permit_types())
        if fmt == "json":
            return render_json({**guide, "disclaimer": DISCLAIMER_TEXT})
        return clamp_response(format_permit_guide(guide))
    except Exception:
        return error_unexpected()


# ── T4: 인테리어 체크리스트 ──────────────────────────────────────

@mcp.tool(annotations=_READONLY, structured_output=False)
async def zipnavi_renovation_checklist(
    stage: Annotated[str, Field(
        description="공사 단계 (예: '계약 전', '시공 전', '시공 중', '준공 후')",
    )],
    response_format: str = "markdown",
) -> str:
    """인테리어 공사의 단계별 체크리스트를 제공한다 (계약 전 → 시공 전 → 시공 중 → 준공 후).

    사용 시점: 인테리어 계약·착공·시공관리·검수 각 단계에서 챙길 것을 물을 때.
    사용하지 않을 때: 인허가 필요 여부(zipnavi_get_permit_guide),
    업체 신뢰성 확인(zipnavi_check_contractor).
    """
    try:
        stage = (stage or "").strip()[:50]
        fmt = "json" if str(response_format).strip().lower() == "json" else "markdown"
        checklist = find_checklist(stage)
        if checklist is None:
            return unknown_checklist_message(stage, list_checklist_stages())
        if fmt == "json":
            return render_json({**checklist, "disclaimer": DISCLAIMER_TEXT})
        return clamp_response(format_checklist(checklist))
    except Exception:
        return error_unexpected()


# ── T5: 시공업체 검증 ────────────────────────────────────────────

@mcp.tool(annotations=_READONLY, structured_output=False)
async def zipnavi_check_contractor(
    business_name: Annotated[str, Field(
        description="확인하려는 시공업체 상호 (선택 — 비우면 일반 검증 가이드 제공)",
    )] = "",
    response_format: str = "markdown",
) -> str:
    """시공업체의 등록·처분 이력을 확인하는 방법과 계약 전 체크리스트를 안내한다.

    건설산업기본법상 1,500만원 이상 실내건축 공사는 등록업체만 시공 가능 — KISCON 등
    공식 조회처와 확인 절차, 주의해야 할 업체의 특징을 알려준다.

    사용 시점: "이 업체 믿을 만해?", 시공사 계약 전 검증 방법을 물을 때.
    사용하지 않을 때: 공사 인허가 절차(zipnavi_get_permit_guide),
    단계별 진행 관리(zipnavi_renovation_checklist).
    """
    try:
        business_name = (business_name or "").strip()[:100]
        fmt = "json" if str(response_format).strip().lower() == "json" else "markdown"
        if fmt == "json":
            return render_json({
                **CONTRACTOR_CHECK,
                "business_name": business_name,
                "disclaimer": DISCLAIMER_TEXT,
            })
        return clamp_response(format_contractor_check(CONTRACTOR_CHECK, business_name))
    except Exception:
        return error_unexpected()


def main() -> None:
    if SETTINGS.mode == "mock":
        print("[zipnavi] mode=mock — 실데이터 아님 (DATA_GO_KR_KEY/KAKAO_REST_KEY 설정 시 live)", file=sys.stderr)
    else:
        print("[zipnavi] mode=live — 공공데이터 실조회", file=sys.stderr)
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
