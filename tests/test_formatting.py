"""formatting.py 유닛 테스트 — 금액/면적/연식/내진 해석 + 24KB 가드."""
import json
from datetime import date

from zipnavi.formatting import (
    DISCLAIMER_TEXT,
    MAX_RESPONSE_BYTES,
    clamp_response,
    describe_seismic,
    describe_use_approval,
    format_area,
    format_man_won,
    no_deals_message,
    render_json,
    timeout_message,
    unsupported_option_message,
)


# ── format_man_won ────────────────────────────────────────────────

def test_man_won_eok_and_man():
    assert format_man_won(82500) == "8억 2,500만원"


def test_man_won_exact_eok():
    assert format_man_won(10000) == "1억원"


def test_man_won_under_eok():
    assert format_man_won(9700) == "9,700만원"


def test_man_won_comma_string_input():
    assert format_man_won("82,500") == "8억 2,500만원"


def test_man_won_zero():
    assert format_man_won(0) == "0원"


def test_man_won_negative():
    assert format_man_won(-5000) == "-5,000만원"


def test_man_won_unparseable_returns_original():
    assert format_man_won("협의") == "협의"


# ── format_area ───────────────────────────────────────────────────

def test_area_normal():
    out = format_area(84.98)
    assert "84.98㎡" in out
    assert "평" in out


def test_area_zero_and_bad():
    assert format_area(0) == "정보 없음"
    assert format_area("없음") == "정보 없음"
    assert format_area(None) == "정보 없음"


# ── describe_use_approval ─────────────────────────────────────────

def test_use_approval_normal():
    text, elapsed = describe_use_approval("20040820", today=date(2026, 7, 3))
    assert "2004년 8월" in text
    assert elapsed == 21


def test_use_approval_month_boundary():
    # 오늘 달(month)이 승인 달보다 앞이면 만 나이 방식으로 1년 차감
    _, before = describe_use_approval("20200801", today=date(2026, 7, 1))
    _, after = describe_use_approval("20200601", today=date(2026, 7, 1))
    assert before == 5
    assert after == 6


def test_use_approval_bad_input():
    assert describe_use_approval("") == ("정보 없음", None)
    assert describe_use_approval(None) == ("정보 없음", None)
    assert describe_use_approval("20049920") == ("정보 없음", None)


# ── describe_seismic ──────────────────────────────────────────────

def test_seismic_applied_with_ability():
    out = describe_seismic("1", "Ⅶ-0.196g")
    assert out.startswith("✅")
    assert "Ⅶ-0.196g" in out


def test_seismic_not_applied():
    assert describe_seismic("N").startswith("❌")


def test_seismic_unknown():
    assert "정보 없음" in describe_seismic("")


# ── clamp_response (24KB PlayMCP 하드 제약) ───────────────────────

def test_clamp_short_text_unchanged():
    assert clamp_response("짧은 응답") == "짧은 응답"


def test_clamp_over_limit_korean_multibyte_safe():
    # 한글(3바이트)로 24KB 초과 텍스트 — 멀티바이트 경계에서 깨지지 않아야 함
    big = "가나다라마바사아" * 4000  # 8자 × 3바이트 × 4000 = 96KB
    out = clamp_response(big)
    assert len(out.encode("utf-8")) <= MAX_RESPONSE_BYTES
    assert "줄였어요" in out


def test_clamp_exactly_at_limit_unchanged():
    text = "a" * MAX_RESPONSE_BYTES
    assert clamp_response(text) == text


# ── render_json ───────────────────────────────────────────────────

def test_render_json_korean_preserved():
    payload = {"주소": "역삼동", "disclaimer": DISCLAIMER_TEXT}
    out = render_json(payload)
    assert "역삼동" in out  # ensure_ascii=False
    assert out == json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    parsed = json.loads(out)
    assert parsed["주소"] == "역삼동"


def test_render_json_oversized_returns_valid_truncation_envelope():
    payload = {"내용": "가" * MAX_RESPONSE_BYTES}

    out = render_json(payload)
    parsed = json.loads(out)

    assert len(out.encode("utf-8")) <= MAX_RESPONSE_BYTES
    assert parsed["truncated"] is True
    assert "범위를 좁혀" in parsed["message"]
    assert parsed["original_size_bytes"] > MAX_RESPONSE_BYTES


# ── no_deals_message (0건 행동유도 안내 — 감수 #9) ────────────────

def test_no_deals_suggests_doubled_months():
    msg = no_deals_message("역삼동 736-1", "아파트", "매매", 6)
    assert "'역삼동 736-1'" in msg
    assert "months를 12로" in msg


def test_no_deals_at_max_months_no_self_suggestion():
    # 이미 24개월 조회면 "기간을 늘려보세요" 제안이 나오면 안 된다
    msg = no_deals_message("역삼동 736-1", "아파트", "매매", 24)
    assert "조회 기간을 늘려보세요" not in msg


def test_no_deals_partial_failure_notice():
    msg = no_deals_message("역삼동 736-1", "아파트", "매매", 6, partial=True)
    assert "실패" in msg


# ── 신축(당해 준공) 연식 0년 표기 — 감수 #8 ───────────────────────

def test_use_approval_new_building_zero_years():
    text, elapsed = describe_use_approval("20260101", today=date(2026, 7, 3))
    assert elapsed == 0
    assert "준공 1년 미만 신축" in text


# ── timeout / unsupported_option 안내문 — 감수 #4·#2 ──────────────

def test_timeout_message_is_actionable_korean():
    msg = timeout_message()
    assert "다시 시도" in msg
    assert "months" in msg


def test_unsupported_option_lists_supported_values():
    msg = unsupported_option_message("주택 유형", "우주선", ["아파트", "오피스텔"])
    assert "지원하지 않는" in msg
    assert "- 아파트" in msg


def test_unsupported_option_blank_value_shown():
    msg = unsupported_option_message("거래 유형", "   ", ["매매", "전월세"])
    assert "(빈 값)" in msg
