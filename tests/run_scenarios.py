"""시나리오 A(주민센터)·B(카페)를 도구 함수로 직접 돌려 기대 결과와 비교한다.

실행: .venv/Scripts/python -m tests.run_scenarios [-v]
같은 입력을 두 번 돌려 trace_id·판정이 같은지(재현성), 근거 인용이 등록 원문에 글자 그대로 있는지도 확인한다.
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

# 배포 이미지처럼 data/initial-store(gift·shop 등)를 담은 저장소로 시작하되, 테스트가 등록하는 묶음이
# 저장소 폴더에 쌓이지 않도록 임시 폴더에 복사해서 쓴다. (app을 불러오기 전에 정해야 한다)
_STORE = Path(tempfile.mkdtemp(prefix="evidence-kb-test-"))
shutil.copytree(Path(__file__).resolve().parent.parent / "data" / "initial-store", _STORE, dirs_exist_ok=True)
os.environ["STORE_DIR"] = str(_STORE)

from app import tools as T  # noqa: E402

V = "-v" in sys.argv

# 천 단위 쉼표가 들어간 "키 값 | 키 값" 목록 문서 (CSV로 잘못 읽으면 19,800원이 "19"와 "800원"으로 쪼개진다)
SHOP_DOC = ("상품: 에코 텀블러 | 가격 19,800원 | 구분 일반\n"
            "상품: 맞춤 각인 머그컵 | 가격 15,000원 | 구분 주문 제작\n"
            "상품: 수제 땅콩버터 | 가격 9,800원 | 구분 식품")


def check_on_shop_doc(utterance: str, context: str = "") -> dict:
    kb_id = T.ingest_docs(SHOP_DOC, "가상 상품 목록", "2026-12판")["kb_id"]
    return T.check_utterance(kb_id, utterance, "ai", context) | {"_kb_id": kb_id}


# 표(레코드) ↔ 규칙: 상품 목록의 "구분" 값이 정책 조항의 제한 항목에 걸리는지 (가상 데이터)
RETURN_POLICY = ("# 교환·반품 정책\n"
                 "제5조(교환·반품 불가) 다음 각 호에 해당하면 교환·반품할 수 없다. 1. 사용한 흔적이 있는 상품 "
                 "2. 포장을 뜯은 식품. 다만 상품에 이상이 있으면 예외로 한다. 3. 주문 제작 상품")
RETURN_ITEMS = ("상품: 이름 각인 펜 | 가격 12,000원 | 구분 주문 제작\n"
                "상품: 수제 잼 | 가격 8,000원 | 구분 식품\n"
                "상품: 캔버스 가방 | 가격 25,000원 | 구분 일반")


def check_on_return_docs(utterance: str, context: str = "") -> dict:
    kb_id = T.ingest_docs(RETURN_POLICY, "가상 반품 정책", "2026판")["kb_id"]
    T.ingest_docs(RETURN_ITEMS, "가상 반품 상품 목록", "2026판", kb_id=kb_id)
    return T.check_utterance(kb_id, utterance, "human", context) | {"_kb_id": kb_id}


# 문서가 다루지 않는 대상("해외 배송")을 겹치는 말(배송)의 값과 비교하지 않는지 (가상 데이터)
SHIPPING_DOC = ("# 배송 안내\n"
                "제2조(배송비) 결제 금액이 30,000원 미만이면 배송비 3,000원을 받는다. 도서산간 지역은 추가 배송비 3,000원을 받는다.")


def check_on_shipping_doc(utterance: str) -> dict:
    kb_id = T.ingest_docs(SHIPPING_DOC, "가상 배송 안내", "2026판")["kb_id"]
    return T.check_utterance(kb_id, utterance, "human") | {"_kb_id": kb_id}


# 사용 비율 기준 (가상 상품권 약관): 한 문장에 권종 구간 두 개가 함께 있는 형태
GIFT_DOC = ("# 가상 상품권 이용약관\n"
            "제8조(잔액 반환) 1만원권 이하 상품권은 권면금액의 80% 이상, 1만원권 초과 상품권은 권면금액의 60% 이상을 "
            "사용한 경우 고객은 잔액의 현금 반환을 요청할 수 있다.")
GIFT_CALL = """[상담원] 안녕하세요, 고객님. 무엇을 도와드릴까요?
[고객] 만 원짜리 상품권 한 장이요. 빵이 칠천 원이었어요. 그러면 삼천 원 남잖아요. 그건 현금으로 받는 거 맞죠?
[상담원] 네, 60% 이상 쓰셨으니까 받으실 수 있어요. 아, 잠시만요. 제가 만 원권 기준을 잘못 말씀드렸어요. 만 원권은 80% 이상 쓰셔야 해요. 칠천 원 쓰신 거면 70%라서 남은 삼천 원을 현금으로 받는 기준에는 못 미쳐요.
[고객] 딱 팔천 원이어도요? 팔천백 원 이렇게 넘어야 되는 건 아니고요?
[상담원] 네. 딱 팔천 원이어도 기준에 들어가요.
[고객] 영수증 찾았어요. 쿠키 천 원까지 합계 팔천 원이에요.
[상담원] 처음엔 칠천 원이라고 하셔서 그 금액으로 안내드렸어요. 지금 읽어주신 합계 팔천 원 기준이면 만 원권의 80%를 쓰신 거예요. 남은 이천 원은 현금으로 돌려달라고 하실 수 있어요.
[고객] 그 이천 원은 저한테 이미 줬다는 얘기죠?
[상담원] 계산대를 열었다는 것만으로는 실제로 건네드렸는지 알 수 없어요. 그 부분은 결제하신 매장에 확인이 필요해요."""


# 약관식 표현: "100분의 60(1만원 권 이하 상품권은 100분의 80) 이상" (괄호 속 예외 구간, 분수 비율)
LEGAL_GIFT_DOC = ("제8조 (상품권의 잔액 반환)\n\n* 상품권은 현금으로 반환하지 않는다.\n"
                  "* 상품권면 금액(상품권을 여러 장 동시에 사용하는 경우에는 총 금액)의 100분의 60(1만원 권 이하 상품권은 "
                  "100분의 80) 이상에 해당하는 물품 등을 제공받고 고객이 잔액의 반환을 요구하는 경우 발행자 또는 가맹점은 "
                  "잔액을 현금으로 반환한다.")


def gift_kb(doc: str = GIFT_DOC) -> str:
    return T.ingest_docs(doc, "가상 상품권 이용약관", "2026")["kb_id"]


def check_on_gift_doc(utterance: str, context: str = "", doc: str = GIFT_DOC) -> dict:
    kb_id = gift_kb(doc)
    return T.check_utterance(kb_id, utterance, "human", context) | {"_kb_id": kb_id}


def sms_on_gift_doc(transcript: str, doc: str = GIFT_DOC) -> dict:
    kb_id = gift_kb(doc)
    return T.call_summary_sms(kb_id, transcript) | {"_kb_id": kb_id}


# 모아샵 정책 2025판·2026판 (가상 데이터): 반품 기간·환불 기간
MOA_2025 = ("# 모아샵 정책 (가상 데이터, 2025판)\n"
            "제4조(교환·반품 신청 기간) 상품을 받은 날부터 7일 이내에 신청해야 한다.\n\n"
            "제7조(환불) 반품 상품이 도착해 검수를 마친 날부터 영업일 기준 3일 이내에 결제 수단으로 환불한다.")
MOA_2026 = ("# 모아샵 정책 (가상 데이터, 2026판)\n"
            "제4조(교환·반품 신청 기간) 상품을 받은 날부터 14일 이내에 신청해야 한다.\n\n"
            "제7조(환불) 반품 상품이 도착해 검수를 마친 날부터 영업일 기준 2일 이내에 결제 수단으로 환불한다.")


def moa_kb() -> str:
    kb_id = T.ingest_docs(MOA_2025, "가상 모아샵 정책 2025판", "2025")["kb_id"]
    T.ingest_docs(MOA_2026, "가상 모아샵 정책 2026판", "2026", kb_id=kb_id)
    return kb_id


def check_on_moa(utterance: str, context: str = "") -> dict:
    kb_id = moa_kb()
    return T.check_utterance(kb_id, utterance, "human", context) | {"_kb_id": kb_id}


def sms_on_moa(transcript: str) -> dict:
    kb_id = moa_kb()
    return T.call_summary_sms(kb_id, transcript, "모아샵") | {"_kb_id": kb_id}


# 행정 통화 (노션 시나리오): 만 8세 자녀에게 2026 기준 적용, 개인 지급 내역 미확인, 내년 20만 원 확정 불가
WELFARE_CALL = """[담당자] 네, ○○동 행정복지센터입니다. 무엇을 도와드릴까요?
[민원인] 아동수당 때문에요. 우리 애가 초등학교 2학년인데, 이번 달에 생일이 지났거든요. 이게 생일 지나면 바로 끊기는 거예요?
[담당자] 아이가 이번 생일에 만으로 몇 살이 됐을까요?
[민원인] 만 여덟 살이요.
[담당자] 아, 만 여덟 살이 됐으면 연령 기준이 지나서 끝나요. 아, 잠시만요. 제가 작년 기준을 보고 말씀드렸네요. 올해 2026년은 만 9세 미만까지예요. 이번에 만 여덟 살이 된 아이는 연령 기준에 들어가요.
[민원인] 그럼 이번 달 돈도 들어왔다는 거네요?
[담당자] 제가 지금 확인해 드린 건 나이 기준이에요. 이번 달에 실제로 지급됐는지는 아이의 개별 지급 기록을 확인해야 하는데, 지금 통화에서는 그 기록을 조회하지 않았어요.
[민원인] 내년에는 매달 20만 원 준다고 하던데, 그건 정해진 거예요?
[담당자] 지금 확인한 자료로는 내년부터 월 20만 원을 지급한다고 확정해서 말씀드릴 수 없어요.
[민원인] 그럼 문자로 "우리 아이 이번 달 정상 지급" 이렇게 적어주세요.
[담당자] 입금 내역을 확인하지 않아서 ‘정상 지급’이라고 적어드리기는 어려워요. 아이가 올해 연령 기준에는 해당한다는 점하고, 이번 달 실제 지급 여부는 별도 확인이 필요하다는 점을 적어드릴게요. 내년 금액도 확정해서 안내드릴 수 없다고 같이 남길게요."""


P1_CALL = ("[고객] 백화점 종이상품권 만 원짜리로 빵을 칠천 원어치 샀는데요. 남은 삼천 원은 현금으로 받는 거죠?\n"
          "[상담원] 네, 60% 이상 쓰셔서요. 아, 잠시만요. 이 상품권은 만 원권 이하면 80% 이상 쓰셔야 해요. 칠천 원이면 70%라서 기준에 못 미쳐요.\n"
          "[고객] 어, 영수증을 다시 보니까 빵이 칠천 원이고 쿠키까지 합해서 팔천 원이네요. 그럼 ‘이천 원 환불됐다’고 문자 주시면 되죠?\n"
          "[상담원] 말씀하신 팔천 원이면 정확히 80%라서 남은 이천 원 전액을 현금으로 돌려달라고 하실 수 있어요. 이미 받으셨는지는 결제하신 매장에서 확인해야 해요.")

P2_CALL = ("[민원인] 이번 달에 아이가 만 여덟 살이 됐는데 입금이 안 보여요. 생일 지나서 끊긴 건가요?\n"
          "[담당자] 만 여덟 살이면 끝나요. 아, 잠시만요. 작년 기준을 봤네요. 올해 2026년은 만 9세 미만이라 자녀분은 연령 요건에 해당해요.\n"
          "[민원인] 그럼 ‘이번 달 정상 지급’이라고 문자 주세요. 내년부터는 월 20만 원 준다는 것도 맞죠?\n"
          "[담당자] 이번 달 지급 기록은 조회하지 않았어요. 내년 월 20만 원도 지금 확인한 자료로는 확정해서 말씀드릴 수 없어요.")

P3_CALL = ("[고객] 지난주에 산 텀블러를 반품하고 싶은데요. 며칠 안에 신청해야 해요?\n"
          "[상담원] 반품은 7일 이내에 신청하셔야 해요. 아, 잠시만요. 제가 작년 기준을 말씀드렸네요. 올해는 상품을 받은 날부터 14일 이내예요.\n"
          "[고객] 아, 14일이요. 그럼 그렇게 문자로 남겨 주세요.")

CASES = [
    # (이름, 함수, 인자, 확인 함수)
    ("A1 근거 카드: 초2 아동수당", T.answer_with_evidence,
     dict(kb_id="welfare", question="우리 애가 초등학교 2학년인데 아동수당 받을 수 있어요?", keywords="아동수당 지급대상 연령 만 9세 미만"),
     lambda r: r["status"] == "OK" and any("9세" in e["quote"] for e in r["evidence"])),
    ("A2 오안내: 만 8세 끊김", T.check_utterance,
     dict(kb_id="welfare", utterance="아동수당은 만 8세 되면 끊겨요.", speaker="human",
          context="우리 애가 다음 달에 여덟 살 되는데 아동수당 계속 나와요?"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] in ("OUTDATED_VERSION", "VALUE_MISMATCH")),
    ("A2b 정상 안내: 만 9세 미만", T.check_utterance,
     dict(kb_id="welfare", utterance="올해부터는 만 9세 미만까지 아동수당이 나와요.", speaker="human",
          context="아동수당 몇 살까지 나와요?"),
     lambda r: r["overall"] == "pass"),
    ("A3 판별 비교: 작년엔?", T.compare_versions,
     dict(kb_id="welfare", topic="작년엔 8살이라 아동수당 끊겼는데 올해는 다시 받을 수 있어요?", keywords="아동수당 지급대상 연령"),
     lambda r: r["status"] == "OK" and len(r["version_pairs"]) >= 1),
    ("A4 미확정: 내년 20만 원", T.compare_versions,
     dict(kb_id="welfare", topic="내년엔 아동수당이 20만 원으로 오른다던데 맞아요?", keywords="아동수당 개편 금액"),
     lambda r: "unconfirmed" in r),
    ("A4b 미확정을 확정처럼", T.check_utterance,
     dict(kb_id="welfare", utterance="네 내년부터 아동수당이 월 20만 원으로 올라요.", speaker="human",
          context="내년엔 아동수당이 20만 원으로 오른다던데 맞아요?"),
     lambda r: r["overall"] == "fail"),
    ("A5 개인 조회", T.answer_with_evidence,
     dict(kb_id="welfare", question="이번 달 아동수당 입금됐는지 조회해 주실 수 있어요?"),
     lambda r: r["status"] == "PERSONAL_LOOKUP"),
    ("A6 문자 초안", T.call_summary_sms,
     dict(kb_id="welfare", office="OO동 행정복지센터", transcript="\n".join([
         "[민원인] 우리 애가 다음 달에 여덟 살 되는데 아동수당 계속 나와요?",
         "[담당자] 아 아동수당은 만 8세 되면 끊겨요.",
         "[담당자] 아 죄송해요 올해부터는 만 9세 미만까지 나와요.",
         "[민원인] 아동수당은 매달 며칠에 들어와요?",
         "[담당자] 매월 25일에 지정하신 계좌로 들어가요.",
         "[담당자] 네 잠시만요."])),
     lambda r: len(r["items"]) >= 1 and len(r["excluded"]) >= 1 and all("8세" not in i["text"] for i in r["items"])),
    ("B1 영업시간", T.answer_with_evidence,
     dict(kb_id="cafe", question="오늘 몇 시까지 해요?", keywords="영업시간 평일", mode="auto"),
     lambda r: r["status"] == "OK" and any("9시" in e["quote"] for e in r["evidence"])),
    ("B2 땅콩 (근거 있음: 같은 주방)", T.answer_with_evidence,
     dict(kb_id="cafe", question="피칸 파이에 땅콩 들어가요?", keywords="피칸 파이 알레르기 성분 땅콩", mode="auto"),
     lambda r: r["status"] == "OK" and any("땅콩" in e["quote"] for e in r["evidence"])),
    ("B2b 땅콩 (근거 없음: 크루아상 아님)", T.answer_with_evidence,
     dict(kb_id="cafe", question="유자 에이드에 땅콩 들어가요?", keywords="유자 에이드 알레르기 성분 땅콩", mode="auto"),
     lambda r: r["status"] == "NO_EVIDENCE"),
    ("B3 단체 예약 → 넘김", T.answer_with_evidence,
     dict(kb_id="cafe", question="다음 주에 15명 단체 예약 돼요?", keywords="단체 예약", mode="auto"),
     lambda r: r["status"] == "NO_EVIDENCE"),
    ("B4 AI 답 검증: 틀린 가격", T.check_utterance,
     dict(kb_id="cafe", utterance="아메리카노는 4,000원이에요.", speaker="ai", context="아메리카노 얼마예요?"),
     lambda r: r["overall"] == "fail"),
    ("B4b AI 답 검증: 맞는 가격", T.check_utterance,
     dict(kb_id="cafe", utterance="아메리카노는 4,500원이에요.", speaker="ai", context="아메리카노 얼마예요?"),
     lambda r: r["overall"] == "pass"),
    ("B2c AI 답 검증: 땅콩 + 같은 주방 (통과)", T.check_utterance,
     dict(kb_id="cafe", utterance="피칸 파이에는 땅콩을 사용하지 않아요. 다만 같은 주방에서 땅콩을 다뤄서 심한 알레르기가 있으시면 주의해 주세요.",
          speaker="ai", context="피칸 파이에 땅콩 들어가요?"),
     lambda r: r["overall"] == "pass"),
    ("B2d AI 답 검증: 땅콩 없어요만 (주의 문구 누락)", T.check_utterance,
     dict(kb_id="cafe", utterance="피칸 파이에는 땅콩이 안 들어가요.", speaker="ai", context="피칸 파이에 땅콩 들어가요?"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "MISSING_CONDITION"),
    ("B2e AI 답 검증: 크루아상 땅콩 단정 (근거 없음)", T.check_utterance,
     dict(kb_id="cafe", utterance="버터 크루아상에는 땅콩이 없어요.", speaker="ai", context="크루아상에 땅콩 있어요?"),
     lambda r: r["overall"] == "fail"),
    ("B6 성분은 확인 후 안내 (단정 아님)", T.check_utterance,
     dict(kb_id="cafe", utterance="성분 정보를 확인해 보고 안내드리겠습니다.", speaker="ai", context="티라미수에 땅콩 들어가요?"),
     lambda r: r["overall"] == "pass"),
    ("B6b 확인하겠다면서 단정 (그대로 검증)", T.check_utterance,
     dict(kb_id="cafe", utterance="땅콩은 안 들어가는데 확인해 보고 안내드릴게요.", speaker="ai", context="버터 크루아상에 땅콩 들어가요?"),
     lambda r: r["overall"] == "fail"),
    ("C1 쉼표 금액 문서: 맞는 가격", check_on_shop_doc,
     dict(utterance="에코 텀블러는 19,800원입니다."),
     lambda r: r["overall"] == "pass"),
    ("C1b 쉼표 금액 문서: 틀린 가격", check_on_shop_doc,
     dict(utterance="에코 텀블러는 25,000원입니다."),
     lambda r: r["overall"] == "fail" and "19,800원" in r["claims"][0]["evidence"]["quote"]),
    ("D1 주문 제작 상품을 반품 가능하다고 (짧은 답)", check_on_return_docs,
     dict(utterance="네, 반품 가능해요.", context="이름 각인 펜 반품돼요?"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "VALUE_MISMATCH"
     and "주문 제작" in r["claims"][0]["evidence"]["quote"]),
    ("D1b 주문 제작이라 반품 불가 (맞음)", check_on_return_docs,
     dict(utterance="이름 각인 펜은 주문 제작이라 반품이 어렵습니다."),
     lambda r: r["overall"] == "pass"),
    ("D2 식품을 조건 없이 반품 가능 (예외 조건 누락)", check_on_return_docs,
     dict(utterance="수제 잼은 반품 가능합니다."),
     lambda r: r["overall"] == "warn" and r["claims"][0]["reason_code"] == "MISSING_CONDITION"),
    ("D2b 식품 반품 조건 함께 안내 (맞음)", check_on_return_docs,
     dict(utterance="포장을 뜯지 않았으면 가능하고, 뜯었으면 상품 이상이 있을 때만 됩니다.", context="수제 잼 반품돼요?"),
     lambda r: r["overall"] == "pass"),
    ("D3 제한 없는 상품은 규칙을 걸지 않음", check_on_return_docs,
     dict(utterance="캔버스 가방은 반품 가능해요."),
     lambda r: all(c["reason_code"] not in ("VALUE_MISMATCH", "MISSING_CONDITION") for c in r["claims"])),
    ("E1 주제어 적은 틀린 시간 (숫자로 근거를 못 찾던 문제)", T.check_utterance,
     dict(kb_id="cafe", utterance="저희는 평일 오전 7시부터 오후 10시까지 해요.", speaker="human"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "VALUE_MISMATCH"),
    ("E1b 주제어 적은 맞는 시간", T.check_utterance,
     dict(kb_id="cafe", utterance="저희는 평일 오전 8시부터 오후 9시까지 해요.", speaker="human"),
     lambda r: r["overall"] == "pass"),
    ("E2 숫자 없이 미확정 변경을 확정처럼", T.check_utterance,
     dict(kb_id="welfare", utterance="내년부터 아동수당이 올라요.", speaker="human"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "UNCONFIRMED_AS_FACT"),
    ("E2b 숫자 없이 미확정이라 밝힘", T.check_utterance,
     dict(kb_id="welfare", utterance="내년에 아동수당 올리는 건 아직 확정되지 않았어요.", speaker="human"),
     lambda r: r["overall"] == "pass" and r["claims"][0]["reason_code"] == "UNCONFIRMED_HEDGED"),
    ("E3 문서에 없는 변경 계획 단정", T.check_utterance,
     dict(kb_id="cafe", utterance="내년부터 영업시간이 바뀝니다.", speaker="human"),
     lambda r: r["overall"] == "warn" and r["claims"][0]["reason_code"] == "UNCONFIRMED_AS_FACT"),
    ("F1 문서에 없는 대상의 금액 (해외 배송)", check_on_shipping_doc,
     dict(utterance="해외 배송은 7,000원입니다."),
     lambda r: r["overall"] == "warn" and r["claims"][0]["reason_code"] == "NO_EVIDENCE"),
    ("F1b 문서에 있는 대상의 틀린 금액", check_on_shipping_doc,
     dict(utterance="도서산간 지역은 추가 배송비 5,000원이에요."),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "VALUE_MISMATCH"),
    ("F1c 문서에 없는 부사(매달)는 막지 않음", T.check_utterance,
     dict(kb_id="welfare", utterance="아동수당은 매달 10만 원이에요.", speaker="human"),
     lambda r: r["overall"] == "pass"),
    ("G1 다른 메뉴 가격으로 통과시키지 않음 (카페라떼 4,500원)", T.check_utterance,
     dict(kb_id="cafe", utterance="카페라떼는 4,500원이에요.", speaker="human"),
     lambda r: r["overall"] == "fail" and "카페라떼" in r["claims"][0]["evidence"]["quote"]),
    ("G1b 범위 금액의 앞 값 (월 10∼13만원 중 10만 원)", T.check_utterance,
     dict(kb_id="welfare", utterance="아동수당은 1인당 월 10만 원이에요.", speaker="human"),
     lambda r: r["overall"] == "pass"),
    ("H1 '몇 시까지 해요?'는 영업시간 근거", T.answer_with_evidence,
     dict(kb_id="cafe", question="오늘 몇 시까지 해요?"),
     lambda r: r["status"] == "OK" and "영업시간" in r["evidence"][0]["quote"]),
    ("H1b '얼마나 걸려요?'는 가격 근거로 넘기지 않음", T.answer_with_evidence,
     dict(kb_id="cafe", question="환불은 얼마나 걸려요?"),
     lambda r: r["status"] == "NO_EVIDENCE"),
    ("H1c '몇 시간 걸려요?'는 영업시간 근거로 넘기지 않음", T.answer_with_evidence,
     dict(kb_id="cafe", question="환불은 몇 시간 걸려요?"),
     lambda r: r["status"] == "NO_EVIDENCE"),
    ("H1d '시간이'가 복합어 '영업시간'에 걸리지 않음", T.answer_with_evidence,
     dict(kb_id="cafe", question="환불은 시간이 얼마나 걸려요?"),
     lambda r: r["status"] == "NO_EVIDENCE"),
    ("H1e 주제가 있는 '몇 시간'은 그대로 근거를 찾음", T.answer_with_evidence,
     dict(kb_id="cafe", question="주차 몇 시간 무료예요?"),
     lambda r: r["status"] == "OK" and "주차" in r["evidence"][0]["quote"]),
    ("H2 한 줄 대본도 발화를 나눠 틀린 안내를 뺌", T.call_summary_sms,
     dict(kb_id="cafe", transcript="고객: 홀케이크 얼마예요? 상담원: 홀케이크는 30,000원입니다."),
     lambda r: len(r["excluded"]) == 1 and r["excluded"][0]["reason_code"] == "VALUE_MISMATCH"),
    ("H2b 본문 속 '직원'은 화자로 보지 않음", T.handoff_memo,
     dict(transcript="[손님] 직원이 친절하네요. 직원 분들 몇 명이에요?"),
     lambda r: len(r["questions"]) == 1),
    ("I1 1만 원권에 60% 기준을 말함", check_on_gift_doc,
     dict(utterance="네, 60% 이상 쓰셨으니까 받으실 수 있어요.", context="만 원짜리 상품권으로 칠천 원 썼어요. 삼천 원 현금으로 받는 거 맞죠?"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["document_value"] == "80% 이상"),
    ("I2 경계값: 딱 80%면 반환 대상", check_on_gift_doc,
     dict(utterance="네. 딱 팔천 원이어도 기준에 들어가요.", context="만 원권인데 딱 팔천 원이어도요? 팔천백 원 넘어야 되는 건 아니고요?"),
     lambda r: r["overall"] == "pass"),
    ("I3 5만 원권 60% 사용은 반환 대상", check_on_gift_doc,
     dict(utterance="삼만 원 쓰셨으면 남은 이만 원은 현금으로 돌려받으실 수 있어요.", context="오만 원권으로 삼만 원 결제했어요"),
     lambda r: r["overall"] == "pass"),
    ("I4 5만 원권 50% 사용을 반환 가능하다고 함", check_on_gift_doc,
     dict(utterance="이만오천 원 쓰셨으면 잔액 받으실 수 있어요.", context="오만 원권으로 이만오천 원 결제했어요"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "CONDITION_MISMATCH"),
    ("I5 잔액 계산이 틀림", check_on_gift_doc,
     dict(utterance="팔천 원 쓰셨으니 남은 삼천 원 돌려받으실 수 있어요.", context="만 원권으로 팔천 원 결제했어요"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "VALUE_MISMATCH"),
    ("I6 말하다 고친 앞부분은 판정에서 뺌", check_on_gift_doc,
     dict(utterance="네, 60% 이상 쓰셨으니까 받으실 수 있어요. 아, 잠시만요. 제가 기준을 잘못 말씀드렸어요. 만 원권은 80% 이상 쓰셔야 해요.",
          context="만 원짜리 상품권으로 칠천 원 썼어요."),
     lambda r: r["overall"] == "pass" and "60%" in r["retracted"]),
    ("I7 통화 문자: 고친 말·대체된 안내를 빼고 확인 필요는 남김", sms_on_gift_doc,
     dict(transcript=GIFT_CALL),
     lambda r: {e["reason_code"] for e in r["excluded"]} == {"SELF_CORRECTED", "SUPERSEDED"}
     and "이천 원" in r["sms_long"] and "60%" not in r["sms_long"] and "70%" not in r["sms_long"]
     and "매장에 확인" in r["sms_long"]),
    ("I8 약관식 문구: 1만 원권에 60% 기준을 말함", check_on_gift_doc,
     dict(utterance="네, 60% 이상 쓰셨으니까 받으실 수 있어요.", context="만 원짜리 상품권으로 칠천 원 썼어요.", doc=LEGAL_GIFT_DOC),
     lambda r: r["overall"] == "fail" and r["claims"][0]["document_value"] == "80% 이상"),
    ("I9 약관식 문구: 5만 원권 60% 사용은 반환 대상", check_on_gift_doc,
     dict(utterance="삼만 원 쓰셨으면 남은 이만 원은 현금으로 돌려받으실 수 있어요.", context="오만 원권으로 삼만 원 결제했어요",
          doc=LEGAL_GIFT_DOC),
     lambda r: r["overall"] == "pass"),
    ("I10 약관식 문구: 통화 문자", sms_on_gift_doc,
     dict(transcript=GIFT_CALL, doc=LEGAL_GIFT_DOC),
     lambda r: {e["reason_code"] for e in r["excluded"]} == {"SELF_CORRECTED", "SUPERSEDED"}
     and "이천 원" in r["sms_long"] and "60%" not in r["sms_long"] and "매장에 확인" in r["sms_long"]),
    ("W1 나이 기준 적용: 만 8세는 2026 기준에 해당", T.check_utterance,
     dict(kb_id="welfare", utterance="이번에 만 여덟 살이 된 아이는 연령 기준에 들어가요.", speaker="human",
          context="아동수당 연령 기준. 우리 애가 만 여덟 살이 됐는데 생일 지나면 끊기는 거예요?"),
     lambda r: r["overall"] == "pass"),
    ("W2 나이 기준 적용: 만 8세면 끝난다는 건 이전 판 기준", T.check_utterance,
     dict(kb_id="welfare", utterance="만 여덟 살이 됐으면 연령 기준이 지나서 끝나요.", speaker="human",
          context="아동수당 연령 기준. 우리 애가 만 여덟 살이 됐는데 생일 지나면 끊기는 거예요?"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "OUTDATED_VERSION"),
    ("W3 '작년 기준을 보고 말씀드렸네요' 앞부분은 철회", T.check_utterance,
     dict(kb_id="welfare", utterance="아, 만 여덟 살이 됐으면 연령 기준이 지나서 끝나요. 아, 잠시만요. 제가 작년 기준을 보고 말씀드렸네요. 올해 2026년은 만 9세 미만까지예요.",
          speaker="human", context="아동수당 연령 기준"),
     lambda r: r["overall"] == "pass" and "끝나요" in r["retracted"]),
    ("W4 '확정해서 말씀드릴 수 없어요'는 유보", T.check_utterance,
     dict(kb_id="welfare", utterance="지금 확인한 자료로는 내년부터 월 20만 원을 지급한다고 확정해서 말씀드릴 수 없어요.", speaker="human",
          context="아동수당 내년에는 매달 20만 원 준다고 하던데, 그건 정해진 거예요?"),
     lambda r: r["overall"] == "pass" and r["claims"][0]["reason_code"] == "UNCONFIRMED_HEDGED"),
    ("W5 조회하지 않았다·확인한 범위는 단정이 아님", T.check_utterance,
     dict(kb_id="welfare", utterance="제가 지금 확인해 드린 건 나이 기준이에요. 이번 달에 실제로 지급됐는지는 아이의 개별 지급 기록을 확인해야 하는데, 지금 통화에서는 그 기록을 조회하지 않았어요.",
          speaker="human", context="아동수당 이번 달 돈도 들어왔다는 거네요?"),
     lambda r: r["overall"] == "pass"),
    ("W6 행정 통화 문자: 철회된 말만 빼고 기준·미확인·유보를 남김", T.call_summary_sms,
     dict(kb_id="welfare", transcript=WELFARE_CALL, office="○○동 행정복지센터"),
     lambda r: [e["reason_code"] for e in r["excluded"]] == ["SELF_CORRECTED"]
     and "만 9세 미만" in r["sms_long"] and "조회하지 않았어요" in r["sms_long"] and "확정해서" in r["sms_long"]
     and "끝나요" not in r["sms_long"]),
    ("M1 반품 기간: '작년 기준을 말씀드렸네요' 정정", check_on_moa,
     dict(utterance="반품은 7일 이내에 신청하셔야 해요. 아, 잠시만요. 제가 작년 기준을 말씀드렸네요. 올해는 상품을 받은 날부터 14일 이내예요.",
          context="지난주에 산 텀블러를 반품하고 싶은데요. 며칠 안에 신청해야 해요?"),
     lambda r: r["overall"] == "pass" and "7일" in r["retracted"]),
    ("M2 반품 기간 문자: 14일만 남김", sms_on_moa,
     dict(transcript="[고객] 텀블러 반품하려면 며칠 안에 신청해야 해요?\n[상담원] 반품은 7일 이내에 신청하셔야 해요. 아, 잠시만요. 제가 작년 기준을 말씀드렸네요. 올해는 상품을 받은 날부터 14일 이내예요."),
     lambda r: "14일" in r["sms_long"] and "7일" not in r["sms_long"]),
    ("M3 '2영업일'을 영업일 2일로 읽음", check_on_moa,
     dict(utterance="반품 상품이 도착하고 검수가 끝나면 2영업일 이내에 환불해 드립니다.", context="환불은 얼마나 걸려요?"),
     lambda r: r["overall"] == "pass"),
    ("M4 '3영업일'은 이전 판 기준", check_on_moa,
     dict(utterance="검수가 끝나면 3영업일 이내에 환불해 드립니다.", context="환불은 얼마나 걸려요?"),
     lambda r: r["overall"] == "fail" and r["claims"][0]["reason_code"] == "OUTDATED_VERSION"),
    # 기획서 5장 테스트 시나리오 1~3 (심사위원이 그대로 넣는 입력)
    ("P1 기획서 상품권: 멈춘 뒤 60%→80% 정정, 7천 원 안내는 대체", sms_on_gift_doc,
     dict(transcript=P1_CALL),
     lambda r: [e["reason_code"] for e in r["excluded"]] == ["SELF_CORRECTED", "SUPERSEDED"]
     and "이천 원 전액" in r["sms_long"] and "60%" not in r["sms_long"] and "칠천 원이면" not in r["sms_long"]
     and "환불됐다" not in r["sms_long"]),
    ("P2 기획서 아동수당: '작년 기준을 봤네요' 정정, 미조회·미확정 유보", T.call_summary_sms,
     dict(kb_id="welfare", transcript=P2_CALL),
     lambda r: [e["reason_code"] for e in r["excluded"]] == ["SELF_CORRECTED"]
     and "만 9세 미만" in r["sms_long"] and "조회하지 않았어요" in r["sms_long"] and "확정해서" in r["sms_long"]
     and "끝나요" not in r["sms_long"] and "정상 지급" not in r["sms_long"]),
    ("P3 기획서 쇼핑몰: 같은 발언 안의 7일→14일 정정", sms_on_moa,
     dict(transcript=P3_CALL),
     lambda r: [e["reason_code"] for e in r["excluded"]] == ["SELF_CORRECTED"]
     and "14일" in r["sms_long"] and "7일" not in r["sms_long"]),
    ("P4 멈춤만 있고 값이 같으면 정정 아님", lambda text: {"retracted": T.split_retraction(text)[0]},
     dict(text="반품은 14일 이내예요. 아, 잠시만요. 네, 14일 이내 맞아요."),
     lambda r: r["retracted"] == ""),
    ("R1 kb_id='auto': 상품권 대본은 gift, 보고서에 판정·근거·문자·뺀 안내·trace", T.call_summary_sms,
     dict(kb_id="auto", transcript=P1_CALL),
     lambda r: r["kb_id"] == "gift"
     and r["report"].startswith("**근거와 일치합니다. 통화 중 바로 고친 말과 고객이 정보를 고쳐 말해 대체된 안내는 문자에서 빼고,")
     and "SELF_CORRECTED" in r["report"] and "SUPERSEDED" in r["report"] and "‘이천 원 환불됐다’" in r["report"]
     and r["sms_long"] in r["report"] and r["report"].rstrip().endswith(f"[trace: {r['trace_id']}]")),
    ("R2 kb_id='auto': 아동수당 대본은 welfare, 미확정 개편안은 확정 아님으로 표시", T.call_summary_sms,
     dict(kb_id="auto", transcript=P2_CALL),
     lambda r: r["kb_id"] == "welfare" and "UNCONFIRMED_HEDGED" in r["report"] and "아직 확정되지 않은 개편안" in r["sms_long"]
     and "‘이번 달 정상 지급’" in r["report"] and "[○○동 행정복지센터]" in r["sms_long"]),
    ("R3 kb_id='auto': 반품 대본은 shop", T.call_summary_sms,
     dict(kb_id="auto", transcript=P3_CALL),
     lambda r: r["kb_id"] == "shop" and "[모아샵]" in r["sms_long"] and "14일" in r["report"]
     and r["report"].startswith("**근거와 일치합니다. 통화 중 바로 고친 말은 문자에서 빼고,")),
    ("R4 kb_id='auto': 묶음을 정할 수 없으면 고르지 않고 kb_id를 요청", T.call_summary_sms,
     dict(kb_id="auto", transcript="[고객] 안녕하세요.\n[상담원] 네, 말씀하세요."),
     lambda r: r["status"] == "ERROR" and "kb_id" in r["error"]),
    ("R5 문서와 다른 안내가 있으면 보고서 첫 줄이 경고", T.call_summary_sms,
     dict(kb_id="auto", transcript="[고객] 무료배송 기준이 얼마예요?\n[상담원] 3만 원 이상 구매하시면 무료배송입니다."),
     lambda r: r["kb_id"] == "shop" and r["report"].startswith("**⚠ 문서와 다른 안내가 1건") and not r["sms_long"]),
    ("R6 빈 줄·PDF식 줄바꿈이 섞여도 보고서와 trace가 같음",
     lambda t: {"same": len({(r["report"], r["trace_id"]) for r in (T.call_summary_sms("auto", x) for x in
                (t, t.replace("\n", "\n\n"), t.replace("이 상품권은 만 원권", "이 상품권은\n만 원권").replace("  ", " ")))}) == 1},
     dict(t=P1_CALL),
     lambda r: r["same"]),
    ("B5 전달 메모", T.handoff_memo,
     dict(transcript="[손님] 다음 주 토요일에 15명 단체 예약 돼요?\n[AI] 사장님께 전달해 드릴게요. 연락처 남겨 주시겠어요?\n[손님] 010-1234-5678이요",
          unanswered="단체 예약 가능 여부", store_name="하루카페"),
     lambda r: r["contact"] and r["questions"]),
]


def _evidence(node):
    """결과 안의 근거({doc, quote})를 모두 꺼낸다."""
    if isinstance(node, dict):
        if isinstance(node.get("quote"), str) and node.get("doc"):
            yield node
        for v in node.values():
            yield from _evidence(v)
    elif isinstance(node, list):
        for v in node:
            yield from _evidence(v)


def bad_quotes(kb_id, result) -> list[str]:
    """인용이 그 문서의 등록 원문에 글자 그대로 있는지 본다 (지어낸·이어 붙인 인용을 잡는다)."""
    kb = T.REG.get(kb_id) if kb_id else None
    if kb is None:
        return []
    bad = []
    for e in _evidence(result):
        q = e["quote"].strip().strip("…").strip()
        texts = [c["text"] for c in kb.chunks if c["doc_label"] == e["doc"]]
        if q and not any(q in t for t in texts):
            bad.append(f"{e['doc']}: {q[:60]}")
    return bad


def main() -> None:
    ok = 0
    for name, fn, kw, check in CASES:
        r1, r2 = fn(**kw), fn(**kw)
        same = json.dumps(r1, ensure_ascii=False, sort_keys=True) == json.dumps(r2, ensure_ascii=False, sort_keys=True)
        try:
            passed = bool(check(r1))
        except Exception as e:  # noqa: BLE001
            passed = False
            r1["_check_error"] = repr(e)
        bad = bad_quotes(kw.get("kb_id") or r1.get("_kb_id"), r1)
        if bad:
            passed = False
            r1["_bad_quotes"] = bad
        ok += passed and same
        size = len(json.dumps(r1, ensure_ascii=False))
        print(f"{'PASS' if passed else 'FAIL'} {'재현O' if same else '재현X'} {'인용O' if not bad else '인용X'} {size:5d}자  {name}")
        if V or not passed:
            print(json.dumps(r1, ensure_ascii=False, indent=1)[:2500])
    print(f"\n{ok}/{len(CASES)} 통과")
    sys.exit(0 if ok == len(CASES) else 1)


if __name__ == "__main__":
    main()
