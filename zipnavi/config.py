"""환경설정 — env 기반 로딩. 키 하드코딩 금지, repo 커밋 금지."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    mode: str  # "mock" | "live"
    data_go_kr_key: str  # 공공데이터포털 서비스 키
    kakao_rest_key: str  # 카카오 로컬 API REST 키 (주소 해석용)
    port: int
    juso_confm_key: str = ""  # juso.go.kr 승인키 (주소 폴백용, 선택)


def load_settings() -> Settings:
    """env에서 설정을 읽는다.

    모드 결정 규칙:
    - ZIPNAVI_MODE=mock|live 명시가 최우선
    - 미명시 시: 키 2종이 모두 있으면 live, 아니면 mock
      (키 발급 대기 중에도 mock으로 개발·테스트 가능하게)
    """
    data_key = os.environ.get("DATA_GO_KR_KEY", "").strip()
    kakao_key = os.environ.get("KAKAO_REST_KEY", "").strip()

    mode = os.environ.get("ZIPNAVI_MODE", "").strip().lower()
    if mode not in ("mock", "live"):
        mode = "live" if (data_key and kakao_key) else "mock"

    return Settings(
        mode=mode,
        data_go_kr_key=data_key,
        kakao_rest_key=kakao_key,
        port=int(os.environ.get("ZIPNAVI_PORT", "8000")),
        juso_confm_key=os.environ.get("JUSO_CONFM_KEY", "").strip(),
    )
