"""AI 코드 해설 — 분석 결과 스키마, 검증, 구버전 변환, 캐시 키.

AI 호출·화면과 분리된 순수 함수만 둔다 (표준 라이브러리만 사용).
- validate(data, line_count) → (정규화된 v2 데이터 | None, [오류 문자열])
- migrate(data) → 구버전(schemaVersion 1, kind 없음)을 v2 형식으로
- cache_key(code, level, prompt_version) → 캐시 키 (코드 지문 + 레벨 + 스키마 버전 + 프롬프트 버전)
"""
import hashlib
import json
from pathlib import Path

SCHEMA_VERSION = 2

LEVEL_MAP = {"초급": "beginner", "중급": "intermediate", "고급": "advanced"}      # 화면 레벨 → 스키마 레벨
LEVELS = tuple(LEVEL_MAP.values())
KINDS = ("pattern", "support")
PATTERNS = ("iterate", "filter", "transform", "accumulate", "group", "sort_search")
SUPPORT_TYPES = ("init", "validate", "return", "edge_case", "setup")
CONFIDENCE = ("high", "medium", "low")

TECH_FILE = Path(__file__).with_name("explain_techniques.json")


def techniques(desc=False):
    """복잡도 technique 목록 {id: 한국어 이름} (desc=True면 '이름 — 뜻', AI 프롬프트용) — explain_techniques.json에 한 줄 넣으면 추가된다"""
    try:
        items = json.loads(TECH_FILE.read_text(encoding="utf-8"))["techniques"]
        return {t["id"]: t.get("label", t["id"]) + (f" — {t['desc']}" if desc and t.get("desc") else "") for t in items}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def level_of(level):
    """'초급' 또는 'beginner' → 'beginner' (모르면 None)"""
    if level in LEVELS:
        return level
    return LEVEL_MAP.get(level)


def code_hash(code):
    """코드 지문 — app.text_hash와 같은 방식 (줄바꿈 CRLF/LF 차이는 같은 코드로 본다)"""
    return hashlib.sha1((code or "").replace("\r\n", "\n").encode("utf-8")).hexdigest()


def cache_key(code, level, prompt_version):
    lv = level_of(level) or str(level)
    raw = f"{code_hash(code)}|{lv}|s{SCHEMA_VERSION}|p{prompt_version}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 구버전 변환
def migrate(data):
    """구버전 데이터를 v2 모양으로 바꾼 사본 (검증은 하지 않음). v1: kind 없음 → 모두 패턴 청크"""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    ver = out.get("schemaVersion")
    if ver in (None, 1, "1"):
        chunks = []
        for c in out.get("chunks") or []:
            if isinstance(c, dict):
                c = dict(c)
                c.setdefault("kind", "pattern")
                c.setdefault("parentId", None)
                c.setdefault("relatedChunkIds", [])
                c.setdefault("complexity", None)
                c.setdefault("application", None)
            chunks.append(c)
        out["chunks"] = chunks
        out["schemaVersion"] = SCHEMA_VERSION
    if out.get("level") in LEVEL_MAP:              # 한국어 레벨로 저장된 것도 받아 줌
        out["level"] = LEVEL_MAP[out["level"]]
    return out


# ---------------------------------------------------------------- 검증
class _V:
    """오류를 모으며 정규화된 사본을 만든다"""

    def __init__(self):
        self.errors = []

    def err(self, path, msg):
        self.errors.append(f"{path}: {msg}")

    def text(self, obj, key, path, required=True, allow_empty=False):
        v = obj.get(key)
        if v is None:
            if required:
                self.err(f"{path}.{key}", "필수 값이 없습니다")
            return None
        if not isinstance(v, str):
            self.err(f"{path}.{key}", f"문자열이어야 합니다 (지금: {type(v).__name__})")
            return None
        if required and not allow_empty and not v.strip():
            self.err(f"{path}.{key}", "비어 있으면 안 됩니다")
        return v

    def enum(self, obj, key, path, allowed, required=True, nullable=False):
        v = obj.get(key)
        if v is None:
            if required and not nullable:
                self.err(f"{path}.{key}", f"필수 값이 없습니다 (허용: {', '.join(allowed)})")
            return None
        if v not in allowed:
            self.err(f"{path}.{key}", f"'{v}'는 허용 값이 아닙니다 (허용: {', '.join(allowed)})")
            return None
        return v

    def text_list(self, obj, key, path):
        v = obj.get(key)
        if v is None:
            return []
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            self.err(f"{path}.{key}", "문자열 목록이어야 합니다")
            return []
        return list(v)

    def obj_list(self, obj, key, path, fields):
        """[{필드: 문자열}] 목록"""
        v = obj.get(key)
        if v is None:
            return []
        if not isinstance(v, list):
            self.err(f"{path}.{key}", "목록이어야 합니다")
            return []
        out = []
        for i, x in enumerate(v):
            p = f"{path}.{key}[{i}]"
            if not isinstance(x, dict):
                self.err(p, "객체여야 합니다")
                continue
            out.append({f: self.text(x, f, p) for f in fields})
        return out

    def sub(self, obj, key, path, fields, required=False):
        """{필드: 문자열} 객체 (input/output/overall/transfer)"""
        v = obj.get(key)
        if v is None:
            if required:
                self.err(f"{path}.{key}", "필수 값이 없습니다")
            return None
        if not isinstance(v, dict):
            self.err(f"{path}.{key}", "객체여야 합니다")
            return None
        return {f: self.text(v, f, f"{path}.{key}", required=req) for f, req in fields}


def _complexity(v, c, path):
    if c is None:
        return None
    if not isinstance(c, dict):
        v.err(path, "객체 또는 null이어야 합니다")
        return None
    techs = tuple(techniques())
    return {
        "technique": v.enum(c, "technique", path, techs, nullable=True),
        "time": v.text(c, "time", path),
        "space": v.text(c, "space", path),
        "why": v.text(c, "why", path, required=False),
        "easyExplain": v.text(c, "easyExplain", path, required=False),
        "alternatives": v.obj_list(c, "alternatives", path, ("name", "tradeoff")),
        "pitfall": v.text(c, "pitfall", path, required=False),
        "implNotes": v.text(c, "implNotes", path, required=False),     # 고급: 메모리·정렬 안정성·해시 충돌 등 구현 특성
        "scaling": v.text(c, "scaling", path, required=False),         # 고급: 입력이 매우 커질 때의 거동
        "confidence": v.enum(c, "confidence", path, CONFIDENCE),
    }


def _application(v, a, path):
    if a is None:
        return None
    if not isinstance(a, dict):
        v.err(path, "객체 또는 null이어야 합니다")
        return None
    return {
        "recognitionSignals": v.text_list(a, "recognitionSignals", path),
        "variations": v.obj_list(a, "variations", path, ("change", "before", "after")),
        "transfer": v.sub(a, "transfer", path, (("domain", True), ("example", True), ("mapping", True))),
        "composition": v.text(a, "composition", path, required=False),
        "confidence": v.enum(a, "confidence", path, CONFIDENCE),
    }


def _chunk(v, c, i, line_count):
    path = f"chunks[{i}]"
    if not isinstance(c, dict):
        v.err(path, "객체여야 합니다")
        return None
    cid = c.get("id")
    if not isinstance(cid, str) or not cid.strip():
        v.err(f"{path}.id", "비어 있지 않은 문자열이어야 합니다")
        cid = None
    else:
        path = f"chunks[{i}]({cid})"
    kind = v.enum(c, "kind", path, KINDS)
    pattern, stype = c.get("pattern"), c.get("supportType")
    if kind == "pattern":
        pattern = v.enum(c, "pattern", path, PATTERNS)
        if stype is not None:
            v.err(f"{path}.supportType", "패턴 청크에는 supportType을 넣지 않습니다")
        stype = None
    elif kind == "support":
        stype = v.enum(c, "supportType", path, SUPPORT_TYPES)
        if pattern is not None:
            v.err(f"{path}.pattern", "보조 청크에는 pattern을 넣지 않습니다")
        pattern = None
    lines = []
    for k in ("startLine", "endLine"):
        n = c.get(k)
        if isinstance(n, bool) or not isinstance(n, int):
            v.err(f"{path}.{k}", "정수여야 합니다")
            n = None
        lines.append(n)
    s, e = lines
    if s is not None and e is not None:
        if s > e:
            v.err(path, f"startLine({s})이 endLine({e})보다 큽니다")
        if s < 1 or e > line_count:
            v.err(path, f"줄 범위 {s}~{e}가 코드 범위(1~{line_count})를 벗어났습니다")
    parent = c.get("parentId")
    if parent is not None and not isinstance(parent, str):
        v.err(f"{path}.parentId", "문자열 또는 null이어야 합니다")
        parent = None
    rel = c.get("relatedChunkIds")
    if rel is None:
        rel = []
    elif not isinstance(rel, list) or not all(isinstance(x, str) for x in rel):
        v.err(f"{path}.relatedChunkIds", "문자열 목록이어야 합니다")
        rel = []
    return {
        "id": cid, "parentId": parent, "kind": kind,
        **({"pattern": pattern} if kind == "pattern" else {}),
        **({"supportType": stype} if kind == "support" else {}),
        "startLine": s, "endLine": e,
        "title": v.text(c, "title", path),
        "how": v.text(c, "how", path),
        "dataChange": v.text(c, "dataChange", path, allow_empty=True),
        "role": v.text(c, "role", path),
        "relatedChunkIds": rel,
        "confidence": v.enum(c, "confidence", path, CONFIDENCE),
        "complexity": _complexity(v, c.get("complexity"), f"{path}.complexity"),
        "application": _application(v, c.get("application"), f"{path}.application"),
    }


def _relations(v, chunks):
    """id 중복, parentId·relatedChunkIds 참조, 부모 안 범위, 순환, 형제 부분 겹침"""
    by_id = {}
    for c in chunks:
        if c["id"] is None:
            continue
        if c["id"] in by_id:
            v.err(f"chunks({c['id']})", "id가 중복됩니다")
        by_id[c["id"]] = c
    ok_range = lambda c: c["startLine"] is not None and c["endLine"] is not None
    for c in chunks:
        if c["id"] is None:
            continue
        p = c["parentId"]
        if p is not None:
            if p == c["id"]:
                v.err(f"chunks({c['id']}).parentId", "자기 자신을 부모로 둘 수 없습니다")
            elif p not in by_id:
                v.err(f"chunks({c['id']}).parentId", f"없는 청크 '{p}'를 가리킵니다")
            else:
                par = by_id[p]
                if ok_range(c) and ok_range(par) and not (par["startLine"] <= c["startLine"] and c["endLine"] <= par["endLine"]):
                    v.err(f"chunks({c['id']})", f"자식 범위 {c['startLine']}~{c['endLine']}가 부모 {p}의 범위 "
                                                f"{par['startLine']}~{par['endLine']}를 벗어났습니다")
        for r in c["relatedChunkIds"]:
            if r == c["id"]:
                v.err(f"chunks({c['id']}).relatedChunkIds", "자기 자신을 연결할 수 없습니다")
            elif r not in by_id:
                v.err(f"chunks({c['id']}).relatedChunkIds", f"없는 청크 '{r}'를 가리킵니다")
    for c in chunks:                                     # 부모 사슬 순환
        seen, cur = set(), c
        while cur is not None and cur["parentId"] is not None and cur["id"] is not None:
            if cur["id"] in seen:
                v.err(f"chunks({c['id']}).parentId", "부모 관계가 순환합니다")
                break
            seen.add(cur["id"])
            cur = by_id.get(cur["parentId"])
    groups = {}
    for c in chunks:
        if c["id"] is not None and ok_range(c):
            groups.setdefault(c["parentId"], []).append(c)
    for sibs in groups.values():                         # 형제끼리: 떨어져 있거나 한쪽이 다른 쪽을 품으면 OK, 걸치면 오류
        for i, a in enumerate(sibs):
            for b in sibs[i + 1:]:
                overlap = a["startLine"] <= b["endLine"] and b["startLine"] <= a["endLine"]
                a_in_b = b["startLine"] <= a["startLine"] and a["endLine"] <= b["endLine"]
                b_in_a = a["startLine"] <= b["startLine"] and b["endLine"] <= a["endLine"]
                if overlap and not (a_in_b or b_in_a):
                    v.err(f"chunks({a['id']},{b['id']})", f"형제 청크 범위가 걸쳐 겹칩니다 "
                                                         f"({a['startLine']}~{a['endLine']} / {b['startLine']}~{b['endLine']})")


def validate(data, line_count, lines=None):
    """분석 결과 검증. 반환: (정규화된 v2 데이터 또는 None, 오류 목록). 오류가 하나라도 있으면 데이터는 None
    lines(코드 줄 목록)를 주면 빈 줄만 가리키는 청크도 오류로 본다 (AI 줄 번호가 밀렸을 때 잡기)"""
    v = _V()
    if not isinstance(data, dict):
        return None, ["(최상위): JSON 객체여야 합니다"]
    data = migrate(data)
    if data.get("schemaVersion") != SCHEMA_VERSION:
        v.err("schemaVersion", f"지원하지 않는 버전입니다: {data.get('schemaVersion')!r} (지원: {SCHEMA_VERSION})")
    out = {
        "schemaVersion": SCHEMA_VERSION,
        "level": v.enum(data, "level", "", LEVELS),
        "summary": v.text(data, "summary", ""),
        "input": v.sub(data, "input", "", (("type", True), ("example", True))),
        "output": v.sub(data, "output", "", (("type", True), ("example", True))),
        "overall": v.sub(data, "overall", "", (("time", False), ("space", False), ("oneLineTip", False))),
    }
    raw = data.get("chunks")
    if not isinstance(raw, list):
        v.err("chunks", "목록이어야 합니다")
        raw = []
    elif not raw:
        v.err("chunks", "청크가 하나도 없습니다")
    chunks = [x for x in (_chunk(v, c, i, line_count) for i, c in enumerate(raw)) if x is not None]
    if lines is not None:
        for c in chunks:
            s, e = c["startLine"], c["endLine"]
            if s is not None and e is not None and 1 <= s <= e <= len(lines) and not any(l.strip() for l in lines[s - 1:e]):
                v.err(f"chunks({c['id']})", f"빈 줄만 가리킵니다 ({s}~{e}줄) — 줄 번호가 밀렸을 수 있습니다")
    _relations(v, chunks)
    out["chunks"] = chunks
    errs = [e.lstrip(".") for e in v.errors]
    return (None, errs) if errs else (out, [])


# ---------------------------------------------------------------- 개발용 fixture (AI 없이 화면 만들기)
FIXTURE_DIR = Path(__file__).parent / "fixtures" / "explain"
FIXTURE_ENV = "CODETUTOR_EXPLAIN_FIXTURE"        # 1이면 fixture 코드와 같은 문서에 AI 대신 정답 분석을 쓴다


def fixtures():
    """[(이름, 코드, 분석 JSON)] — fixtures/explain/<이름>.py + <이름>.json"""
    out = []
    for py in sorted(FIXTURE_DIR.glob("*.py")):
        js = py.with_suffix(".json")
        if js.is_file():
            out.append((py.stem, py.read_text(encoding="utf-8"), json.loads(js.read_text(encoding="utf-8"))))
    return out


def fixture_for(code):
    """코드가 fixture 샘플과 같으면 (이름, 분석 JSON), 아니면 None"""
    h = code_hash(code)
    for name, src, data in fixtures():
        if code_hash(src) == h:
            return name, data
    return None


# ---------------------------------------------------------------- 복잡도·응용 (2차 분석) 합치기·레벨별 보기
def analysis_hash(data):
    """1차 분석(청크 id·종류·줄 범위)의 지문 — 2차 결과가 어느 1차 분석에 붙는지 (다시 분석하면 바뀜)"""
    sig = [(c["id"], c["kind"], c.get("pattern") or c.get("supportType"), c["startLine"], c["endLine"]) for c in data["chunks"]]
    return hashlib.sha1(json.dumps(sig, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def enrich_key(code, level, analysis_prompt_version, enrich_prompt_version, analysis):
    return cache_key(code, level, f"{analysis_prompt_version}+e{enrich_prompt_version}+{analysis_hash(analysis)}")


NO_COMPLEXITY = ("init", "return", "setup")      # 단순 준비·반환 보조 청크: 따질 복잡도가 없음 → complexity는 늘 null


def strip_enrich(data):
    """분석에서 복잡도·응용·overall을 뺀 사본 (1차 분석만)"""
    out = {**data, "overall": None}
    out["chunks"] = [{**c, "complexity": None, "application": None} for c in data["chunks"]]
    return out


def merge_enrich(analysis, enrich, line_count):
    """1차 분석 + 2차 결과({overall, chunks:[{id, complexity, application}]}) → 검증된 합본. (합본 | None, 오류)"""
    if not isinstance(enrich, dict):
        return None, ["(최상위): JSON 객체여야 합니다"]
    ids = {c["id"]: c for c in analysis["chunks"]}
    errs, add = [], {}
    raw = enrich.get("chunks")
    if not isinstance(raw, list):
        errs.append("chunks: 목록이어야 합니다")
        raw = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict) or e.get("id") not in ids:
            errs.append(f"chunks[{i}].id: 1차 분석에 없는 청크 '{e.get('id') if isinstance(e, dict) else e}'입니다")
            continue
        add[e["id"]] = e
    merged = {**analysis, "overall": enrich.get("overall")}
    merged["chunks"] = []
    for c in analysis["chunks"]:
        e = add.get(c["id"], {})
        cx = e.get("complexity")
        if c["kind"] == "support" and c.get("supportType") in NO_COMPLEXITY:
            cx = None                                      # 규칙: 단순 초기화·반환에는 복잡도를 붙이지 않음
        merged["chunks"].append({**c, "complexity": cx, "application": e.get("application")})
    out, verr = validate(merged, line_count)
    return (out, []) if not errs and not verr else (None, errs + verr)


def enrich_part(data):
    """합본에서 2차 결과 부분만 (캐시에 저장할 것)"""
    return {"overall": data.get("overall"),
            "chunks": [{"id": c["id"], "complexity": c["complexity"], "application": c["application"]} for c in data["chunks"]]}


def is_enriched(data):
    return bool(data.get("overall")) or any(c.get("complexity") or c.get("application") for c in data["chunks"])


EASY_BIGO = {"O(1)": "일정", "O(log n)": "로그", "O(n)": "선형", "O(n log n)": "n·log n", "O(n^2)": "제곱", "O(n²)": "제곱",
             "O(k)": "선형", "O(m)": "선형", "O(m log m)": "n·log n"}


def easy_bigo(s):
    """'O(n)' → '선형' (초급용 쉬운 말, 모르면 None)"""
    return EASY_BIGO.get((s or "").replace(" ", "").replace("logn", "log n").replace("nlog", "n log").strip()) if s else None


def level_view(data, level):
    """레벨에 맞춰 화면에 보낼 복잡도·응용만 남긴 사본 (캐시는 전부 저장하고, 보낼 때만 거른다)
    초급: Big-O·근거·함정 숨김, 쉬운 설명 + 대안 1개, 변형 2개
    중급: Big-O + 근거 + 대안 2개 + 함정 / 신호·변형·도메인 적용·조합
    고급: 전부 + 구현 특성(implNotes)·큰 입력에서의 거동(scaling)"""
    lv = level_of(level) or "beginner"
    techs = techniques()
    out = {**data}
    ov = data.get("overall")
    if ov:
        out["overall"] = {"oneLineTip": ov.get("oneLineTip")} if lv == "beginner" else dict(ov)
        if lv == "beginner":
            out["overall"]["easy"] = easy_bigo(ov.get("time"))
    chunks = []
    for c in data["chunks"]:
        c = dict(c)
        cx, ap = c.get("complexity"), c.get("application")
        if cx:
            v = {"technique": cx.get("technique"), "techniqueLabel": techs.get(cx.get("technique")) if cx.get("technique") else None,
                 "confidence": cx.get("confidence"), "easyExplain": cx.get("easyExplain")}
            if lv == "beginner":
                v.update(badge=easy_bigo(cx.get("time")), alternatives=(cx.get("alternatives") or [])[:1])
            else:
                v.update(time=cx.get("time"), space=cx.get("space"), badge=cx.get("time"), why=cx.get("why"),
                         alternatives=(cx.get("alternatives") or [])[:2], pitfall=cx.get("pitfall"))
                if lv == "advanced":
                    v.update(alternatives=cx.get("alternatives") or [], implNotes=cx.get("implNotes"), scaling=cx.get("scaling"))
            c["complexity"] = v
        if ap:
            if lv == "beginner":
                c["application"] = {"variations": (ap.get("variations") or [])[:2], "confidence": ap.get("confidence")}
            else:
                c["application"] = dict(ap)
        chunks.append(c)
    out["chunks"] = chunks
    out["enriched"] = is_enriched(data)
    return out


# ---------------------------------------------------------------- 반복문·조건문 빠짐없이 (해설 태그)
def control_blocks(code):
    """파이썬 코드의 반복문(for/while)·조건문(if/elif) 목록 [{line, end, kind, text}] — 줄 번호 순 (문법 오류면 [])"""
    import ast as _ast
    try:
        tree = _ast.parse(code)
    except SyntaxError:
        return []
    lines = code.split("\n")
    out, elifs = [], set()
    for n in _ast.walk(tree):
        if isinstance(n, _ast.If) and len(n.orelse) == 1 and isinstance(n.orelse[0], _ast.If):
            o = n.orelse[0]
            if lines[o.lineno - 1].lstrip().startswith("elif"):
                elifs.add(id(o))
    for n in _ast.walk(tree):
        if isinstance(n, (_ast.For, _ast.AsyncFor, _ast.While, _ast.If)):
            kind = "for" if isinstance(n, (_ast.For, _ast.AsyncFor)) else "while" if isinstance(n, _ast.While) else ("elif" if id(n) in elifs else "if")
            # 조건문은 그 조건의 몸통까지만 (뒤따르는 elif/else는 따로) · 반복문은 몸통 끝까지
            end = n.body[-1].end_lineno if kind in ("if", "elif") and n.orelse else n.end_lineno
            out.append({"line": n.lineno, "end": end, "kind": kind, "text": lines[n.lineno - 1].strip()[:80]})
    return sorted(out, key=lambda b: b["line"])


def coverage_errors(data, code):
    """반복문·조건문 줄마다 그 줄에서 시작하는 청크가 있어야 함 → 빠진 것 오류 목록 (AI 재시도 문구)"""
    starts = {c["startLine"] for c in data["chunks"]}
    name = {"for": "반복문", "while": "반복문", "if": "조건문", "elif": "조건문"}
    return [f"L{b['line']} '{b['text']}': {name[b['kind']]}에 청크가 없습니다 — {b['line']}~{b['end']}줄을 청크로 추가하세요"
            for b in control_blocks(code) if b["line"] not in starts]


def _describe(b, code):
    """AI가 설명하지 않은 반복문·조건문 → 코드 문장으로 쉬운 풀이 (확신도 low로 표시)"""
    import ast as _ast
    src = code.split("\n")[b["line"] - 1].strip().rstrip(":")
    try:
        node = _ast.parse(src + ":\n    pass").body[0] if b["kind"] != "elif" else _ast.parse("if" + src[4:] + ":\n    pass").body[0]
    except SyntaxError:
        node = None
    if b["kind"] == "for" and isinstance(node, _ast.For):
        return f"‘{_ast.unparse(node.iter)}’의 값을 하나씩 꺼내 {_ast.unparse(node.target)}에 담으며 몸통을 반복한다"
    if b["kind"] == "while" and isinstance(node, _ast.While):
        return f"‘{_ast.unparse(node.test)}’ 조건이 참인 동안 몸통을 계속 반복한다"
    if isinstance(node, _ast.If):
        return f"‘{_ast.unparse(node.test)}’ 조건이 참일 때만 몸통을 실행한다" + (" (앞의 조건이 아닐 때 확인)" if b["kind"] == "elif" else "")
    return f"'{src}' 블록"


def add_control_chunks(data, code):
    """검사 뒤에도 빠진 반복문·조건문에 자동 청크를 붙인다 (가장 안쪽 청크의 자식, 겹치면 건너뜀) → (새 데이터, 붙인 수)"""
    blocks = [b for b in control_blocks(code) if b["line"] not in {c["startLine"] for c in data["chunks"]}]
    if not blocks:
        return data, 0
    lines = code.split("\n")
    chunks, added = list(data["chunks"]), 0
    for k, b in enumerate(blocks):
        par = [c for c in chunks if c["startLine"] <= b["line"] and b["end"] <= c["endLine"]]
        parent = min(par, key=lambda c: c["endLine"] - c["startLine"]) if par else None
        body = [l.strip() for l in lines[b["line"]:b["end"]] if l.strip()]
        guard = b["kind"] in ("if", "elif") and len(body) == 1 and body[0].split(" ")[0] in ("return", "raise", "continue", "break")
        c = {"id": next(f"auto{j}" for j in range(k + 1, 10_000) if f"auto{j}" not in {x["id"] for x in chunks}), "parentId": parent["id"] if parent else None,
             "kind": "support" if guard else "pattern", **({"supportType": "edge_case"} if guard else {"pattern": "iterate" if b["kind"] in ("for", "while") else "filter"}),
             "startLine": b["line"], "endLine": b["end"],
             "title": ("반복문" if b["kind"] in ("for", "while") else "조건문") + ": " + b["text"].rstrip(":"),
             "how": _describe(b, code), "dataChange": "",
             "role": "AI가 따로 설명하지 않은 " + ("반복문" if b["kind"] in ("for", "while") else "조건문") + " — 코드 문장을 그대로 풀이했습니다",
             "relatedChunkIds": [], "confidence": "low", "complexity": None, "application": None}
        if not validate({**data, "chunks": chunks + [c]}, len(lines))[1]:   # 걸쳐 겹치면 그 자리는 건너뜀
            chunks.append(c)
            added += 1
    out, errs = validate({**data, "chunks": chunks}, len(lines))
    return (out, added) if not errs else (data, 0)
