"""pytest 공통 설정 — zipnavi 패키지 경로 + mock 모드 강제.

zipnavi.server 는 import 시점에 load_settings() 를 실행하므로,
테스트 모듈이 import 되기 전에(=conftest import 시점에) 환경변수를 고정한다.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ["ZIPNAVI_MODE"] = "mock"
