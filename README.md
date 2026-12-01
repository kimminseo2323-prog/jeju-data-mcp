# jeju-data-mcp — 제주 데이터 관제실 분석 도구를 MCP 서버로

[제주 데이터 관제실](https://github.com/kimminseo2323-prog/jeju-data-control-room)의 분석 도구 7종과 숫자 검증기를 MCP(Model Context Protocol) 서버로 감쌌습니다. 이 서버를 연결하면 Claude Code 같은 MCP 클라이언트가 제주 읍면동 데이터를 직접 조회하고, 답을 쓴 뒤 검증기로 숫자를 대조합니다.

> **2026-12 지원 준비 중 만든 실습입니다.** 제주 프로젝트(2026-11, 2인 팀장)는 로컬 LLM과 정해진 도구 호출로 만들었고 MCP는 쓰지 않았습니다. 이 레포는 그 도구를 MCP로 연결하는 연습입니다. 계산 코드는 원래 레포 그대로 쓰고 새로 만든 것은 MCP 연결층·테스트·사용 기록입니다.

## 구조

```
Claude Code (MCP 클라이언트)
   │  stdio (MCP)
   ▼
jeju_mcp/server.py ── 도구 호출마다 결과에 id(R1, R2…)를 붙여 세션에 보관
   │  import (읽기만)
   ▼
jeju-data-control-room/app ── 이상 탐지·맥락·문서 검색·검증기 (기존 코드)
   │
   ▼
data/cache (제주데이터허브 수집본 — 이 레포에 없음)
```

## 도구 9개

| 도구 | 하는 일 |
|---|---|
| `list_regions` | 신호별 읍면동 목록과 자료 기간 |
| `get_series` | 읍면동 일 단위 값 요약과 최근 7일 |
| `detect_anomalies` | 평소(같은 요일 앞뒤 4주 중앙값)와 크게 다른 날·구간 |
| `scan_regions` | 43개 읍면동을 훑어 이상 구간을 점수 순으로 |
| `find_co_movements` | 같은 날 다른 신호·제주 전체·인근 읍면동이 함께 움직였는지 |
| `check_context` | 기상·공휴일·행사·입도객 성수기, 작년 같은 시기 반복 여부 |
| `nationality_mix` | 외국인 변화의 국적별 분해 |
| `search_docs` | 데이터 명세·API 문서 BM25 검색 |
| `verify_answer` | 답 문장의 숫자·날짜·근거 id를 세션의 결과와 대조 (ok=false면 고쳐서 다시) |

v0.2부터 요청 기간이 자료 기간 밖이면 결과에 `coverage_warning`을 붙입니다. 실사용에서 찾은 문제를 고친 것으로, 아래 기록에 경위가 있습니다.

## Claude Code에서 실제로 쓴 기록

[demo/README.md](demo/README.md) — 같은 질문으로 두 번 실행했습니다.

| 실행 | MCP 호출 | verify_answer | 시간 |
|---|---|---|---|
| 1차 (v0.1) | 10회 | 통과 | 64초 |
| 2차 (v0.2) | 11회 | 불통과 → 수정 → 통과 | 73초 |

- **1차**: 숫자는 맞았지만, 자료가 없는 2023년 조회 결과 '0건'을 '작년엔 이상 없음'으로 해석했습니다. 검증기는 숫자만 보므로 이 오류를 막지 못했습니다. 그래서 서버에 자료 기간 경고(v0.2)를 넣었습니다.
- **2차**: 근거 없이 원인을 단정한 초안을 검증기가 막았고, Claude가 문장을 고쳐 통과했습니다.

## 실행

```bash
# 1) 제주 데이터 관제실 레포와 데이터 캐시가 옆 폴더에 있어야 합니다 (JEJU_ROOT로 경로 지정 가능)
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
# 2) 테스트 (인메모리 + 실제 stdio 프로세스)
.venv/Scripts/python -m pytest -q      # 6 passed
# 3) Claude Code에 연결
claude -p "<질문>" --mcp-config demo/mcp.json --strict-mcp-config --allowedTools mcp__jeju-data
```

## 한계

- 데이터 캐시(제주데이터허브 수집본)와 문서 원문은 이 레포에 없습니다. 원래 레포와 같은 이유입니다. 캐시가 없으면 테스트를 건너뜁니다.
- 첫 호출 때 데이터와 문서 색인을 읽느라 약 20초가 걸립니다.
- 검증기는 숫자·날짜·근거 id·원인 표현만 확인합니다. 해석의 옳고 그름까지는 보장하지 못합니다(1차 기록 참고).
- 구현에는 Claude Code를 활용했습니다. 설계, 실사용 검토, 문제 판단, 수정 방향은 본인이 정했습니다.
