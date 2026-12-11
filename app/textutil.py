"""토큰화, 숫자 정규화, 근거 검사 도우미 (규칙만, 모델 호출 없음).

연습 구현(practice/step2-search/common.py, step3-ask/card.py, warn.py)에서 옮겨 와 일반 문서용으로 넓혔다.
"""

from __future__ import annotations

import html
import re

_TAG = re.compile(r"<[^>]+>")
_WORD = re.compile(r"[가-힣]+|[a-zA-Z]+|\d+")


def clean(text: str) -> str:
    """표 HTML·파서 잔여물을 읽을 수 있는 텍스트로."""
    text = text.replace("<br>", " ").replace("</td>", " | ").replace("</tr>", "\n")
    text = _TAG.sub(" ", text)
    text = html.unescape(text).replace("\\", "")
    return re.sub(r"[ \t]+", " ", text).strip()


def tokenize(text: str) -> list[str]:
    """한국어 BM25용 토큰: 단어 + 한글 2글자 조각(조사·어미가 붙어도 걸리도록)."""
    tokens = []
    for w in _WORD.findall(text.lower()):
        tokens.append(w)
        if len(w) >= 3 and "가" <= w[0] <= "힣":
            tokens.extend(w[i:i + 2] for i in range(len(w) - 1))
    return tokens


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s).replace("∼", "~").replace(",", "")


# ---------------------------------------------------------------- 숫자

# 음성 인식·구어체는 "한 달", "여덟 살"처럼 한글 숫자를 쓴다 → 비교 전에 바꾼다.
_KNUM = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_KUNIT = {"달": "개월", "살": "세", "해": "년"}
_KPAT = re.compile(r"(?<![가-힣])(열|한|두|세|네|다섯|여섯|일곱|여덟|아홉)\s*(달|살|해)")
_HOUR_WORD = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10,
              "열한": 11, "열두": 12}
_KHOUR = re.compile(r"(?<![가-힣])(열한|열두|열|한|두|세|네|다섯|여섯|일곱|여덟|아홉)\s*시(?!간)")
_PM = re.compile(r"(오후|저녁|밤)\s*(\d{1,2})\s*시")
_AM = re.compile(r"(오전|아침|새벽)\s*(\d{1,2})\s*시")
_COLON_TIME = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")


_SINO = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
_SINO_UNIT = {"십": 10, "백": 100, "천": 1000}
# 구어 금액·비율 ("칠천 원", "만 원짜리", "팔천백 원", "팔십 프로"). 뒤가 '원래·원칙'처럼 다른 낱말이면 금액이 아니다.
_KMONEY = re.compile(r"(?<![가-힣\d.,])([일이삼사오육칠팔구십백천만]+)\s*(원|프로|퍼센트)(?!래|인|칙|하|장|본|리|활|만|하)")


def _sino(word: str) -> int | None:
    total, part, digit = 0, 0, None
    for ch in word:
        if ch in _SINO:
            if digit is not None:
                return None
            digit = _SINO[ch]
        elif ch in _SINO_UNIT:
            part += (digit or 1) * _SINO_UNIT[ch]
            digit = None
        elif ch == "만":
            total += (part + (digit or 0) or 1) * 10000
            part, digit = 0, None
    return total + part + (digit or 0)


def _money_word(m: re.Match) -> str:
    word, unit = m.group(1), m.group(2)
    # "이 원", "오 프로"처럼 한 글자 숫자는 조사·감탄사와 헷갈려 바꾸지 않는다 (만·천·백·십은 바꿈)
    if len(word) == 1 and word not in "만천백십":
        return m.group(0)
    v = _sino(word)
    if v is None:
        return m.group(0)
    return f"{v}원" if unit == "원" else f"{v}%"


def korean_numbers(text: str) -> str:
    """한글 숫자·시각 표현을 아라비아 숫자로 ("여덟 살" → "8세", "오후 9시" → "21시", "21:00" → "21시",
    "칠천 원" → "7000원", "팔십 프로" → "80%")."""
    text = _KMONEY.sub(_money_word, text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*(프로|퍼센트)", r"\1%", text)
    text = _KPAT.sub(lambda m: f"{_KNUM[m.group(1)]}{_KUNIT[m.group(2)]}", text)
    text = _KHOUR.sub(lambda m: f"{_HOUR_WORD[m.group(1)]}시", text)
    text = re.sub(r"(\d+)\s*살", r"\1세", text)
    text = _PM.sub(lambda m: f"{int(m.group(2)) + 12 if int(m.group(2)) < 12 else int(m.group(2))}시", text)
    text = _AM.sub(lambda m: f"{int(m.group(2))}시", text)
    text = _COLON_TIME.sub(lambda m: f"{int(m.group(1))}시" + (f" {int(m.group(2))}분" if m.group(2) != "00" else ""),
                           text)
    return text


# 숫자 + 단위. "시간"이 "시"보다 먼저, "만 원"이 "원"보다 먼저 와야 한다.
NUM = re.compile(r"(\d+(?:\.\d+)?)\s*(만\s*원|만원|천\s*원|원|날짜|세|개월|시간|시|분|일|주|년|%|회|차|명|잔|개)")

_DAYS = {"일": 1, "주": 7, "개월": 30, "년": 365}
_WON = {"원": 1, "천원": 1000, "만원": 10000}
UNIT_KIND = {"기간": "기간", "금액": "금액", "세": "나이", "시": "시각", "시간": "시간", "분": "분",
             "%": "비율", "날짜": "날짜", "회": "횟수", "차": "차수", "명": "인원", "잔": "수량", "개": "수량"}


def _numbers(text: str):
    t = korean_numbers(text)
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)   # 4,500원 → 4500원
    t = re.sub(r"(?<!\d)(19|20)\d\d\s*년", " ", t)   # "2026년"은 연도이지 기간이 아니다
    t = re.sub(r"(\d+)\s*영업일", r"영업일 \1일", t)   # "2영업일" → "영업일 2일"
    # "12월 25일"은 날짜 → 기간이 아니라 날짜 종류로 (1225날짜)
    t = re.sub(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", lambda m: f"{int(m.group(1)) * 100 + int(m.group(2))}날짜", t)
    return [(n, u) for n, u in NUM.findall(t)]


# "10∼13만원", "1~2일"처럼 앞 숫자에 단위가 없는 범위: 앞 숫자에도 뒤의 단위를 붙인다
_RANGE = re.compile(r"(?<![\d:])(\d[\d,]*(?:\.\d+)?)(\s*만)?\s*([~∼～])\s*(\d[\d,]*(?:\.\d+)?)(\s*만)?\s*"
                    r"(원|일|개월|년|주|세|살|시간|분|%)")


def _spell_ranges(text: str) -> str:
    def rep(m):
        a, am, sep, b, bm, unit = m.groups()
        man = (am or bm or "").strip()
        return f"{a}{man}{unit} {sep} {b}{(bm or '').strip()}{unit}"
    return _RANGE.sub(rep, text)


def quantities(text: str) -> dict[str, set[float]]:
    """숫자를 종류별로 같은 단위로 맞춘다: 기간은 일, 금액은 원, 나이는 세, 시각은 시.
    "한 달"과 "30일", "3개월"과 "90일"을 같은 저울에 올려 비교하기 위해서."""
    out: dict[str, set[float]] = {}
    for n, u in _numbers(_spell_ranges(text)):
        u, v = u.replace(" ", ""), float(n)
        if u in _DAYS:
            out.setdefault("기간", set()).add(v * _DAYS[u])
        elif u in _WON:
            out.setdefault("금액", set()).add(v * _WON[u])
        else:
            out.setdefault(UNIT_KIND.get(u, u), set()).add(v)
    return out


def show_values(kind: str, vals) -> str:
    def one(v: float) -> str:
        if kind == "금액":
            return f"{v:,.0f}원"
        if kind == "기간":
            return f"{v:g}일"
        if kind == "나이":
            return f"만 {v:g}세"
        if kind == "시각":
            return f"{v:g}시"
        if kind == "날짜":
            return f"{int(v) // 100}월 {int(v) % 100}일"
        return f"{v:g}"
    return ", ".join(one(v) for v in sorted(vals))


def unsupported_numbers(text: str, context: str) -> list[str]:
    """text의 숫자+단위가 context(근거 원문)에 없으면 지어낸 숫자로 본다 (종류별로 단위를 맞춰 비교)."""
    have = quantities(context)
    bad = []
    for kind, vals in quantities(text).items():
        for v in vals:
            if v not in have.get(kind, set()):
                bad.append(show_values(kind, [v]))
    return bad


# ---------------------------------------------------------------- 질문 판별

_GRADE = re.compile(r"(초등학교|초등|중학교|중학생|중)\s*(\d)\s*학년")
_SCHOOL_BASE = {"초등학교": 5, "초등": 5, "중학교": 11, "중학생": 11, "중": 11}


def age_hints(text: str) -> list[str]:
    """학년 → 만 나이 (모델이 자주 틀리는 계산을 코드로)."""
    out = []
    for school, grade in _GRADE.findall(text):
        lo = _SCHOOL_BASE[school] + int(grade)
        out.append(f"{school} {grade}학년은 보통 만 {lo}~{lo + 1}세")
    return out


# 개인 내역 조회 ("입금됐는지 조회해 주세요"): 문서로 답할 수 없다. 모델에 넘기면 지어낸다.
LOOKUP = re.compile(
    r"(입금|지급|처리|접수|승인|신청|등록|변경|정지|환수|예약)\s*(이\s*)?(됐|되었|됬|완료됐|안\s*됐|했)\S*\s*(는지|나요|어요|는데|을까요)"
    r"|(들어왔|들어갔|나왔|받았)는지"
    r"|조회\S*\s*(해|좀|가능|되나|돼)"
    r"|(제|저희|우리)\s*(애|아이|아들|딸)?\s*(것|거|꺼)?\s*(확인|조회)해\s*주")

# 과거·미래 비교 질문. "달라요"는 뺀다 ("서울이랑 달라요?"는 지역 비교).
PAST = re.compile(r"작년|재작년|예전|전에는|전엔|옛날|원래는|지난해|지난달|올해(는|부터)|바뀌|바꼈|달라졌|달라진|다시 (받|나오|준)")
FUTURE = re.compile(r"내년|후년|앞으로|오른다|오른대|오른다던|인상|개편|20\d\d년(부터|엔|에는)")


def time_trigger(text: str) -> str:
    """'future' / 'past' / ''. 미래가 먼저: '내년엔 오른다던데'는 미확정 안내가 필요하다."""
    if FUTURE.search(text):
        return "future"
    if PAST.search(text):
        return "past"
    return ""


# 안전 관련 (알레르기·성분·복약): 근거가 없으면 단정하지 않는다.
SAFETY = re.compile(r"알레르기|알러지|땅콩|견과|우유|유제품|글루텐|밀가루|갑각류|새우|계란|달걀|대두|복숭아|비건|성분|임산부|카페인")

# "안 돼요·없어요·끊겨요" 같은 제한 표현 (숫자 없는 안내 중 확인할 가치가 있는 것)
RESTRICT = re.compile(r"안\s*(돼|되|나와|나오|줘|주)|못|없|불가|끊|정지|중단|뿐|소급|휴무|쉬어|쉽니다|닫")

_STOP = {"합니다", "있습니다", "됩니다", "입니다", "경우", "해당", "주세요", "있어요", "어떻게", "있나요", "되나요", "돼요",
         "해요", "하나요", "인데", "그럼", "혹시", "그리고", "근데", "저희", "우리", "제가", "이번", "지금", "그냥", "정도",
         "얼마", "언제", "어디", "무엇", "뭐예요", "받을", "수", "있어", "있는", "되는", "하는", "나와요", "알려"}


_ASK_DURATION = re.compile(r"몇\s*시간")


def key_terms(text: str) -> list[str]:
    """질문에서 근거 매칭에 쓸 핵심 단어 (2글자 이상, 흔한 말 제외)."""
    # "몇 시간"은 "얼마"처럼 묻는 말이라 핵심 단어로 쓰지 않는다 (문서의 "1시간"·"영업시간"에 걸리지 않게)
    words = re.findall(r"[가-힣]{2,}|[a-zA-Z]{2,}|\d+", _ASK_DURATION.sub(" ", korean_numbers(text)))
    out = []
    for w in words:
        if w in _STOP or word_stem(w) in _STOP:
            continue
        # 조사 떼기 (단순): 끝 1글자가 조사면 뗀 것도 같이 본다
        out.append(w)
    return list(dict.fromkeys(out))


# 어미·조사 ("영업합니다" ↔ 문서의 "영업한다"처럼 활용만 다른 말을 같은 단어로 본다)
_ENDING = re.compile(r"(?:합니다|합니까|했어요|했습니다|해요|한다|하는|하고|하면|됩니다|돼요|되면|된다|이에요|예요|입니다|"
                     r"이요|에서|까지|부터|으로|은|는|이|가|을|를|에|로|도|만|요)$")


def word_stem(w: str) -> str:
    return _ENDING.sub("", w)


# 여러 복합어의 꼬리로 붙는 말. 문서에서 다른 말 뒤에 붙어 있으면("영업시간") 맞은 것으로 보지 않는다.
# "환불은 몇 시간 걸려요?"의 "시간"이 "영업시간"에 걸려 영업시간 근거가 나가던 문제.
_BOUND_WORDS = {"시간"}


def term_hits(terms: list[str], text: str) -> list[str]:
    """terms 중 text에 (앞 2글자 이상이) 들어 있는 것."""
    t = norm(text)
    hits = []
    for w in terms:
        stem = word_stem(w)
        bound = stem if stem in _BOUND_WORDS else (w[:-1] if w[:-1] in _BOUND_WORDS else None)
        if bound or w in _BOUND_WORDS:
            if re.search(r"(?<![가-힣])" + (bound or w), text):
                hits.append(w)
            continue
        if (w in t or (len(w) >= 3 and w[:-1] in t) or (len(w) >= 4 and w[:2] in t and w[2:4] in t)
                or (len(stem) >= 2 and stem != w and stem in t)):
            hits.append(w)
    return hits


_SENT = re.compile(r"(?<=[다요음함임\.\!\?])\s+|\n|(?<=\|)\s*")


def sentences(text: str) -> list[str]:
    out = []
    for s in _SENT.split(text):
        s = (s or "").strip(" |-•·○◦▪*")
        if len(s) >= 4:
            out.append(s)
    return out


def excerpt(text: str, terms: list[str], limit: int = 320) -> str:
    """길면 검색어가 가장 많이 모인 부분을 잘라 낸다 (앞부분에 답이 없을 때가 많다)."""
    if len(text) <= limit:
        return text
    words = [w for w in terms if len(w) >= 2]
    if not words:
        return text[:limit] + "…"
    step = 40
    best, best_score = 0, -1
    for start in range(0, max(1, len(text) - limit + step), step):
        win = text[start:start + limit]
        score = sum(win.count(w) + win.count(w[:2]) * 0.3 for w in words)
        if score > best_score:
            best, best_score = start, score
    return ("…" if best else "") + text[best:best + limit] + ("…" if best + limit < len(text) else "")
