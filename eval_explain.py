"""AI 코드 해설 품질 평가 — 정답이 알려진 샘플(fixtures/explain_eval)을 실제 AI로 분석해 일치율을 낸다.

    python eval_explain.py                          # 설정의 AI로 13개 전부 (1차 분석 + 복잡도·응용)
    python eval_explain.py --provider ollama --model gemma4:12b
    python eval_explain.py --only nested_duplicate binary_search --no-enrich
    python eval_explain.py --save out.json          # 결과 저장 → 프롬프트를 고친 뒤 비교
    python eval_explain.py --from out.json          # AI 없이 저장한 결과만 다시 채점

실제 AI를 부르므로 시간이 걸리고, 클라우드 API면 요금이 든다. 해설 캐시·질문 기록은 임시 DB에만 쓴다 (실제 데이터 그대로).
"""
import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL_DIR = HERE / "fixtures" / "explain_eval"

# ---------------------------------------------------------------- 채점 (순수 함수 — tests/test_explain_eval.py)
ORDER = ["o(1)", "o(logn)", "o(n)", "o(nlogn)", "o(n^2)", "o(n^3)", "o(2^n)"]


def norm_bigo(s):
    """'O(m log m)', 'O(n²)', 'O(n * n)', 'O(n + k)' → 비교용 'o(nlogn)', 'o(n^2)', 'o(n)' (변수 이름은 모두 n으로)"""
    if not s:
        return None
    t = str(s).lower().replace("²", "^2").replace("³", "^3").replace("·", "*")
    m = re.match(r"\s*o\s*\((.*)\)\s*$", t)
    if not m:
        return t.replace(" ", "")
    t = re.sub(r"(?<![a-z])(?!log)([a-z])(?![a-z])", "n", m.group(1))     # 괄호 안의 m, k, u … → n
    t = "o(" + t.replace(" ", "") + ")"
    t = t.replace("n*n*n", "n^3").replace("n*n", "n^2").replace("n*logn", "nlogn")
    t = re.sub(r"n\+n(\+n)*", "n", t)
    t = re.sub(r"\(n\+nlogn\)|\(nlogn\+n\)", "(nlogn)", t)
    return t


def bigo_rank(s):
    n = norm_bigo(s)
    return ORDER.index(n) if n in ORDER else None


def ctype(c):
    return c.get("pattern") if c.get("kind") == "pattern" else c.get("supportType")


def iou(a, b):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    inter = max(0, hi - lo + 1)
    return inter / ((a[1] - a[0] + 1) + (b[1] - b[0] + 1) - inter)


def score_case(expected, data):
    """기대 청크마다 가장 잘 맞는 AI 청크를 찾아 채점. data=None이면 분석 실패"""
    exp = expected["chunks"]
    r = {"range": 0, "exact": 0, "type": 0, "tech": 0, "tech_n": 0, "time": 0, "time_n": 0, "n": len(exp),
         "overall": None, "extra": 0, "errors": []}
    if data is None:
        r["errors"].append(("분석 실패 (형식 검사 2회 탈락·오류)", "결과 없음"))
        r["time_n"] = sum(1 for e in exp if e.get("time"))
        r["tech_n"] = sum(1 for e in exp if "technique" in e)
        return r
    ai = data["chunks"]
    used = set()
    for e in exp:
        er = e["lines"]
        best = max(ai, key=lambda c: (iou(er, (c["startLine"], c["endLine"])), ctype(c) in e["type"]), default=None)
        ov = iou(er, (best["startLine"], best["endLine"])) if best else 0
        where = f"기대 L{er[0]}-{er[1]} {'/'.join(e['type'])}"
        if not best or ov < 0.6:
            got = f"L{best['startLine']}-{best['endLine']} {ctype(best)}" if best else "없음"
            if best and ov > 0:
                wide = (best["endLine"] - best["startLine"]) > (er[1] - er[0])
                r["errors"].append(("청크 범위가 넓음 (여러 부분을 한 청크로 묶음)" if wide else "청크 범위가 좁음 (한 부분을 잘게 쪼갬)", f"{where} ← AI {got}"))
            else:
                r["errors"].append(("기대한 청크가 없음", f"{where} ← AI {got}"))
            if e.get("time"):
                r["time_n"] += 1
            if "technique" in e:
                r["tech_n"] += 1
            continue
        used.add(best["id"])
        r["range"] += 1
        r["exact"] += (best["startLine"], best["endLine"]) == tuple(er)
        t = ctype(best)
        if t in e["type"]:
            r["type"] += 1
        else:
            exp_support = all(x in ("init", "validate", "return", "edge_case", "setup") for x in e["type"])
            if exp_support and best["kind"] == "pattern":
                cat = "초기화를 패턴으로 오분류" if "init" in e["type"] else "보조 코드를 패턴으로 오분류"
            elif not exp_support and best["kind"] == "support":
                cat = "패턴을 보조 코드로 오분류"
            else:
                cat = "패턴 종류가 다름"
            r["errors"].append((cat, f"{where} ← AI {t}"))
        cx = best.get("complexity") or {}
        if "technique" in e:
            r["tech_n"] += 1
            if cx.get("technique") in e["technique"]:
                r["tech"] += 1
            else:
                r["errors"].append(("기법(technique)이 다름", f"{where} 기대 {'/'.join(map(str, e['technique']))} ← AI {cx.get('technique')}"))
        if e.get("time"):
            r["time_n"] += 1
            if norm_bigo(cx.get("time")) == norm_bigo(e["time"]):
                r["time"] += 1
            else:
                r["errors"].append((_bigo_cat(e["time"], cx.get("time")), f"{where} 기대 {e['time']} ← AI {cx.get('time')}"))
    ov_exp = expected["overall"] if isinstance(expected["overall"], list) else [expected["overall"]]
    ov_got = (data.get("overall") or {}).get("time")
    r["overall"] = norm_bigo(ov_got) in [norm_bigo(x) for x in ov_exp]
    if not r["overall"]:
        r["errors"].append((_bigo_cat(ov_exp[0], ov_got, "전체 "), f"전체 기대 {'/'.join(ov_exp)} ← AI {ov_got}"))
    extra = [c for c in ai if c["id"] not in used and not (ctype(c) == "setup" and c["startLine"] == 1)]
    r["extra"] = len(extra)
    if len(extra) >= 2:
        r["errors"].append(("청크를 너무 잘게 쪼갬 (정답에 없는 청크 2개 이상)", ", ".join(f"L{c['startLine']}-{c['endLine']} {ctype(c)}" for c in extra)))
    return r


def _bigo_cat(exp, got, pre=""):
    if not got:
        return f"{pre}복잡도 없음"
    a, b = bigo_rank(exp), bigo_rank(got)
    if a is None or b is None:
        return f"{pre}복잡도 표기가 다름"
    if b < a:
        return f"{pre}복잡도 과소평가 (예: 이중 루프를 O(n)으로)"
    return f"{pre}복잡도 과대평가"


def summarize(results):
    keys = ("range", "exact", "type", "tech", "time")
    tot = {k: sum(r[k] for r in results.values()) for k in keys}
    n = sum(r["n"] for r in results.values())
    tech_n = sum(r["tech_n"] for r in results.values())
    time_n = sum(r["time_n"] for r in results.values())
    ov = [r["overall"] for r in results.values() if r["overall"] is not None]
    pct = lambda a, b: f"{100 * a / b:5.1f}% ({a}/{b})" if b else "  -"
    cats = {}
    for name, r in results.items():
        for cat, ex in r["errors"]:
            cats.setdefault(cat, []).append(f"{name}: {ex}")
    return {
        "청크 범위 일치율 (IoU≥0.6)": pct(tot["range"], n),
        "  └ 줄 범위 정확히 일치": pct(tot["exact"], n),
        "패턴·보조 유형 일치율": pct(tot["type"], n),
        "기법 일치율": pct(tot["tech"], tech_n),
        "청크 복잡도 일치율": pct(tot["time"], time_n),
        "전체 복잡도 일치율": pct(sum(ov), len(results)),
        "정답에 없는 청크 (평균)": f"{sum(r['extra'] for r in results.values()) / max(1, len(results)):.1f}개",
    }, cats


# ---------------------------------------------------------------- 실제 AI로 분석
def _err_kind(e):
    """형식 검사 오류 문장을 유형으로 묶기 (값·위치 빼고)"""
    e = re.sub(r"chunks\[\d+\](\([^)]*\))?", "chunks[i]", e)
    e = re.sub(r"'[^']*'", "'…'", e)
    return re.sub(r"\d+", "N", e)[:90]


def run_ai(names, level, provider, model, enrich, delay=0.0):
    sys.path.insert(0, str(HERE))
    import app
    import explain_enrich_prompt
    import explain_prompt
    import explain_schema as es
    seen_errs = []                                    # AI가 처음 낸 JSON에서 걸린 형식 오류 (재시도 문구에 들어가는 것)
    for mod in (explain_prompt, explain_enrich_prompt):
        orig = mod.retry
        mod.retry = (lambda o: lambda errors: (seen_errs.extend(errors), o(errors))[1])(orig)
    real_stream = app.stream_ai

    def paced(*a, **k):                               # 무료 등급 분당 한도(429)를 넘지 않게 호출 사이를 띄움
        if delay:
            time.sleep(delay)
        return real_stream(*a, **k)
    app.stream_ai = paced
    tmp = Path(tempfile.mkdtemp())
    app.DB_PATH = tmp / "eval.db"                     # 해설 캐시·질문 기록은 임시 DB에만
    app.init_db()
    base_cfg = app.load_cfg

    def cfg():
        c = base_cfg()
        if provider:
            c["provider"] = provider
        if model:
            c[f"{c['provider']}_model"] = model
        return c
    app.load_cfg = cfg
    c0 = cfg()
    print(f"AI: {c0['provider']} · {c0.get(c0['provider'] + '_model')}   레벨: {level}   복잡도·응용: {'함께' if enrich else '빼고'}\n")
    api = app.Api.__new__(app.Api)
    api._stops, api._window = {}, None
    events = []
    api._js = lambda fn, *a: events.append((fn, a))
    lv = es.level_of(level) or "intermediate"
    out = {}
    for name in names:
        code = (EVAL_DIR / f"{name}.py").read_text(encoding="utf-8")
        did = api.new_doc(name, code, "python")["id"]
        d = api._doc(did)
        t0 = time.time()
        events.clear()
        seen_errs.clear()
        api._run_explain("x-" + name, d, lv)                          # 같은 스레드에서 바로 실행
        analysis = api._explain_analysis(d, lv)[0]
        note = ""
        if analysis is None:
            err = next((a[1] for f, a in events if f == "onExplainError"), {})
            note = err.get("message", "")
            if "429" in note:
                note = "API 요청 한도(HTTP 429) — 분석 품질과 무관. --delay 5 로 다시"
            data = None
        else:
            if any(f == "onExplainDone" and a[1].get("retried") for f, a in events):
                note = "1차 재시도함"
            auto = next((a[1].get("autoCtrl") for f, a in events if f == "onExplainDone"), 0)
            if auto:
                note += f" 반복문·조건문 자동 태그 {auto}곳"
            data = analysis
            if enrich:
                events.clear()
                api._run_enrich("e-" + name, d, lv, analysis)
                data = api._with_enrich(d, lv, analysis)
                if not es.is_enriched(data):
                    err = next((a[1] for f, a in events if f == "onEnrichError"), {})
                    msg = err.get("message", "")
                    note += " 복잡도 실패: " + ("API 요청 한도(HTTP 429)" if "429" in msg else msg[:120])
                elif any(f == "onEnrichDone" and a[1].get("retried") for f, a in events):
                    note += " 복잡도 재시도함"
        out[name] = {"data": data, "sec": round(time.time() - t0, 1), "note": note.strip(), "format_errors": list(seen_errs)}
        print(f"  {name:22} {out[name]['sec']:5}초  {'실패 — ' + note if data is None else note}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--level", default="중급", help="초급 | 중급 | 고급 (기본 중급 — 복잡도가 모두 나오는 레벨)")
    ap.add_argument("--provider", help="ollama | gemini | openai (기본: 앱 설정)")
    ap.add_argument("--model", help="모델 이름 (기본: 앱 설정)")
    ap.add_argument("--only", nargs="*", help="이 샘플만")
    ap.add_argument("--no-enrich", action="store_true", help="복잡도·응용(2차 분석)은 빼고 1차 분석만")
    ap.add_argument("--save", help="AI 결과를 JSON으로 저장")
    ap.add_argument("--delay", type=float, default=0, help="AI 호출 사이 대기(초). Gemini 무료 등급(분당 15회)이면 5")
    ap.add_argument("--from", dest="src", help="저장한 결과로 다시 채점 (AI 안 부름)")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    expected = json.loads((EVAL_DIR / "expected.json").read_text(encoding="utf-8"))["cases"]
    names = a.only or list(expected)
    if a.src:
        runs = json.loads(Path(a.src).read_text(encoding="utf-8"))
        names = [n for n in names if n in runs]
    else:
        runs = run_ai(names, a.level, a.provider, a.model, not a.no_enrich, a.delay)
        if a.save:
            Path(a.save).write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"\n저장: {a.save}")
    results = {n: score_case(expected[n], runs[n]["data"]) for n in names}
    print(f"\n{'샘플':22} {'범위':>6} {'유형':>6} {'기법':>6} {'복잡도':>6} 전체  추가청크")
    for n, r in results.items():
        f = lambda x, y: f"{x}/{y}" if y else "-"
        print(f"{n:22} {f(r['range'], r['n']):>6} {f(r['type'], r['n']):>6} {f(r['tech'], r['tech_n']):>6} "
              f"{f(r['time'], r['time_n']):>6} {'O' if r['overall'] else 'X' if r['overall'] is False else '-':>3}  {r['extra']}")
    summary, cats = summarize(results)
    print("\n== 일치율")
    for k, v in summary.items():
        print(f"  {k:28} {v}")
    if a.no_enrich and not a.src:
        print("  (복잡도·응용을 빼고 돌렸으므로 기법·복잡도는 0으로 나옵니다)")
    print("\n== 틀린 유형")
    for cat, ex in sorted(cats.items(), key=lambda x: -len(x[1])):
        print(f"  [{len(ex)}] {cat}")
        for x in ex[:4]:
            print(f"        - {x}")
        if len(ex) > 4:
            print(f"        … 외 {len(ex) - 4}개")
    if not cats:
        print("  없음")
    fe = {}
    for n in names:
        for e in runs[n].get("format_errors", []):
            fe.setdefault(_err_kind(e), []).append(f"{n}: {e}")
    print(f"\n== AI 첫 응답이 형식 검사에 걸린 이유 (재시도 {sum(1 for n in names if runs[n].get('format_errors'))}/{len(names)}건)")
    for k, ex in sorted(fe.items(), key=lambda x: -len(x[1])):
        print(f"  [{len(ex)}] {k}")
        for x in ex[:2]:
            print(f"        - {x[:150]}")
    if not fe:
        print("  없음")


if __name__ == "__main__":
    main()
