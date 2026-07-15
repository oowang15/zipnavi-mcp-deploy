"""주소 해석 — 자연어 주소 → 건축물대장/실거래가 조회 코드.

파이프라인 (docs/api-research.md §3):
  카카오 로컬 API (1차) → juso.go.kr (폴백, confmKey 있을 때만)

변환 매핑:
  b_code/admCd(법정동코드 10자리) → sigunguCd(앞 5) + bjdongCd(뒤 5)
  main_address_no/lnbrMnnm → bun(4자리 zero-pad), sub_address_no/lnbrSlno → ji
  mountain_yn "Y"/mtYn "1" → platGbCd "1"(산), 아니면 "0"(대지)

⚠️ 카카오 로컬 API 응답은 저장(캐시·채록) 금지 — 즉시 변환·소비만 한다 (약관).
"""

from dataclasses import dataclass

from .clients import ApiError, fetch_juso_address, fetch_kakao_address
from .config import Settings

RESOLVE_GUIDE = (
    "주소를 찾지 못했어요. '서울 강남구 역삼동 736-1' 또는 '서울 강남구 테헤란로 152'처럼 "
    "시·군·구와 동(또는 도로명)을 포함한 전체 주소로 다시 시도해주세요."
)

SERVICE_UNSTABLE = (
    "주소 검색 서비스가 일시적으로 불안정해요. 잠시 후 다시 시도해주세요."
)


class AddressResolutionError(Exception):
    """주소 해석 실패 — str(e)가 그대로 사용자 안내문."""


@dataclass(frozen=True)
class ResolvedAddress:
    sigungu_cd: str      # 시군구코드 5자리 (= RTMS LAWD_CD)
    bjdong_cd: str       # 법정동코드 뒤 5자리
    plat_gb_cd: str      # "0" 대지 / "1" 산
    bun: str             # 번 4자리 zero-pad
    ji: str              # 지 4자리 zero-pad
    dong_name: str       # 법정동명 (예: "역삼동") — RTMS umdNm 필터용
    jibun_label: str     # "736-1" 평문 (산 접두 없음) — RTMS jibun 비교용
    matched_address: str  # 검색 API가 매칭한 전체 주소 (표시용)
    source: str          # "kakao" | "juso"

    @property
    def lawd_cd(self) -> str:
        return self.sigungu_cd

    @property
    def display_label(self) -> str:
        prefix = "산 " if self.plat_gb_cd == "1" else ""
        return self.matched_address or f"{self.dong_name} {prefix}{self.jibun_label}"


def _pad4(v) -> str | None:
    """번지 값 → 4자리 zero-pad. 빈 값은 '0000', 숫자 아님·4자리 초과는 None(무효)."""
    s = str(v or "").strip()
    if not s:
        s = "0"
    if not s.isdigit() or len(s) > 4:
        return None
    return s.zfill(4)


def from_kakao_document(doc: dict) -> ResolvedAddress | None:
    """카카오 로컬 문서 1건 → ResolvedAddress. 지번 정보 불충분 시 None."""
    addr = doc.get("address") or {}
    b_code = str(addr.get("b_code") or "").strip()
    if len(b_code) != 10 or not b_code.isdigit():
        return None
    bun = _pad4(addr.get("main_address_no"))
    ji = _pad4(addr.get("sub_address_no"))
    if bun is None or ji is None or bun == "0000":
        return None
    dong = str(addr.get("region_3depth_name") or "").strip()
    jibun = str(int(bun)) + (f"-{int(ji)}" if int(ji) else "")
    return ResolvedAddress(
        sigungu_cd=b_code[:5],
        bjdong_cd=b_code[5:],
        plat_gb_cd="1" if str(addr.get("mountain_yn") or "").upper() == "Y" else "0",
        bun=bun,
        ji=ji,
        dong_name=dong,
        jibun_label=jibun,
        matched_address=str(addr.get("address_name") or doc.get("address_name") or "").strip(),
        source="kakao",
    )


def from_juso_record(rec: dict) -> ResolvedAddress | None:
    """juso.go.kr 레코드 1건 → ResolvedAddress. 지번 정보 불충분 시 None."""
    adm_cd = str(rec.get("admCd") or "").strip()
    if len(adm_cd) != 10 or not adm_cd.isdigit():
        return None
    bun = _pad4(rec.get("lnbrMnnm"))
    ji = _pad4(rec.get("lnbrSlno"))
    if bun is None or ji is None or bun == "0000":
        return None
    dong = str(rec.get("emdNm") or "").strip()
    jibun = str(int(bun)) + (f"-{int(ji)}" if int(ji) else "")
    return ResolvedAddress(
        sigungu_cd=adm_cd[:5],
        bjdong_cd=adm_cd[5:],
        plat_gb_cd="1" if str(rec.get("mtYn") or "").strip() == "1" else "0",
        bun=bun,
        ji=ji,
        dong_name=dong,
        jibun_label=jibun,
        matched_address=str(rec.get("jibunAddr") or rec.get("roadAddr") or "").strip(),
        source="juso",
    )


async def resolve_address(query: str, settings: Settings, client=None) -> ResolvedAddress:
    """자연어 주소 → ResolvedAddress. 실패 시 AddressResolutionError(한국어 안내문)."""
    query = (query or "").strip()
    if not query:
        raise AddressResolutionError(RESOLVE_GUIDE)

    kakao_failed = False
    try:
        payload = await fetch_kakao_address(query, settings, client=client)
        for doc in payload.get("documents") or []:
            resolved = from_kakao_document(doc)
            if resolved:
                return resolved
    except ApiError:
        kakao_failed = True

    if settings.juso_confm_key:
        try:
            payload = await fetch_juso_address(query, settings, client=client)
            results = (payload.get("results") or {}).get("juso") or []
            for rec in results:
                resolved = from_juso_record(rec)
                if resolved:
                    return resolved
        except ApiError:
            if kakao_failed:
                # 두 검색 제공자 모두 통신 실패 — 주소 문제가 아니라 서비스 문제
                raise AddressResolutionError(SERVICE_UNSTABLE) from None
    elif kakao_failed:
        raise AddressResolutionError(SERVICE_UNSTABLE) from None

    raise AddressResolutionError(RESOLVE_GUIDE)
