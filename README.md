# 근거 검증 전화 응대 MCP (2026 Be My Agent 출품작)

문서(지침·메뉴판·안내문)를 등록하면, 전화 응대에서 나가는 말이 그 문서 근거를 통과하게 만드는 MCP 서버입니다.
사람이 받든(모드 A, 행정 민원) AI가 받든(모드 B, 동네 가게) 같은 도구를 씁니다.

- 질문 → 근거 원문(문서·판·쪽) 또는 `NO_EVIDENCE`
- 사람/AI가 한 안내 → 문서와 대조해 `pass / warn / fail` + 이유 코드
- "작년엔/내년엔" → 판별 차이, 미확정 개편안 구분
- 통화 후 → 근거를 통과한 안내만 담은 문자 초안 / 답 못 한 문의는 전달 메모

**서버 안에서 모델을 부르지 않습니다.** 검색은 BM25, 판정은 숫자·단위 규칙 비교라 같은 입력이면 같은 결과(`trace_id`)가 나옵니다.
답 문장은 이 서버를 붙인 에이전트의 모델이 근거 인용만으로 씁니다.

## 도구

| 도구 | 하는 일 |
| --- | --- |
| `list_kbs` | 문서 묶음과 판 목록 (`welfare`, `cafe` 시연 묶음 내장) |
| `ingest_docs` | 붙여 넣은 텍스트·마크다운·CSV 등록. 같은 내용 → 같은 kb_id·해시 |
| `answer_with_evidence` | 근거 원문 검색, 근거 없음·개인 조회·안전(알레르기) 판별 |
| `check_utterance` | 금액·나이·기간·시각·날짜 대조. `VALUE_MISMATCH`, `OUTDATED_VERSION`, `UNCONFIRMED_AS_FACT`, `NO_EVIDENCE`, `UNSAFE_CLAIM`, `NEEDS_REVIEW` |
| `compare_versions` | 이전 판 ↔ 현재 판 같은 항목 짝짓기, 값 차이, 미확정 개편안 |
| `call_summary_sms` | 화자 표시 대본 → 검증 통과 안내만 문자 초안, 틀린 안내는 excluded |
| `handoff_memo` | 답하지 않은 문의를 사장님·담당자용 메모로 |

## 실행

```powershell
uv venv .venv --python 3.12; uv pip install --python .venv -r requirements.txt
$env:DATA_DIR="data"; $env:STORE_DIR=".store"; .venv\Scripts\python -m app.server   # http://localhost:8000/mcp
.venv\Scripts\python -m tests.run_scenarios          # 시나리오 37개 + 재현성 + 인용 원문 확인
.venv\Scripts\python -m unittest tests.test_photo_specs   # 사진 수량·규격·촬영 시기 (data/initial-store 사용)
.venv\Scripts\python -m tests.mcp_client_check http://localhost:8000/mcp
```

## Be My Agent 빌더 등록

리소스 → MCP Server → MCP Server 생성 → **Git 소스 빌드**

| 항목 | 값 |
| --- | --- |
| Git URL / 브랜치 | 이 저장소 / `main` |
| Dockerfile 경로 | `Dockerfile` |
| 컨테이너 포트 | `8000` |
| 환경 변수·시크릿 | 없음 (외부 API를 부르지 않음) |
| 엔드포인트 | `/mcp` (Streamable HTTP, stateless), 상태 확인 `GET /health` |

## 데이터와 출처

- `data/packs/welfare`: 보건복지부 「2025·2026 아동수당 사업안내」, 「2026 첫만남이용권 사업안내」, 「2026 복지서비스(아동·청소년)」, 보건복지부·정책브리핑 보도자료 3건을 텍스트로 변환해 나눈 것 (공공 자료).
- `data/packs/cafe`: 시연용 가상 매장 정보 (실존 매장 아님).
- 검색·숫자 검사 코드는 대회 전 연습 구현(`practice/`)을 옮겨 고친 것입니다. 모델 호출 제거, 일반 문서 등록, 판정 스키마, 모드 B 도구는 이번에 새로 만들었습니다.
