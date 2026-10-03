"""GX Works2 래더 인쇄 PDF(벡터 도면)를 기하 분석해 렁 구조로 변환.

선·곡선·글자 좌표만 사용하고 AI는 쓰지 않는다.
- 접점: 같은 높이의 짧은 세로선 두 개(사이에 사선이면 b접점, 세로선+화살촉이면 펄스)
- 코일: '(' ')' 곡선 쌍, 명령 박스: '[' ']' (세로선 + 위아래 짧은 가로 틱)
- 배선: 가로선과 병렬 세로선을 도체로 보고 맞닿은 것끼리 같은 노드로 묶음
- 렁 조건: 왼쪽 모선 → 출력 노드까지의 그래프를 직렬·병렬로 축약
반환 형식은 ladder.rung_json_to_il()이 받는 {"rungs":[...]}와 같다.
"""
from collections import defaultdict

TOL = 0.7
CMP_OPS = {"=", "<>", "<", ">", "<=", ">=", "D=", "D<>", "D<", "D>", "D<=", "D>="}


class UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _pt_seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def _touch(a, b, tol=TOL):
    for (px, py) in (a[:2], a[2:4]):
        if _pt_seg_dist(px, py, *b[:4]) < tol:
            return True
    for (px, py) in (b[:2], b[2:4]):
        if _pt_seg_dist(px, py, *a[:4]) < tol:
            return True
    return False


def _segments(page):
    """(x1,y1,x2,y2) 목록. y는 위에서부터. 곡선은 따로."""
    segs, curves = [], []
    for obj in list(page.lines) + list(page.curves):
        pts = obj.get("pts") or []
        path = obj.get("path") or []
        if obj["object_type"] == "curve" and any(cmd[0] == "c" for cmd in path):
            pts, cur = [], None
            for cmd in path:
                if cmd[0] in ("m", "l"):
                    cur = cmd[1]
                    pts.append(cur)
                elif cmd[0] == "c" and cur is not None:
                    (x1, y1), (x2, y2), (x3, y3) = cmd[1], cmd[2], cmd[3]
                    for k in range(1, 9):
                        t = k / 8
                        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
                        pts.append((a * cur[0] + b * x1 + c * x2 + d * x3, a * cur[1] + b * y1 + c * y2 + d * y3))
                    cur = (x3, y3)
        if len(pts) < 2:
            continue
        if obj["object_type"] == "curve" and len(pts) > 2:
            xs = [p[0] for p in pts]
            straight = all(abs(p[1] - pts[0][1]) < 0.3 for p in pts) or all(abs(p[0] - pts[0][0]) < 0.3 for p in pts)
            if not straight:
                curves.append(pts)
                continue
            pts = [(min(xs), pts[0][1]), (max(xs), pts[-1][1])] if all(abs(p[1] - pts[0][1]) < 0.3 for p in pts) \
                else [(pts[0][0], min(p[1] for p in pts)), (pts[0][0], max(p[1] for p in pts))]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            segs.append((float(x1), float(y1), float(x2), float(y2)))
    return segs, curves


def _kind(s):
    x1, y1, x2, y2 = s
    if abs(y1 - y2) < 0.3 and abs(x1 - x2) >= 0.3:
        return "H"
    if abs(x1 - x2) < 0.3 and abs(y1 - y2) >= 0.3:
        return "V"
    if abs(x1 - x2) < 0.3 and abs(y1 - y2) < 0.3:
        return "P"
    return "D"


def _norm_seg(s):
    x1, y1, x2, y2 = s
    k = _kind(s)
    if k == "H" and x1 > x2:
        return (x2, y2, x1, y1)
    if k == "V" and y1 > y2:
        return (x2, y2, x1, y1)
    return s


def _merge_cmp(tokens):
    """'>=' 처럼 기호가 쪼개져 나온 경우 합치기."""
    out = []
    for t in tokens:
        if out and out[-1] in ("<", ">", "D<", "D>") and t in ("=", ">"):
            out[-1] += t
        else:
            out.append(t)
    return out


def parse_page(page):
    """pdfplumber Page → {"rungs":[...]} 또는 None(래더 도면이 아님)."""
    raw, curves = _segments(page)
    segs = [_norm_seg(s) for s in raw if _kind(s) != "P"]
    H = [s for s in segs if _kind(s) == "H"]
    V = [s for s in segs if _kind(s) == "V"]
    D = [s for s in segs if _kind(s) == "D"]
    if not H or not V:
        return None

    # --- 모선: 세로선 총길이가 긴 x 위치의 가장 왼쪽/오른쪽
    vx = defaultdict(float)
    for s in V:
        vx[round(s[0], 1)] += s[3] - s[1]
    longest = max(vx.values())
    rails = sorted(x for x, L in vx.items() if L >= 0.4 * longest)
    if len(rails) < 2 or longest < 40:
        return None
    LX, RX = rails[0], rails[-1]
    rail_segs = [s for s in V if abs(s[0] - LX) < TOL or abs(s[0] - RX) < TOL]
    ytop = min(s[1] for s in rail_segs)
    ybot = max(s[3] for s in rail_segs)
    inside = lambda s: LX - TOL <= min(s[0], s[2]) and max(s[0], s[2]) <= RX + TOL and ytop - TOL <= min(s[1], s[3]) <= ybot + TOL
    H = [s for s in H if inside(s)]
    V = [s for s in V if inside(s) and not (abs(s[0] - LX) < TOL or abs(s[0] - RX) < TOL)]
    D = [s for s in D if inside(s)]

    shortV = [s for s in V if s[3] - s[1] < 25]
    if not shortV:
        return None
    hs = sorted(s[3] - s[1] for s in shortV)
    barh = hs[len(hs) // 2]

    # --- 괄호 '[' ']' : 짧은 세로선 + 양 끝 짧은 가로 틱
    ticks = [s for s in H if s[2] - s[0] < 0.5 * barh]
    brackets, bracket_ids = [], set()
    for i, v in enumerate(shortV):
        side = []
        for t in ticks:
            for (ty) in (v[1], v[3]):
                if abs(t[1] - ty) < TOL:
                    if abs(t[0] - v[0]) < TOL:
                        side.append(1)
                    elif abs(t[2] - v[0]) < TOL:
                        side.append(-1)
        if len(side) >= 2 and len(set(side)) == 1:
            brackets.append({"x": v[0], "y": (v[1] + v[3]) / 2, "dir": side[0], "seg": v})
            bracket_ids.add(i)
    wires_h = [s for s in H if s not in ticks]

    # --- 접점: 같은 높이 짧은 세로선 쌍
    bars = [v for i, v in enumerate(shortV) if i not in bracket_ids and v[3] - v[1] < 1.6 * barh]
    bars.sort(key=lambda s: (round((s[1] + s[3]) / 2, 0), s[0]))
    contacts, used_bars = [], set()
    for i, a in enumerate(bars):
        if i in used_bars:
            continue
        for j in range(i + 1, len(bars)):
            b = bars[j]
            if j in used_bars:
                continue
            if abs(a[1] - b[1]) < TOL and abs(a[3] - b[3]) < TOL and 1.0 < b[0] - a[0] < 1.2 * barh:
                mx = 0.45 * barh
                inner = lambda s: a[0] - mx < min(s[0], s[2]) and max(s[0], s[2]) < b[0] + mx and a[1] - TOL <= min(s[1], s[3]) and max(s[1], s[3]) <= a[3] + TOL
                diag = [s for s in D if inner(s)]
                mids = [s for s in shortV if inner(s) and a[0] + TOL < s[0] < b[0] - TOL]
                long_diag = [s for s in diag if ((s[2] - s[0]) ** 2 + (s[3] - s[1]) ** 2) ** 0.5 > 0.6 * barh]
                edge = ""
                if mids:
                    m = mids[0]
                    heads = [s for s in diag if s not in long_diag]
                    tip_top = sum(1 for s in heads if min(abs(s[1] - m[1]), abs(s[3] - m[1])) < TOL)
                    tip_bot = sum(1 for s in heads if min(abs(s[1] - m[3]), abs(s[3] - m[3])) < TOL)
                    edge = "p" if tip_top >= tip_bot else "f"
                contacts.append({"l": a, "r": b, "y": (a[1] + a[3]) / 2, "cx": (a[0] + b[0]) / 2,
                                 "neg": bool(long_diag), "edge": edge, "inner": diag + mids})
                used_bars.update((i, j))
                break
    inner_ids = {id(s) for c in contacts for s in c["inner"]}

    # --- 곡선 괄호 '(' ')'
    parens = []
    for pts in curves:
        ys = [p[1] for p in pts]
        if not (0.5 * barh < max(ys) - min(ys) < 2 * barh):
            continue
        xs = [p[0] for p in pts]
        mid_x = pts[len(pts) // 2][0]
        side = 1 if mid_x < (xs[0] + xs[-1]) / 2 else -1
        x_attach = min(xs) if side == 1 else max(xs)
        y = (min(ys) + max(ys)) / 2
        parens.append({"x": x_attach, "y": y, "dir": side, "seg": (x_attach, min(ys), x_attach, max(ys))})

    # --- 도체(배선)와 노드
    conductors = wires_h + [s for s in V if id(s) not in inner_ids] + [p["seg"] for p in parens] + [b["seg"] for b in brackets] \
        + ticks
    cond_ids = list(range(len(conductors)))
    uf = UF()
    grid = defaultdict(list)
    G = 8.0
    for i, s in enumerate(conductors):
        for gx in range(int(min(s[0], s[2]) // G) - 1, int(max(s[0], s[2]) // G) + 2):
            for gy in range(int(min(s[1], s[3]) // G) - 1, int(max(s[1], s[3]) // G) + 2):
                grid[(gx, gy)].append(i)
    for cell in grid.values():
        for a in range(len(cell)):
            for b in range(a + 1, len(cell)):
                i, j = cell[a], cell[b]
                if uf.find(i) != uf.find(j) and _touch(conductors[i], conductors[j]):
                    uf.union(i, j)
    # 접점 막대는 도체로 넣지 않았으므로, 막대에 닿는 배선을 찾아 노드로 사용
    def node_at(x, y):
        best, bd = None, 1e9
        for i in cond_ids:
            d = _pt_seg_dist(x, y, *conductors[i][:4])
            if d < bd:
                best, bd = i, d
        return uf.find(best) if bd < TOL * 2 else ("float", round(x, 1), round(y, 1))

    on_left = set()
    for i, s in enumerate(conductors):
        if _kind(s) == "H" and abs(s[0] - LX) < TOL:
            on_left.add(uf.find(i))
    on_right = set()
    for i, s in enumerate(conductors):
        if _kind(s) == "H" and abs(s[2] - RX) < TOL:
            on_right.add(uf.find(i))

    # --- 글자
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
    W = [{"t": w["text"], "x0": w["x0"], "x1": w["x1"], "top": w["top"], "bot": w["bottom"],
          "cx": (w["x0"] + w["x1"]) / 2, "cy": (w["top"] + w["bottom"]) / 2, "used": False} for w in words]

    def take_inside(x0, x1, y):
        got = [w for w in W if not w["used"] and x0 < w["cx"] < x1 and abs(w["cy"] - y) < 0.9 * barh]
        for w in got:
            w["used"] = True
        return [w["t"] for w in sorted(got, key=lambda w: (round(w["cy"] / barh), w["x0"]))]

    def take_above(cx, y, span):
        cand = [w for w in W if not w["used"] and y - 2.2 * barh < w["bot"] < y - 0.2 * barh and abs(w["cx"] - cx) < span]
        if not cand:
            return ""
        w = min(cand, key=lambda w: (abs(w["cx"] - cx) + 0.5 * abs(w["bot"] - y)))
        w["used"] = True
        return w["t"]

    def take_below(cx, y, span):
        cand = [w for w in W if not w["used"] and y + 0.3 * barh < w["top"] < y + 3.0 * barh and abs(w["cx"] - cx) < span]
        for w in cand:
            w["used"] = True
        return " ".join(w["t"] for w in sorted(cand, key=lambda w: (round(w["top"]), w["x0"])))

    edges, outputs, later, coils = [], [], [], []
    # 괄호 쌍 → 명령 박스 (출력 또는 비교 접점)
    lb = sorted([b for b in brackets if b["dir"] == 1], key=lambda b: b["x"])
    rb = sorted([b for b in brackets if b["dir"] == -1], key=lambda b: b["x"])
    for l in lb:
        r = next((r for r in rb if r["x"] > l["x"] and abs(r["y"] - l["y"]) < 0.5 * barh and not r.get("used")), None)
        if not r:
            continue
        r["used"] = True
        toks = _merge_cmp(take_inside(l["x"], r["x"], l["y"]))
        if not toks:
            continue
        n_l, n_r = node_at(l["x"], l["y"]), node_at(r["x"], r["y"])
        span = ((l["x"] + r["x"]) / 2, l["y"], (r["x"] - l["x"]) / 2 + barh)
        if n_r in on_right or abs(r["x"] - RX) < 2 * barh:
            o = {"node": n_l, "y": l["y"], "x": l["x"], "ins": toks[0].upper(), "ops": toks[1:], "note": ""}
            outputs.append(o)
            later.append((o, span))
        elif toks[0] in CMP_OPS:
            e = {"cmp": toks[0], "ops": toks[1:3], "note": "", "_y": l["y"], "_x": l["x"]}
            edges.append((n_l, n_r, e, l["y"]))
            later.append((e, span))
        else:
            edges.append((n_l, n_r, {"special": toks[0].upper(), "_y": l["y"], "_x": l["x"]}, l["y"]))
    # 곡선 괄호 쌍 → 코일
    lp = sorted([p for p in parens if p["dir"] == 1], key=lambda p: p["x"])
    rp = sorted([p for p in parens if p["dir"] == -1], key=lambda p: p["x"])
    for l in lp:
        r = next((r for r in rp if r["x"] > l["x"] and abs(r["y"] - l["y"]) < 0.5 * barh and not r.get("used")), None)
        if not r:
            continue
        r["used"] = True
        toks = take_inside(l["x"], r["x"], l["y"])
        o = {"node": node_at(l["x"], l["y"]), "y": l["y"], "x": l["x"], "ins": "OUT", "ops": toks, "note": ""}
        span = ((l["x"] + r["x"]) / 2, l["y"], (r["x"] - l["x"]) / 2 + barh)
        outputs.append(o)
        coils.append((o, span))
        later.append((o, span))
    # 접점
    for c in sorted(contacts, key=lambda c: (c["y"], c["cx"])):
        dev = take_above(c["cx"], c["y"], 2.2 * barh)
        e = {"dev": dev, "neg": c["neg"], "edge": c["edge"], "note": "", "_y": c["y"], "_x": c["cx"]}
        edges.append((node_at(c["l"][0], c["y"]), node_at(c["r"][0], c["y"]), e, c["y"]))
        later.append((e, (c["cx"], c["y"], 2.0 * barh)))
    # 코일 위의 설정값(타이머 K30 등) — 접점 이름을 다 배정한 뒤
    for o, (cx, y, sp) in coils:
        extra = take_above(cx, y, sp)
        if extra:
            o["ops"].append(extra)
    # 코멘트(아래 글자)는 이름을 모두 배정한 다음에
    for obj, (cx, y, sp) in sorted(later, key=lambda t: (t[1][1], t[1][0])):
        obj["note"] = take_below(cx, y, sp)

    if not outputs:
        return None

    # --- 렁 묶기: 모선을 제외하고 연결된 성분
    comp = UF()
    for u, v, _, _ in edges:
        comp.union(("n", u), ("n", v))
    for o in outputs:
        comp.find(("n", o["node"]))
    groups = defaultdict(lambda: {"outs": [], "edges": []})
    for o in outputs:
        groups[comp.find(("n", o["node"]))]["outs"].append(o)
    for e in edges:
        groups[comp.find(("n", e[0]))]["edges"].append(e)

    # 스텝 번호: 왼쪽 모선 왼쪽의 숫자
    steps = [w for w in W if w["x1"] < LX and w["t"].isdigit() and ytop - barh < w["cy"] < ybot + barh]

    rungs = []
    for key, g in groups.items():
        if not g["outs"]:
            continue
        ys = [o["y"] for o in g["outs"]] + [e[3] for e in g["edges"]]
        y0, y1 = min(ys), max(ys)
        st = [w for w in steps if y0 - 0.8 * barh < w["cy"] < y1 + 0.8 * barh]
        step = min(st, key=lambda w: w["cy"])["t"] if st else ""
        for w in st:
            w["used"] = True
        outs = sorted(g["outs"], key=lambda o: (o["y"], o["x"]))
        exprs = [_reduce(g["edges"], on_left, o["node"]) for o in outs]
        rung = _factor(outs, exprs)
        rung.update({"step": int(step) if step else "", "_y": (y0 - 2.2 * barh, y1 + 1.2 * barh)})
        rungs.append(rung)
    rungs.sort(key=lambda r: r["_y"][0])
    # 품질 검사: GX 인쇄본이면 렁마다 스텝 번호가 있다. 절반 이상 없으면 래더 도면이 아닌 것으로 판단
    if not rungs or sum(1 for r in rungs if r["step"] == "") * 2 > len(rungs):
        return None

    def has_blank(x):
        if isinstance(x, dict):
            if "dev" in x and not x["dev"]:
                return True
            return any(has_blank(v) for v in x.values())
        if isinstance(x, list):
            return any(has_blank(v) for v in x)
        return False
    for r in rungs:
        if has_blank(r["cond"]) or any(has_blank(o.get("cond")) or not o["ops"] and o["ins"] == "OUT" for o in r["outputs"]):
            r["unsure"] = True

    # 남은 글자 중 모선 안쪽 = 행간 스테이트먼트/노트 → 바로 아래 렁에 붙임
    lines = defaultdict(list)
    for w in W:
        if not w["used"] and LX < w["cx"] < RX and ytop < w["cy"] < ybot:
            lines[round(w["top"])].append(w)
    for top, ws in sorted(lines.items()):
        text = " ".join(w["t"] for w in sorted(ws, key=lambda w: w["x0"]))
        target = next((r for r in rungs if r["_y"][1] > top), None)
        if target is not None:
            target["statement"] = (target.get("statement", "") + " " + text).strip()

    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if not k.startswith("_")}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x
    rungs = [{**strip({k: v for k, v in r.items() if k != "_y"}), "_y": r["_y"]} for r in rungs]
    H_page = float(page.height)
    for r in rungs:
        a, b = r.pop("_y")
        r["y"] = [max(0, int(a / H_page * 1000)), min(1000, int(b / H_page * 1000) + 1)]
    return {"rungs": rungs}


# ---------- 그래프 → 직렬·병렬 식 ----------
def _S(items):
    items = [x for x in items if x is not None]
    flat = []
    for x in items:
        flat += x["s"] if isinstance(x, dict) and "s" in x else [x]
    if not flat:
        return None
    return flat[0] if len(flat) == 1 else {"s": flat}


def _pos(x):
    """식의 도면상 위치(가장 위, 가장 왼쪽 요소) — 병렬 가지를 도면 순서대로 정렬하는 데 사용."""
    if "s" in x or "p" in x:
        return min(_pos(c) for c in x.get("s") or x.get("p"))
    return (x.get("_y", 0), x.get("_x", 0))


def _P(items):
    if any(x is None for x in items):
        return None  # 배선으로 바로 연결된 가지가 있으면 항상 도통
    flat = []
    for x in items:
        flat += x["p"] if isinstance(x, dict) and "p" in x else [x]
    flat.sort(key=_pos)
    return flat[0] if len(flat) == 1 else {"p": flat}


def _reduce(edges, left_nodes, target):
    """모선(left_nodes) → target 노드까지 도통 조건식."""
    E = [("L", n, None) for n in left_nodes] + [(u, v, e) for u, v, e, _ in edges]
    # 도달 가능한 간선만
    fwd = defaultdict(list)
    bwd = defaultdict(list)
    for u, v, _ in E:
        fwd[u].append(v)
        bwd[v].append(u)

    def reach(start, nb):
        seen, st = {start}, [start]
        while st:
            x = st.pop()
            for y in nb[x]:
                if y not in seen:
                    seen.add(y)
                    st.append(y)
        return seen

    a, b = reach("L", fwd), reach(target, bwd)
    E = [(u, v, e) for u, v, e in E if u in a and v in b and u in b and v in a]
    if target in left_nodes and not any(v == target and u != "L" for u, v, _ in E):
        return None
    if not E:
        return None
    for _ in range(500):
        changed = False
        groups = defaultdict(list)
        for u, v, e in E:
            groups[(u, v)].append(e)
        if any(len(x) > 1 for x in groups.values()):
            E = [(u, v, x[0] if len(x) == 1 else _P(x)) for (u, v), x in groups.items()]
            changed = True
        indeg, outdeg = defaultdict(list), defaultdict(list)
        for i, (u, v, e) in enumerate(E):
            outdeg[u].append(i)
            indeg[v].append(i)
        for n in list(indeg):
            if n in ("L", target):
                continue
            if len(indeg[n]) == 1 and len(outdeg[n]) == 1:
                i, j = indeg[n][0], outdeg[n][0]
                (u, _, e1), (_, w, e2) = E[i], E[j]
                E = [x for k, x in enumerate(E) if k not in (i, j)] + [(u, w, _S([e1, e2]))]
                changed = True
                break
        if len(E) == 1 and E[0][0] == "L" and E[0][1] == target:
            return E[0][2]
        if not changed:
            break
    # 직렬·병렬로 안 풀리는 회로(브리지 등) → 모든 경로의 OR
    adj = defaultdict(list)
    for u, v, e in E:
        adj[u].append((v, e))
    paths = []

    def dfs(n, acc, seen):
        if len(paths) > 64:
            return
        if n == target:
            paths.append(_S(acc))
            return
        for v, e in adj[n]:
            if v not in seen:
                dfs(v, acc + [e], seen | {v})
    dfs("L", [], {"L"})
    return _P(paths) if paths else None


def _factor(outs, exprs):
    def out_obj(o, cond=None):
        return {"ins": o["ins"], "ops": o["ops"], "note": o["note"], "cond": cond}

    if len(outs) == 1:
        return {"cond": exprs[0], "outputs": [out_obj(outs[0])]}
    if all(e == exprs[0] for e in exprs):
        return {"cond": exprs[0], "outputs": [out_obj(o) for o in outs]}
    seqs = [(e["s"] if isinstance(e, dict) and "s" in e else ([e] if e is not None else [])) for e in exprs]
    k = 0
    while all(len(s) > k for s in seqs) and all(s[k] == seqs[0][k] for s in seqs):
        k += 1
    if k == 0:
        return {"cond": None, "outputs": [out_obj(o, e) for o, e in zip(outs, exprs)]}
    return {"cond": _S(seqs[0][:k]), "outputs": [out_obj(o, _S(s[k:])) for o, s in zip(outs, seqs)]}
