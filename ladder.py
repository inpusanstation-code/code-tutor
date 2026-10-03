"""GX Works2 니모닉(IL) <-> CSV 변환, 래더 렁 구조 해석."""
import csv
import io
import re
from pathlib import Path

LOAD = {"LD", "LDI", "LDP", "LDF", "LDPI", "LDFI"}
AND = {"AND", "ANI", "ANDP", "ANDF", "ANDPI", "ANDFI"}
OR = {"OR", "ORI", "ORP", "ORF", "ORPI", "ORFI"}
NEG = {"LDI", "ANI", "ORI", "LDPI", "ANDPI", "ORPI", "LDFI", "ANDFI", "ORFI"}
RISE = {"LDP", "ANDP", "ORP", "LDPI", "ANDPI", "ORPI"}
FALL = {"LDF", "ANDF", "ORF", "LDFI", "ANDFI", "ORFI"}
CMP = re.compile(r"^(LD|AND|OR)(D|E|\$)?(=|<>|<=|>=|<|>)$")
STACK = {"ANB", "ORB", "MPS", "MRD", "MPP"}
SPECIAL = {"INV", "MEP", "MEF"}
STANDALONE = {"END", "FEND", "NOP"}
DEV = re.compile(r"^(?:(SB|SW|[XYBW])([0-9A-F]+)|(SM|SD|ZR|[MLFVSDRTCZ])(\d+))$", re.I)
WORD = {"D", "W", "R", "ZR", "SD", "Z"}
MNEMONIC = re.compile(r"^[A-Z][A-Z0-9$=<>]*$", re.I)

DEFAULT_HEADER = ["Step No.", "Line Statement", "Instruction", "I/O(Device)", "Blank", "PI Statement", "Note"]
DEFAULT_COLS = {"step": 0, "line": 1, "ins": 2, "dev": 3, "note": 6}
COL_KEYS = [
    ("step", ("step", "스텝", "ステップ")),
    ("line", ("line", "행간", "行間")),
    ("ins", ("instruction", "명령", "命令")),
    ("dev", ("i/o", "device", "디바이스", "デバイス")),
    ("note", ("note", "노트", "ノート")),
]


class NotLadder(Exception):
    pass


def kind(ins):
    u = ins.upper()
    m = CMP.match(u)
    if u in LOAD or (m and m.group(1) == "LD"):
        return "load"
    if u in AND or (m and m.group(1) == "AND"):
        return "and"
    if u in OR or (m and m.group(1) == "OR"):
        return "or"
    if u in STACK:
        return u.lower()
    if u in SPECIAL:
        return "special"
    if u in STANDALONE:
        return "standalone"
    return "output"


def parse_il(text):
    out = []
    for n, raw in enumerate(text.split("\n"), 1):
        s = raw.strip()
        if not s or s.startswith("//"):
            continue
        body, _, note = s.partition(";")
        t = body.split()
        if not t:
            continue
        out.append({"line": n, "ins": t[0], "ops": t[1:], "note": note.strip(), "kind": kind(t[0])})
    return out


def _leaf(r):
    u = r["ins"].upper()
    return {
        "t": "c", "line": r["line"], "ins": r["ins"], "ops": r["ops"], "note": r["note"],
        "neg": u in NEG, "edge": "p" if u in RISE else ("f" if u in FALL else ""),
        "cmp": bool(CMP.match(u)),
    }


def _join(t, a, b):
    if a is None:
        return b
    if b is None:
        return a
    ca = a["c"] if a["t"] == t else [a]
    cb = b["c"] if b["t"] == t else [b]
    return {"t": t, "c": ca + cb}


def rungs(text):
    instrs = parse_il(text)
    result = []
    st = {"cur": None, "stack": [], "mps": [], "outs": [], "lines": [], "error": False}

    def flush():
        if st["outs"] or st["lines"]:
            result.append({"outputs": st["outs"], "lines": st["lines"], "error": st["error"]})
        st.update(cur=None, stack=[], mps=[], outs=[], lines=[], error=False)

    prev = None
    for r in instrs:
        k = r["kind"]
        if k == "load" and prev == "output":
            flush()
        if k == "standalone":
            flush()
            result.append({"outputs": [{"cond": None, "line": r["line"], "ins": r["ins"], "ops": r["ops"], "note": r["note"]}],
                           "lines": [r["line"]], "error": False})
            prev = k
            continue
        st["lines"].append(r["line"])
        try:
            if k == "load":
                if st["cur"] is not None:
                    st["stack"].append(st["cur"])
                st["cur"] = _leaf(r)
            elif k in ("and", "special"):
                st["cur"] = _join("s", st["cur"], _leaf(r))
            elif k == "or":
                st["cur"] = _join("p", st["cur"], _leaf(r))
            elif k == "anb":
                st["cur"] = _join("s", st["stack"].pop(), st["cur"])
            elif k == "orb":
                st["cur"] = _join("p", st["stack"].pop(), st["cur"])
            elif k == "mps":
                st["mps"].append(st["cur"])
            elif k == "mrd":
                st["cur"] = st["mps"][-1]
            elif k == "mpp":
                st["cur"] = st["mps"].pop()
            else:
                st["outs"].append({"cond": st["cur"], "line": r["line"], "ins": r["ins"], "ops": r["ops"], "note": r["note"]})
        except IndexError:
            st["error"] = True
        prev = k
    flush()
    return result


def devices(text, limit=200):
    seen = []
    for r in parse_il(text):
        for op in r["ops"]:
            u = op.upper()
            if DEV.match(u) and u not in seen:
                seen.append(u)
    return seen[:limit]


def set_note(line, text):
    s = line.strip()
    if not s or s.startswith("//"):
        return line
    indent = line[: len(line) - len(line.lstrip())]
    body = line.strip().split(";", 1)[0].rstrip()
    return f"{indent}{body} ; {text}"


def _cols(header):
    cols = dict(DEFAULT_COLS)
    used = set()
    for i, h in enumerate(header):
        hl = h.strip().lower()
        for k, keys in COL_KEYS:
            if k not in used and any(x in hl for x in keys):
                cols[k] = i
                used.add(k)
                break
    return cols


def read_gx_csv(path):
    raw = Path(path).read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        enc = "utf-16"
    elif raw[:3] == b"\xef\xbb\xbf":
        enc = "utf-8-sig"
    else:
        enc = "latin-1"
        for e in ("utf-8", "cp949", "shift_jis"):
            try:
                raw.decode(e)
                enc = e
                break
            except UnicodeDecodeError:
                pass
    text = raw.decode(enc)
    delim = "\t" if text.count("\t") >= text.count(",") else ","
    quoted = '"' in text[:4000]
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    hi = next((i for i, r in enumerate(rows)
               if len(r) >= 4 and any(k in c.lower() for c in r[:2] for k in ("step", "스텝", "ステップ"))), -1)
    header = rows[hi] if hi >= 0 else DEFAULT_HEADER
    cols = _cols(header) if hi >= 0 else dict(DEFAULT_COLS)

    def g(r, k):
        i = cols.get(k)
        return r[i].strip() if i is not None and i < len(r) else ""

    entries, cur = [], None
    for r in rows[hi + 1:]:
        stmt, ins, dev, note = g(r, "line"), g(r, "ins"), g(r, "dev"), g(r, "note")
        if stmt:
            entries.append({"stmt": stmt})
        if ins:
            if hi < 0 and not MNEMONIC.match(ins):
                raise NotLadder()
            cur = {"ins": ins, "ops": [dev] if dev else [], "note": note}
            entries.append(cur)
        elif cur is not None:
            if dev:
                cur["ops"].append(dev)
            if note:
                cur["note"] = (cur["note"] + " " + note).strip()
    if not any("ins" in e for e in entries):
        raise NotLadder()
    lines = []
    for e in entries:
        if "stmt" in e:
            lines.append("// " + " ".join(e["stmt"].split()))
        else:
            note = " ".join(e["note"].split())
            lines.append(" ".join([e["ins"]] + e["ops"]) + (f" ; {note}" if note else ""))
    meta = {"enc": enc, "delim": delim, "quoted": quoted,
            "preamble": rows[:hi] if hi >= 0 else [], "header": header, "cols": cols}
    return "\n".join(lines), meta


def step_size(ins, ops):
    k = kind(ins)
    if k in ("anb", "orb", "mps", "mrd", "mpp", "special", "standalone"):
        return 1
    if k in ("load", "and", "or") and not CMP.match(ins.upper()):
        return 1
    if ins.upper() in ("OUT", "SET", "RST") and len(ops) == 1:
        return 1
    return 1 + len(ops)


def write_gx_csv(text, path, meta=None):
    m = meta or {}
    enc = m.get("enc", "utf-16")
    if enc == "latin-1":
        enc = "utf-16"
    delim = m.get("delim", "\t")
    quoted = m.get("quoted", True)
    header = m.get("header") or DEFAULT_HEADER
    cols = {**DEFAULT_COLS, **(m.get("cols") or {})}
    pre = m.get("preamble") or []
    n = max(len(header), max(cols.values()) + 1)
    rows, step = [], 0
    for raw in text.split("\n"):
        s = raw.strip()
        if not s:
            continue
        if s.startswith("//"):
            r = [""] * n
            r[cols["line"]] = s[2:].strip()
            rows.append(r)
            continue
        body, _, note = s.partition(";")
        t = body.split()
        if not t:
            continue
        r = [""] * n
        r[cols["step"]] = str(step)
        r[cols["ins"]] = t[0]
        if len(t) > 1:
            r[cols["dev"]] = t[1]
        r[cols["note"]] = note.strip()
        rows.append(r)
        for op in t[2:]:
            r2 = [""] * n
            r2[cols["dev"]] = op
            rows.append(r2)
        step += step_size(t[0], t[1:])
    with open(path, "w", encoding=enc, errors="replace", newline="") as f:
        w = csv.writer(f, delimiter=delim, quoting=csv.QUOTE_ALL if quoted else csv.QUOTE_MINIMAL, lineterminator="\r\n")
        w.writerows(pre)
        w.writerow(header)
        w.writerows(rows)


SAMPLE = """// 컨베이어 운전: 시작 버튼으로 ON, 정지 버튼 또는 생산 완료 시 OFF
LD X0 ; 시작 버튼 PB1
OR Y20 ; 자기유지 접점
ANI X1 ; 정지 버튼 PB2
ANI M10 ; 생산 완료 래치
OUT Y20 ; 컨베이어 모터
// 모터 가동 3초 후 경고등
LD Y20
OUT T0 K30 ; 3초 타이머(100ms 단위)
LD T0
OUT Y21 ; 경고등
// 제품 카운트: 모터 가동 중 센서가 감지할 때마다 1 증가, 10개면 완료
LD X2 ; 제품 감지 센서
AND Y20
OUT C0 K10 ; 10개 카운터
LD C0
MPS
OUT Y22 ; 완료 램프
MPP
ANI X3
SET M10 ; 완료 래치
// 리셋 버튼으로 카운터와 래치 초기화
LD X3 ; 리셋 버튼
RST C0
RST M10
// 생산량 기록과 절반 도달 표시
LDP X2
MOV C0 D0 ; 현재 카운트를 D0에 복사
LD>= D0 K5
OUT Y23 ; 절반 도달 표시
END"""


# ---------- PDF 판독 결과(JSON) → 니모닉 ----------
_MN = {"LD": ("LD", "LDI", "LDP", "LDF", "LDPI", "LDFI"),
       "AND": ("AND", "ANI", "ANDP", "ANDF", "ANDPI", "ANDFI"),
       "OR": ("OR", "ORI", "ORP", "ORF", "ORPI", "ORFI")}
_EDGE_IDX = {("", False): 0, ("", True): 1, ("p", False): 2, ("f", False): 3, ("p", True): 4, ("f", True): 5}
MARK = re.compile(r"^\s*//\s*\[p(\d+)\s+s(\S*)\s+y(\d+)-(\d+)\]")
PAGE_MARK = re.compile(r"^// ===== 페이지 (\d+) =====$", re.M)


def _clean(s):
    return " ".join(str("" if s is None else s).split())


def _norm(e):
    if e is None or e == "" or e == [] or e == {}:
        return None
    if isinstance(e, str):
        return {"dev": e}
    if isinstance(e, list):
        e = {"s": e}
    for k in ("s", "p"):
        if k in e:
            kids = [c for c in (_norm(x) for x in e[k] or []) if c is not None]
            if not kids:
                return None
            if len(kids) == 1:
                return kids[0]
            return {k: kids}
    return e


def _leaf_line(c, base):
    if "cmp" in c:
        return [_line(f"{base}{c['cmp']}", [_clean(o) for o in c.get("ops", [])], c.get("note"))]
    edge = (c.get("edge") or "").lower()[:1]
    edge = edge if edge in ("p", "f") else ""
    ins = _MN[base][_EDGE_IDX[(edge, bool(c.get("neg")))]]
    return [_line(ins, [_clean(c.get("dev"))], c.get("note"))]


def _line(ins, ops, note=None):
    s = " ".join([ins] + [o for o in ops if o])
    note = _clean(note)
    return s + (f" ; {note}" if note else "")


def _gen(e, load):
    e = _norm(e)
    if e is None:
        return []
    if "s" in e:
        out = []
        for i, c in enumerate(e["s"]):
            out += _gen(c, load if i == 0 else False)
        return out
    if "p" in e:
        if not load:
            return _gen(e, True) + ["ANB"]
        out = []
        for i, c in enumerate(e["p"]):
            if i == 0:
                out += _gen(c, True)
            elif "s" not in c and "p" not in c and "special" not in c:
                out += _leaf_line(c, "OR")
            else:
                out += _gen(c, True) + ["ORB"]
        return out
    if "special" in e:
        return [_clean(e["special"]).upper()]
    return _leaf_line(e, "LD" if load else "AND")


def rung_json_to_il(page, data):
    """이미지 인식 AI가 돌려준 {"rungs":[...]} 를 니모닉 줄 목록으로 변환."""
    lines = []
    for r in data.get("rungs", []) or []:
        y = r.get("y") or [0, 0]
        try:
            y0, y1 = int(y[0]), int(y[1])
        except (TypeError, ValueError, IndexError):
            y0, y1 = 0, 0
        stmt = _clean(r.get("statement"))
        if r.get("unsure"):
            stmt = (stmt + " (판독 불확실 — 원본 확인 필요)").strip()
        lines.append(f"// [p{page} s{_clean(r.get('step')) or '-'} y{y0}-{y1}]" + (f" {stmt}" if stmt else ""))
        cond = r.get("cond")
        outs = [o for o in (r.get("outputs") or []) if isinstance(o, dict) and o.get("ins")]
        lines += _gen(cond, True)
        multi = len(outs) > 1 and any(_norm(o.get("cond")) for o in outs)
        for k, o in enumerate(outs):
            if multi:
                lines.append("MPS" if k == 0 else ("MPP" if k == len(outs) - 1 else "MRD"))
            oc = _norm(o.get("cond"))
            if oc:
                lines += _gen(oc, not (_norm(cond) or multi))
            ops = o.get("ops") or []
            if isinstance(ops, str):
                ops = ops.split()
            lines.append(_line(_clean(o["ins"]).upper(), [_clean(x) for x in ops], o.get("note")))
    return lines


def set_page_block(content, page, il_lines):
    """content 안의 '// ===== 페이지 N =====' 블록을 교체하거나 페이지 순서대로 삽입."""
    parts = PAGE_MARK.split(content)
    head, blocks = parts[0], {}
    for i in range(1, len(parts), 2):
        blocks[int(parts[i])] = parts[i + 1].strip("\n")
    blocks[page] = "\n".join(il_lines)
    out = [head.strip("\n")] if head.strip() else []
    for n in sorted(blocks):
        out.append(f"// ===== 페이지 {n} =====")
        if blocks[n]:
            out.append(blocks[n])
    return "\n".join(out)


# ---------- 명령 리스트 형식으로 인쇄된 PDF 텍스트 → 니모닉 ----------
KNOWN_OUT = {"OUT", "SET", "RST", "PLS", "PLF", "MOV", "MOVP", "DMOV", "DMOVP", "BMOV", "FMOV", "INC", "INCP",
             "DEC", "DECP", "ADD", "SUB", "MUL", "DIV", "CJ", "CALL", "RET", "MC", "MCR", "FF", "ZRST", "CMP",
             "BCD", "BIN", "SFT", "WAND", "WOR", "+", "-", "*", "/", "+P", "-P"}
OPERAND = re.compile(r"^(?:K-?\d+|H[0-9A-F]+|E[-0-9.]+|\"[^\"]*\"|"
                     r"(?:SB|SW|[XYBW])[0-9A-F]+(?:Z\d+)?|(?:SM|SD|ZR|[MLFVSDRTCZNPIJ])\d+(?:Z\d+)?|U[0-9A-F]+\\G\d+)$", re.I)


def il_from_text(text):
    """'스텝 명령 디바이스 [코멘트]' 형태의 줄이 충분히 많으면 니모닉으로 변환, 아니면 None."""
    out, hits, last = [], 0, None
    for raw in text.split("\n"):
        t = raw.split()
        if not t:
            continue
        if len(t) >= 2 and t[0].isdigit() and last is not None and OPERAND.match(t[1]) and len(t) <= 4:
            last["ops"].append(t[1])
            if len(t) > 2:
                last["note"] = (last["note"] + " " + " ".join(t[2:])).strip()
            continue
        if len(t) >= 2 and t[0].isdigit() and MNEMONIC.match(t[1]):
            ins = t[1].upper()
            if kind(ins) == "output" and ins not in KNOWN_OUT and not ins.endswith("P"):
                continue
            ops, rest = [], t[2:]
            while rest and OPERAND.match(rest[0]):
                ops.append(rest.pop(0))
            last = {"ins": ins, "ops": ops, "note": " ".join(rest)}
            out.append(last)
            hits += 1
        elif last is not None and len(t) <= 4 and OPERAND.match(t[0]) and not t[0].isdigit():
            last["ops"].append(t[0])
            if len(t) > 1:
                last["note"] = (last["note"] + " " + " ".join(t[1:])).strip()
    if hits < 8:
        return None
    return "\n".join(_line(r["ins"], r["ops"], r["note"]) for r in out)
