"""HTTP 종단 왕복 테스트 — 실제 uvicorn 기동 후 /health + streamable-http MCP 왕복.

PlayMCP가 등록 시 수행하는 원격 initialize→tools/list를 로컬 포트에서 재현한다.
"""
import asyncio
import socket
import threading
import time

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import zipnavi.server


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_http_health_and_mcp_roundtrip():
    port = _free_port()
    app = zipnavi.server.mcp.streamable_http_app()
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning",
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            assert time.monotonic() < deadline, "uvicorn 기동 시간 초과"
            time.sleep(0.05)

        base = f"http://127.0.0.1:{port}"

        # 1) /health — 배포 후 생존 확인 경로
        health = httpx.get(f"{base}/health", timeout=5)
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["service"] == "zipnavi"
        assert body["mode"] == "mock"

        # 2) MCP streamable-http 왕복 — PlayMCP 등록 검증 재현
        async def roundtrip():
            async with streamable_http_client(f"{base}/mcp") as (read, write, _):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    assert init.serverInfo.name == "zipnavi_mcp"

                    tools = await session.list_tools()
                    assert len(tools.tools) == 5

                    result = await session.call_tool(
                        "zipnavi_get_building_info",
                        {"address": "서울 강남구 역삼동 736-1"},
                    )
                    assert not result.isError
                    assert "행복타워" in result.content[0].text

        asyncio.run(roundtrip())
    finally:
        server.should_exit = True
        thread.join(timeout=5)
