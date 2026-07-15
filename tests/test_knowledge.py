"""knowledge.py 유닛 테스트 — 정적 지식 데이터 구조·조회 함수."""
from zipnavi.knowledge import (
    CHECKLISTS,
    CONTRACTOR_CHECK,
    PERMIT_GUIDES,
    find_checklist,
    find_permit_guide,
    list_checklist_stages,
    list_permit_types,
)


# ── 인허가 가이드 ─────────────────────────────────────────────────

def test_every_permit_type_resolvable():
    types = list_permit_types()
    assert len(types) >= 5
    for t in types:
        guide = find_permit_guide(t)
        assert guide is not None, f"제목으로 조회 실패: {t}"
        assert guide["title"]
        assert guide["permit"]
        assert guide["procedure"]


def test_permit_alias_lookup():
    # 데이터에 정의된 별칭으로도 같은 가이드가 나와야 한다
    checked = 0
    for guide in PERMIT_GUIDES.values():
        for alias in guide.get("aliases", []):
            assert find_permit_guide(alias) is not None, f"별칭 조회 실패: {alias}"
            checked += 1
    assert checked > 0, "별칭이 하나도 정의되지 않음"


def test_permit_unknown_returns_none():
    assert find_permit_guide("우주정거장 건설") is None


def test_permit_matcher_disambiguation():
    # 3단 매처(정확 키 → 별칭 정확 → 최장 별칭 포함) — '철거' 오배선 방지 (감수 #7)
    assert find_permit_guide("상가 인테리어")["title"] == PERMIT_GUIDES["commercial_interior"]["title"]
    assert find_permit_guide("벽 철거")["title"] == PERMIT_GUIDES["non_bearing_wall"]["title"]
    assert find_permit_guide("단독주택 리모델링")["title"] == PERMIT_GUIDES["detached_remodel"]["title"]
    assert find_permit_guide("철거")["title"] == PERMIT_GUIDES["demolition"]["title"]


def test_permit_matcher_generic_word_returns_none():
    # 무관 키워드가 아무 가이드에나 걸리면 안 된다
    assert find_permit_guide("보일러 교체") is None


# ── 체크리스트 ────────────────────────────────────────────────────

def test_every_checklist_stage_resolvable():
    stages = list_checklist_stages()
    assert len(stages) == 4
    for s in stages:
        cl = find_checklist(s)
        assert cl is not None
        assert cl["title"]
        assert len(cl["items"]) > 0


def test_checklist_unknown_returns_none():
    assert find_checklist("없는단계") is None


# ── 업체 검증 정보 ────────────────────────────────────────────────

def test_contractor_check_structure():
    assert CONTRACTOR_CHECK["title"]
    assert CONTRACTOR_CHECK["why"]
    assert len(CONTRACTOR_CHECK["links"]) > 0
    for link in CONTRACTOR_CHECK["links"]:
        assert link["name"]
        assert link["url"].startswith("https://"), f"비HTTPS 링크: {link['url']}"
        assert link["how"]
    assert len(CONTRACTOR_CHECK["checklist"]) > 0
    assert len(CONTRACTOR_CHECK["red_flags"]) > 0


def test_static_data_is_korean():
    # 사용자 대면 문자열이 한국어인지 대략 검증 (한글 포함 여부)
    def has_hangul(s: str) -> bool:
        return any("가" <= ch <= "힣" for ch in s)

    assert has_hangul(CONTRACTOR_CHECK["title"])
    for guide in PERMIT_GUIDES.values():
        assert has_hangul(guide["title"])
    for cl in CHECKLISTS.values():
        assert has_hangul(cl["title"])
