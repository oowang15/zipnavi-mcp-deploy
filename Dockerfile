# zipnavi MCP 서버 — Fly.io 배포 이미지
# 진입점: python -m zipnavi.server → main()  (zipnavi/server.py:420,428)
#         → mcp.run(transport="streamable-http")  (server.py:425)
#         FastMCP(host="0.0.0.0", port=ZIPNAVI_PORT, stateless_http, json_response)  (server.py:86)
# 엔드포인트: /mcp (streamable-http) · 헬스체크 /health (server.py:105)
FROM python:3.11-slim

# 테스트 검증 런타임과 동일 계열(3.11.15). 빌드·로그 안정용.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ZIPNAVI_PORT=8080

WORKDIR /app

# 1) 의존성 먼저 — 소스 변경이 pip 레이어 캐시를 깨지 않도록 분리
COPY requirements.txt ./
RUN pip install -r requirements.txt

# 2) 애플리케이션 패키지 + mock 픽스처
#    FIXTURES_DIR = <pkg>/../fixtures = /app/fixtures  (clients.py:22)
#    live 모드(키 주입)에선 미사용이나, 키 없이 부팅(mock) 시 동작하도록 포함
COPY zipnavi ./zipnavi
COPY fixtures ./fixtures

# streamable-http 서버는 0.0.0.0:$ZIPNAVI_PORT 바인드 (문서화용, Fly는 fly.toml로 라우팅)
EXPOSE 8080

CMD ["python", "-m", "zipnavi.server"]
