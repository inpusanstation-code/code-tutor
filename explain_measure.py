"""AI 코드 해설 — 복잡도 직접 확인해보기: 측정 실행(complexity_probe.py)과 증가율 판정·AI 설명과 비교 (순수 함수는 테스트)."""
import json
import math
import os
import platform
import re
import subprocess
import tempfile
from pathlib import Path

PROBE = Path(__file__).with_name("complexity_probe.py")
SIZES = [10, 100, 1000, 10000]
LIMIT = 3                     # 크기 하나당 초 (줄 세기 실행)

CLASSES = ["O(1)", "O(log n)", "O(n)", "O(n log n)", "O(n²)", "O(n³) 이상"]
EASY = {"O(1)": "일정", "O(log n)": "로그", "O(n)": "선형", "O(n log n)": "n·log n", "O(n²)": "제곱", "O(n³) 이상": "세제곱 이상"}
CLOSE = {frozenset(("O(1)", "O(log n)")), frozenset(("O(n)", "O(n log n)"))}     # 측정으로 가르기 어려운 이웃


def classify_series(sizes, vals):
    """측정값 목록 → 등급. 기울기가 작으면 '조금씩 일정하게 느는지(로그)'와 '그대로인지(일정)'를 따로 본다"""
    s = slope_of(sizes, vals)
    c = classify(s)
    if c in ("O(1)", "O(log n)"):
        v = [x for x in vals if x]
        if len(v) >= 3:
            d = [b - a for a, b in zip(v, v[1:])]
            if v[-1] - v[0] <= max(2, 0.05 * v[0]):
                return "O(1)"
            if all(x > 0 for x in d):
                return "O(log n)"
    return c


def classify(slope):
    """로그-로그 기울기 → 복잡도 등급 (크기가 10배 늘 때 횟수가 10^기울기배)"""
    if slope is None:
        return None
    for lim, c in ((0.15, "O(1)"), (0.6, "O(log n)"), (1.07, "O(n)"), (1.6, "O(n log n)"), (2.5, "O(n²)")):
        if slope < lim:
            return c
    return "O(n³) 이상"


def slope_of(sizes, vals):
    """마지막 두 점(가장 큰 입력)의 기울기 — 작은 입력에서는 고정 비용이 커서 끝쪽이 정확"""
    pts = [(n, v) for n, v in zip(sizes, vals) if v and v > 0]
    if len(pts) < 2:
        return None
    (n1, v1), (n2, v2) = pts[-2], pts[-1]
    return math.log(v2 / v1) / math.log(n2 / n1)


def norm_class(s):
    """AI가 쓴 'O(m log m)', 'O(n^2)', 'O(n * n)' → CLASSES 중 하나 (모르면 None)"""
    if not s:
        return None
    t = str(s).lower().replace("²", "^2").replace("³", "^3")
    m = re.match(r"\s*o\s*\((.*)\)\s*$", t)
    if not m:
        return None
    t = re.sub(r"(?<![a-z])(?!log)([a-z])(?![a-z])", "n", m.group(1)).replace(" ", "")
    t = t.replace("n*n*n", "n^3").replace("n*n", "n^2").replace("n*logn", "nlogn")
    t = re.sub(r"n\+n(\+n)*", "n", t)
    t = re.sub(r"^n\+nlogn$|^nlogn\+n$", "nlogn", t)
    return {"1": "O(1)", "logn": "O(log n)", "n": "O(n)", "nlogn": "O(n log n)", "n^2": "O(n²)",
            "n^3": "O(n³) 이상", "2^n": "O(n³) 이상"}.get(t)


def verdict(ai, measured):
    """'same' | 'close'(측정으로 가르기 어려운 이웃) | 'differ'(크게 다름 → 화면에 알림) | None(비교 불가)"""
    a = norm_class(ai) if ai not in CLASSES else ai
    if not a or not measured:
        return None
    if a == measured:
        return "same"
    if frozenset((a, measured)) in CLOSE:
        return "close"
    return "differ"


def analyze(res, ai_overall=None, chunk=None):
    """측정 결과 → 함수 전체(·고른 청크)의 증가율 등급과 AI 설명 비교"""
    sizes = res.get("sizes") or []
    out = {"sizes": sizes, "ops": res.get("ops") or [], "time": res.get("time") or [], "stopped": res.get("stopped"),
           "func": res.get("func"), "basis": "ops"}
    s_ops, s_time = slope_of(sizes, out["ops"]), slope_of(sizes, out["time"])
    m = classify_series(sizes, out["ops"])
    # 줄 수에는 sorted·sum 같은 내장 함수 안쪽 일이 안 잡힌다 → 줄 수로는 거의 안 늘었는데 시간이 늘면 시간으로
    if m in ("O(1)", "O(log n)") and s_time is not None and s_time >= 0.8 and out["time"] and out["time"][-1] > 0.0003:
        m, out["basis"] = classify(s_time), "time"
    out["measured"] = m
    out["slope"] = round(s_ops, 2) if s_ops is not None else None
    out["ai"] = ai_overall
    out["verdict"] = verdict(ai_overall, m)
    if res.get("stopped") and res["stopped"].get("why") == "timeout" and m:
        out["note"] = f"크기 {res['stopped']['n']}에서 시간 제한({LIMIT}초)을 넘어 멈췄습니다 — 큰 입력에서 더 가파르게 늘 수 있습니다"
    if chunk:
        lines = res.get("lines") or []
        cops = [sum(v for k, v in per.items() if chunk["startLine"] <= int(k) <= chunk["endLine"]) for per in lines]
        cm = classify_series(sizes, cops)
        cx = chunk.get("complexity") or {}
        out["chunk"] = {"id": chunk["id"], "ops": cops, "measured": cm, "ai": cx.get("time"),
                        # 안쪽 청크의 AI 복잡도는 '한 번 실행 비용'이라 전체 횟수와 직접 비교하지 않는다
                        "verdict": verdict(cx.get("time"), cm) if not chunk.get("parentId") else None,
                        "nested": bool(chunk.get("parentId"))}
    for k in ("measured",):
        out[k + "Easy"] = EASY.get(out[k])
    if chunk:
        out["chunk"]["measuredEasy"] = EASY.get(out["chunk"]["measured"])
    return out


def run(py, code, input_spec, func=None, timeout=None):
    """complexity_probe.py를 학생 파이썬으로 실행 (격리 모드, 임시 폴더, 창 없이)"""
    req = json.dumps({"code": code, "func": func, "input": input_spec, "sizes": SIZES, "limit": LIMIT}, ensure_ascii=False).encode("utf-8")
    cwd = Path(tempfile.gettempdir()) / "codetutor_measure"
    cwd.mkdir(exist_ok=True)
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if platform.system() == "Windows" else {}
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run([py, "-I", "-B", str(PROBE)], input=req, capture_output=True, cwd=str(cwd), env=env,
                           timeout=timeout or LIMIT * 2 * len(SIZES) + 10, **flags)
    except subprocess.TimeoutExpired:
        return {"error": "측정이 시간 제한 안에 끝나지 않아 멈췄습니다 (무한 반복이나 입력 대기일 수 있음)"}
    except OSError as e:
        return {"error": f"파이썬을 실행하지 못했습니다: {py} — {e}"}
    try:
        return json.loads(r.stdout.decode("utf-8"))
    except Exception:
        err = r.stderr.decode("utf-8", "ignore").strip()[-600:]
        return {"error": f"측정 프로세스가 비정상 종료했습니다 — {err or '출력 없음'}"}


def compare(py, code, code2, input_spec, timeout=30):
    """코드 수정 전·후를 같은 입력으로 실행해 비교 (옵션 B 동작 검증) — {same, cases} | {error}"""
    req = json.dumps({"mode": "compare", "code": code, "code2": code2, "input": input_spec}, ensure_ascii=False).encode("utf-8")
    cwd = Path(tempfile.gettempdir()) / "codetutor_measure"
    cwd.mkdir(exist_ok=True)
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if platform.system() == "Windows" else {}
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run([py, "-I", "-B", str(PROBE)], input=req, capture_output=True, cwd=str(cwd), env=env, timeout=timeout, **flags)
    except subprocess.TimeoutExpired:
        return {"error": "동작 비교가 시간 안에 끝나지 않았습니다"}
    except OSError as e:
        return {"error": f"파이썬을 실행하지 못했습니다: {py} — {e}"}
    try:
        return json.loads(r.stdout.decode("utf-8"))
    except Exception:
        return {"error": "동작 비교 프로세스가 비정상 종료했습니다 — " + (r.stderr.decode("utf-8", "ignore").strip()[-300:] or "출력 없음")}


def measurable(code, input_spec):
    """직접 확인해보기를 할 수 있는지 미리 확인 → (가능, 이유). 버튼을 누르기 전에 화면이 알려 주려고"""
    import ast
    import random
    import complexity_probe as cp
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return False, "코드에 문법 오류가 있어 실행해 볼 수 없어요"
    if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in tree.body):
        return False, "함수(def)로 된 코드만 직접 확인할 수 있어요"
    t = (input_spec or {}).get("type") or ""
    types = cp.split_types(t)
    if not types:
        return False, "분석에 입력 형태가 없어 입력을 만들 수 없어요"
    try:
        cp.make_args(types, (input_spec or {}).get("example") or "", 3, random.Random(0), False)
    except ValueError:
        bad = next((x for x in types if cp.make_value(x, 3, random.Random(0), False) is None), t)
        return False, (f"이 함수는 '{bad}' 같은 실제 파일·객체를 입력으로 받아서 자동으로 입력을 만들 수 없어요. "
                       "직접 확인해보기는 리스트·문자열·숫자·딕셔너리처럼 만들 수 있는 입력에서만 됩니다")
    return True, ""
