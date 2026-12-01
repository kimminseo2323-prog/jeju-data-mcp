"""제주 데이터 관제실의 분석 도구 7종과 숫자 검증기를 MCP 서버로 연결한다.

- 계산은 기존 코드(2611_JEJU/app)가 그대로 하고, 이 서버는 MCP 규격으로 감싸기만 한다.
- 도구를 부를 때마다 결과에 id(R1, R2, ...)를 붙여 서버 세션에 보관한다.
- 클라이언트(Claude Code 등)가 답을 쓰면 `verify_answer`로 답 속 숫자·날짜·근거 id를
  보관한 결과와 대조한다. 통과하지 못한 답은 쓰지 않도록 안내한다.

실행: python -m jeju_mcp.server   (stdio)
환경 변수 JEJU_ROOT: 제주 데이터 관제실 폴더(기본값: 이 폴더 옆의 jeju-data-control-room 또는 2611_JEJU)
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

HERE = Path(__file__).resolve().parent.parent
_default = next((p for p in (HERE.parent / "jeju-data-control-room", HERE.parent / "2611_JEJU") if p.exists()), HERE.parent / "jeju-data-control-room")
JEJU_ROOT = Path(os.environ.get("JEJU_ROOT", _default)).resolve()
if str(JEJU_ROOT) not in sys.path:
    sys.path.insert(0, str(JEJU_ROOT))

from app.agent.tools import Toolbox, ToolError, ToolResult  # noqa: E402  (JEJU_ROOT 추가 후 import)
from app.agent.verify import verify  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

Signal = Literal["유동인구", "와이파이", "버스", "외국인"]
Emd = Annotated[str, Field(description="읍면동 이름. 예: '제주시 이호동', '서귀포시 성산읍'. 모르면 list_regions로 확인")]
Date = Annotated[str, Field(description="YYYY-MM-DD")]

INSTRUCTIONS = """제주 읍면동 유동인구·와이파이·버스·외국인 일 단위 데이터를 조회하고 이상 신호를 찾는 도구입니다.
- 숫자는 반드시 도구 결과에서 가져오고, 문장마다 근거 결과 id를 [R1]처럼 붙이세요.
- 답을 사용자에게 보여 주기 전에 verify_answer로 검증하세요. ok=false면 errors를 보고 고친 뒤 다시 검증하세요.
- 원인은 단정하지 말고 check_context·find_co_movements 결과를 근거로 '후보'로 표현하세요."""


class Session:
    """도구 결과를 id와 함께 보관한다(검증기가 대조할 사실표)."""

    def __init__(self) -> None:
        self._tb: Toolbox | None = None
        self.results: dict[str, ToolResult] = {}
        self.seq = 0

    @property
    def toolbox(self) -> Toolbox:
        if self._tb is None:   # 첫 호출 때 한 번만 데이터·문서 색인을 읽는다
            from app.rag.corpus import load_corpus
            from app.rag.index import build_index
            from app.store.cache import CacheStore
            self._tb = Toolbox(CacheStore(JEJU_ROOT / "data" / "cache"), build_index(load_corpus(JEJU_ROOT)))
        return self._tb

    def call(self, name: str, args: dict) -> dict:
        args = {k: v for k, v in args.items() if v is not None}
        t0 = time.perf_counter()
        try:
            self.seq += 1
            rid = f"R{self.seq}"
            r = self.toolbox.dispatch(name, args, rid)
        except ToolError as e:
            self.seq -= 1
            return {"error": str(e)}
        self.results[rid] = r
        out = {"result_id": rid, "data": r.data, "sources": r.sources, "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
        note = self._coverage_note(args)
        if note:
            out["coverage_warning"] = note
        return out

    def _coverage_note(self, args: dict) -> str | None:
        """v0.2: 요청 기간이 자료 기간 밖이면 경고. '자료 없음'을 '이상 0건'으로 읽는 실수를 막는다
        (v0.1 실사용에서 Claude가 자료가 없는 2023년 조회 결과 0건을 '작년엔 이상 없음'으로 해석함)."""
        if not {"signal", "emd"} <= args.keys() or not ({"start", "end"} & args.keys()):
            return None
        try:
            obs = self.toolbox.store.series(args["signal"], args["emd"]).dropna()
        except ToolError:
            return None
        if obs.empty:
            return None
        lo, hi = obs.index.min(), obs.index.max()
        import pandas as pd
        s = pd.Timestamp(args.get("start") or lo)
        e = pd.Timestamp(args.get("end") or hi)
        rng = f"{lo.date()}~{hi.date()}"
        if e < lo or s > hi:
            return f"요청 기간 {s.date()}~{e.date()}은 자료 기간({rng}) 밖입니다. 결과가 0건이어도 '이상 없음'이 아니라 '확인 불가'로 답하세요."
        if s < lo or e > hi:
            return f"요청 기간 일부가 자료 기간({rng}) 밖입니다. 그 구간은 '확인 불가'입니다."
        return None


S = Session()
mcp = MCPServer("jeju-data", instructions=INSTRUCTIONS, version="0.2.0")


@mcp.tool()
def list_regions(signal: Signal = "유동인구") -> dict:
    """신호별로 데이터가 있는 읍면동 목록과 자료 기간을 돌려준다."""
    store = S.toolbox.store
    cov = {k: [str(lo.date()), str(hi.date())] for k, (lo, hi) in (getattr(store, "coverage", {}) or {}).items()}
    return {"signal": signal, "regions": store.regions(signal), "coverage": cov}


@mcp.tool()
def get_series(signal: Signal, emd: Emd, start: Date | None = None, end: Date | None = None) -> dict:
    """읍면동의 일 단위 신호 값을 조회한다(요약 통계와 최근 7일 값)."""
    return S.call("get_series", dict(signal=signal, emd=emd, start=start, end=end))


@mcp.tool()
def detect_anomalies(signal: Signal, emd: Emd, start: Date | None = None, end: Date | None = None,
                     threshold: float = 3.0) -> dict:
    """평소(같은 요일 앞뒤 4주 중앙값)와 크게 다른 날과 이상 구간을 찾는다."""
    return S.call("detect_anomalies", dict(signal=signal, emd=emd, start=start, end=end, threshold=threshold))


@mcp.tool()
def scan_regions(signal: Signal, start: Date | None = None, end: Date | None = None, top: int = 10) -> dict:
    """모든 읍면동을 훑어 기간 안의 이상 구간을 점수 순으로 모은다(어디서 언제 이상했나)."""
    return S.call("scan_regions", dict(signal=signal, start=start, end=end, top=top))


@mcp.tool()
def find_co_movements(date: Date, emd: Emd, exclude_signal: Signal | None = None, window: int = 0) -> dict:
    """그날 같은 읍면동의 다른 신호, 제주 전체 합계, 인근 읍면동도 함께 크게 움직였는지 확인한다."""
    return S.call("find_co_movements", dict(date=date, emd=emd, exclude_signal=exclude_signal, window=window))


@mcp.tool()
def check_context(date: Date, emd: Emd, signal: Signal | None = None) -> dict:
    """그날의 기상·공휴일·행사·입도객 성수기 여부, 작년 같은 시기 반복 여부를 확인한다."""
    return S.call("check_context", dict(date=date, emd=emd, signal=signal))


@mcp.tool()
def nationality_mix(date: Date, emd: Emd, top: int = 3) -> dict:
    """외국인 방문인구가 크게 바뀐 날, 어느 국적이 평소보다 얼마나 늘거나 줄었는지 나눠 본다."""
    return S.call("nationality_mix", dict(date=date, emd=emd, top=top))


@mcp.tool()
def search_docs(query: str, k: int = 3) -> dict:
    """데이터 명세·API 문서·반출 기준에서 관련 내용을 BM25로 검색한다(출처 포함)."""
    return S.call("search_docs", dict(query=query, k=k))


@mcp.tool()
def verify_answer(text: str) -> dict:
    """답 문장을 이 세션의 도구 결과와 대조한다: 숫자·날짜가 인용한 결과([Rn])에 있는지,
    없는 id를 인용하지 않았는지, 원인 주장에 맥락 근거가 있는지. ok=false면 답을 고쳐서 다시 검증한다."""
    v = verify(text, S.results)
    return {"ok": v.ok, "errors": v.errors, "warnings": v.warnings, "results_in_session": sorted(S.results, key=lambda k: int(k[1:]))}


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
