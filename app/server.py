"""근거 검증 응대 MCP 서버 (Streamable HTTP, 경로 /mcp, 상태 확인 /health).

실행: python -m app.server   (PORT 기본 8000)
"""

from __future__ import annotations

import os
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse

from . import tools as T

INSTRUCTIONS = """등록한 문서(지침·메뉴판·안내문)를 근거로, 전화 응대에서 나가는 말이 문서 근거를 통과하게 만드는 도구 모음.
- 질문에 답할 때: answer_with_evidence → 근거 quote로만 답을 쓴다 → 보낼 답은 check_utterance(speaker='ai')로 검증.
- 사람(담당자)이 한 안내를 점검할 때: check_utterance(speaker='human').
- '작년엔/예전엔/내년엔' 질문: compare_versions.
- 화자를 표시한 통화 대본: call_summary_sms(kb_id='auto')를 한 번만 부르고, 돌려받은 report를 그대로 보여 준다.
- 답하지 못한 손님 문의는 handoff_memo.
시연 묶음: kb_id='welfare'(아동수당 2025·2026판 등, 행정 민원), 'shop'(가상 쇼핑몰 모아샵 정책), 'gift'(가상 상품권 이용약관), 'cafe'(가상 카페, 가게 AI 응대)."""

mcp = FastMCP(
    "evidence-call-mcp",
    instructions=INSTRUCTIONS,
    host="0.0.0.0",
    port=int(os.environ.get("PORT", "8000")),
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

KbId = Annotated[str, Field(description="문서 묶음 ID. 시연용 'welfare'(아동수당 등 복지 지침), 'shop'(가상 쇼핑몰), "
                                        "'gift'(가상 상품권 약관), 'cafe'(가상 카페), 또는 ingest_docs가 돌려준 kb_id")]


@mcp.tool()
def list_kbs() -> dict:
    """사용할 수 있는 문서 묶음(kb_id)과 각 묶음의 문서·판(version)·예시 질문을 보여 준다.
    어떤 kb_id를 쓸지 모를 때 가장 먼저 호출한다."""
    return T.list_kbs()


@mcp.tool()
def ingest_docs(
    content: Annotated[str, Field(description="문서 본문 전체. 텍스트·마크다운·CSV(첫 줄은 열 이름) 그대로. 최대 20만 자")],
    doc_label: Annotated[str, Field(description="문서 이름. 예: '하루카페 메뉴판', '2026 아동수당 사업안내'")],
    version: Annotated[str, Field(description="판 표시. 예: '2026', '2026-12'. 같은 이름의 문서는 version이 가장 높은 것이 현재 기준")] = "",
    effective_from: Annotated[str, Field(description="적용 시작일(선택). 예: '2026-04-01'")] = "",
    kb_id: Annotated[str, Field(description="기존 묶음에 추가할 때만 그 kb_id. 비우면 새 묶음을 만든다")] = "",
    unconfirmed: Annotated[bool, Field(description="법 개정 전 개편안처럼 확정되지 않은 문서면 true")] = False,
) -> dict:
    """채팅에 붙여 넣은 문서를 검색 가능한 묶음으로 등록한다. 같은 내용을 다시 넣으면 같은 kb_id·해시가 나온다.
    가격표를 고쳤을 때처럼 새 판을 넣으려면 같은 kb_id와 doc_label에 더 높은 version으로 등록한다.
    PDF·HWP 파일은 아직 지원하지 않으므로 본문 텍스트를 넣는다."""
    return T.ingest_docs(content, doc_label, version, effective_from, kb_id, "", "auto", unconfirmed)


@mcp.tool()
def answer_with_evidence(
    kb_id: KbId,
    question: Annotated[str, Field(description="손님·민원인의 질문 원문")],
    keywords: Annotated[str, Field(description="질문을 문서 용어로 바꾼 검색어(공백 구분). 예: '아동수당 지급대상 연령', "
                                               "'영업시간 평일'. 숫자 정답은 넣지 않는다")] = "",
    mode: Annotated[str, Field(description="'assist'(사람 응대 보조) 또는 'auto'(AI가 직접 응대)")] = "assist",
) -> dict:
    """질문에 대한 근거 원문(문서·판·쪽·인용)을 찾는다. 답 문장은 만들지 않으며, 호출한 쪽이 quote만으로 답을 쓴다.
    근거가 없으면 status='NO_EVIDENCE'(지어내지 말 것), 개인 내역 조회면 'PERSONAL_LOOKUP'.
    알레르기·성분처럼 안전 관련 질문은 문서에 명시돼 있을 때만 OK."""
    return T.answer_with_evidence(kb_id, question, keywords, mode)


@mcp.tool()
def check_utterance(
    kb_id: KbId,
    utterance: Annotated[str, Field(description="검증할 안내 문장 (담당자가 한 말 또는 AI가 보내려는 답)")],
    speaker: Annotated[str, Field(description="'human'(사람이 한 안내) 또는 'ai'(AI가 보내려는 답)")] = "human",
    context: Annotated[str, Field(description="직전 질문 등 맥락(선택). 무슨 제도·메뉴 얘기인지 알려 주면 정확해진다")] = "",
) -> dict:
    """안내 문장을 문서와 대조해 판정한다. 금액·나이·기간·시각·날짜는 규칙으로 비교하고, 서술형은 근거만 붙여 warn으로 둔다.
    결과: overall(pass/warn/fail)과 문장별 verdict(supported/contradicted/unverifiable),
    reason_code(CONDITION_MISMATCH, VALUE_MISMATCH, MISSING_CONDITION, OUTDATED_VERSION, UNCONFIRMED_AS_FACT, NO_EVIDENCE, UNSAFE_CLAIM, NEEDS_REVIEW),
    근거 quote와 정정 힌트. speaker='ai'면 근거 없는 문장도 fail(내보내지 말 것).
    상품권 잔액 반환처럼 '권면금액의 N% 이상 사용' 규칙은 권종별 기준, 사용률 계산, 경계값까지 본다.
    말하는 중에 스스로 고친 앞부분('잘못 말씀드렸어요' 앞)은 retracted로 빼고 고친 뒤 안내만 판정한다."""
    return T.check_utterance(kb_id, utterance, speaker, context)


@mcp.tool()
def compare_versions(
    kb_id: KbId,
    topic: Annotated[str, Field(description="비교할 주제나 질문. 예: '작년엔 8살이라 끊겼는데 올해는요?'")],
    keywords: Annotated[str, Field(description="문서 용어 검색어(선택). 예: '아동수당 지급대상 연령'")] = "",
) -> dict:
    """같은 문서의 이전 판과 현재 판에서 같은 항목을 짝지어 차이(값 변화)를 보여 준다.
    미확정 개편안이 있으면 unconfirmed로 따로 표시한다(확정처럼 안내 금지). '작년엔/예전엔/내년엔' 질문에 쓴다."""
    return T.compare_versions(kb_id, topic, keywords)


@mcp.tool()
def call_summary_sms(
    kb_id: Annotated[str, Field(description="문서 묶음 ID. 'auto'면 대본 내용으로 시연 묶음(welfare·shop·gift·cafe)을 "
                                            "서버가 고른다. ingest_docs로 등록한 묶음은 그 kb_id를 직접 준다")],
    transcript: Annotated[str, Field(description="화자를 표시한 통화 대본. 줄마다 '[민원인] …' / '[담당자] …' "
                                                 "(손님·고객 / 직원·사장·AI도 가능)")],
    office: Annotated[str, Field(description="문자 머리말에 넣을 기관·가게 이름(선택)")] = "",
) -> dict:
    """통화가 끝난 뒤, 담당자(또는 AI)가 실제로 한 안내 중 문서 근거를 통과한 것만 모아 근거가 달린 안내 문자 초안을 만든다.
    문서와 다른 안내는 excluded로 빼고 이유를 알려 준다(SELF_CORRECTED: 통화 중 바로 고친 말,
    SUPERSEDED: 고객이 금액 등을 고쳐 말해 뒤의 안내로 대체됨). 문자는 사람이 확인한 뒤 보낸다.
    report에는 안내별 판정·근거 원문·문자 초안·뺀 안내·trace가 정리돼 있다. 같은 입력이면 report도 같다. report를 그대로 보여 준다."""
    return T.call_summary_sms(kb_id, transcript, office)


@mcp.tool()
def handoff_memo(
    transcript: Annotated[str, Field(description="손님과의 대화(화자 표시 권장) 또는 손님 질문")],
    unanswered: Annotated[str, Field(description="근거가 없어 답하지 못한 질문들(줄바꿈 구분)")] = "",
    store_name: Annotated[str, Field(description="가게 이름(선택)")] = "",
) -> dict:
    """AI가 근거 없이 답하지 않은 문의를 사장님·담당자에게 넘길 전달 메모로 정리한다(손님 질문, 미답변 항목, 연락처)."""
    return T.handoff_memo(transcript, unanswered, store_name)


@mcp.custom_route("/health", methods=["GET", "HEAD"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "kbs": {k: len(v.chunks) for k, v in T.REG.kbs.items()}})


DEMO_PAGE = os.path.join(os.path.dirname(__file__), "demo", "index.html")


@mcp.custom_route("/demo", methods=["GET"])
async def demo(_: Request) -> FileResponse:
    """시연 화면: 통화 화면·받아쓰기·검증 결과를 한 화면에. 판정은 이 서버의 /mcp 도구를 실제로 불러서 나온다."""
    return FileResponse(DEMO_PAGE, media_type="text/html; charset=utf-8")


app = mcp.streamable_http_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
