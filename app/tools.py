"""MCP 도구 7개의 본체. 전부 규칙과 BM25로만 동작한다 (모델 호출 없음 → 같은 입력이면 같은 결과).

답 문장을 쓰는 일은 이 서버를 붙인 호스트 에이전트(빌더의 모델)가 하고,
이 서버는 "근거 원문"과 "판정"만 결정적으로 돌려준다.
"""

from __future__ import annotations

import hashlib
import json
import re

from . import photo_specs, records, thresholds
from .kb import KB, MAX_INGEST_CHARS, Registry, add_document, expand_query, intent_terms
from .textutil import (LOOKUP, RESTRICT, SAFETY, age_hints, excerpt, key_terms, korean_numbers, norm, quantities,
                       sentences, show_values, term_hits, time_trigger)

REG = Registry()
QUOTE_CHARS = 300


# ---------------------------------------------------------------- 공통

def _trace(kb: KB | None, tool: str, *args) -> str:
    base = (kb.fingerprint() if kb else "-") + "|" + tool + "|" + json.dumps(args, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:12]


def _no_kb(kb_id: str) -> dict:
    return {"status": "ERROR", "error": f"kb_id '{kb_id}'를 찾지 못했습니다. list_kbs로 목록을 확인하거나 ingest_docs로 먼저 등록하세요.",
            "available_kb_ids": sorted(REG.kbs)}


def _ev(c: dict, terms: list[str], n: int | None = None, quote: str | None = None) -> dict:
    e = {"doc": c["doc_label"], "version": c["version"], "page": c.get("page"), "section": (c.get("heading") or "")[:80],
         "quote": quote if quote is not None else excerpt(c["text"], terms, QUOTE_CHARS)}
    if c["status"] != "current":
        e["doc_status"] = {"past": "이전 판(현재 기준 아님)", "unconfirmed": "미확정 개편안(확정 아님)"}[c["status"]]
    if n is not None:
        e = {"n": n, **e}
    return e


def _cite(e: dict) -> str:
    s = f"{e['doc']}"
    if e.get("page"):
        s += f" p.{e['page']}"
    return s


# ---------------------------------------------------------------- 1. list_kbs

def list_kbs() -> dict:
    out = []
    for kb in REG.kbs.values():
        docs = [{"doc": d.label, "version": d.version,
                 "status": {"current": "현재 기준", "past": "이전 판", "unconfirmed": "미확정"}[d.status],
                 "chunks": d.n_chunks} for d in sorted(kb.docs.values(), key=lambda d: (d.family, d.version))]
        out.append({"kb_id": kb.kb_id, "name": kb.name, "description": kb.description,
                    "builtin": kb.builtin, "documents": docs[:20], "example_questions": kb.examples})
    return {"status": "OK", "kbs": out,
            "note": "welfare=행정 민원(모드 A) 시연용, cafe=가게 AI 응대(모드 B) 시연용. 다른 문서는 ingest_docs로 등록."}


# ---------------------------------------------------------------- 2. ingest_docs

def ingest_docs(content: str, doc_label: str, version: str = "", effective_from: str = "", kb_id: str = "",
                kb_name: str = "", fmt: str = "auto", unconfirmed: bool = False) -> dict:
    content = (content or "").strip()
    if not content:
        return {"status": "ERROR", "error": "content가 비어 있습니다. 문서 본문(텍스트·마크다운·CSV)을 그대로 넣어 주세요."}
    if len(content) > MAX_INGEST_CHARS:
        return {"status": "ERROR", "error": f"문서가 너무 깁니다 ({len(content):,}자). {MAX_INGEST_CHARS:,}자 이하로 나눠 등록하세요."}
    with REG.lock:
        kb = REG.get(kb_id) if kb_id else None
        if kb_id and kb is None and kb_id in ("welfare", "cafe"):
            return {"status": "ERROR", "error": "미리 넣은 시연 묶음에는 문서를 추가할 수 없습니다. kb_id를 비우면 새 묶음을 만듭니다."}
        if kb is not None and kb.builtin:
            return {"status": "ERROR", "error": "미리 넣은 시연 묶음에는 문서를 추가할 수 없습니다. kb_id를 비우면 새 묶음을 만듭니다."}
        if kb is None:
            # 같은 내용·이름·판이면 같은 kb_id (재현성)
            new_id = kb_id or ("kb-" + hashlib.sha256(f"{doc_label}|{version}|{content}".encode("utf-8")).hexdigest()[:8])
            kb = REG.get(new_id) or KB(new_id, kb_name or f"{doc_label} 묶음", "ingest_docs로 등록한 문서")
            REG.kbs[new_id] = kb
        before = set(kb.docs)
        doc = add_document(kb, content, doc_label, version, effective_from, fmt,
                           "unconfirmed" if unconfirmed else "")
        if doc.doc_id not in before:
            REG.save(kb, [{"content": content, "label": doc_label, "version": doc.version,
                           "effective_from": effective_from, "format": fmt,
                           "status": "unconfirmed" if unconfirmed else ""}])
    versions = [{"doc": d.label, "version": d.version,
                 "status": {"current": "현재 기준", "past": "이전 판", "unconfirmed": "미확정"}[d.status]}
                for d in kb.docs.values() if d.family == doc.family]
    return {"status": "OK", "kb_id": kb.kb_id, "doc_id": doc.doc_id, "doc": doc.label, "version": doc.version,
            "sha256": doc.sha256[:16], "chunks": doc.n_chunks, "already_registered": doc.doc_id in before,
            "same_document_versions": versions,
            "next": f"이 kb_id('{kb.kb_id}')로 answer_with_evidence / check_utterance를 호출하세요."}


# ---------------------------------------------------------------- 3. answer_with_evidence

def _relevance(question: str, keywords: str, hits: list[dict], kb_id: str = "") -> tuple[list[str], list[str]]:
    """질문(+검색어+용어집) 단어 중 근거 조각에 실제로 있는 것. 용어집 단어만 맞은 경우는 matched에서 표시해 둔다."""
    own = key_terms(f"{question} {keywords}")
    own += [t for t in intent_terms(kb_id, question) if t not in own]
    terms = key_terms(expand_query(kb_id, f"{question} {keywords}")) if kb_id else own
    text = " ".join(f"{h['doc_label']} {h.get('heading', '')} {h['text']}" for h in hits)
    matched = term_hits(terms, text)
    # 질문·검색어에서 온 단어가 하나도 안 맞으면 (용어집 단어만 맞으면) 관련 없는 것으로 본다
    if not any(t in own for t in matched):
        matched = []
    return own, matched


def _enough(terms: list[str], matched: list[str]) -> bool:
    """질문 핵심 단어의 3분의 1 이상(최소 1개)이 근거에 있으면 관련 있다고 본다."""
    core = [t for t in terms if not t.isdigit()]
    return len(matched) >= 2 or (len(matched) >= 1 and len(matched) * 3 >= len(core))


def answer_with_evidence(kb_id: str, question: str, keywords: str = "", mode: str = "assist") -> dict:
    kb = REG.get(kb_id)
    if kb is None:
        return _no_kb(kb_id)
    question = (question or "").strip()
    trace = _trace(kb, "answer", question, keywords, mode)
    if LOOKUP.search(question):
        return {"status": "PERSONAL_LOOKUP", "trace_id": trace,
                "reason": "개인 내역 조회 요청이라 문서로 답할 수 없습니다.",
                "how_to_answer": ("모드 A: 담당자에게 '업무 시스템에서 직접 조회'를 안내. 모드 B: 답하지 말고 handoff_memo로 전달."
                                  " 조회 결과를 지어내지 말 것.")}
    q = korean_numbers(question)
    hits = kb.search(f"{q} {keywords}", k=4, scope="current")
    terms, matched = _relevance(question, keywords, hits, kb.kb_id)
    trigger = time_trigger(question)
    out: dict = {"trace_id": trace, "kb_id": kb.kb_id, "question": question}

    safety_terms = SAFETY.findall(question)
    if not hits or not _enough(terms, matched):
        out.update(status="NO_EVIDENCE", reason_code="NO_EVIDENCE",
                   reason="등록 문서에서 이 질문의 근거를 찾지 못했습니다.",
                   how_to_answer=("답을 지어내지 말 것. 모드 A: '지침에서 확인되지 않는다'고 담당자에게 알림."
                                  " 모드 B: '사장님께 전달해 드릴게요'라고 하고 handoff_memo 호출."),
                   searched_terms=terms)
        if trigger == "future":
            out["how_to_answer"] += " 미래 변경 질문이면 compare_versions도 호출해 미확정 개편안이 있는지 확인."
        return out

    evidence = [_ev(h, terms, n) for n, h in enumerate(hits, 1)]
    if safety_terms:
        subject = [t for t in key_terms(question) if not SAFETY.search(t) and t not in ("들어가요", "들어", "들어있어요")]
        missing = []
        for t in dict.fromkeys(safety_terms):
            if t in ("성분", "알레르기", "알러지"):
                continue
            ok_chunk = any(norm(t) in norm(h["text"]) and term_hits(subject, f"{h.get('heading', '')} {h['text']}")
                           for h in hits)
            if not ok_chunk:
                missing.append(t)
        if missing:
            out.update(status="NO_EVIDENCE", reason_code="UNSAFE_CLAIM",
                       reason=f"안전 관련 질문({', '.join(missing)})인데 문서에 그 성분·조건이 명시돼 있지 않습니다.",
                       how_to_answer="'들어 있지 않다'고 단정하지 말 것. 모드 B는 사장님께 전달(handoff_memo). 아래 근거는 참고용.",
                       evidence=evidence[:2])
            return out
    out.update(status="OK", evidence=evidence,
               matched_terms=matched,
               how_to_answer=("evidence의 quote에 있는 내용만으로 답하라. 숫자·금액·나이·기간·시간은 quote에 있는 그대로 쓴다."
                              " 답 끝에 근거를 '(문서명 p.쪽, 판)' 형식으로 붙인다. quote에 답이 없으면 모른다고 한다."
                              " 보낼 답 문장은 check_utterance(speaker='ai')로 검증한 뒤 내보낸다."))
    if hints := age_hints(question):
        out["computed_hints"] = hints
    if trigger == "past":
        out["note"] = "이전 기준을 묻는 질문입니다. compare_versions로 판별 차이도 확인하세요."
    elif trigger == "future":
        out["note"] = ("미래 변경을 묻는 질문입니다. compare_versions로 미확정 개편안을 확인하고,"
                       " 미확정이면 '아직 확정되지 않았다'고 현재 기준과 함께 안내하세요.")
    if safety_terms:
        out["safety"] = "안전 관련 질문: quote의 성분·주의 문구를 빠짐없이 그대로 전달할 것 (같은 주방 사용 등 포함)."
    return out


# ---------------------------------------------------------------- 4. check_utterance

_SPLIT = re.compile(r"(?<=[요다죠까\.\!\?])\s+|[\n;]")
# 지난 기준을 설명하는 문장 ("기존 아동수당은 8세 미만…"): 현재 기준의 근거로 쓰지 않는다
_PAST_SENT = re.compile(r"기존|종전|개정\s*전|이전에는|그동안|해왔|했었|였으나|이었으나|중이나")
# 주장(안내)에서 과거를 말하는 표현. 질문용 PAST와 달리 "올해부터"는 현재 기준이다
_CLAIM_PAST = re.compile(r"작년|재작년|예전|전에는|전엔|옛날|원래는|지난해")
# 앞으로의 변경을 말하는 표현 ("내년부터 올라요", "곧 바뀝니다")
_CHANGE = re.compile(r"바뀌|바뀔|바뀝|변경|오르|오를|올라|오릅|올리|올린|인상|인하|내려|내릴|내리|내린|달라|늘어|줄어|개편|폐지|없어지|없어집|생깁|생겨")
_CHANGE_WORDS = re.compile(r"\S*(?:바뀌|바뀔|바뀝|변경|오르|오를|올라|오릅|올리|올린|인상|인하|내려|내릴|내리|내린|달라|늘어|줄어|개편|폐지|없어지|없어집|생깁|생겨)\S*"
                           r"|내년\S*|후년\S*|앞으로|곧|조만간|다음\s*달\S*")
_HEDGE_WORDS = re.compile(r"\S*(?:미확정|확정|예정|발표|검토|아직|않았|않아|아니)\S*|건|것은|거예요")
_HEDGE = re.compile(r"미확정|확정되지\s*않|확정된\s*(건|것은)\s*아니|예정|발표|검토\s*중|아직"
                    r"|확정(해서|하여|적으로)?\s*(말씀|안내)\S*\s*(수\s*(가\s*)?없|어렵|못)"   # "확정해서 말씀드릴 수 없어요"
                    r"|확정(됐|되었|된)\S*\s*(안내|말씀)\S*\s*(수\s*(가\s*)?없|어렵|못)"    # "확정됐다고 안내할 수 없어요"
                    r"|결정(됐|되었|된)\S*\s*(뜻|것|건)\S*\s*아니")                          # "안 준다고 결정됐다는 뜻도 아니에요"


def _claims(text: str) -> list[str]:
    out = []
    for s in _SPLIT.split(text):
        s = (s or "").strip()
        if len(s) >= 5 or photo_specs.COUNT_CLAIM.fullmatch(s):
            out.append(s)
    return out or ([text.strip()] if text.strip() else [])


def _best_sentence(hits: list[dict], kind: str, terms: list[str]) -> tuple[str, dict | None, set[float]]:
    """근거 조각들에서 같은 종류의 숫자가 있고 질문 단어가 가장 많이 겹치는 문장."""
    best, src, best_vals, best_score = "", None, set(), -1.0
    for rank, h in enumerate(hits):
        for s in sentences(h["text"]):
            vals = quantities(s).get(kind)
            if not vals or (h["status"] == "current" and _PAST_SENT.search(s)):
                continue
            score = len(term_hits(terms, s)) * 2 + len(term_hits(terms, h.get("heading", ""))) - rank * 0.5
            # 변경 대조 문장("8세 미만 → 9세 미만")은 옛 값과 새 값이 같이 있어 판정에 쓰지 않는다
            if re.search(r"→|에서\s*\S+\s*(으로|로)\s*(확대|상향|변경|인상)", s):
                score -= 3
            if score > best_score:
                best, src, best_vals, best_score = s, h, vals, score
    return best, src, best_vals


def _value_in(hits: list[dict], kind: str, vals: set[float], terms: list[str]) -> tuple[str, dict] | None:
    """said 값이 들어 있고 질문 단어와도 겹치는 문장 (이전 판·미확정 문서에서 찾을 때)."""
    for h in hits:
        for s in sentences(h["text"]):
            if h["status"] == "current" and _PAST_SENT.search(s):
                continue
            if vals & quantities(s).get(kind, set()) and term_hits(terms, s + " " + h.get("heading", "")):
                return s, h
    return None


_GENERIC_SAFETY = {"알레르기", "알러지", "성분"}
_NEG = re.compile(r"않|없|안\s*(들어|넣|써|씁)|미사용|빠져|빼고")
_CAUTION = re.compile(r"같은\s*(주방|공간|설비|시설)|교차\s*오염|미량|혼입")
# "성분 정보를 확인해 보고 안내드리겠습니다"처럼 확인 후 알려 주겠다는 말 (단정이 아니다)
_DEFER = re.compile(r"(확인|알아)\S*\s*(보고|본\s*(뒤|후)|봐서|후에?|하고|해서|드리고)\s*(\S+\s*)?(안내|연락|알려|말씀)"
                    r"|(확인|알아)\S*\s*(해\s*)?(드릴게요|드리겠습니다)")
# "실제 지급 여부는 매장 확인이 필요해요", "건네드렸는지 알 수 없어요"처럼 모른다·확인이 필요하다는 말 (단정이 아니다)
_UNKNOWN = re.compile(r"확인이\s*필요|확인(하셔야|해\s*보셔야|이\s*안\s*(돼|되))|알\s*수\s*(없|가\s*없)|문의하셔야|문의해\s*보셔야"
                      r"|(확인|조회)해야|(확인|조회)하지\s*않")
# 말하다가 스스로 고친 안내: 이 표현 앞의 말은 철회된 것으로 본다
_OLD_BASIS = r"(작년|지난해|예전|이전|옛)\s*기준(을|으로)?\s*(봤|보고\s*(말씀|안내|알려)|(말씀|안내|알려))"   # "작년 기준을 보고 말씀드렸네요", "작년 기준을 봤네요"
_RETRACT = re.compile(r"잘못\s*(말씀|안내|알려)|정정(할게요|합니다|드릴게요|해\s*드릴게요|하면|드리면)|다시\s*말씀드리면|" + _OLD_BASIS)
_RETRACT_META = re.compile(r"^[^\d%]*(잘못\s*(말씀|안내|알려)|" + _OLD_BASIS + r")\S*\s*$")
_PAUSE = re.compile(r"^(아|어|음|앗)?[\s,.]*(잠시만요|잠깐만요|잠깐요|아니)[\s,.!]*$")
_SCOPE = re.compile(r"(확인|말씀|안내)(해\s*)?드린\s*(건|것은|부분은)")
# 고객이 한 말을 되짚는 문장 ("처음엔 칠천 원이라고 하셔서 그 금액으로 안내드렸어요"): 안내가 아니다
_REPORTED = re.compile(r"(이?라고|다고)\s*(하셔서|하셨|말씀하셔)")
_ASSERT = re.compile(r"들어(가|있|갑)|함유|포함|있어요|있습니다|없어요|없습니다|않아요|않습니다|안\s*들어")


def _check_safety(res: dict, claim: str, full: str, context: str, hits: list[dict], terms: list[str]) -> dict:
    """알레르기·성분 안내: 근거 조각(같은 메뉴)에 그 성분이 명시돼 있고, 있다/없다가 근거와 같고,
    근거의 주의 문구(같은 주방 사용 등)를 빠뜨리지 않았을 때만 통과."""
    allergens = [w for w in dict.fromkeys(SAFETY.findall(claim)) if w not in _GENERIC_SAFETY]
    subject = [t for t in key_terms(f"{context} {claim}") if not SAFETY.search(t)]
    src = next((h for h in hits if term_hits(subject, f"{h.get('heading', '')} {h['text']}")
                and all(a in h["text"] for a in allergens)), None)
    if not allergens or src is None:
        res.update(verdict="unverifiable", reason_code="UNSAFE_CLAIM", evidence=_ev(hits[0], terms),
                   reason="안전(알레르기·성분) 안내인데, 같은 메뉴의 근거에 그 성분이 명시돼 있지 않습니다. 단정하지 마세요.")
        return res
    sents = [x for x in sentences(src["text"]) if any(a in x for a in allergens)] or [src["text"]]
    if _CAUTION.search(claim) and _CAUTION.search(src["text"]):
        # "같은 주방에서 땅콩을 다뤄요" 같은 주의 문구 자체를 전하는 문장
        caution = next((x for x in sentences(src["text"]) if _CAUTION.search(x)), src["text"])
        res.update(verdict="supported", reason_code="OK", evidence=_ev(src, terms, quote=caution[:QUOTE_CHARS]))
        return res
    claim_neg = bool(_NEG.search(claim))
    ev_sent = next((x for x in sents if bool(_NEG.search(x)) == claim_neg), None)
    if ev_sent is None:
        res.update(verdict="contradicted", reason_code="UNSAFE_CLAIM", evidence=_ev(src, terms, quote=sents[0][:QUOTE_CHARS]),
                   reason="성분이 '있다/없다'가 근거와 반대입니다.",
                   suggested_fix="evidence.quote의 성분 문구를 그대로 전하세요.")
        return res
    if _CAUTION.search(src["text"]) and not _CAUTION.search(full):
        caution = next((x for x in sentences(src["text"]) if _CAUTION.search(x)), src["text"])
        res.update(verdict="contradicted", reason_code="MISSING_CONDITION",
                   evidence=_ev(src, terms, quote=caution[:QUOTE_CHARS]),
                   reason="근거에 있는 주의 문구(같은 주방 사용 등)가 빠졌습니다.",
                   suggested_fix="성분 안내와 함께 주의 문구도 그대로 전하세요.")
        return res
    res.update(verdict="supported", reason_code="OK", evidence=_ev(src, terms, quote=ev_sent[:QUOTE_CHARS]))
    return res


# Compare elapsed calendar months only when the statement applies a photo-age
# rule to an individual photo. A policy restatement stays on the original path.
_PHOTO_AGE = re.compile(r"(?:\d+\s*개월\s*전|찍은\s*지\s*\d+\s*개월)")
_PHOTO_LIMIT = re.compile(r"(\d+)\s*개월\s*(이내|미만)")
_PHOTO_ASSESSMENT = re.compile(
    r"(?:정확히\s*)?(?P<months>\d+)\s*개월\s*전(?:에)?\s*(?:찍은\s*)?(?:본인\s*)?사진[은는이가]\s*"
    # "6개월 이내 조건에"처럼 기준을 같이 말하면 그 기준도 근거와 맞는지 본다.
    r"(?:촬영\s*)?(?:(?P<said_limit>\d+)\s*개월\s*(?P<said_op>이내|미만)(?:의)?\s*)?(?:촬영\s*)?"
    r"(?:시기|기간|기한)?\s*(?:조건|기준|요건)에\s*"
    r"(?P<judgment>맞습니다|맞아요|맞지\s*않습니다|맞지\s*않아요|안\s*맞습니다|안\s*맞아요)[.!]?"
)
_PHOTO_TOO_OLD = re.compile(
    r"찍은\s*지\s*(?P<months>\d+)\s*개월(?:이면|이라서|이어서)\s*"
    r"(?:제출\s*)?사진으로\s*쓰기엔\s*(?:너무\s*)?오래(?:됐어요|됐습니다)[.!]?"
)


_PHOTO_ACCEPTANCE = re.compile(
    r"(?P<months>\d+)\s*개월\s*전(?:에)?\s*(?:찍은\s*)?사진으로도?\s*"
    r"재발급(?:을|이)?\s*(?:할\s*수\s*있어요|가능합니다)[.!]?"
)


def _photo_age_check(said, hits, terms):
    if not _PHOTO_AGE.search(said) or "사진" not in said:
        return None
    unknown = dict(verdict="unverifiable", reason_code="NEEDS_REVIEW",
                   reason="사진의 촬영 시점, 적용 기준 또는 발언의 결론을 하나로 특정할 수 없습니다.")
    blanket_acceptance = _PHOTO_ACCEPTANCE.fullmatch(said)
    assessment = _PHOTO_ASSESSMENT.fullmatch(said) or _PHOTO_TOO_OLD.fullmatch(said) or blanket_acceptance
    if not assessment:
        return unknown
    limits = {}
    for hit in hits:
        if hit.get("status") != "current" or hit.get("kind") not in ("body", "form"):
            continue
        for sentence in sentences(hit["text"]):
            if not all(word in sentence for word in ("사진", "촬영")) or _PAST_SENT.search(sentence):
                continue
            for value, operator in _PHOTO_LIMIT.findall(sentence):
                limits[(int(value), operator)] = (hit, sentence)
    if len(limits) != 1:
        return unknown
    (limit, operator), (hit, quote) = next(iter(limits.items()))
    months = int(assessment["months"])
    said_limit = assessment.groupdict().get("said_limit")
    if said_limit and (int(said_limit), assessment["said_op"]) != (limit, operator):
        return dict(verdict="contradicted", reason_code="VALUE_MISMATCH",
                    reason=f"말한 기준은 {said_limit}개월 {assessment['said_op']}, 근거의 기준은 {limit}개월 {operator}입니다.",
                    evidence=_ev(hit, terms, quote=quote[:QUOTE_CHARS]))
    eligible = months <= limit if operator == "이내" else months < limit
    if blanket_acceptance and eligible:
        return dict(unknown, reason="촬영 시기는 맞지만 다른 제출 요건이나 재발급 가능 여부는 확인되지 않았습니다.",
                    evidence=_ev(hit, terms, quote=quote[:QUOTE_CHARS]))
    affirmative = bool(blanket_acceptance) or assessment.groupdict().get("judgment") in ("맞습니다", "맞아요")
    correct = eligible == affirmative
    return dict(verdict="supported" if correct else "contradicted",
                reason_code="OK" if correct else "CONDITION_MISMATCH",
                reason=f"촬영 후 {months}개월. 근거의 {limit}개월 {operator} 조건 충족 여부: {eligible}.",
                evidence=_ev(hit, terms, quote=quote[:QUOTE_CHARS]))


def _topic(text: str) -> str:
    """숫자가 든 어절(9시부터·4,500원이에요)과 오전·오후를 뺀 주제 부분.
    근거가 '같은 주제'인지는 주제어로만 본다. 숫자까지 세면 틀린 값을 말할수록 근거를 못 찾아
    틀린 안내(fail)가 '근거 없음'(warn)으로 빠진다."""
    return " ".join(w for w in text.split() if not re.search(r"\d", w) and w not in ("오전", "오후"))


_CORPUS: dict[str, tuple[int, str]] = {}
_STOP_WORDS = {"저희", "저희는", "제가", "여기", "거기", "그거", "이거", "네", "딱", "총"}


_VERBAL = re.compile(r"(요|다|면|고|지|서|며|니까|는데|던|었|았|겠|시|세요|한|운|인)$")
_TIME_WORDS = re.compile(r"^(올해|내년|작년|지금|아직|이번|오늘|내일|매일|매달|매월|매주|매년|매번|항상|보통|평소|요즘|원래|대략|약|최대|최소)")


def _unknown_terms(kb: KB, said: str) -> list[str]:
    """문서에 있는 주제어를 바로 앞에서 꾸미는데 등록 문서(현재 판) 어디에도 없는 말.
    "해외 배송은 7,000원"의 '해외'처럼 문서가 다루지 않는 대상을 말하면, 겹치는 말(배송)의 값과
    비교해 맞다·틀리다 하면 안 된다. 동사·시간 표현("신청하시면", "올해부터는")은 보지 않는다."""
    n = len(kb.chunks)
    if kb.kb_id not in _CORPUS or _CORPUS[kb.kb_id][0] != n:
        text = " ".join(f"{c.get('heading', '')} {c['text']}" for c in kb.chunks if c.get("status") == "current")
        _CORPUS[kb.kb_id] = (n, text)
    corpus = _CORPUS[kb.kb_id][1]
    toks = re.findall(r"[가-힣A-Za-z]+", _topic(said))
    out = []
    for w, nxt in zip(toks, toks[1:]):
        if len(w) < 2 or _VERBAL.search(w) or _TIME_WORDS.match(w) or w in _STOP_WORDS:
            continue
        if term_hits([w], corpus) or not (len(nxt) >= 2 and term_hits([nxt], corpus)):
            continue
        out.append(w)
    return out


# 나이 기준 적용 판단. 기준 자체를 말하는 문장("만 9세 미만까지")은 여기서 보지 않는다.
_AGE_LIMIT = re.compile(r"만\s*(\d+)\s*세\s*미만")
_AGE_RULE_SAID = re.compile(r"\d+\s*세\s*(미만|이하|까지|이상|초과)")
_AGE_POS = re.compile(r"(기준|요건|대상)\S*\s*(에\s*)?(들어|해당(해|돼|되|됩|합|하))|받(을|으실)\s*수\s*있|끊기(지\s*않|는\s*(건|것은)\s*아니)")
_AGE_NEG = re.compile(r"끝나|끝납|끊기|끊겨|끊깁|못\s*받|안\s*나와|해당(하지\s*않|이?\s*안)|지나서|벗어나|제외")


def _age_limit(kb: KB, q: str, scope: str):
    for h in kb.search(f"{q} 지급대상 연령 만 세 미만", k=5, scope=scope, kinds=("body", "form")):
        for sent in sentences(h["text"]):
            m = _AGE_LIMIT.search(sent)
            if m and not (scope == "current" and _PAST_SENT.search(sent)):
                return int(m.group(1)), sent, h
    return None


def _age_rule(kb: KB, said: str, context: str, terms: list[str]) -> dict | None:
    ages = quantities(said).get("나이", set())
    if len(ages) != 1 or _AGE_RULE_SAID.search(said):
        return None
    pos = bool(_AGE_POS.search(said))
    if not pos and not _AGE_NEG.search(said):
        return None
    age = next(iter(ages))
    cur = _age_limit(kb, f"{context} {_topic(said)}", "current")
    if not cur:
        return None
    limit, sent, h = cur
    ok = (age < limit) == pos
    res = dict(evidence=_ev(h, terms, quote=sent[:QUOTE_CHARS]))
    if ok:
        res.update(verdict="supported", reason_code="OK",
                   reason=f"만 {age:g}세는 현재 기준(만 {limit}세 미만) {'안에 듭니다' if age < limit else '을 넘습니다'}. 판단이 근거와 맞습니다.")
        return res
    res.update(verdict="contradicted", reason_code="CONDITION_MISMATCH", document_value=f"만 {limit}세 미만",
               reason=f"만 {age:g}세는 현재 기준(만 {limit}세 미만) {'안에 드는데 대상이 아니라고' if age < limit else '을 넘는데 대상이라고'} 안내했습니다.",
               suggested_fix=f"현재 기준은 만 {limit}세 미만입니다. 만 {age:g}세는 {'연령 요건에 해당합니다' if age < limit else '연령 요건에 해당하지 않습니다'}.")
    old = _age_limit(kb, f"{context} {_topic(said)}", "past")
    if old and old[0] != limit and ((age < old[0]) == pos):
        res["reason_code"] = "OUTDATED_VERSION"
        res["outdated_evidence"] = _ev(old[2], terms, quote=old[1][:QUOTE_CHARS])
        res["reason"] = f"이전 판 기준(만 {old[0]}세 미만)으로 안내했습니다. 현재 기준은 만 {limit}세 미만입니다."
    return res


def _pause_correction(parts: list[str]) -> int | None:
    """"60% 이상이에요. 아, 잠시만요. 80% 이상이에요."처럼 고친다는 말 없이 멈춘 뒤 같은 종류의 다른 값을 말하면 정정으로 본다.
    멈춤 뒤에 같은 종류의 숫자가 없거나 값이 같으면 정정이 아니다(정정의 뒷부분을 가리키는 위치를 돌려준다)."""
    for i, p in enumerate(parts):
        if i == 0 or i == len(parts) - 1 or not _PAUSE.match(p):
            continue
        before, after = quantities(" ".join(parts[:i])), quantities(" ".join(parts[i + 1:]))
        if any(k in after and not (before[k] & after[k]) for k in before):
            return i
    return None


def split_retraction(text: str) -> tuple[str, str]:
    """(철회된 앞부분, 고친 뒤 부분). 고친 표현이 없으면 ("", text)."""
    parts = [p.strip() for p in _SPLIT.split(text or "") if p and p.strip()]
    idx = next((i for i, p in enumerate(parts) if _RETRACT.search(p)), None)
    if idx is None:
        idx = _pause_correction(parts)
    if idx is None or idx == 0:
        return "", text
    before = [p for p in parts[:idx] if not _PAUSE.match(p)]
    after = parts[idx:] if not _RETRACT_META.match(parts[idx]) else parts[idx + 1:]
    after = [p for p in after if not _PAUSE.match(p)]
    if not before or not after:
        return "", text
    return " ".join(before), " ".join(after)


def _check_claim(kb: KB, claim: str, context: str, speaker: str, full: str = "", history: str = "") -> dict:
    said = korean_numbers(claim)
    q = f"{context} {said}".strip()
    terms = key_terms(expand_query(kb.kb_id, q))   # 용어집으로 넓힌 단어로 근거 문장을 고른다
    trig = time_trigger(said)
    trig = "future" if trig == "future" else ("past" if _CLAIM_PAST.search(said) else "")
    scope = "past" if trig == "past" else "current"
    q_topic = f"{context} {_topic(said)}".strip()
    hits = kb.search(q, k=5, scope=scope, kinds=("body", "press", "form"))   # 순위는 숫자까지 넣어 매긴다
    topic_terms, matched = _relevance(q_topic, "", hits, kb.kb_id)
    res: dict = {"text": claim}
    sq = quantities(said)
    is_safety = bool(SAFETY.search(claim))

    if _DEFER.search(said) and not sq and not _ASSERT.search(said):
        res.update(verdict="supported", reason_code="OK",
                   reason="확인한 뒤 안내하겠다는 말이라 사실을 단정하지 않았습니다.")
        return res
    if _UNKNOWN.search(said) and not sq:
        res.update(verdict="supported", reason_code="OK", deferred=True,
                   reason="확인이 필요하다·알 수 없다는 말이라 사실을 단정하지 않았습니다.")
        return res
    if _SCOPE.search(said) and not sq:
        res.update(verdict="supported", reason_code="OK", deferred=True,
                   reason="어디까지 확인했는지 밝힌 말이라 사실을 단정하지 않았습니다.")
        return res

    # 사용 비율 기준 (상품권 잔액 반환 등): 권종별 비율, 사용률 계산, 경계값
    if scope == "current" and not is_safety:
        # 구어 질문("딱 팔천 원이어도요?")은 규칙 문장과 겹치는 낱말이 적어, 규칙 쪽 낱말로 한 번 더 찾는다
        th_hits = hits + kb.search(f"{said} 권면금액 사용 잔액 반환 이상", k=3, scope="current", kinds=("body", "form"))
        th = thresholds.verify(said, context, history, th_hits)
        if th:
            source, quote = th.pop("source"), th.pop("quote")
            res.update(th, evidence=_ev(source, terms, quote=quote[:QUOTE_CHARS]))
            return res

    # 나이 기준을 한 아이에게 적용한 안내 ("만 8세가 된 아이는 연령 기준에 들어가요")
    if scope == "current" and not is_safety:
        age = _age_rule(kb, said, context, terms)
        if age:
            res.update(age)
            return res

    # 표(상품·메뉴 목록)의 속성이 규칙(교환·반품 불가 등)에 걸리는 안내
    rec = records.verify(kb, said, context, full)
    if rec:
        source, quote = rec.pop("source"), rec.pop("quote")
        res.update(rec, evidence=_ev(source, terms, quote=quote[:QUOTE_CHARS]))
        return res

    if trig == "future":
        unc = kb.search(q, k=3, scope="unconfirmed")
        hit = None
        for kind, vals in sq.items():
            hit = hit or _value_in(unc, kind, vals, terms)
        if hit and not _HEDGE.search(claim):
            s, h = hit
            res.update(verdict="contradicted", reason_code="UNCONFIRMED_AS_FACT",
                       evidence=_ev(h, terms, quote=s[:QUOTE_CHARS]),
                       suggested_fix="아직 확정되지 않은 개편안입니다. 현재 기준을 먼저 안내하고 '확정되면 다시 안내'한다고 말하세요.")
            return res
        if hit:
            s, h = hit
            res.update(verdict="supported", reason_code="UNCONFIRMED_HEDGED", evidence=_ev(h, terms, quote=s[:QUOTE_CHARS]),
                       note="미확정 개편안을 미확정이라고 밝혀 안내했습니다.")
            return res
        if not sq and _CHANGE.search(said):
            # "내년부터 기준이 올라요"처럼 숫자 없이 앞으로의 변경을 말한 경우
            # 변경·시점·유보 표현을 빼고 남은 주제어의 절반 넘게가 개편안에 있어야 같은 주제로 본다
            plain = _HEDGE_WORDS.sub(" ", _CHANGE_WORDS.sub(" ", _topic(said)))
            core = [t for t in key_terms(plain) if not t.isdigit()]
            unc = kb.search(f"{context} {plain}", k=3, scope="unconfirmed")
            unc_text = " ".join(f"{h.get('heading', '')} {h['text']}" for h in unc[:1])
            src = unc[0] if unc and core and len(term_hits(core, unc_text)) * 2 > len(core) else None
            hedged = bool(_HEDGE.search(claim))
            if src and hedged:
                res.update(verdict="supported", reason_code="UNCONFIRMED_HEDGED", evidence=_ev(src, terms),
                           note="미확정 개편안을 미확정이라고 밝혀 안내했습니다.")
            elif src:
                res.update(verdict="contradicted", reason_code="UNCONFIRMED_AS_FACT", evidence=_ev(src, terms),
                           reason="아직 확정되지 않은 개편안을 확정된 변경처럼 안내했습니다.",
                           suggested_fix="현재 기준을 먼저 안내하고, 개편안은 아직 확정되지 않았다고 밝히세요.")
            elif hedged:
                res.update(verdict="unverifiable", reason_code="NO_EVIDENCE",
                           reason="등록 문서에 앞으로의 변경 계획이 없습니다.")
            else:
                res.update(verdict="unverifiable", reason_code="UNCONFIRMED_AS_FACT",
                           reason="등록 문서에 없는 앞으로의 변경을 확정처럼 안내했습니다.",
                           suggested_fix="문서에 없는 변경 계획입니다. 현재 기준만 안내하고, 바뀌면 다시 안내한다고 말하세요.")
            return res

    if not sq and _HEDGE.search(said) and not _ASSERT.search(said):
        res.update(verdict="supported", reason_code="OK", deferred=True,
                   reason="확정되지 않았다·확정해서 말할 수 없다는 말이라 사실을 단정하지 않았습니다.")
        return res

    if hits and scope == "current" and not trig and not is_safety:
        spec = photo_specs.verify(said, context, hits)
        if spec:
            verdict, reason_code, source, quote = spec
            res.update(verdict=verdict, reason_code=reason_code)
            if source:
                res["evidence"] = _ev(source, terms, quote=quote[:QUOTE_CHARS])
            return res

    if not hits or not _enough(topic_terms, matched):
        res.update(verdict="unverifiable", reason_code="NO_EVIDENCE",
                   reason="등록 문서에서 이 안내의 근거를 찾지 못했습니다.")
        if is_safety:
            res["reason_code"] = "UNSAFE_CLAIM"
        return res

    if scope == "current" and not trig and not is_safety:
        photo_check = _photo_age_check(said, hits, terms)
        if photo_check is not None:
            return dict(res, **photo_check)

    if sq:
        verdicts = []
        # 판정은 지침 본문을 먼저 본다. 보도자료는 "지금은 8세 미만이나 앞으로 상향" 같은 경과 설명이 많다
        body = [h for h in hits if h.get("kind") in ("body", "form")]
        hits = body or hits
        for kind, vals in sq.items():
            best, src, ev_vals = _best_sentence(hits, kind, terms)
            if not src:
                verdicts.append(("unverifiable", kind, None, None, ev_vals))
                continue
            if vals & ev_vals:
                verdicts.append(("supported", kind, best, src, ev_vals))
                continue
            # 말한 값이 다른 문장에 있으면 그 문장이 같은 대상을 말하는지 본다.
            # 겹침은 숫자를 빼고 센다: "4,500원"의 4·500이 아메리카노 줄과 겹쳐도 카페라떼 근거가 아니다.
            alt = _value_in(hits, kind, vals, terms)
            words = [t for t in terms if not t.isdigit()]
            if (alt and not re.search(r"→|에서\s*\S+\s*(으로|로)", alt[0])
                    and len(term_hits(words, alt[0])) >= max(2, len(term_hits(words, best)))):
                verdicts.append(("supported", kind, alt[0], alt[1], vals))
                continue
            verdicts.append(("contradicted", kind, best, src, ev_vals))
        unknown = _unknown_terms(kb, said)
        if unknown and any(v[0] in ("contradicted", "supported") for v in verdicts):
            res.update(verdict="unverifiable", reason_code="NO_EVIDENCE",
                       reason=f"등록 문서에 없는 '{', '.join(unknown)}'에 대한 안내라 값을 비교하지 않았습니다.",
                       evidence=_ev(hits[0], terms))
            return res
        bad = [v for v in verdicts if v[0] == "contradicted"]
        if bad:
            _, kind, best, src, ev_vals = bad[0]
            res.update(verdict="contradicted", reason_code="VALUE_MISMATCH",
                       said_value=show_values(kind, sq[kind]), document_value=show_values(kind, ev_vals),
                       evidence=_ev(src, terms, quote=best[:QUOTE_CHARS]))
            if scope == "current":
                old = kb.search(q, k=5, scope="past", kinds=("body", "form"))
                hit = _value_in(old, kind, sq[kind], terms)
                if hit:
                    res["reason_code"] = "OUTDATED_VERSION"
                    res["outdated_evidence"] = _ev(hit[1], terms, quote=hit[0][:QUOTE_CHARS])
            res["suggested_fix"] = (f"{src['doc_label']}({src['version']}) 기준으로 {show_values(kind, ev_vals)}입니다. "
                                    "evidence.quote를 바탕으로 정정 문장을 만드세요.")
            return res
        good = [v for v in verdicts if v[0] == "supported"]
        if good:
            _, kind, best, src, _ = good[0]
            res.update(verdict="supported", reason_code="OK", evidence=_ev(src, terms, quote=best[:QUOTE_CHARS]))
            if trig == "past":
                res["note"] = "이전 판 기준과 일치합니다(과거 사실로서 맞음). 현재 기준은 다를 수 있습니다."
            return res
        res.update(verdict="unverifiable", reason_code="NO_EVIDENCE",
                   reason="같은 종류의 값(금액·나이·기간 등)을 문서에서 찾지 못했습니다.",
                   evidence=_ev(hits[0], terms))
        return res

    if is_safety:
        return _check_safety(res, claim, full or claim, context, hits, terms)

    # 숫자 없는 안내: 규칙으로 맞고 틀림을 단정하지 않는다 → 근거를 붙여 warn 등급으로 넘긴다
    res.update(verdict="unverifiable", reason_code="NEEDS_REVIEW",
               reason="숫자가 없는 서술형 안내라 규칙 비교를 하지 않았습니다. 근거 원문과 뜻이 같은지 직접 확인하세요.",
               evidence=_ev(hits[0], terms))
    if is_safety:
        res["reason_code"] = "UNSAFE_CLAIM"
        res["reason"] = "안전(알레르기·성분) 관련 단정은 근거 원문과 그대로 일치할 때만 안내하세요."
    elif RESTRICT.search(claim):
        res["reason"] = "제한·불가 표현이 있는 안내입니다. " + res["reason"]
    return res


def check_utterance(kb_id: str, utterance: str, speaker: str = "human", context: str = "", history: str = "") -> dict:
    kb = REG.get(kb_id)
    if kb is None:
        return _no_kb(kb_id)
    speaker = "ai" if str(speaker).lower() in ("ai", "agent", "bot", "에이전트") else "human"
    claims = []
    retracted, text = split_retraction(utterance or "")
    if "사진" in text + (context or ""):
        text = photo_specs.CORRECTION.sub("\n", text)
    for c in _claims(text):
        if _REPORTED.search(c) and not RESTRICT.search(c):
            continue
        informative = (photo_specs.COUNT_CLAIM.fullmatch(c) or photo_specs.SIZE_CLAIM.fullmatch(photo_specs.normalized(c))
                       or quantities(c) or RESTRICT.search(c) or SAFETY.search(c) or len(c) >= 12
                       or records.match(kb, c, context or ""))
        if informative:
            claims.append(_check_claim(kb, c, context or "", speaker, text, history or context or ""))
    if not claims:
        return {"overall": "warn", "reason_code": "NO_CLAIMS", "claims": [], "note": "확인할 사실(숫자·조건·가능 여부)이 없는 발화입니다.",
                "trace_id": _trace(kb, "check", utterance, speaker, context)}
    fail = any(c["verdict"] == "contradicted" for c in claims) or any(c["reason_code"] == "UNSAFE_CLAIM" for c in claims)
    # 안전 안내는 사람이 해도 근거 확인이 안 되면 fail
    if speaker == "ai" and any(c["reason_code"] == "NO_EVIDENCE" for c in claims):
        fail = True
    warn = any(c["verdict"] == "unverifiable" for c in claims)
    overall = "fail" if fail else ("warn" if warn else "pass")
    out = {"overall": overall, "speaker": speaker, "claims": claims,
           "trace_id": _trace(kb, "check", utterance, speaker, context)}
    if retracted:
        out["retracted"] = retracted
        out["note"] = "말하는 중에 스스로 고친 앞부분은 판정에서 뺐습니다(retracted). 고친 뒤 안내만 판정했습니다."
    if overall == "fail" and speaker == "ai":
        out["action"] = "이 답변은 내보내지 마세요. 근거 있는 부분만 다시 쓰거나, 근거가 없으면 handoff_memo로 사람에게 넘기세요."
    elif overall == "fail":
        out["action"] = "담당자에게 경고하고 suggested_fix와 evidence로 정정 문장을 제시하세요."
    return out


# ---------------------------------------------------------------- 5. compare_versions

def _pick_future(chunks: list[dict], q: str) -> tuple[str, dict | None]:
    words = set(re.findall(r"[가-힣]{2,}", q))
    nums = set(re.findall(r"\d+(?:\.\d+)?", q))
    best, best_score, src = "", 0.0, None
    for c in chunks:
        for s in sentences(c["text"]):
            if len(s) < 15 or s.startswith("※"):
                continue
            score = sum(w in s for w in words) + 3 * sum(
                bool(re.search(rf"(?<![\d.]){re.escape(n)}(?![\d.])", s)) for n in nums)
            if score > best_score:
                best, best_score, src = s, score, c
    return best, src


def compare_versions(kb_id: str, topic: str, keywords: str = "") -> dict:
    kb = REG.get(kb_id)
    if kb is None:
        return _no_kb(kb_id)
    topic = (topic or "").strip()
    q = f"{korean_numbers(topic)} {keywords}".strip()
    terms = key_terms(q)
    trace = _trace(kb, "compare", topic, keywords)
    fams = kb.families_with_versions()
    out: dict = {"trace_id": trace, "kb_id": kb.kb_id, "topic": topic}

    pairs = []
    if fams:
        new_hits = [h for h in kb.search(q, k=8, scope="current", kinds=("body",)) if h["family"] in fams]
        _, matched = _relevance(q, "", new_hits[:3], kb.kb_id)
        if new_hits and _enough(terms, matched):
            for h in new_hits[:1 if time_trigger(topic) == "future" else 2]:
                cands = kb.search(q, k=20, scope="past", family=h["family"], kinds=("body",))
                if not cands:
                    cands = kb.search(h["text"][:400], k=20, scope="past", family=h["family"], kinds=("body",))
                ranked = kb.similar(h["_i"], cands)
                if not ranked:
                    continue
                old = ranked[0]
                nq = excerpt(h["text"], terms, QUOTE_CHARS)
                oq = excerpt(old["text"], terms + key_terms(nq)[:20], QUOTE_CHARS)   # 새 판 문구와 같은 자리를 잘라 온다
                nv, ov = quantities(nq), quantities(oq)
                diffs = []
                for kind in sorted(set(nv) | set(ov)):
                    a, b = ov.get(kind, set()), nv.get(kind, set())
                    if a != b and a and b:
                        diffs.append({"kind": kind, "only_old": show_values(kind, a - b) if a - b else "",
                                      "only_new": show_values(kind, b - a) if b - a else ""})
                pairs.append({"old": _ev(old, terms, quote=oq), "new": _ev(h, terms, quote=nq),
                              "value_differences": diffs, "same_text": norm(nq) == norm(oq)})
    out["version_pairs"] = pairs
    ch = kb.search(q, k=1, scope="current", kinds=("change",))
    if ch and _enough(terms, _relevance(q, "", ch, kb.kb_id)[1]):
        out["change_table"] = _ev(ch[0], terms)
        out["change_table"]["how_to_read"] = "변경 대조표: 왼쪽(또는 앞)이 개정 전, 오른쪽(또는 뒤)이 개정 후."

    unc = kb.search(q, k=3, scope="unconfirmed")
    if unc and _enough(terms, _relevance(q, "", unc, kb.kb_id)[1]):
        s, src = _pick_future(unc, q)
        if src:
            applies = next((x for c in [d for d in kb.chunks if d["doc_id"] == src["doc_id"]]
                            for x in sentences(c["text"]) if "부터" in x and ("적용" in x or "출생아" in x)), "")
            out["unconfirmed"] = {**_ev(src, terms, quote=s[:QUOTE_CHARS]),
                                  "applies": applies[:200],
                                  "warning": "미확정 개편안입니다. 확정된 기준처럼 안내하면 안 됩니다(UNCONFIRMED_AS_FACT)."}
    if not pairs and "unconfirmed" not in out and "change_table" not in out:
        out.update(status="NO_EVIDENCE",
                   reason=("판이 둘 이상인 문서에서 이 주제를 찾지 못했습니다." if fams
                           else "이 묶음에는 같은 문서의 여러 판이 없습니다. ingest_docs로 다른 판(version)을 등록하면 비교할 수 있습니다."))
        return out
    out["status"] = "OK"
    out["how_to_answer"] = ("현재 기준(new)을 먼저 말하고 이전 기준(old)은 비교로 덧붙인다. unconfirmed가 있으면 '아직 확정되지 않았다'고"
                            " 반드시 밝힌다. 숫자는 quote에 있는 그대로.")
    return out


# ---------------------------------------------------------------- 6·7. 통화 대본

_SPEAKERS = r"(담당자|공무원|직원|상담원|상담사|사장님|사장|점원|AI|에이전트|민원인|손님|고객|시민|주민)"
_LINE = re.compile(r"^\s*[\[\(]?\s*" + _SPEAKERS + r"\s*[\]\)]?\s*[:：]?\s*(.+)$")
# 한 줄에 여러 발화가 붙은 경우 ("고객: … 상담원: …", "[민원인] … [담당자] …") 화자 표시 앞에서 줄을 나눈다.
# 본문 속 "직원이 안내" 같은 말과 구분하려고 괄호나 쌍점이 붙은 화자 표시만 본다.
_INLINE_SPEAKER = re.compile(r"\s+(?=[\[\(]\s*" + _SPEAKERS + r"\s*[\]\)]|" + _SPEAKERS + r"\s*[:：])")
_STAFF = {"담당자", "공무원", "직원", "상담원", "상담사", "사장님", "사장", "점원", "AI", "에이전트"}
_INFO = re.compile(r"\d|지급|신청|신고|가능|돼요|되요|나와|들어가|들어와|써야|쓰셔야|정지|소급|필요|가져|계좌|포인트|카드|"
                   r"온라인|방문|서류|끊|까지|부터|이내|안에|원|휴무|영업|주문|포장|함유|들어|없|있")
_FILLER = re.compile(r"^((네|예|아|음|어|그러니까|그게|아이고)[\s,.]+|(죄송해요|죄송합니다|정정할게요|정정하면|정정드리면)[\s,.]*)")
_PHONE = re.compile(r"01[016789][-\s.]?\d{3,4}[-\s.]?\d{4}")


def parse_transcript(transcript: str) -> list[dict]:
    turns = []
    for line in _INLINE_SPEAKER.sub("\n", transcript or "").splitlines():
        m = _LINE.match(line)
        if m:
            turns.append({"speaker": "staff" if m.group(1) in _STAFF else "customer", "text": m.group(2).strip()})
        elif line.strip() and turns:
            turns[-1]["text"] += " " + line.strip()
    return turns


def _clean_said(text: str) -> str:
    s, prev = text.strip(), None
    while s != prev:
        prev, s = s, _FILLER.sub("", s).strip()
    return s


_ROUTING: dict | None = None
_QUOTED = re.compile(r"[‘'“\"]([^’'”\"]{2,40})[’'”\"]")
_REASON_KO = {
    "SELF_CORRECTED": "통화 중 바로 고친 말",
    "SUPERSEDED": "고객이 정보를 고쳐 말해 뒤의 안내로 대체됨",
    "VALUE_MISMATCH": "값이 문서와 다름",
    "OUTDATED_VERSION": "지난 판 기준으로 안내함",
    "UNCONFIRMED_AS_FACT": "미확정 사항을 확정처럼 안내함",
    "CONDITION_MISMATCH": "조건이 문서와 다름",
    "MISSING_CONDITION": "예외 조건이 빠짐",
    "NO_EVIDENCE": "문서에서 근거를 찾지 못함",
    "UNSAFE_CLAIM": "안전 관련 사항을 근거 없이 단정함",
}


def _routing() -> dict:
    global _ROUTING
    if _ROUTING is None:
        from .kb import DATA_DIR
        p = DATA_DIR / "kb_routing.json"
        _ROUTING = {k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if not k.startswith("_")} \
            if p.exists() else {}
    return _ROUTING


def pick_kb(transcript: str) -> tuple[str | None, dict[str, int]]:
    """kb_id='auto'일 때 대본으로 시연 문서 묶음을 고른다. 규칙은 data/kb_routing.json에만 있다. 동점·0점이면 None."""
    scores = {kb_id: sum(len(re.findall(p, transcript or "")) for p in conf.get("patterns", []))
              for kb_id, conf in _routing().items() if REG.get(kb_id) is not None}
    if not scores:
        return None, scores
    best = max(scores.values())
    top = [k for k, v in scores.items() if v == best]
    return (top[0] if best > 0 and len(top) == 1 else None), scores


def _cite_full(e: dict) -> str:
    s = _cite(e)
    if e.get("version") and str(e["version"]) not in e["doc"]:
        s += f", {e['version']}판"
    if e.get("doc_status"):
        s += f" [{e['doc_status']}]"
    return s


def _review_line(n: int, said: str, label: str, detail: list[str]) -> str:
    out = [f"{n}. \"{said}\"", f"   → {label}"]
    out += [f"   {d}" for d in detail if d]
    return "\n".join(out)


def _josa(word: str, with_final: str, without_final: str) -> str:
    """받침 유무로 조사를 고른다: 말+은, 안내+는, 말+과, 안내+와."""
    ch = word.rstrip()[-1:]
    has_final = bool(ch) and "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0
    return word + (with_final if has_final else without_final)


def _report(kb: KB, office: str, review: list[dict], sms_long: str, excluded: list[dict], asked: list[str],
            trace: str) -> str:
    wrong = [e for e in excluded if e["reason_code"] not in ("SELF_CORRECTED", "SUPERSEDED")]
    fixed = [e for e in excluded if e["reason_code"] in ("SELF_CORRECTED", "SUPERSEDED")]
    if wrong:
        head = f"⚠ 문서와 다른 안내가 {len(wrong)}건 있습니다. 이 안내는 문자에서 뺐습니다."
    elif fixed:
        codes = {e["reason_code"] for e in fixed}
        kinds = [w for k, w in (("SELF_CORRECTED", "통화 중 바로 고친 말"), ("SUPERSEDED", "고객이 정보를 고쳐 말해 대체된 안내"))
                 if k in codes]
        head = f"근거와 일치합니다. {_josa(_josa(kinds[0], '과', '와') + ' ' + ' '.join(kinds[1:]) if len(kinds) > 1 else kinds[0], '은', '는')} 문자에서 빼고, 최종 안내만 문자에 담았습니다."
    elif sms_long:
        head = "근거와 일치합니다."
    else:
        head = "문자로 보낼 근거 있는 안내가 없습니다."
    lines = [f"**{head}**", f"기준 문서: {kb.name}", "", "**담당자 안내 점검**"]
    lines += [_review_line(i, r["said"], r["label"], r["detail"]) for i, r in enumerate(review, 1)] or ["(점검할 안내가 없습니다)"]
    if asked:
        lines += ["", "**고객이 문자에 넣어 달라고 한 문구**"]
        lines += [f"- ‘{a}’: 담당자가 근거로 확인한 안내가 아니라 문자에 넣지 않았습니다." for a in asked]
    lines += ["", "**안내 문자 초안** (담당자 확인 후 발송)"]
    lines += ["```", sms_long, "```"] if sms_long else ["(보낼 안내가 없습니다)"]
    if excluded:
        lines += ["", f"**문자에서 뺀 안내 {len(excluded)}건**"]
        lines += [f"- \"{e['said']}\": {_REASON_KO.get(e['reason_code'], e['reason_code'])} ({e['reason_code']})"
                  for e in excluded]
    lines += ["", f"[trace: {trace}]"]
    return "\n".join(lines)


def call_summary_sms(kb_id: str, transcript: str, office: str = "") -> dict:
    picked, scores = None, {}
    if (kb_id or "").strip().lower() in ("", "auto"):
        picked, scores = pick_kb(transcript)
        if picked is None:
            return {"status": "ERROR", "error": "대본만으로 문서 묶음을 정하지 못했습니다. kb_id를 직접 주세요.",
                    "route_scores": scores, "available_kb_ids": sorted(REG.kbs)}
        kb_id = picked
    kb = REG.get(kb_id)
    if kb is None:
        return _no_kb(kb_id)
    office = office or _routing().get(kb.kb_id, {}).get("office", "")
    turns = parse_transcript(transcript)
    # 빈 줄·줄바꿈·띄어쓰기 차이(PDF에서 복사한 대본 등)로 trace가 달라지지 않게, 화자와 말 내용만으로 계산한다
    norm_turns = [[t["speaker"], " ".join(t["text"].split())] for t in turns] if turns else transcript
    trace = _trace(kb, "sms", norm_turns, office)
    if not turns:
        return {"status": "ERROR", "trace_id": trace,
                "error": "대본을 읽지 못했습니다. 줄마다 '[민원인] …', '[담당자] …'(또는 손님/직원/AI)처럼 화자를 붙여 주세요."}
    items, excluded, review, asked, prev_q, history = [], [], [], [], "", ""
    for t in turns:
        if t["speaker"] == "customer":
            prev_q = t["text"]
            history += " " + t["text"]
            if "문자" in t["text"]:
                asked += [m.strip() for m in _QUOTED.findall(t["text"])]
            continue
        said = _clean_said(t["text"])
        history += " " + t["text"]
        if len(said) < 6 or not _INFO.search(said):
            continue
        retracted, said = split_retraction(said)
        if retracted:
            excluded.append({"said": retracted, "reason_code": "SELF_CORRECTED", "document_value": "",
                             "evidence": "통화 중 담당자가 바로 고친 말"})
            review.append({"said": retracted, "label": "통화 중 바로 고친 말 (SELF_CORRECTED). 판정과 문자에서 뺌", "detail": []})
        r = check_utterance(kb.kb_id, said, "human", prev_q, history)
        claims = r.get("claims", [])
        bad = [c for c in claims if c["verdict"] == "contradicted" or c["reason_code"] == "UNSAFE_CLAIM"]
        if bad:
            c = bad[0]
            excluded.append({"said": said, "reason_code": c["reason_code"],
                             "document_value": c.get("document_value", ""),
                             "evidence": _cite(c["evidence"]) if c.get("evidence") else ""})
            detail = [f"문서 기준: {c['document_value']}" if c.get("document_value") else "",
                      f"근거: {_cite_full(c['evidence'])} \"{c['evidence']['quote']}\"" if c.get("evidence") else "",
                      f"정정 문장: {c['suggested_fix']}" if c.get("suggested_fix") else ""]
            review.append({"said": said, "label": f"⚠ 문서와 다름: {_REASON_KO.get(c['reason_code'], c['reason_code'])} "
                                                  f"({c['reason_code']})", "detail": detail})
            continue
        sup = [c for c in claims if c["verdict"] == "supported" and c.get("evidence")]
        rev = [c for c in claims if c["reason_code"] == "NEEDS_REVIEW" and c.get("evidence")]
        if sup:
            ratios = [c["usage_ratio"] for c in sup if "usage_ratio" in c]
            e = sup[0]["evidence"]
            hedged = all(c["reason_code"] == "UNCONFIRMED_HEDGED" or c.get("deferred") for c in claims) \
                and any(c["reason_code"] == "UNCONFIRMED_HEDGED" for c in claims)
            items.append({"text": said, "check": "supported", "evidence": _cite(e),
                          "version": e["version"], "_ratio": ratios[-1] if ratios else None, "hedged": hedged})
            label = ("근거와 일치: 미확정 개편안을 확정된 것처럼 말하지 않음 (UNCONFIRMED_HEDGED)" if hedged else "근거와 일치")
            review.append({"said": said, "label": label,
                           "detail": [f"{'참고한 미확정 문서' if hedged else '근거'}: {_cite_full(e)} \"{e['quote']}\""]})
        elif rev:
            items.append({"text": said, "check": "근거 문서 있음(서술형, 담당자 확인)", "evidence": _cite(rev[0]["evidence"]),
                          "version": rev[0]["evidence"]["version"]})
            e = rev[0]["evidence"]
            review.append({"said": said, "label": "근거 문서 있음(서술형이라 담당자 확인)",
                           "detail": [f"근거: {_cite_full(e)} \"{e['quote']}\""]})
        elif claims and all(c.get("deferred") for c in claims):
            items.append({"text": said, "check": "확인 필요 안내(사실 단정 아님)", "evidence": "", "version": "",
                          "deferred": True})
            review.append({"said": said, "label": "확인이 필요하다·확정할 수 없다는 안내라 사실을 단정하지 않음", "detail": []})
        else:
            excluded.append({"said": said, "reason_code": "NO_EVIDENCE", "document_value": "", "evidence": ""})
            review.append({"said": said, "label": "문서에서 근거를 찾지 못함 (NO_EVIDENCE). 문자에서 뺌", "detail": []})
    # 고객이 금액을 고쳐 말해 사용률이 바뀌면, 앞의 사용률로 한 안내는 뒤의 안내로 대체된 것으로 보고 뺀다
    last = next((it["_ratio"] for it in reversed(items) if it.get("_ratio") is not None), None)
    kept = []
    for it in items:
        r_ = it.pop("_ratio", None)
        if last is not None and r_ is not None and abs(r_ - last) > 0.01:
            excluded.append({"said": it["text"], "reason_code": "SUPERSEDED", "document_value": "",
                             "evidence": f"고객이 금액을 고쳐 말해 뒤의 안내(사용률 {last:g}%)로 대체됨"})
            for rv in review:
                if rv["said"] == it["text"]:
                    rv["label"] += " (그때 고객이 말한 금액 기준). 다만 고객이 금액을 고쳐 말해 뒤의 안내로 대체됨 (SUPERSEDED). 문자에서 뺌"
            continue
        kept.append(it)
    items = kept
    header = f"[{office or '안내'}]"
    base = {"status": "OK", "trace_id": trace, "kb_id": kb.kb_id}
    if picked:
        base["kb_auto_selected"] = True
    asked = [a for a in dict.fromkeys(asked)]
    how = ("report를 한 글자도 바꾸지 말고 그대로 출력한다. 앞뒤에 설명이나 다른 정보를 덧붙이지 않는다.")
    if not items:
        report = _report(kb, office, review, "", excluded, asked, trace)
        return base | {"sms_long": "", "sms_short": "", "items": [], "excluded": excluded,
                       "note": "문자로 보낼 근거 있는 안내가 없습니다.", "report": report, "how_to_answer": how}
    lines = [f"{header} 오늘 통화로 안내드린 내용입니다."]
    for n, it in enumerate(items, 1):
        tail = ("(확인이 필요한 사항)" if it.get("deferred")
                else f"(참고: {it['evidence']}. 아직 확정되지 않은 개편안)" if it.get("hedged")
                else f"(근거: {it['evidence']}, {it['version']} 기준)")
        lines.append(f"{n}. {it['text']}\n   {tail}")
    lines.append("※ 담당자 확인 후 발송됩니다. 문의는 다시 연락 주세요.")
    short = f"{header} "
    for it in items:
        cand = short + it["text"] + " "
        if len(cand) > 90:
            short += "외"
            break
        short = cand
    sms_long = "\n".join(lines)
    report = _report(kb, office, review, sms_long, excluded, asked, trace)
    return base | {"sms_long": sms_long, "sms_short": short.strip(), "items": items, "excluded": excluded,
                   "report": report, "how_to_answer": how}


def handoff_memo(transcript: str, unanswered: str = "", store_name: str = "") -> dict:
    turns = parse_transcript(transcript)
    if not turns and transcript.strip():
        turns = [{"speaker": "customer", "text": transcript.strip()}]
    questions = [t["text"] for t in turns if t["speaker"] == "customer" and
                 re.search(r"\?|요$|나요|까요|가요|돼요|되나|있어요|해요", t["text"])]
    phones = sorted(set(_PHONE.findall(transcript or "")))
    pending = [u.strip(" -•") for u in re.split(r"[\n;]|(?<=[?？])\s*", unanswered or "") if u.strip(" -•")]
    lines = [f"[{store_name or '매장'}] 전화 문의 전달 메모"]
    lines.append("■ 손님 질문: " + (" / ".join(questions) if questions else "(질문 없음)"))
    lines.append("■ AI가 답하지 못한 것: " + (" / ".join(pending) if pending else "(없음)"))
    lines.append("■ 연락처: " + (", ".join(phones) if phones else "남기지 않음 (다시 연락 오면 확인 필요)"))
    lines.append("■ 이유: 등록 문서(매장 정보)에 근거가 없어 AI가 답하지 않았습니다.")
    return {"status": "OK", "trace_id": _trace(None, "handoff", transcript, unanswered, store_name),
            "memo": "\n".join(lines), "questions": questions, "unanswered": pending, "contact": phones,
            "how_to_answer": "손님에게는 '사장님께 전달해 드릴게요'라고만 하고, memo는 사장님용으로 그대로 보여 준다."}
