"""문서 묶음(Knowledge Base) 등록·색인·검색. 모델 호출 없이 BM25만 쓴다 (같은 입력 → 같은 결과).

- 미리 넣은 묶음: data/packs/welfare (아동수당 2025·2026판, 첫만남이용권, 보도자료), data/packs/cafe (가상 카페)
- ingest_docs: 채팅에 붙여 넣은 텍스트·마크다운·CSV를 새 문서로 등록
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .textutil import clean, tokenize

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
STORE_DIR = Path(os.environ.get("STORE_DIR", "/tmp/evidence-kb"))
CHUNK_CHARS = 700
MIN_CHARS = 20
MAX_INGEST_CHARS = 200_000


# ---------------------------------------------------------------- BM25

class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = np.array([len(d) for d in docs], dtype=np.float32) if docs else np.zeros(0, np.float32)
        self.avg = float(self.len.mean()) if len(docs) else 1.0
        df: dict[str, int] = defaultdict(int)
        for c in self.tf:
            for t in c:
                df[t] += 1
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for i, c in enumerate(self.tf):
            for t, f in c.items():
                self.postings[t].append((i, f))

    def scores(self, query: list[str]) -> np.ndarray:
        s = np.zeros(len(self.tf), dtype=np.float32)
        for t in set(query):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, f in self.postings[t]:
                s[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


# ---------------------------------------------------------------- 묶음별 용어집
# 구어 → 문서 용어. 정답 숫자는 넣지 않는다 (연습 구현 topic.py에서 옮김).
GLOSSARY: dict[str, list[tuple[re.Pattern, str]]] = {
    "welfare": [
        (re.compile(r"금액|얼마|만 ?원|액수"), "지급 금액 수급아동 1인당 월"),
        (re.compile(r"통장|계좌|명의"), "지급 계좌 보호자 아동 명의"),
        (re.compile(r"\d+\s*(살|세)|살|나이|개월|끊|년생|학년"), "지급대상 연령 만 세 미만 개월"),
        (re.compile(r"주소|이사|전출|전입"), "신고 의무 변동 사항 관할 읍면동"),
        (re.compile(r"외국|해외|출국|체류|여행|유학"), "국외 체류 지급 정지"),
        (re.compile(r"며칠|날짜|언제 들어|입금|들어와|들어가"), "지급일 매월 지급"),
        (re.compile(r"대리|대신|할머니|할아버지|위임"), "대리 신청 대리인"),
        (re.compile(r"신청|서류"), "신청 방법 구비서류"),
    ],
    "cafe": [
        (re.compile(r"몇 ?시(?!간)|영업|문 ?(열|닫)|마감|오픈"), "영업시간"),
        (re.compile(r"쉬|휴무|문 ?닫|크리스마스|이브"), "정기휴무 임시휴무"),
        (re.compile(r"얼마|가격|값"), "메뉴 가격 원"),
        (re.compile(r"알레르기|알러지|땅콩|견과|성분|들어가"), "알레르기 성분 함유"),
        (re.compile(r"주차"), "주차"),
        (re.compile(r"결제|카드|페이"), "결제 수단"),
    ],
}


def expand_query(kb_id: str, query: str) -> str:
    extra = [t for pat, t in GLOSSARY.get(kb_id, []) if pat.search(query)]
    return f"{query} {' '.join(extra)}" if extra else query


# 질문 표현 자체가 주제를 가리키는 경우 ("몇 시까지 해요?" → 영업시간).
# 여기 단어는 질문에서 나온 단어로 친다. "얼마"처럼 여러 주제에 걸치는 말은 넣지 않는다.
INTENT: dict[str, list[tuple[re.Pattern, str]]] = {
    "cafe": [
        (re.compile(r"몇 ?시(?!간)|영업|문 ?(열|닫)|오픈"), "영업시간"),
    ],
}


def intent_terms(kb_id: str, query: str) -> list[str]:
    return [t for pat, t in INTENT.get(kb_id, []) if pat.search(query)]


# ---------------------------------------------------------------- 조각 종류 (지침 문서용)

_LAW = re.compile(r"제\d+조")


def chunk_kind(c: dict) -> str:
    """근거로 쓰기 좋은 정도: 본문 > 서식 > 법령 부록·변경 대조표·목차. 보도자료는 press."""
    if c.get("doc_type") == "press":
        return "press"
    t, h, f = c["text"], c.get("heading", ""), c.get("file", "")
    if ("변경사유" in t or "주요 변경사항" in t or "변경 사항" in h or "변경사항" in h or "목차" in h
            or "CONTENTS" in t[:200]):
        return "change"
    in_guideline = bool(re.match(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]", h))
    if (len(_LAW.findall(t)) >= 3 and not in_guideline) or "시행규칙 |" in t or "| 아동수당법 시행령" in t:
        return "law"
    if ("서식" in f or h.startswith("서식") or re.search(r"(신청서|통지서|위임장|별지서식|확인서|동의서)\s*(>|$)", h)
            or re.search(r"\(서식 ?\d+호\)|별지 제\d+호", t[:120])):
        return "form"
    return "body"


KIND_WEIGHT = {"body": 1.0, "press": 0.8, "form": 0.75, "law": 0.55, "change": 0.55}


# ---------------------------------------------------------------- 자료 구조

@dataclass
class Doc:
    doc_id: str
    label: str            # 화면에 보일 문서 이름
    family: str           # 같은 문서의 다른 판끼리 묶는 이름 (예: "아동수당 사업안내")
    version: str          # "2026", "2025", "2026-12" …
    status: str = "current"   # current | past | unconfirmed (미확정 개편안)
    effective_from: str = ""
    source: str = ""
    sha256: str = ""
    n_chunks: int = 0


@dataclass
class KB:
    kb_id: str
    name: str
    description: str
    docs: dict[str, Doc] = field(default_factory=dict)
    chunks: list[dict] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    emb: np.ndarray | None = None      # 조각 임베딩 (미리 계산된 묶음만. 판끼리 짝지을 때만 씀)
    builtin: bool = False
    _bm25: BM25 | None = None

    # 색인 ------------------------------------------------------------
    def reindex(self) -> None:
        for c in self.chunks:
            d = self.docs[c["doc_id"]]
            c["status"] = d.status
            c["version"] = d.version
            c["family"] = d.family
            c["doc_label"] = d.label
        self._bm25 = BM25([tokenize(f"{c['doc_label']} {c.get('heading', '')} {c['text']}") for c in self.chunks])
        for d in self.docs.values():
            d.n_chunks = sum(1 for c in self.chunks if c["doc_id"] == d.doc_id)

    def fingerprint(self) -> str:
        return hashlib.sha256("|".join(sorted(d.sha256 for d in self.docs.values())).encode()).hexdigest()[:12]

    def families_with_versions(self) -> dict[str, list[Doc]]:
        fam: dict[str, list[Doc]] = defaultdict(list)
        for d in self.docs.values():
            if d.status != "unconfirmed":
                fam[d.family].append(d)
        return {k: sorted(v, key=lambda d: d.version) for k, v in fam.items() if len(v) >= 2}

    # 검색 ------------------------------------------------------------
    def search(self, query: str, k: int = 4, scope: str = "current", family: str | None = None,
               version: str | None = None, kinds: tuple[str, ...] | None = None) -> list[dict]:
        """scope: current(현재 판) | past(이전 판) | unconfirmed(미확정 개편안) | all.
        거르는 것은 순위를 매기기 전에 한다 (나중에 거르면 다른 판 조각이 상위를 다 차지한다)."""
        if not self.chunks:
            return []
        assert self._bm25 is not None
        query = expand_query(self.kb_id, query)
        s = self._bm25.scores(tokenize(query)).copy()
        # 질문에 문서 이름의 단어("아동수당", "첫만남")가 있으면 그 문서 조각을 앞으로.
        # 통합 안내서(여러 제도를 조금씩 다룸)가 숫자·단어가 많아 상위를 차지하는 것을 막는다.
        qwords = set(re.findall(r"[가-힣]{2,}", query))
        named = {w for w in qwords if any(w in d.label for d in self.docs.values())}
        if named:
            boost = np.array([1.8 if any(w in c["doc_label"] for w in named) else 1.0 for c in self.chunks],
                             dtype=np.float32)
            s *= boost
        out = []
        order = np.argsort(-s, kind="stable")
        for i in order:
            if s[i] <= 0:
                break
            c = self.chunks[int(i)]
            if scope == "all" or scope == "any":
                pass
            elif scope == "current" and c["status"] != "current":
                continue
            elif scope == "past" and c["status"] != "past":
                continue
            elif scope == "unconfirmed" and c["status"] != "unconfirmed":
                continue
            if family and c["family"] != family:
                continue
            if version and c["version"] != version:
                continue
            if kinds and c.get("kind", "body") not in kinds:
                continue
            out.append((float(s[i]) * KIND_WEIGHT.get(c.get("kind", "body"), 1.0), int(i)))
            if len(out) >= k * 4:
                break
        out.sort(key=lambda x: (-x[0], x[1]))
        return [{**self.chunks[i], "score": round(sc, 3), "_i": i} for sc, i in out[:k]]

    def similar(self, i: int, candidates: list[dict]) -> list[dict]:
        """조각 i와 비슷한 순으로 후보 정렬 (임베딩이 있으면 임베딩, 없으면 BM25)."""
        if not candidates:
            return []
        if self.emb is not None:
            v = self.emb[i]
            return sorted(candidates, key=lambda c: -float(self.emb[c["_i"]] @ v))
        assert self._bm25 is not None
        s = self._bm25.scores(tokenize(self.chunks[i]["text"]))
        return sorted(candidates, key=lambda c: -float(s[c["_i"]]))


# ---------------------------------------------------------------- 문서 → 조각

def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chunk_markdown(text: str, doc_id: str) -> list[dict]:
    """#·## 제목 단위로 자르고 길면 700자 안팎에서 끊는다. 제목 경로를 heading으로 남긴다."""
    chunks, buf = [], []
    path = {1: "", 2: ""}

    def flush():
        nonlocal buf
        body = "\n".join(buf).strip()
        if len(body) >= MIN_CHARS or (body and path[2]):
            chunks.append({"doc_id": doc_id, "heading": " > ".join(p for p in (path[1], path[2]) if p),
                           "page": None, "text": body, "kind": "body"})
        buf = []

    for raw in text.splitlines():
        level = len(raw) - len(raw.lstrip("#")) if raw.startswith("#") else 0
        if level in (1, 2):
            flush()
            path[level] = clean(raw.lstrip("#"))[:60]
            if level == 1:
                path[2] = ""
            continue
        line = clean(raw.lstrip("#"))
        if not line:
            continue
        buf.append(line)
        if sum(len(b) for b in buf) >= CHUNK_CHARS:
            flush()
    flush()
    return chunks


def chunk_csv(text: str, doc_id: str) -> list[dict]:
    """표(메뉴·가격·영업시간)는 한 행이 한 조각. "열이름: 값" 형태로 바꿔 검색되게 한다."""
    rows = list(csv.reader(io.StringIO(text.strip())))
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    chunks = []
    for r in rows[1:]:
        if not any(x.strip() for x in r):
            continue
        cells = [x.strip() for x in r]
        pairs = [f"{h}: {v}" for h, v in zip(header, cells) if v]
        heading = " > ".join(cells[:2]) if len(cells) >= 2 else cells[0]
        chunks.append({"doc_id": doc_id, "heading": heading, "page": None, "text": " / ".join(pairs), "kind": "body"})
    return chunks


_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")


def detect_format(text: str, fmt: str) -> str:
    if fmt in ("csv", "markdown", "text"):
        return fmt
    lines = [l for l in text.strip().splitlines() if l.strip()]
    if len(lines) < 2 or lines[0].startswith("#"):
        return "markdown"
    # "19,800원" 같은 천 단위 쉼표는 칸 구분자가 아니다. 그것만 있는 줄이면 표로 보지 않는다.
    if not all(_THOUSANDS.sub("", l).count(",") >= 1 for l in lines[:5]):
        return "markdown"
    # 표라면 앞 줄들의 칸 수가 같다 (따옴표로 감싼 "19,800"은 csv가 한 칸으로 읽는다).
    widths = {len(r) for r in csv.reader(io.StringIO("\n".join(lines[:5])))}
    return "csv" if len(widths) == 1 else "markdown"


# ---------------------------------------------------------------- 저장소

class Registry:
    def __init__(self):
        self.kbs: dict[str, KB] = {}
        self.lock = threading.Lock()
        self._load_builtin()
        self._load_store()

    # 미리 넣은 묶음 -----------------------------------------------------
    def _load_builtin(self) -> None:
        w = DATA_DIR / "packs" / "welfare"
        if (w / "chunks.jsonl").exists():
            self.kbs["welfare"] = load_welfare(w)
        c = DATA_DIR / "packs" / "cafe"
        if c.exists():
            kb = KB("cafe", "하루카페 (가상 매장, 모드 B 시연)",
                    "가상의 동네 카페 매장정보 시트(메뉴·가격·영업시간·임시휴무·알레르기 성분)와 손님 안내문",
                    builtin=True,
                    examples=["오늘 몇 시까지 해요?", "피칸 파이에 땅콩 들어가요?", "단체 예약 돼요?"])
            for p in sorted(c.iterdir()):
                if p.suffix in (".csv", ".md", ".txt"):
                    add_document(kb, p.read_text(encoding="utf-8"), p.stem.replace("_", " "), "2026-12",
                                 fmt="csv" if p.suffix == ".csv" else "markdown", reindex=False)
            kb.reindex()
            self.kbs["cafe"] = kb

    # 등록한 문서 보관 (컨테이너가 다시 떠도 같은 kb_id로 찾도록) -------------------
    def _load_store(self) -> None:
        if not STORE_DIR.exists():
            return
        for p in sorted(STORE_DIR.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                kb = KB(data["kb_id"], data["name"], data.get("description", ""))
                for d in data["docs"]:
                    add_document(kb, d["content"], d["label"], d["version"], d.get("effective_from", ""),
                                 d.get("format", "auto"), d.get("status", ""), reindex=False)
                kb.reindex()
                self.kbs[kb.kb_id] = kb
            except Exception:  # noqa: BLE001 - 깨진 파일은 건너뜀
                continue

    def save(self, kb: KB, raw_docs: list[dict]) -> None:
        try:
            STORE_DIR.mkdir(parents=True, exist_ok=True)
            p = STORE_DIR / f"{kb.kb_id}.json"
            old = json.loads(p.read_text(encoding="utf-8"))["docs"] if p.exists() else []
            seen = {_hash(d["content"]) for d in old}
            docs = old + [d for d in raw_docs if _hash(d["content"]) not in seen]
            p.write_text(json.dumps({"kb_id": kb.kb_id, "name": kb.name, "description": kb.description,
                                     "docs": docs}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def get(self, kb_id: str) -> KB | None:
        return self.kbs.get((kb_id or "").strip())


def refresh_status(kb: KB) -> None:
    """같은 family 안에서 가장 높은 판만 current, 나머지는 past. 미확정은 그대로."""
    fam: dict[str, list[Doc]] = defaultdict(list)
    for d in kb.docs.values():
        if d.status != "unconfirmed":
            fam[d.family].append(d)
    for docs in fam.values():
        top = max(d.version for d in docs)
        for d in docs:
            d.status = "current" if d.version == top else "past"


def add_document(kb: KB, content: str, label: str, version: str = "", effective_from: str = "",
                 fmt: str = "auto", status: str = "", reindex: bool = True) -> Doc:
    content = content.strip()
    sha = _hash(content)
    doc_id = "d" + sha[:10]
    if doc_id in kb.docs:
        return kb.docs[doc_id]
    label = (label or "문서").strip()[:60]
    version = (version or "1").strip()[:20]
    family = re.sub(r"\s*\(?(19|20)\d\d(년|판)?\)?\s*", " ", label).strip() or label
    doc = Doc(doc_id, label, family, version, status or "current", effective_from, sha256=sha)
    f = detect_format(content, fmt)
    chunks = chunk_csv(content, doc_id) if f == "csv" else chunk_markdown(content, doc_id)
    if not chunks:  # 제목만 있거나 너무 짧은 문서
        chunks = [{"doc_id": doc_id, "heading": label, "page": None, "text": clean(content), "kind": "body"}]
    kb.docs[doc_id] = doc
    for c in chunks:
        c["year"] = int(m.group(0)) if (m := re.match(r"(19|20)\d\d", version)) else None
        kb.chunks.append(c)
    if status != "unconfirmed":
        refresh_status(kb)
    if reindex:
        kb.reindex()
    return doc


# ---------------------------------------------------------------- 복지 묶음 (연습 때 파싱·색인한 것)

def load_welfare(folder: Path) -> KB:
    kb = KB("welfare", "아동 복지 지침 (아동수당 2025·2026판, 첫만남이용권, 보도자료)",
            "보건복지부 아동수당 사업안내 2025년판·2026년판, 2026 첫만남이용권 사업안내, 2026 복지서비스 안내(아동·청소년), "
            "아동수당 관련 보건복지부 보도자료(확정 2건, 2027 개편안 1건은 미확정)",
            builtin=True,
            examples=["초등학교 2학년인데 아동수당 받을 수 있어요?", "아동수당은 만 8세 되면 끊겨요.",
                      "작년엔 8살이라 끊겼는데 올해는 다시 받을 수 있어요?", "내년엔 아동수당이 20만 원으로 오른다던데 맞아요?"])
    raw = [json.loads(l) for l in (folder / "chunks.jsonl").open(encoding="utf-8")]
    max_year = max(c["year"] or 0 for c in raw)
    for c in raw:
        f = c["file"]
        is_press = c.get("doc_type") == "press"
        stem = f.rsplit(".", 1)[0]
        if is_press:
            label = stem.split("_", 1)[1].replace("_", " ") + f" ({c.get('date', '')})"
            family = label
            version = c.get("date", "")
            status = "unconfirmed" if c.get("status") == "unconfirmed" else "current"
        else:
            label = stem.replace("_", " ")
            family = re.sub(r"^\d{4}\s*", "", label)
            version = str(c["year"])
            # 2026 문서만 현재 기준. 2025년판(서식 포함)은 이전 판
            status = "current" if c["year"] == max_year else "past"
        doc_id = "w" + hashlib.sha256(f.encode()).hexdigest()[:10]
        if doc_id not in kb.docs:
            kb.docs[doc_id] = Doc(doc_id, label, family, version, status, c.get("effective_from", ""),
                                  c.get("source", ""), sha256=hashlib.sha256(f.encode()).hexdigest())
        kb.chunks.append({"doc_id": doc_id, "heading": c.get("heading", ""), "page": c.get("page"),
                          "text": clean(c["text"]), "year": c.get("year"), "file": f,
                          "doc_type": c.get("doc_type", "guideline")})
    for c in kb.chunks:
        c["kind"] = chunk_kind(c)
    e = folder / "emb.npy"
    if e.exists():
        emb = np.load(e)
        if len(emb) == len(kb.chunks):
            kb.emb = emb
    kb.reindex()
    return kb
