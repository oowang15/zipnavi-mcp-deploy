"""한국어 응답 포맷 — TextContent(markdown) 전용 + 24KB 길이 가드.

PlayMCP 하드 제약 (docs/api-research.md §5):
- 응답은 TextContent만, 마크다운 권장
- 응답 24KB 초과는 등록 반려 사유 → 모든 도구 출력은 clamp_response()를 거친다
- 에러도 스택트레이스 없이 행동유도형 한국어 문장으로
"""

import json
from datetime import date

# ── 상수 ──────────────────────────────────────────────────────────

DISCLAIMER_TEXT = (
    "본 정보는 공공데이터 기반 참고용이며 법적 효력이 없습니다. "
    "계약·인허가 전 건축물대장 원부(세움터)와 관할 행정청을 확인하세요."
)
DISCLAIMER = f"> ⚠️ {DISCLAIMER_TEXT}"

MOCK_NOTICE_TEXT = "데모 모드 응답 — 실제 공공데이터가 아닌 예시 데이터"
MOCK_BANNER = "⚠️ 데모 모드 응답입니다 — 실제 공공데이터가 아닌 예시 데이터예요.\n\n"

MAX_RESPONSE_BYTES = 24 * 1024  # PlayMCP 하드 제약 — 초과 시 등록 반려
_SAFE_LIMIT_BYTES = MAX_RESPONSE_BYTES - 1024  # 잘림 안내문 여유분
_TRUNCATION_NOTICE = "\n\n…(응답이 길어 일부를 줄였어요. 조회 기간이나 범위를 좁혀 다시 시도해주세요.)"

SEUMTEO_URL = "https://cloud.eais.go.kr"  # 세움터 (건축물대장 원부 발급)


# ── 공통 가드·유틸 ────────────────────────────────────────────────

def clamp_response(text: str) -> str:
    """UTF-8 기준 24KB를 넘으면 안전선에서 자르고 안내문을 붙인다 (멀티바이트 경계 안전)."""
    raw = text.encode("utf-8")
    if len(raw) <= MAX_RESPONSE_BYTES:
        return text
    cut = raw[:_SAFE_LIMIT_BYTES].decode("utf-8", errors="ignore")
    return cut + _TRUNCATION_NOTICE


def render_json(payload: dict) -> str:
    """response_format=json 경로 — 24KB 안에서 항상 유효한 JSON을 반환한다."""
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    original_size = len(rendered.encode("utf-8"))
    if original_size <= MAX_RESPONSE_BYTES:
        return rendered

    envelope = {
        "truncated": True,
        "message": (
            "응답이 너무 길어 JSON 전체를 제공하지 못했어요. "
            "조회 기간이나 범위를 좁혀 다시 시도해주세요."
        ),
        "original_size_bytes": original_size,
    }
    return json.dumps(envelope, ensure_ascii=False, indent=2)


def format_man_won(value) -> str:
    """만원 단위 정수 → '8억 2,500만원'. 파싱 불가 값은 원문 반환."""
    try:
        n = int(str(value).replace(",", "").strip())
    except (ValueError, TypeError):
        return str(value)
    if n == 0:
        return "0원"
    sign = "-" if n < 0 else ""
    eok, man = divmod(abs(n), 10_000)
    if eok and man:
        return f"{sign}{eok}억 {man:,}만원"
    if eok:
        return f"{sign}{eok}억원"
    return f"{sign}{man:,}만원"


def format_area(sqm) -> str:
    """㎡ 값 → '84.98㎡ (약 25.7평)'. 0 이하·파싱 불가는 '정보 없음'."""
    try:
        v = float(str(sqm).replace(",", "").strip())
    except (ValueError, TypeError):
        return "정보 없음"
    if v <= 0:
        return "정보 없음"
    return f"{v:,.2f}㎡ (약 {v / 3.3058:.1f}평)"


def describe_use_approval(use_apr_day, today: date | None = None) -> tuple[str, int | None]:
    """사용승인일 'YYYYMMDD' → ('2004년 8월 (준공 후 약 21년 경과)', 21).

    반환 2번째 값은 경과 연수(해석 포인트 생성용). 파싱 불가 시 ('정보 없음', None).
    """
    s = str(use_apr_day or "").strip()
    if len(s) < 6 or not s[:6].isdigit():
        return "정보 없음", None
    year, month = int(s[:4]), int(s[4:6])
    if year < 1800 or not (1 <= month <= 12):
        return "정보 없음", None
    t = today or date.today()
    elapsed = t.year - year - (1 if t.month < month else 0)
    elapsed = max(elapsed, 0)
    if elapsed == 0:
        return f"{year}년 {month}월 (준공 1년 미만 신축)", elapsed
    return f"{year}년 {month}월 (준공 후 약 {elapsed}년 경과)", elapsed


def describe_seismic(apply_yn, ability="") -> str:
    """내진설계 적용 여부 필드 해석. 'Y'/'1'→적용, 'N'/'0'→미적용, 그 외→정보 없음."""
    v = str(apply_yn or "").strip().upper()
    ab = str(ability or "").strip()
    if v in ("Y", "1"):
        base = "✅ 내진설계 적용"
    elif v in ("N", "0"):
        base = "❌ 내진설계 미적용"
    else:
        return "내진설계 정보 없음 — 대장 원부(세움터)에서 확인 권장"
    if ab:
        base += f" (내진능력: {ab})"
    return base


def _int0(v) -> int:
    """대장 숫자 필드 방어 파싱 — 빈 문자열·None·이상값은 0."""
    try:
        return int(float(str(v).replace(",", "").strip()))
    except (ValueError, TypeError):
        return 0


def _fmt_rate(v) -> str:
    try:
        f = float(str(v).strip())
    except (ValueError, TypeError):
        return "정보 없음"
    if f <= 0:
        return "정보 없음"
    return f"{f:.2f}%"


# ── T1: 건축물대장 ────────────────────────────────────────────────

def _building_insights(item: dict, elapsed: int | None, seismic_raw: str) -> list[str]:
    """대장 필드를 근거로 한 해석 포인트 — T1 킬러 피처(스펙 '해설')의 핵심."""
    tips: list[str] = []
    if elapsed is not None:
        year = elapsed
        if year >= 30:
            tips.append(
                f"준공 후 {year}년 경과 — 노후 건축물입니다. 배관·전기·방수 전면 교체 비용을 견적에 반영하고, "
                "리모델링 규모가 크면 대수선 허가 대상인지 확인하세요."
            )
        elif year >= 20:
            tips.append(
                f"준공 후 {year}년 경과 — 배관·방수 등 설비 노후가 시작되는 연식입니다. "
                "인테리어 시 설비 교체를 함께 검토하면 재공사를 줄일 수 있어요."
            )
        elif year <= 3:
            label = "준공 1년 미만" if year == 0 else f"준공 후 {year}년 이내"
            tips.append(
                f"{label} 신축 — 하자담보책임 기간(부위별 2~10년) 내입니다. "
                "하자는 시공사(사업주체)에 보수 청구가 우선이에요."
            )
    seismic = str(seismic_raw or "").strip().upper()
    if seismic in ("N", "0"):
        tips.append(
            "내진설계 미적용 — 1988년 내진설계 의무화 이전 준공이거나 소규모 건축물일 수 있어요. "
            "구조 변경 공사 전 내진 보강 여부를 전문가와 확인하세요."
        )
    purpose = str(item.get("mainPurpsCdNm") or "")
    if "공동주택" in purpose or "아파트" in str(item.get("etcPurps") or ""):
        tips.append(
            "공동주택 — 내부 벽 철거·확장 등 구조 변경은 행위허가(신고) 대상입니다. "
            "공사 전 비내력벽 여부 확인이 필수예요 (zipnavi_get_permit_guide에서 '비내력벽 철거' 참조)."
        )
    strct = str(item.get("strctCdNm") or "")
    if "벽식" in strct or ("콘크리트" in strct and "라멘" not in strct):
        tips.append(
            f"구조: {strct} — 벽이 하중을 받는 구조일 가능성이 있어 벽 철거 전 내력벽 판정이 특히 중요해요."
        )
    return tips


def format_building_markdown(
    items: list[dict],
    address_label: str,
    source: str = "",
    today: date | None = None,
) -> str:
    """건축물대장 표제부 → 한국어 해설 마크다운. items는 1건 이상 보장(0건은 no_building_message)."""
    item = items[0]
    bld_nm = str(item.get("bldNm") or "").strip() or "(건물명 미기재)"
    purpose = str(item.get("mainPurpsCdNm") or "").strip() or "용도 미상"
    etc_purps = str(item.get("etcPurps") or "").strip()
    strct = str(item.get("strctCdNm") or "").strip() or "구조 미상"

    approval_text, elapsed = describe_use_approval(item.get("useAprDay"), today=today)
    seismic_text = describe_seismic(item.get("rserthqkDsgnApplyYn"), item.get("rserthqkAblty"))

    grnd, ugrnd = _int0(item.get("grndFlrCnt")), _int0(item.get("ugrndFlrCnt"))
    floors = f"지상 {grnd}층" + (f" / 지하 {ugrnd}층" if ugrnd else "")
    hhld, fmly, ho = _int0(item.get("hhldCnt")), _int0(item.get("fmlyCnt")), _int0(item.get("hoCnt"))
    units = " · ".join(
        p for p in (
            f"{hhld}세대" if hhld else "",
            f"{fmly}가구" if fmly else "",
            f"{ho}호" if ho else "",
        ) if p
    ) or "정보 없음"

    ride, emgen = _int0(item.get("rideUseElvtCnt")), _int0(item.get("emgenUseElvtCnt"))
    elevator = (
        " · ".join(p for p in (
            f"승용 {ride}대" if ride else "",
            f"비상용 {emgen}대" if emgen else "",
        ) if p) or "없음(또는 미기재)"
    )

    parking_parts = {
        "옥내 자주식": _int0(item.get("indrAutoUtcnt")),
        "옥외 자주식": _int0(item.get("oudrAutoUtcnt")),
        "옥내 기계식": _int0(item.get("indrMechUtcnt")),
        "옥외 기계식": _int0(item.get("oudrMechUtcnt")),
    }
    parking_total = sum(parking_parts.values())
    parking = (
        f"총 {parking_total}대 (" + " · ".join(f"{k} {v}" for k, v in parking_parts.items() if v) + ")"
        if parking_total else "없음(또는 미기재)"
    )

    lines = [
        f"## 🏢 건축물대장 요약 — {address_label}",
        "",
        f"**{bld_nm}** · {purpose}" + (f"({etc_purps})" if etc_purps and etc_purps != purpose else "") + f" · {strct}",
        "",
        "### 핵심 안전 정보",
        f"- **내진설계**: {seismic_text}",
        f"- **사용승인**: {approval_text}",
        f"- **위반건축물 여부**: 오픈API로는 제공되지 않아요 — 정부24 또는 세움터({SEUMTEO_URL})에서 "
        "대장을 발급하면 상단 '위반건축물' 표기로 확인할 수 있어요.",
        "",
        "### 규모·면적",
        f"- 층수: {floors}",
        f"- 연면적: {format_area(item.get('totArea'))} / 건축면적: {format_area(item.get('archArea'))}",
        f"- 건폐율 {_fmt_rate(item.get('bcRat'))} / 용적률 {_fmt_rate(item.get('vlRat'))}",
        f"- 세대·가구·호: {units}",
        "",
        "### 생활 설비",
        f"- 승강기: {elevator}",
        f"- 주차: {parking}",
    ]

    tips = _building_insights(item, elapsed, item.get("rserthqkDsgnApplyYn", ""))
    if tips:
        lines += ["", "### 💡 이 대장에서 읽어야 할 포인트"]
        lines += [f"- {t}" for t in tips]

    if len(items) > 1:
        others = ", ".join(
            (str(x.get("dongNm") or "").strip() or str(x.get("bldNm") or "").strip() or f"표제부 {i + 2}")
            for i, x in enumerate(items[1:5])
        )
        lines += [
            "",
            f"ℹ️ 이 지번에는 표제부가 총 {len(items)}건(동) 있어요. 위는 첫 번째 건 기준이고, "
            f"나머지: {others}{' 외' if len(items) > 5 else ''}. 동별 상세는 세움터에서 확인할 수 있어요.",
        ]

    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def no_building_message(address_label: str) -> str:
    return (
        f"'{address_label}' 위치의 건축물대장 표제부를 찾지 못했어요.\n"
        "- 지번이 정확한지 확인해주세요 (예: '서울 강남구 역삼동 736-1' — 동·리와 번지까지)\n"
        "- 신축 건물은 사용승인 후 대장 등재까지 시간이 걸릴 수 있어요\n"
        f"- 세움터({SEUMTEO_URL})에서 원부 열람으로 재확인할 수 있어요"
    )


# ── T2: 실거래가 ──────────────────────────────────────────────────

def _deal_date(d: dict) -> str:
    day = d.get("day") or 0
    if day:
        return f"{d['year']}-{d['month']:02d}-{day:02d}"
    return f"{d['year']}-{d['month']:02d}"


def _deal_area(d: dict) -> str:
    area = d.get("area")
    if not area:
        return "-"
    return f"{area:.2f}㎡"


def format_deals_markdown(
    deals: list[dict],
    *,
    address_label: str,
    property_type: str,
    deal_type: str,
    months: int,
    scope_note: str,
    partial: bool = False,
    limit: int = 15,
) -> str:
    """정규화된 거래 리스트 → 표 + 요약 마크다운. deals는 1건 이상·최신순 정렬 전제."""
    n = len(deals)
    shown = deals[:limit]
    lines = [
        f"## 💰 실거래가 — {address_label} ({property_type} {deal_type})",
        "",
        f"최근 {months}개월 · {scope_note} · 총 {n}건" + (f" (최신 {limit}건 표시)" if n > limit else ""),
        "",
    ]

    if deal_type == "매매":
        lines += [
            "| 계약일 | 단지·건물 | 전용면적 | 층 | 거래금액 |",
            "|---|---|---|---|---|",
        ]
        for d in shown:
            lines.append(
                f"| {_deal_date(d)} | {d.get('name') or '-'} | {_deal_area(d)} "
                f"| {d.get('floor') or '-'} | {format_man_won(d['amount'])} |"
            )
        amounts = [d["amount"] for d in deals]
        lines += [
            "",
            f"**금액 범위**: {format_man_won(min(amounts))} ~ {format_man_won(max(amounts))} "
            f"(평균 {format_man_won(round(sum(amounts) / n))})",
        ]
    else:  # 전월세
        lines += [
            "| 계약일 | 단지·건물 | 전용면적 | 층 | 보증금 | 월세 | 구분 |",
            "|---|---|---|---|---|---|---|",
        ]
        for d in shown:
            monthly = d.get("monthly") or 0
            kind = "전세" if monthly == 0 else "월세"
            ctype = d.get("contract_type") or ""
            lines.append(
                f"| {_deal_date(d)} | {d.get('name') or '-'} | {_deal_area(d)} | {d.get('floor') or '-'} "
                f"| {format_man_won(d['deposit'])} | {format_man_won(monthly) if monthly else '-'} "
                f"| {kind}{('·' + ctype) if ctype else ''} |"
            )
        jeonse = [d for d in deals if not d.get("monthly")]
        wolse = n - len(jeonse)
        summary = []
        if jeonse:
            deps = [d["deposit"] for d in jeonse]
            summary.append(f"전세 {len(jeonse)}건 (보증금 {format_man_won(min(deps))} ~ {format_man_won(max(deps))})")
        if wolse:
            summary.append(f"월세 {wolse}건")
        lines += ["", "**요약**: " + " · ".join(summary)]

    if partial:
        lines += ["", "⚠️ 일부 월의 조회에 실패해 결과가 불완전할 수 있어요."]
    lines += [
        "",
        "> 실거래 신고는 계약 후 30일 이내라 최신 계약이 아직 반영되지 않았을 수 있고, "
        "해제·정정 신고로 값이 바뀔 수 있어요.",
        DISCLAIMER,
    ]
    return "\n".join(lines)


def no_deals_message(address_label: str, property_type: str, deal_type: str,
                     months: int, partial: bool = False) -> str:
    lines = [
        f"'{address_label}' 지역에서 최근 {months}개월 내 신고된 "
        f"{property_type} {deal_type} 거래를 찾지 못했어요.",
    ]
    if partial:
        lines.append("- 일부 기간은 조회에 실패했어요 — 잠시 후 다시 시도하면 더 나올 수 있어요")
    if months < 24:
        lines.append(f"- 조회 기간을 늘려보세요 (months를 {min(months * 2, 24)}로)")
    lines.append("- 유형을 바꿔보세요 (아파트 ↔ 연립다세대 ↔ 오피스텔, 매매 ↔ 전월세)")
    lines.append("- 실거래 신고는 계약 후 30일 이내라, 최근 계약은 아직 없을 수 있어요")
    return "\n".join(lines)


# ── T3: 인허가 가이드 ─────────────────────────────────────────────

def format_permit_guide(guide: dict) -> str:
    lines = [
        f"## 📋 인허가 가이드 — {guide['title']}",
        "",
        f"**인허가 필요 여부**: {guide['permit']}",
        f"**법적 근거**: {guide['legal_basis']}",
        "",
        "### 절차",
    ]
    lines += [f"{i}. {step}" for i, step in enumerate(guide.get("procedure", []), 1)]
    cautions = guide.get("cautions", [])
    if cautions:
        lines += ["", "### ⚠️ 주의사항"]
        lines += [f"- {c}" for c in cautions]
    scope = guide.get("scope_note")
    if scope:
        lines += ["", f"_적용 범위: {scope}_"]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def unknown_permit_message(project_type: str, supported: list[str]) -> str:
    return (
        f"'{project_type}' 유형의 가이드를 찾지 못했어요. 지원하는 공사 유형:\n"
        + "\n".join(f"- {t}" for t in supported)
        + "\n\n위 유형 중 하나로, 또는 '베란다 확장'·'벽 철거'처럼 구체적인 공사 내용으로 다시 물어봐주세요."
    )


# ── T4: 체크리스트 ────────────────────────────────────────────────

def format_checklist(checklist: dict) -> str:
    lines = [f"## ✅ 인테리어 체크리스트 — {checklist['title']}", ""]
    lines += [f"- [ ] {item}" for item in checklist.get("items", [])]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def unknown_checklist_message(stage: str, supported: list[str]) -> str:
    return (
        f"'{stage}' 단계의 체크리스트를 찾지 못했어요. 지원하는 단계:\n"
        + "\n".join(f"- {s}" for s in supported)
        + "\n\n위 단계 중 하나로 다시 물어봐주세요 (예: '계약 전', '공사 중')."
    )


# ── T5: 시공업체 검증 ─────────────────────────────────────────────

def format_contractor_check(info: dict, business_name: str = "") -> str:
    name = (business_name or "").strip()
    lines = [f"## 🔍 {info['title']}" + (f" — '{name}'" if name else ""), ""]
    if name:
        lines += [
            f"'{name}'의 등록·처분 이력은 아래 공식 사이트에서 상호로 직접 검색해 확인하세요. "
            "(등록업체 정보는 실시간 조회가 공식 사이트에서만 가능해요)",
            "",
        ]
    lines += [info["why"], "", "### 공식 조회처"]
    for link in info["links"]:
        lines.append(f"- **{link['name']}** — {link['url']}\n  - {link['how']}")
    lines += ["", "### 계약 전 확인 체크리스트"]
    lines += [f"- [ ] {c}" for c in info["checklist"]]
    lines += ["", "### 🚩 이런 업체는 주의"]
    lines += [f"- {r}" for r in info["red_flags"]]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


# ── 공통 에러 문구 ────────────────────────────────────────────────

def timeout_message() -> str:
    return (
        "공공데이터 응답이 늦어져 조회를 마치지 못했어요. 잠시 후 다시 시도해주세요.\n"
        "- 조회 기간(months)을 줄이면 응답이 빨라져요\n"
        "- 인허가 가이드(zipnavi_get_permit_guide)·체크리스트(zipnavi_renovation_checklist)는 바로 이용할 수 있어요"
    )


def unsupported_option_message(kind: str, value, supported: list[str]) -> str:
    shown = str(value).strip() or "(빈 값)"
    return (
        f"'{shown}'은(는) 지원하지 않는 {kind}이에요. 지원 값:\n"
        + "\n".join(f"- {s}" for s in supported)
        + "\n\n위 값 중 하나로 다시 시도해주세요."
    )


def error_unexpected() -> str:
    return (
        "일시적인 오류가 발생했어요. 잠시 후 다시 시도해주세요. "
        "계속 실패하면 주소를 더 구체적으로 바꿔보시거나, 인허가 가이드(zipnavi_get_permit_guide)와 "
        "체크리스트(zipnavi_renovation_checklist)는 바로 이용하실 수 있어요."
    )
