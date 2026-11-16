"""AI 코드 해설 6단계 — 작업본: 주석 층 만들기·넣기·빼기·검증, 줄 번호 대응 (순수 함수, AI·화면과 분리).

작업본 = 코드 층(code) + 주석 층(comments: [{id, chunkId, line, text}], line은 코드 층의 줄 번호).
render()가 둘을 합쳐 보이는 코드(shown)와 '코드 줄 → 보이는 줄' 대응표(map)를 만든다. 오버레이 줄 번호는 이 대응표로 옮긴다.
"""
import ast
import io
import re
import tokenize
import unicodedata

PATTERN_KO = {"iterate": "순회", "filter": "필터", "transform": "변환", "accumulate": "누적", "group": "그룹", "sort_search": "정렬·탐색"}
SUPPORT_KO = {"init": "준비", "validate": "검증", "return": "반환", "edge_case": "예외 처리", "setup": "설정"}
STYLES = ("summary", "how", "data")          # 한 줄 요약 / 패턴+방식 / 데이터 변화 예시 포함
MAX_TEXT = 220
EOL_WIDTH = 120       # 줄 끝 주석을 붙인 줄의 최대 너비 (한글 2칸) — 넘으면 줄 위에
EOL_TEXT = 84         # 줄 끝에 붙일 수 있는 주석 길이 (너비) — 길면 줄 위에
EOL_ALIGN = 60        # 이 너비보다 긴 코드 줄은 줄 끝 주석 맞춤 칸 계산에서 뺌


def _one_line(s):
    return " ".join(str(s or "").split())


def _no_ids(s):
    """분석 문장 속 청크 id 표시 '누적(c3)' → '누적' (코드 주석에는 의미 없음)"""
    return re.sub(r"\s*\(c\d+(\s*,\s*c\d+)*\)", "", s)


def label_of(c):
    return PATTERN_KO.get(c.get("pattern"), c.get("pattern")) if c.get("kind") == "pattern" else SUPPORT_KO.get(c.get("supportType"), "보조")


def comment_text(c, style="how", level="beginner"):
    """청크 분석 → 주석 한 줄 (AI 호출 없음). 초급은 '왜'(역할)까지, 고급은 핵심만"""
    lb, title, how, role, data = (label_of(c), *(_no_ids(_one_line(c.get(k))) for k in ("title", "how", "role", "dataChange")))
    if level == "beginner":
        body = {"summary": f"{title} — {role}", "how": f"{title}: {how} — 왜: {role}", "data": f"{title}: {how} — 왜: {role}"}[style]
    elif level == "advanced":
        body = {"summary": title, "how": how, "data": how}[style]
    else:
        body = {"summary": title, "how": f"{title}: {how}", "data": f"{title}: {how}"}[style]
    if style == "data" and data:
        body += f" (예: {data})"
    t = f"[{lb}] {body}"
    return t if len(t) <= MAX_TEXT else t[:MAX_TEXT - 1] + "…"


def comment_items(chunks, style="how", level="beginner"):
    """모든 청크의 주석 후보 [{chunkId, line, text, label, title}] — 시작 줄 순, 같은 줄이면 바깥 청크 먼저"""
    by = {c["id"]: c for c in chunks}

    def depth(c):
        d, p = 0, c
        while p.get("parentId") and d < 8:
            p = by.get(p["parentId"], {})
            d += 1
        return d
    out = [{"chunkId": c["id"], "line": c["startLine"], "text": comment_text(c, style, level), "label": label_of(c), "title": c.get("title", "")}
           for c in sorted(chunks, key=lambda c: (c["startLine"], depth(c)))]
    return out


def _indent_for(lines, i):
    """i번째(0부터) 줄의 들여쓰기 — 빈 줄이면 다음 내용 있는 줄을 따른다"""
    for j in range(i, len(lines)):
        if lines[j].strip():
            s = lines[j]
            return s[:len(s) - len(s.lstrip())]
    return ""


def comment_line(indent, text, syntax):
    pre, post = syntax
    t = _one_line(text)
    if post:                                         # 블록 주석 안에 닫는 기호가 들어가면 주석이 깨짐
        t = t.replace(post, post[0] + " " + post[1:])
    return f"{indent}{pre} {t}" + (f" {post}" if post else "")


def _w(s):
    """화면 너비 (한글·전각 2칸)"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _open_lines(code):
    """줄 끝이 여러 줄 문자열 안에 걸린 줄 (그 뒤에 # 를 붙이면 문자열이 되어 버림) — 파이썬처럼 읽힐 때만"""
    out = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.STRING and tok.end[0] > tok.start[0]:
                out.update(range(tok.start[0], tok.end[0]))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return out


def _eol_plan(lines, comments, syntax):
    """pos 'auto' 주석 중 줄 끝에 붙일 것 → {주석 id: 맞춤 칸}. 짧고, 줄이 너무 길지 않고, 이미 주석·역슬래시 이어쓰기·여러 줄 문자열이 없는 줄만.
    한 줄에 하나만, 연달아 붙은 줄끼리는 같은 칸에 맞춘다"""
    pre, post = syntax
    if post:
        return {}
    opened = _open_lines("\n".join(lines)) if pre == "#" else set()
    used, cand = set(), {}
    for c in comments:
        if c.get("pos") != "auto":
            continue
        n = int(c["line"])
        if not 1 <= n <= len(lines) or n in used:
            continue
        line, t = lines[n - 1], _one_line(c["text"])
        if (not line.strip() or pre in line or line.rstrip().endswith("\\") or n in opened
                or _w(t) > EOL_TEXT or _w(line.rstrip()) + 4 + _w(t) > EOL_WIDTH):
            continue
        used.add(n)
        cand[n] = c
    plan, group = {}, []

    def flush():
        ws = [_w(lines[n - 1].rstrip()) for n in group if _w(lines[n - 1].rstrip()) <= EOL_ALIGN]
        col = (max(ws) if ws else 0) + 2
        for n in group:
            c, w = cand[n], _w(lines[n - 1].rstrip())
            plan[c.get("id") or id(c)] = col if w < col and col + 2 + _w(_one_line(c["text"])) <= EOL_WIDTH else w + 2
        group.clear()
    for n in sorted(cand):
        if group and n != group[-1] + 1:
            flush()
        group.append(n)
    if group:
        flush()
    return plan


def render(code, comments, syntax):
    """코드 층 + 주석 층 → {shown, map(1-based: 코드 줄 n → 보이는 줄), commentLines(보이는 줄 번호), placed([{id, shownLine, eol}]), eol({보이는 줄: 붙인 글}), skipped}
    주석은 그 줄 위에 같은 들여쓰기로, pos 'auto'이고 짧으면 그 줄 끝(오른쪽)에"""
    lines = code.split("\n")
    at = {}
    for k, c in enumerate(comments):
        at.setdefault(int(c["line"]), []).append((k, c))
    plan = _eol_plan(lines, comments, syntax)
    out, mp, cl, placed, skipped, eol = [], [0] * (len(lines) + 1), [], [], [], {}
    for n, line in enumerate(lines, 1):
        tail = ""
        for k, c in at.get(n, []):
            col = plan.get(c.get("id") or id(c))
            if col is not None:                          # 줄 끝(오른쪽)에
                pre, _ = syntax
                tail = " " * max(2, col - _w(line)) + f"{pre} {_one_line(c['text'])}"
                continue
            prev = lines[n - 2] if n >= 2 else ""
            if prev.rstrip().endswith("\\"):            # 줄 이어쓰기 중간에는 주석 줄을 넣을 수 없다
                skipped.append({"id": c.get("id"), "reason": "줄 이어쓰기(\\) 바로 다음 줄이라 주석을 넣을 수 없습니다"})
                continue
            out.append(comment_line(_indent_for(lines, n - 1), c["text"], syntax))
            cl.append(len(out))
            placed.append({"id": c.get("id"), "chunkId": c.get("chunkId"), "shownLine": len(out)})
        out.append(line + tail)
        mp[n] = len(out)
        if tail:
            eol[len(out)] = tail
            c = next(c for _, c in at[n] if plan.get(c.get("id") or id(c)) is not None)
            placed.append({"id": c.get("id"), "chunkId": c.get("chunkId"), "shownLine": len(out), "eol": True})
    for ln in at:
        if not 1 <= ln <= len(lines):
            skipped.extend({"id": c.get("id"), "reason": f"없는 줄({ln})"} for _, c in at[ln])
    return {"shown": "\n".join(out), "map": mp, "commentLines": cl, "placed": placed, "skipped": skipped, "eol": eol}


def strip(shown, comment_lines, eol=None):
    """보이는 코드에서 주석 줄(번호 목록)을 빼고 줄 끝에 붙인 주석(eol: {보이는 줄: 붙인 글})을 떼면 코드 층"""
    drop, eol = set(comment_lines), {int(k): v for k, v in (eol or {}).items()}
    return "\n".join((l[:-len(eol[i])] if i in eol and l.endswith(eol[i]) else l)
                     for i, l in enumerate(shown.split("\n"), 1) if i not in drop)


def verify(code, comments, syntax, lang=""):
    """주석을 넣은 결과가 안전한지: 주석 줄을 빼면 코드와 글자 하나까지 같아야 하고, 파이썬이면 여전히 문법이 맞아야 한다.
    반환: (render 결과 | None, 오류 문자열)"""
    r = render(code, comments, syntax)
    if strip(r["shown"], r["commentLines"], r["eol"]) != code:
        return None, "주석을 빼면 원래 코드와 달라집니다 — 적용하지 않았습니다"
    if (lang or "").lower() in ("python", "py"):
        try:
            ast.parse(code)
        except SyntaxError:
            return r, ""                                  # 원래부터 문법이 안 맞으면(노트북 등) 비교하지 않음
        try:
            after = ast.parse(r["shown"])
        except SyntaxError as e:
            return None, f"주석을 넣으면 파이썬 문법이 깨집니다 (L{e.lineno}) — 적용하지 않았습니다"
        if ast.dump(after) != ast.dump(ast.parse(code)):   # 주석은 AST에 안 남는다 → 다르면 문자열 안 등에 끼어든 것
            return None, "주석이 여러 줄 문자열 같은 코드 안쪽에 들어가 동작이 바뀝니다 — 적용하지 않았습니다"
    return r, ""


def remap_chunks(chunks, mp):
    """코드 층 줄 번호의 청크 → 보이는 코드 줄 번호 (주석 줄은 청크 바깥, 시작 줄 위)"""
    out = []
    for c in chunks:
        c = dict(c)
        if 0 < c["startLine"] < len(mp) and 0 < c["endLine"] < len(mp):
            c["startLine"], c["endLine"] = mp[c["startLine"]], mp[c["endLine"]]
        out.append(c)
    return out


# ---------------------------------------------------------------- 옵션 B: 코드 수정 덩어리(edit) 검증·적용
def validate_edits(code, edits):
    """AI가 낸 수정 덩어리 [{startLine, endLine, replacement, reason, behaviorChange}] 검증 → (정리된 목록, 오류)"""
    n = len(code.split("\n"))
    lines = code.split("\n")
    out, errs = [], []
    if not isinstance(edits, list):
        return [], ["edits: 목록이어야 합니다"]
    for i, e in enumerate(edits):
        p = f"edits[{i}]"
        if not isinstance(e, dict):
            errs.append(f"{p}: 객체여야 합니다")
            continue
        s, t, rep = e.get("startLine"), e.get("endLine"), e.get("replacement")
        if isinstance(s, bool) or isinstance(t, bool) or not isinstance(s, int) or not isinstance(t, int):
            errs.append(f"{p}: startLine·endLine은 정수여야 합니다")
            continue
        if not 1 <= s <= t <= n:
            errs.append(f"{p}: 줄 범위 {s}~{t}가 코드 범위(1~{n})를 벗어났거나 거꾸로입니다")
            continue
        if not isinstance(rep, str):
            errs.append(f"{p}.replacement: 문자열이어야 합니다")
            continue
        rep = rep.replace("\r\n", "\n").rstrip("\n")
        if rep == "\n".join(lines[s - 1:t]):
            continue                                       # 바뀌는 게 없는 덩어리는 버림
        out.append({"id": f"e{len(out) + 1}", "startLine": s, "endLine": t, "replacement": rep,
                    "reason": _one_line(e.get("reason")) or "(이유 없음)", "behaviorChange": bool(e.get("behaviorChange"))})
    out.sort(key=lambda e: e["startLine"])
    for a, b in zip(out, out[1:]):
        if b["startLine"] <= a["endLine"]:
            errs.append(f"edits: 줄 {a['startLine']}~{a['endLine']}와 {b['startLine']}~{b['endLine']}를 두 덩어리가 겹쳐 고칩니다")
    return out, errs


def apply_edits(code, edits):
    """고른 수정 덩어리만 적용 → {code, map(옛 줄 n → 새 줄, 바뀐 범위 안 줄은 0, 단 범위 첫 줄은 새 범위 첫 줄)}"""
    lines = code.split("\n")
    out, mp = [], [0] * (len(lines) + 1)
    es = sorted(edits, key=lambda e: e["startLine"])
    k, n = 0, 1
    while n <= len(lines):
        if k < len(es) and es[k]["startLine"] == n:
            e = es[k]
            rep = e["replacement"].split("\n") if e["replacement"] != "" else []
            mp[n] = len(out) + 1 if rep else 0              # 범위 첫 줄에 달린 주석은 바뀐 코드 첫 줄로 따라감
            out.extend(rep)
            n = e["endLine"] + 1
            k += 1
            continue
        out.append(lines[n - 1])
        mp[n] = len(out)
        n += 1
    return {"code": "\n".join(out), "map": mp}


def edit_diff(code, e):
    """한 덩어리의 diff 줄 [['-', 원래 줄], ['+', 새 줄]] (앞뒤 문맥 1줄씩 ' ')"""
    lines = code.split("\n")
    s, t = e["startLine"], e["endLine"]
    d = [[" ", lines[s - 2]]] if s >= 2 else []
    d += [["-", l] for l in lines[s - 1:t]]
    d += [["+", l] for l in (e["replacement"].split("\n") if e["replacement"] != "" else [])]
    if t < len(lines):
        d.append([" ", lines[t]])
    return d


def syntax_error(code, lang="python"):
    """파이썬이면 문법 검사 — 오류 문장 또는 ''"""
    if (lang or "").lower() not in ("python", "py"):
        return ""
    try:
        ast.parse(code)
    except SyntaxError as e:
        return f"L{e.lineno}: {e.msg}"
    return ""


def remap_comments(comments, mp):
    """코드 수정으로 줄이 옮겨진 뒤 주석 층 따라가기 → (남은 주석, 빠진 주석 수)"""
    keep, lost = [], 0
    for c in comments:
        n = int(c["line"])
        if 0 < n < len(mp) and mp[n]:
            keep.append({**c, "line": mp[n]})
        else:
            lost += 1
    return keep, lost


def count_hunks(a, b):
    """두 코드가 다른 곳(덩어리) 수"""
    import difflib
    return sum(1 for op in difflib.SequenceMatcher(None, a.split("\n"), b.split("\n"), autojunk=False).get_opcodes() if op[0] != "equal")
