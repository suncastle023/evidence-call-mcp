"""표(레코드)의 속성값을 규칙 문장과 잇는다.

예) 상품 목록의 "맞춤 각인 머그컵 | 구분 주문 제작"과 정책의 "3. 주문 제작 상품"(교환·반품할 수 없다)을 이어,
"맞춤 각인 머그컵 반품 가능해요"를 틀린 안내로 잡는다. 규칙 항목에 "다만 …" 예외가 있으면
그 조건을 함께 안내했는지 본다 (빠지면 MISSING_CONDITION).
도메인 단어를 코드에 넣지 않고, 문서에 적힌 값과 규칙 문장만 쓴다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textutil import SAFETY, sentences

# 규칙 문장이 '제한'을 말하는가
RESTRICTIVE = re.compile(r"할\s*수\s*없|수\s*없다|불가|제한|금지|안\s*된다|않는다|제외|어렵")
# 안내가 '된다/안 된다' 중 무엇을 말하는가
POS = re.compile(r"가능|돼요|됩니다|되세요|할\s*수\s*있|해\s*드릴|해드릴|받아\s*드|괜찮")
NEG = re.compile(r"불가|안\s*돼|안\s*됩|못\s*(해|하|합|받)|제한|어렵|할\s*수\s*없|수\s*없어|수\s*없습")
EXCEPTION = re.compile(r"(?:다만|단,)\s*(.+)$")
ITEM = re.compile(r"\s(?=\d{1,2}\.\s)|\s(?=[①-⑩])")
ARTICLE = re.compile(r"제\d+조")
_RECORD_HEAD = re.compile(r"([가-힣A-Za-z ]{1,10}):\s*(\S.{1,29})")
UNKNOWN_VALUE = re.compile(r"확인\s*필요|해당\s*없음|^없음$|미정|문의")
# 규칙 주제를 고를 때·예외를 덮었는지 볼 때 뺄 흔한 말
GENERIC = {"상품", "경우", "해당", "다음", "각호", "확인", "확인되면", "예외", "예외로", "한다", "이상", "있는", "하는", "고객"}


@dataclass
class Record:
    name: str
    fields: dict   # CSV: {열: 값}, 목록 줄: {칸 원문: [(속성, 값) 후보]}
    chunk: dict
    line: str


@dataclass
class Rule:
    text: str            # 항목 문장 (예외 부분 제외)
    lead: str            # 항목을 거느리는 문장 ("다음 각 호에 해당하면 교환·반품할 수 없다")
    exception: str       # "다만 …" 뒤
    quote: str           # 근거로 보여 줄 원문 (chunk 본문의 부분 문자열)
    chunk: dict
    words: set = field(default_factory=set)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[가-힣]{2,}", text) if w not in GENERIC}


def _has(word: str, text: str) -> bool:
    """단어(앞 2글자 이상)가 text에 들어 있는가. '개봉한' ↔ '미개봉이면' 같은 활용형도 잡는다."""
    return len(word) >= 2 and word[:2] in text


# ---------------------------------------------------------------- 레코드 읽기

def _segment_values(seg: str) -> list[tuple[str, str]]:
    """'구분 주문 제작' → [('구분', '주문 제작'), ('구분 주문', '제작')]. '키: 값'이면 그대로."""
    if ":" in seg:
        k, v = seg.split(":", 1)
        return [(k.strip(), v.strip())]
    ws = seg.split()
    return [(" ".join(ws[:i]), " ".join(ws[i:])) for i in range(1, len(ws))]


def records(kb) -> list[Record]:
    out = []
    for c in kb.chunks:
        if c.get("status") != "current":
            continue
        if " / " in c["text"] and c["text"].count(": ") >= 2 and "\n" not in c["text"]:
            # CSV 한 행: "열: 값 / 열: 값"
            pairs = [p.split(": ", 1) for p in c["text"].split(" / ") if ": " in p]
            fields = {k.strip(): v.strip() for k, v in pairs}
            name = (c.get("heading") or "").split(" > ")[-1].strip()
            if name:
                out.append(Record(name, fields, c, c["text"]))
            continue
        for line in c["text"].splitlines():
            segs = [s.strip() for s in line.split("|") if s.strip()]
            if len(segs) < 2 or len(line) > 240 or any(len(x) > 40 for x in segs):
                continue
            # "상품: 에코 텀블러 | 가격 19,800원 | …" 형태만. 서식·표 조각(빈 칸이 많은 줄)은 건너뛴다
            m = _RECORD_HEAD.fullmatch(segs[0])
            if not m or line.count("|") > 2 * len(segs) or line.count(":") > 1:
                continue
            name = m[2].strip()
            # 칸마다 (속성, 값) 후보: "구분 주문 제작"은 어디까지가 속성 이름인지 몰라 여러 갈래로 둔다
            fields = {seg: _segment_values(seg) for seg in segs[1:]}
            out.append(Record(name, fields, c, line))
    return out


def _values(rec: Record):
    """레코드의 (속성 이름, 값 후보들). 숫자·알 수 없음·안전(성분) 칸은 규칙 연결에 쓰지 않는다."""
    for key, val in rec.fields.items():
        cands = val if isinstance(val, list) else [(key, val)]
        label = cands[0][0]
        if SAFETY.search(label):
            continue
        vs = [v for _, v in cands if v and len(v) >= 2 and not re.search(r"\d", v)
              and not UNKNOWN_VALUE.search(v) and v != rec.name]
        if vs:
            yield label, vs


# ---------------------------------------------------------------- 규칙 읽기

def _items(line: str) -> list[tuple[str, str]]:
    """(거느리는 문장, 항목) 목록. 번호 항목이 없으면 문장 하나가 항목 하나."""
    parts = ITEM.split(line)
    if len(parts) > 1:
        return [(parts[0], p) for p in parts[1:]]
    sents = sentences(line)
    out = []
    for i, s in enumerate(sents):
        if EXCEPTION.match(s) and out:          # "다만 …"으로 시작하는 문장은 앞 항목의 예외
            lead, prev = out[-1]
            out[-1] = (lead, prev + " " + s)
        else:
            out.append(("", s))
    return out


def rules(kb, rec_lines: set[str]) -> list[Rule]:
    out = []
    for c in kb.chunks:
        if c.get("status") != "current":
            continue
        for line in c["text"].splitlines():
            if line in rec_lines:
                continue
            for lead, item in _items(line):
                m = EXCEPTION.search(item)
                body = item[:m.start()].strip() if m else item
                if not RESTRICTIVE.search(lead + " " + body):
                    continue
                quote = (lead + " " + item).strip() if lead and (lead + " " + item).strip() in c["text"] else item
                out.append(Rule(body, lead, m[1].strip() if m else "", quote, c, _words(lead + " " + body)))
    return out


_CACHE: dict[str, tuple[int, list[Record], list[Rule]]] = {}


def _index(kb):
    key = kb.kb_id
    n = len(kb.chunks)
    if key not in _CACHE or _CACHE[key][0] != n:
        recs = records(kb)
        _CACHE[key] = (n, recs, rules(kb, {r.line for r in recs}))
    return _CACHE[key][1], _CACHE[key][2]


# ---------------------------------------------------------------- 판정

def _mentioned(rec: Record, text: str) -> int:
    """레코드 이름이 text에 나오면 맞은 길이 (긴 이름을 우선). 끝 단어(머그컵)만 나와도 인정."""
    t = text.replace(" ", "")
    name = rec.name.replace(" ", "")
    if name and name in t:
        return len(name)
    last = rec.name.split()[-1] if rec.name.split() else ""
    return len(last) if len(last) >= 2 and last in t else 0


def _entity(recs: list[Record], said: str, context: str) -> Record | None:
    for text in (said, context):
        scored = [(m, r) for r in recs if (m := _mentioned(r, text))]
        if scored:
            return max(scored, key=lambda x: x[0])[1]
    return None


def _topic(rule: Rule, text: str) -> bool:
    """안내가 그 규칙의 주제(교환·반품 등)를 말하는가. 규칙의 주제어가 안내(또는 고객 질문)에 나와야 한다."""
    topic = [w for w in (_words(rule.lead) or rule.words)
             if not RESTRICTIVE.search(w) and not NEG.search(w) and not w.startswith(("해당", "없", "따라"))]
    return any(_has(w, text) for w in topic)


def match(kb, said: str, context: str = ""):
    """(레코드, 속성, 값, 규칙) 또는 None."""
    recs, rls = _index(kb)
    if not recs or not rls or not (POS.search(said) or NEG.search(said)):
        return None
    rec = _entity(recs, said, context)
    if rec is None:
        return None
    topic_text = f"{said} {context}"
    cands = []
    for label, vals in _values(rec):
        for rule in rls:
            hit = max((v for v in vals if v in rule.text), key=len, default="")
            if hit and _topic(rule, topic_text):
                # 다른 문서의 조문을 먼저 (같은 표의 안내 문구보다 규정 본문이 기준)
                order = (rule.chunk["doc_id"] == rec.chunk["doc_id"], not ARTICLE.search(rule.chunk["text"]))
                cands.append((order, label, hit, rule))
    if not cands:
        return None
    _, label, value, rule = min(cands, key=lambda x: x[0])
    return rec, label, value, rule


def verify(kb, said: str, context: str, full: str = "") -> dict | None:
    """레코드 규칙이 걸리는 안내면 판정 dict, 아니면 None."""
    m = match(kb, said, context)
    if m is None:
        return None
    rec, label, value, rule = m
    pos, neg = bool(POS.search(said)), bool(NEG.search(said))
    base = dict(source=rule.chunk, quote=rule.quote)
    rule_text = f"{rule.lead.strip()} → {rule.quote}" if rule.lead and rule.lead not in rule.quote else rule.quote
    why = f"{rec.name}은(는) {label} '{value}'에 해당합니다. 규칙: {rule_text}"
    if neg and not pos:
        return dict(base, verdict="supported", reason_code="OK", reason=why)
    if not rule.exception:
        if neg:   # "가능하고 … 어렵습니다"처럼 둘 다 말했는데 예외가 없는 규칙이면 사람 확인
            return dict(base, verdict="unverifiable", reason_code="NEEDS_REVIEW", reason=why)
        return dict(base, verdict="contradicted", reason_code="VALUE_MISMATCH", reason=why,
                    suggested_fix=f"{rec.name}은(는) 제한 대상이라고 안내해야 합니다: {rule_text}")
    said_all = full or said
    cond = (_words(rule.text) | _words(rule.exception)) - _words(value) - _words(rule.lead)
    if any(_has(w, said_all) for w in cond):
        return dict(base, verdict="supported", reason_code="OK", reason=f"{why} (조건을 함께 안내함)")
    return dict(base, verdict="unverifiable", reason_code="MISSING_CONDITION",
                reason=f"{why} 원칙적으로 제한되고 예외 조건이 있습니다: {rule.exception}",
                suggested_fix=f"조건을 함께 안내해야 합니다: {rule_text}")
