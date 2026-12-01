"""MCP 규격으로 도구를 부르고(인메모리 + 실제 stdio 프로세스), 검증기가 틀린 숫자를 막는지 확인한다.
실제 제주데이터허브 캐시(2611_JEJU/data/cache)가 있어야 돈다."""
import json
import sys
from pathlib import Path

import pytest
from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters

from jeju_mcp.server import JEJU_ROOT, S, mcp

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(not (JEJU_ROOT / "data" / "cache").exists(), reason="데이터 캐시 없음")]
ROOT = Path(__file__).resolve().parent.parent
Q = {"signal": "유동인구", "emd": "제주시 이호동", "start": "2024-07-20", "end": "2024-08-05"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


def body(r) -> dict:
    return json.loads(r.content[0].text)


async def test_tools_listed():
    async with Client(mcp) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == {"list_regions", "get_series", "detect_anomalies", "scan_regions", "find_co_movements",
                     "check_context", "nationality_mix", "search_docs", "verify_answer"}


async def test_result_ids_and_values():
    async with Client(mcp) as c:
        r = body(await c.call_tool("detect_anomalies", Q))
    assert r["result_id"].startswith("R")
    peak = max(r["data"]["episodes"], key=lambda e: e["peak_pct"])
    assert (peak["peak_date"], peak["peak_value"], peak["peak_pct"]) == ("2024-07-28", 96373.0, 103.8)   # 데모 화면과 같은 값


async def test_verify_blocks_changed_number():
    async with Client(mcp) as c:
        rid = body(await c.call_tool("detect_anomalies", Q))["result_id"]
        good = f"2024-07-28 값은 96,373명으로 기대값 47,287.5보다 103.8% 많았습니다 [{rid}]."
        bad = good.replace("96,373", "98,373")
        ok = body(await c.call_tool("verify_answer", {"text": good}))
        ng = body(await c.call_tool("verify_answer", {"text": bad}))
        no_cite = body(await c.call_tool("verify_answer", {"text": "2024-07-28 값은 96,373명이었습니다."}))
        ghost = body(await c.call_tool("verify_answer", {"text": "값은 96,373명이었습니다 [R999]."}))
    assert ok["ok"] is True
    assert ng["ok"] is False and any("98,373" in e for e in ng["errors"])
    assert no_cite["ok"] is False
    assert ghost["ok"] is False


async def test_out_of_coverage_warns():
    """v0.1 실사용에서 찾은 문제: 자료가 없는 2023년 조회 결과 0건을 '작년엔 이상 없음'으로 해석. v0.2에서 경고를 붙인다."""
    async with Client(mcp) as c:
        old = body(await c.call_tool("detect_anomalies", {**Q, "start": "2023-07-15", "end": "2023-08-10"}))
        cur = body(await c.call_tool("detect_anomalies", Q))
    assert old["data"]["count"] == 0 and "확인 불가" in old["coverage_warning"]
    assert "coverage_warning" not in cur


async def test_unknown_region_returns_error_not_crash():
    async with Client(mcp) as c:
        r = body(await c.call_tool("get_series", {"signal": "유동인구", "emd": "없는동"}))
    assert "error" in r


async def test_stdio_process():
    """실제 클라이언트처럼 별도 프로세스(stdio)로 서버를 띄워 호출한다."""
    params = StdioServerParameters(command=sys.executable, args=["-m", "jeju_mcp.server"], cwd=ROOT)
    async with Client(params, read_timeout_seconds=120) as c:
        r = body(await c.call_tool("get_series", Q))
    assert r["data"]["days"] == 17 and r["data"]["recent"]["2024-08-02"] == 59635.0
