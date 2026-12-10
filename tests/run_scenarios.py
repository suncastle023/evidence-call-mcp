"""시나리오 A(주민센터)·B(카페)를 도구 함수로 직접 돌려 기대 결과와 비교한다.

실행: .venv/Scripts/python -m tests.run_scenarios [-v]
같은 입력을 두 번 돌려 trace_id·판정이 같은지(재현성), 근거 인용이 등록 원문에 글자 그대로 있는지도 확인한다.
"""

import json
import sys

from app import tools as T

V = "-v" in sys.argv

# 천 단위 쉼표가 들어간 "키 값 | 키 값" 목록 문서 (CSV로 잘못 읽으면 19,800원이 "19"와 "800원"으로 쪼개진다)
SHOP_DOC = ("상품: 에코 텀블러 | 가격 19,800원 | 구분 일반\n"
            "상품: 맞춤 각인 머그컵 | 가격 15,000원 | 구분 주문 제작\n"
            "상품: 수제 땅콩버터 | 가격 9,800원 | 구분 식품")


def check_on_shop_doc(utterance: str, context: str = "") -> dict:
    kb_id = T.ingest_docs(SHOP_DOC, "가상 상품 목록", "2026-12판")["kb_id"]
    return T.check_utterance(kb_id, utterance, "ai", context) | {"_kb_id": kb_id}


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
