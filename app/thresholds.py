"""사용 비율 기준 규칙 검증 (상품권 잔액 반환처럼 "권면금액의 N% 이상 사용하면 잔액 반환").

문서 문장에서 권종 구간(1만 원권 이하·초과)마다 요구 비율을 읽고, 안내 문장이
1) 말한 기준 비율이 그 권종의 비율과 같은지,
2) 사용 금액 ÷ 권면금액 계산과 말한 사용률·잔액이 맞는지,
3) "받을 수 있다 / 못 미친다" 판단이 계산 결과와 맞는지 (경계값 포함: '이상'은 같아도 해당)
를 본다. 판단할 거리가 없으면 None을 돌려 다른 검사로 넘긴다.
"""
from __future__ import annotations

import re

from .textutil import korean_numbers, sentences

# 규칙 문장인지: 사용 비율과 잔액·반환 이야기가 함께 있어야 한다
_RULE_TOPIC = re.compile(r"사용|잔액|반환|환급|환불|거스름")
_TIER = re.compile(r"(\d+)\s*원\s*권?\s*(이하|미만|초과|이상)")
_PCT_RULE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(이상|초과)")
# 권면금액(권종): "10000원짜리", "10000원권", "10000원 중에", "10000원 상품권"
_DENOM = re.compile(r"(\d+)\s*원\s*(?:짜리|권|\s*중에|\s*상품권)")
_AMOUNT = re.compile(r"(\d+)\s*원(?!\s*(?:짜리|권|중에|상품권))")
_REMAIN_BEFORE = re.compile(r"(남은|남는|잔액|나머지|거스름돈?)\s*$")
_REMAIN_AFTER = re.compile(r"^\s*(?:이|은|을|가)?\s*(?:남|돌려|반환|환불|거슬러)")
_SAID_RULE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(이상|넘|초과)")
# 금액으로 말한 기준: "10000원 중에 8000원 이상을 쓰셨는지를 보는 거예요"
_SAID_RULE_AMT = re.compile(r"(\d+)\s*원\s*중에?\s*(\d+)\s*원\s*(이상|넘)")
_SAID_USED = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:를|을)?\s*(?:쓰|사용|라서|이라서|예요|이에요|입니다|니까|면)")
_NEG = re.compile(r"못\s*미|안\s*(돼|되|됩)|어려|불가|못\s*(받|돌려)|해당\s*(안|하지\s*않)|기준에\s*(안|못)")
_POS = re.compile(r"(받으실|받을|돌려\s*(받|달라|드릴)\S*|반환\S*\s*(요청|받)\S*|요청하실)\s*(하실\s*)?수\s*있|기준에\s*들어|해당(돼|됩|되)|가능(해|합)")
# 약관식 예외 구간: "60%(10000원 권 이하 상품권은 80%) 이상" → 1만 원권 이하 80%, 그 밖 60%
_PAREN = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*\(\s*(\d+)\s*원\s*권?\s*(이하|미만|초과|이상)[^()]*?(\d+(?:\.\d+)?)\s*%\s*\)\s*(이상|초과)")
_OPPOSITE = {"이하": "초과", "미만": "이상", "초과": "이하", "이상": "미만"}
_EPS = 1e-6


def _norm(text: str) -> str:
    """구어·약관 금액을 원 단위 숫자로: "칠천 원" → "7000원", "1만원권" → "10000원권", "4,500원" → "4500원",
    약관식 비율도 %로: "100분의 80" → "80%"."""
    t = korean_numbers(text).replace(",", "")
    t = re.sub(r"(\d+)\s*분의\s*(\d+(?:\.\d+)?)",
               lambda m: f"{float(m.group(2)) / float(m.group(1)) * 100:g}%" if float(m.group(1)) else m.group(0), t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*만\s*원", lambda m: f"{float(m.group(1)) * 10000:.0f}원", t)
    return re.sub(r"(\d+(?:\.\d+)?)\s*천\s*원", lambda m: f"{float(m.group(1)) * 1000:.0f}원", t)


def _rules(hits: list[dict]) -> list[dict]:
    out = []
    for h in hits:
        for s in sentences(h["text"]):
            t = _norm(s)
            if not _RULE_TOPIC.search(t):
                continue
            if m := _PAREN.search(t):
                base_pct, lim, op, pct, pct_op = m.groups()
                out.append(dict(limit=float(lim), op=op, pct=float(pct), pct_op=pct_op, sentence=s, src=h))
                out.append(dict(limit=float(lim), op=_OPPOSITE[op], pct=float(base_pct), pct_op=pct_op, sentence=s, src=h))
                continue
            if not _PCT_RULE.search(t):
                continue
            tiers = list(_TIER.finditer(t))
            pcts = list(_PCT_RULE.finditer(t))
            if not tiers:
                p = pcts[0]
                out.append(dict(limit=None, op=None, pct=float(p.group(1)), pct_op=p.group(2), sentence=s, src=h))
                continue
            for i, tm in enumerate(tiers):
                end = tiers[i + 1].start() if i + 1 < len(tiers) else len(t)
                p = next((p for p in pcts if tm.end() <= p.start() < end), None)
                if p:
                    out.append(dict(limit=float(tm.group(1)), op=tm.group(2), pct=float(p.group(1)),
                                    pct_op=p.group(2), sentence=s, src=h))
    return out


def _in_tier(denom: float, r: dict) -> bool:
    lim, op = r["limit"], r["op"]
    if lim is None:
        return True
    return {"이하": denom <= lim, "미만": denom < lim, "초과": denom > lim, "이상": denom >= lim}.get(op, True)


def _denom(*texts: str) -> float | None:
    for t in texts:
        found = [float(m.group(1)) for m in _DENOM.finditer(t)]
        if found:
            return found[-1]
    return None


def _amounts(t: str, denom: float | None) -> tuple[list[float], list[float]]:
    """(사용 금액, 잔액) 후보. 권면금액 표시는 뺀다."""
    used, remain = [], []
    for m in _AMOUNT.finditer(t):
        v = float(m.group(1))
        if denom is not None and abs(v - denom) < _EPS:
            continue
        before, after = t[max(0, m.start() - 8):m.start()], t[m.end():m.end() + 6]
        (remain if _REMAIN_BEFORE.search(before) or _REMAIN_AFTER.search(after) else used).append(v)
    return used, remain


def verify(said: str, context: str, history: str, hits: list[dict]) -> dict | None:
    rules = _rules(hits)
    if not rules:
        return None
    t, ctx, hist = _norm(said), _norm(context or ""), _norm(history or "")
    said_rule = _SAID_RULE.search(t)
    rule_pct = float(said_rule.group(1)) if said_rule else None
    if rule_pct is None and (m := _SAID_RULE_AMT.search(t)) and float(m.group(1)) > 0:
        rule_pct = float(m.group(2)) / float(m.group(1)) * 100
    said_used = _SAID_USED.search(t) if rule_pct is None else None
    neg, pos = bool(_NEG.search(t)), bool(_POS.search(t))
    if not (rule_pct is not None or said_used or neg or pos):
        return None

    denom = _denom(t, ctx, hist)
    tiered = [r for r in rules if r["limit"] is not None]
    if denom is not None:
        applicable = [r for r in rules if _in_tier(denom, r)]
    else:
        applicable = rules if not tiered else []
    if not applicable:
        return None
    rule = applicable[0]

    used, remain = _amounts(t, denom)
    if not used and not remain and not said_used and (neg or pos) and rule_pct is None:
        used, remain = _amounts(ctx, denom)
    u = used[-1] if used else (denom - remain[-1] if remain and denom else None)
    ratio = u / denom * 100 if (u is not None and denom) else (float(said_used.group(1)) if said_used else None)

    doc_rule = f"{rule['pct']:g}% {rule['pct_op']}"
    base = dict(source=rule["src"], quote=rule["sentence"])
    if ratio is not None:
        base["usage_ratio"] = round(ratio, 4)
    checked = False

    if rule_pct is not None:
        checked = True
        if abs(rule_pct - rule["pct"]) > 0.01:
            return dict(base, verdict="contradicted", reason_code="VALUE_MISMATCH",
                        said_value=f"{rule_pct:g}% 이상", document_value=doc_rule,
                        reason=f"이 권종({denom:,.0f}원)은 권면금액의 {doc_rule} 사용이 기준입니다." if denom
                        else f"근거의 기준은 권면금액의 {doc_rule} 사용입니다.",
                        suggested_fix=f"권면금액의 {doc_rule}을 사용해야 잔액 반환을 요청할 수 있다고 안내하세요.")
    if said_used and u is not None and denom:
        checked = True
        if abs(float(said_used.group(1)) - ratio) > 0.01:
            return dict(base, verdict="contradicted", reason_code="VALUE_MISMATCH",
                        said_value=f"{float(said_used.group(1)):g}%", document_value=f"{ratio:g}%",
                        reason=f"{u:,.0f}원 ÷ {denom:,.0f}원 = {ratio:g}%입니다.")
    if u is not None and denom and remain:
        checked = True
        if abs(remain[-1] - (denom - u)) > _EPS and used:
            return dict(base, verdict="contradicted", reason_code="VALUE_MISMATCH",
                        said_value=f"잔액 {remain[-1]:,.0f}원", document_value=f"잔액 {denom - u:,.0f}원",
                        reason=f"{denom:,.0f}원 중 {u:,.0f}원을 쓰면 잔액은 {denom - u:,.0f}원입니다.")
    if (neg or pos) and ratio is not None:
        checked = True
        eligible = ratio >= rule["pct"] - _EPS if rule["pct_op"] == "이상" else ratio > rule["pct"] + _EPS
        claimed = pos and not neg
        how = f"사용률 {ratio:g}% (기준 {doc_rule}"
        how += ", 경계값 포함)" if rule["pct_op"] == "이상" and abs(ratio - rule["pct"]) < _EPS else ")"
        if eligible != claimed:
            return dict(base, verdict="contradicted", reason_code="CONDITION_MISMATCH",
                        reason=f"{how}이라 잔액 반환 {'대상입니다' if eligible else '대상이 아닙니다'}.",
                        suggested_fix=("남은 잔액의 현금 반환을 요청할 수 있다고 안내하세요." if eligible
                                       else f"권면금액의 {doc_rule}을 쓰지 않아 잔액 반환 기준에 못 미친다고 안내하세요."))
        return dict(base, verdict="supported", reason_code="OK", reason=f"{how} 판단이 근거와 맞습니다.")
    if checked:
        return dict(base, verdict="supported", reason_code="OK", reason=f"근거의 기준 {doc_rule}과 맞습니다.")
    return None
