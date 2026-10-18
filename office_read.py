"""엑셀(.xlsx/.xlsm)·워드(.docx) 읽기 전용 — 표준 라이브러리만 (파일은 XML을 묶은 zip).
코드 화면에 보여 줄 텍스트(줄 번호로 AI가 가리킬 수 있게)와, 미리보기 카드용 구조 요약을 만든다. 쓰기는 하지 않는다.
  read_xlsx(path) → {"sheets": [{name, rows, nrows, ncols, formulas, merged, cut}]}
  xlsx_text(path) / docx_text(path) → 코드 화면용 텍스트
  office_preview(path) → data_preview와 같은 모양의 dict
"""
import datetime
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

EXTS = (".xlsx", ".xlsm", ".docx", ".docm")
OLD = {".xls": "엑셀 97-2003(.xls)", ".doc": "워드 97-2003(.doc)"}
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
      "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
W = "{%s}" % NS["w"]
MAX_ROWS, MAX_COLS, MAX_CELL = 2000, 60, 200     # 화면에 보일 한 시트의 행·열, 셀 글자 수


class OfficeError(Exception):
    pass


def kind(path):
    e = Path(path).suffix.lower()
    return "xlsx" if e in (".xlsx", ".xlsm") else "docx" if e in (".docx", ".docm") else None


def old_format_msg(path):
    e = Path(path).suffix.lower()
    return (f"{OLD[e]} 형식은 읽을 수 없습니다 — 엑셀·워드에서 열어 "
            f"'{'.xlsx' if e == '.xls' else '.docx'}'로 다른 이름으로 저장한 뒤 여세요.") if e in OLD else ""


def _zip(path):
    try:
        return zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise OfficeError("엑셀·워드 파일 형식이 아니거나 손상되었습니다 (암호가 걸린 파일도 열 수 없습니다).")


def col_name(i):
    """0 → A, 25 → Z, 26 → AA"""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _col_index(ref):
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _date_styles(z):
    """셀 스타일 번호 → 'date' | 'time' (숫자로 저장된 날짜·시각을 그렇게 보이게)"""
    try:
        root = ET.fromstring(z.read("xl/styles.xml"))
    except KeyError:
        return {}
    custom = {int(f.get("numFmtId")): f.get("formatCode", "") for f in root.iter("{%s}numFmt" % NS["m"])}
    out = {}
    xfs = root.find("m:cellXfs", NS)
    for i, xf in enumerate(xfs if xfs is not None else []):
        fid = int(xf.get("numFmtId", 0))
        if fid in (14, 15, 16, 17, 22):
            out[i] = "date"
        elif fid in (18, 19, 20, 21, 45, 46, 47):
            out[i] = "time"
        elif fid in custom:
            code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", custom[fid]).lower().split(";")[0]
            if re.search(r"[yd]", code) or (re.search(r"m", code) and not re.search(r"[hs]", code)):
                out[i] = "date"
            elif re.search(r"[hs]", code):
                out[i] = "time"
    return out


def _as_date(v, how, date1904=False):
    try:
        d = float(v)
    except ValueError:
        return v
    base = datetime.datetime(1904, 1, 1) if date1904 else datetime.datetime(1899, 12, 30)
    dt = base + datetime.timedelta(days=d)
    if how == "time" and d < 1:
        return dt.strftime("%H:%M:%S")
    return dt.strftime("%Y-%m-%d") if dt.time() == datetime.time(0) else dt.strftime("%Y-%m-%d %H:%M:%S")


def _num(v):
    try:
        f = float(v)
    except ValueError:
        return v
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return repr(round(f, 10)).rstrip("0").rstrip(".") if "e" not in repr(f) else repr(f)


def read_xlsx(path, max_rows=MAX_ROWS, max_cols=MAX_COLS):
    z = _zip(path)
    with z:
        try:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
        except KeyError:
            raise OfficeError("엑셀 통합 문서(xl/workbook.xml)가 없습니다.")
        pr = wb.find("m:workbookPr", NS)
        d1904 = pr is not None and pr.get("date1904") in ("1", "true")
        rels = {}
        try:
            for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")).findall("pr:Relationship", NS):
                t = r.get("Target").lstrip("/")
                rels[r.get("Id")] = t if t.startswith("xl/") else "xl/" + t
        except KeyError:
            pass
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
        dates = _date_styles(z)
        sheets = []
        for sh in wb.findall("m:sheets/m:sheet", NS):
            name, rid = sh.get("name"), sh.get("{%s}id" % NS["r"])
            target = rels.get(rid)
            if not target or target not in z.namelist():
                continue
            rows, formulas, merged, cut, nrows, ncols = {}, [], [], False, 0, 0
            with z.open(target) as f:
                for _ev, el in ET.iterparse(f):
                    tag = el.tag.split("}")[1]
                    if tag == "c":
                        ref = el.get("r") or ""
                        m = re.match(r"([A-Z]+)(\d+)", ref)
                        if not m:
                            el.clear()
                            continue
                        ci, ri = _col_index(m.group(1)), int(m.group(2))
                        t, v, fe = el.get("t"), el.find("m:v", NS), el.find("m:f", NS)
                        val = v.text if v is not None and v.text is not None else ""
                        if t == "s" and val:
                            val = shared[int(val)] if int(val) < len(shared) else ""
                        elif t == "inlineStr":
                            val = "".join(x.text or "" for x in el.iter("{%s}t" % NS["m"]))
                        elif t == "b":
                            val = "TRUE" if val == "1" else "FALSE"
                        elif t in (None, "n") and val:
                            how = dates.get(int(el.get("s", 0)))
                            val = _as_date(val, how, d1904) if how else _num(val)
                        if val != "" or fe is not None:
                            nrows, ncols = max(nrows, ri), max(ncols, ci + 1)
                            if ri <= max_rows and ci < max_cols:
                                rows.setdefault(ri, {})[ci] = val if val != "" or fe is None or not fe.text else "=" + fe.text   # 계산 결과가 저장 안 된 수식은 수식 그대로
                            else:
                                cut = True
                            if fe is not None and fe.text and len(formulas) < 300:
                                formulas.append((ref, "=" + fe.text, val))
                        el.clear()
                    elif tag == "mergeCell" and len(merged) < 200:
                        merged.append(el.get("ref"))
                    elif tag == "row":
                        el.clear()
            sheets.append({"name": name, "rows": rows, "nrows": nrows, "ncols": ncols, "formulas": formulas, "merged": merged, "cut": cut})
        return {"sheets": sheets}


def _cell(v):
    v = str(v).replace("\r\n", "\n").replace("\n", "⏎").replace("\t", " ")
    return v if len(v) <= MAX_CELL else v[:MAX_CELL - 1] + "…"


def xlsx_text(path):
    """시트마다: 제목 줄, 열 머리(A B C), 행 번호 | 값 | 값 … (빈 행은 건너뜀), 아래에 수식·병합 셀 목록"""
    wb = read_xlsx(path)
    out = [f"# 엑셀 파일 (읽기 전용): {Path(path).name} — 시트 {len(wb['sheets'])}개"]
    for s in wb["sheets"]:
        out += ["", f"## 시트: {s['name']}  ({s['nrows']}행 × {s['ncols']}열)"]
        if not s["rows"]:
            out.append("(빈 시트)")
            continue
        nc = min(s["ncols"], MAX_COLS)
        grid = {r: [_cell(cells.get(c, "")) for c in range(nc)] for r, cells in s["rows"].items()}
        width = [max([len(col_name(c))] + [_w(g[c]) for g in grid.values()][:400]) for c in range(nc)]
        width = [min(w, 40) for w in width]
        rw = len(str(max(grid)))
        out.append((" " * rw + " | " + " | ".join(_pad(col_name(c), width[c]) for c in range(nc))).rstrip())
        for r in sorted(grid):
            out.append(str(r).rjust(rw) + " | " + " | ".join(_pad(v, width[c]) for c, v in enumerate(grid[r])).rstrip())
        if s["cut"]:
            out.append(f"(… 앞 {MAX_ROWS}행·{MAX_COLS}열까지만 보여 줍니다 — 전체 {s['nrows']}행 × {s['ncols']}열)")
        if s["formulas"]:
            out += ["", f"수식 {len(s['formulas'])}개:"] + [f"  {ref} {f}  → {v if v != '' else '(계산 결과가 파일에 없음 — 엑셀에서 열어 저장하면 생김)'}" for ref, f, v in s["formulas"]]
        if s["merged"]:
            out.append("병합 셀: " + ", ".join(s["merged"][:60]))
    return "\n".join(out) + "\n"


def _w(s):
    """고정폭 글꼴에서 한글·한자는 두 칸"""
    return sum(2 if ord(ch) > 0x1100 and not 0x2000 <= ord(ch) < 0x2100 else 1 for ch in s)


def _pad(s, w):
    return s + " " * max(0, w - _w(s))


def _para_text(p):
    out = []
    for el in p.iter():
        t = el.tag
        if t == W + "t":
            out.append(el.text or "")
        elif t == W + "tab":
            out.append("\t")
        elif t in (W + "br", W + "cr"):
            out.append(" ⏎ ")
    return "".join(out)


def docx_text(path):
    """문단 한 줄씩 — 제목은 #, 목록은 -, 표는 | 칸 | 칸 |"""
    z = _zip(path)
    with z:
        try:
            root = ET.fromstring(z.read("word/document.xml"))
        except KeyError:
            raise OfficeError("워드 본문(word/document.xml)이 없습니다.")
    body = root.find("w:body", NS)
    out = [f"# 워드 문서 (읽기 전용): {Path(path).name}", ""]
    def blocks(parent):                                    # 콘텐츠 컨트롤(w:sdt) 안의 문단·표도 꺼냄
        for el in list(parent if parent is not None else []):
            if el.tag == W + "sdt":
                yield from blocks(el.find("w:sdtContent", NS))
            else:
                yield el
    for el in blocks(body):
        if el.tag == W + "p":
            txt = _para_text(el).rstrip()
            ps = el.find("w:pPr/w:pStyle", NS)
            style = (ps.get(W + "val") or "") if ps is not None else ""
            m = re.match(r"(?i)(?:heading|제목)\s*(\d)", style)
            if style.lower() == "title":
                txt = "# " + txt if txt else txt
            elif m and txt:
                txt = "#" * min(6, int(m.group(1)) + 1) + " " + txt
            elif txt and (el.find("w:pPr/w:numPr", NS) is not None or re.match(r"(?i)list|목록", style)):
                lvl = el.find("w:pPr/w:numPr/w:ilvl", NS)
                txt = "  " * int(lvl.get(W + "val", 0) if lvl is not None else 0) + "- " + txt
            out.append(txt)
        elif el.tag == W + "tbl":
            rows = el.findall("w:tr", NS)
            out.append(f"[표 {len(rows)}행]")
            for i, tr in enumerate(rows):
                cells = [" ".join(_para_text(p).strip() for p in tc.findall(".//w:p", NS)).strip() for tc in tr.findall("w:tc", NS)]
                out.append("| " + " | ".join(_cell(c) for c in cells) + " |")
                if i == 0 and len(rows) > 1:
                    out.append("|" + "|".join("---" for _ in cells) + "|")
            out.append("")
    while len(out) > 2 and not out[-1]:
        out.pop()
    # 빈 문단이 여러 개 이어지면 하나로
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out))
    return text + "\n"


def office_text(path):
    k = kind(path)
    if k == "xlsx":
        return xlsx_text(path)
    if k == "docx":
        return docx_text(path)
    raise OfficeError(old_format_msg(path) or "엑셀(.xlsx)·워드(.docx) 파일이 아닙니다.")


def office_preview(path, max_lines=80):
    """미리보기 카드용 — data_preview와 같은 모양: size, ext, total, preview, truncated, summary, keys"""
    p = Path(path)
    k = kind(p)
    size = p.stat().st_size
    if k == "xlsx":
        wb = read_xlsx(p, max_rows=300)
        parts, keys = [], []
        for s in wb["sheets"]:
            head = [str(v) for _c, v in sorted(s["rows"].get(min(s["rows"]), {}).items())] if s["rows"] else []
            parts.append(f"{s['name']}({s['nrows']}행×{s['ncols']}열{': ' + ', '.join(head[:12]) if head else ''})")
            keys += [s["name"]] + head[:60]
        summary = f"시트 {len(wb['sheets'])}개 — " + "; ".join(parts[:12])
        text = xlsx_text(p)
    elif k == "docx":
        text = docx_text(p)
        heads = [l.lstrip("# ").strip() for l in text.split("\n")[1:] if l.startswith("#")]
        nt = text.count("[표 ")
        summary = f"문단 {sum(1 for l in text.split(chr(10))[2:] if l.strip() and not l.startswith('|'))}개 · 표 {nt}개" + \
                  (f" · 제목: {', '.join(heads[:12])}" if heads else "")
        keys = heads[:100]
    else:
        raise OfficeError(old_format_msg(p) or "엑셀·워드 파일이 아닙니다.")
    lines = text.split("\n")
    keys = [x for x in dict.fromkeys(str(x) for x in keys) if len(x) >= 2]
    return {"size": size, "ext": p.suffix.lower().lstrip("."), "total": len(lines), "preview": "\n".join(lines[:max_lines]),
            "truncated": len(lines) > max_lines, "summary": summary[:1500], "keys": keys[:300]}
