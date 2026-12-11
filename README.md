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
| `call_summary_sms` | 화자 표시 대본 → 검증 통과 안내만 문자 초안, 틀린 안내는 excluded. `report`에 안내별 판정·근거·문자 초안·뺀 안내·trace를 정리(같은 입력이면 같은 report). `kb_id="auto"`면 `data/kb_routing.json` 규칙으로 시연 묶음을 고름 |
| `handoff_memo` | 답하지 않은 문의를 사장님·담당자용 메모로 |

## 실행

```powershell
uv venv .venv --python 3.12; uv pip install --python .venv -r requirements.txt
$env:DATA_DIR="data"; $env:STORE_DIR=".store"; .venv\Scripts\python -m app.server   # http://localhost:8000/mcp
.venv\Scripts\python -m tests.run_scenarios          # 시나리오 44개 + 재현성 + 인용 원문 확인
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

## 알려진 한계

- **규칙 기반 검색·판정.** 모델 없이 BM25와 묶음별 용어집으로 찾기 때문에, 문서와 용어집에 없는 구어 표현은 놓칠 수 있습니다(예: 질문의 단어가 문서에 하나도 없으면 `NO_EVIDENCE`). 같은 입력에 같은 결과가 나오게 하려고 고른 방식입니다.
- **단어 일부 일치로 엉뚱한 근거가 붙을 수 있음.** 복합어 검색을 위해 질문 단어가 문서 단어의 일부여도 맞은 것으로 봅니다("수당" ↔ "아동수당"). "시간"은 예외로 다른 말 뒤에 붙은 경우("영업시간")를 빼고, "몇 시간"은 묻는 말로 보고 핵심 단어에서 뺍니다. 다른 일반 명사는 같은 문제가 남아 있을 수 있습니다.
- **숫자 없는 서술형 안내는 사람 확인으로 넘김.** 금액·나이·기간·시각·날짜는 문서 값과 대조하지만, "해외 배송도 가능합니다"처럼 숫자가 없는 말은 `warn / NEEDS_REVIEW`로 둡니다.
- **대본에는 화자 표시가 필요함.** `call_summary_sms`는 `고객:`, `[담당자]`처럼 쌍점이나 괄호가 붙은 화자 표시로 발화를 나눕니다. 한 줄에 이어 써도 나누지만, 화자 표시가 없으면 오류를 돌려줍니다.
- **문자 초안은 문서 문장 그대로.** 서버는 근거를 통과한 안내 문장을 그대로 옮기고, 에이전트도 고쳐 쓰지 않게 했습니다. 그래서 문자 말투로 다듬어져 있지는 않습니다.
- **kb_id는 꼭 넘겨야 함.** 비우거나 없는 kb_id를 넘기면 다른 묶음으로 넘어가지 않고 `ERROR`와 사용할 수 있는 kb_id 목록을 돌려줍니다. 에이전트 지시문은 모드 A는 `welfare`, 모드 B는 `cafe`를 기본값으로 씁니다.
- **등록 문서 보관.** `ingest_docs`로 넣은 문서는 컨테이너 안 `/tmp/evidence-kb`에 저장됩니다. 서버 프로세스만 다시 뜨면 남지만, 다시 배포해서 컨테이너가 새로 만들어지면 사라집니다. 이미지에 넣은 `data/initial-store`는 남습니다.
- **PDF·HWP와 음성(STT/TTS)은 지원하지 않음.** 문서는 텍스트·마크다운·CSV로 넣고, 통화는 텍스트 대본으로 다룹니다.

## 데이터와 출처

- `data/packs/welfare`: 보건복지부 「2025·2026 아동수당 사업안내」, 「2026 첫만남이용권 사업안내」, 「2026 복지서비스(아동·청소년)」, 보건복지부·정책브리핑 보도자료 3건을 텍스트로 변환해 나눈 것 (공공 자료).
- `data/packs/cafe`: 시연용 가상 매장 정보 (실존 매장 아님).
- 검색·숫자 검사 코드는 대회 전 연습 구현(`practice/`)을 옮겨 고친 것입니다. 모델 호출 제거, 일반 문서 등록, 판정 스키마, 모드 B 도구는 이번에 새로 만들었습니다.
