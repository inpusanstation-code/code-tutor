"""복잡도 직접 확인해보기 — 학생 코드의 함수를 입력 크기를 바꿔 가며 실행하고 '실행된 줄 수(연산 횟수)'와 시간을 잰다.

학생이 고른 파이썬 환경에서 별도 프로세스로 실행된다 (tracer.py처럼). 표준 입력 JSON → 표준 출력 JSON.
  {"code", "func"(없으면 첫 번째 함수), "input": {"type", "example"}, "sizes": [10, 100, 1000, 10000], "limit": 크기마다 초}
안전장치: 감사 훅(sys.addaudithook, 3.8+)으로 파일 쓰기·삭제, 네트워크, 다른 프로그램 실행을 막는다. 크기마다 시간 제한.
"""
import ast
import io
import json
import random
import sys
import time

BLOCK_PREFIX = ("socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile", "os.fork",
                "os.remove", "os.unlink", "os.rmdir", "os.rename", "os.replace", "os.truncate", "os.chmod", "os.kill",
                "shutil.rmtree", "shutil.move", "shutil.copyfile", "ctypes.", "winreg.", "urllib.Request", "webbrowser.")
_armed = [False]


class Blocked(Exception):
    pass


def _hook(event, args):
    if not _armed[0]:
        return
    if event == "open":
        mode, flags = (args[1] if len(args) > 1 else None), (args[2] if len(args) > 2 else 0)
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (not isinstance(mode, str) and isinstance(flags, int) and flags & 0o3):
            raise Blocked("파일 쓰기는 직접 확인해보기에서 막혀 있습니다")
    elif event.startswith(BLOCK_PREFIX):
        raise Blocked(f"'{event}'(파일 삭제·네트워크·프로그램 실행 등)은 직접 확인해보기에서 막혀 있습니다")


# ---------------------------------------------------------------- 입력 만들기 (분석의 input.type 기준)
WORDS = ["apple", "bear", "cat", "dog", "eel", "fox", "goat", "hen", "ink", "jam", "kiwi", "lime"]


def split_types(t):
    """'dict[str, int], int' → ['dict[str, int]', 'int'] (대괄호 안 쉼표는 무시)"""
    out, depth, cur = [], 0, ""
    for ch in t:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
        continue
    if cur.strip():
        out.append(cur.strip())
    return out


def make_value(t, n, rnd, sorted_hint):
    t = t.replace(" ", "").lower().replace("typing.", "").replace("sequence", "list").replace("iterable", "list")
    if t in ("int", "float"):
        return n if t == "int" else float(n)
    if t == "str":
        return " ".join(rnd.choice(WORDS) for _ in range(n))
    if t.startswith(("list[", "tuple[")) or t in ("list", "tuple"):
        inner = t[t.index("[") + 1:-1] if "[" in t else "int"
        if inner in ("int", "float"):
            v = rnd.sample(range(-10 * n, 10 * n), n)       # 서로 다른 값 — 중복 찾기 같은 코드가 일찍 끝나지 않게 (최악의 경우)
            if sorted_hint:
                v.sort()
            return v if inner == "int" else [float(x) for x in v]
        if inner == "str":
            v = [rnd.choice(WORDS) + str(rnd.randint(0, n)) for _ in range(n)]
            return sorted(v) if sorted_hint else v
        return None
    if t.startswith("dict[") or t == "dict":
        inner = t[5:-1] if "[" in t else "str,int"
        kt, _, vt = inner.partition(",")
        if kt == "str" and vt in ("int", "float"):
            return {"k%d" % i: rnd.randint(0, 100) for i in range(n)}
        if kt == "int" and vt in ("int", "float"):
            return {i: rnd.randint(0, 100) for i in range(n)}
        return None
    if t.startswith("set[") or t == "set":
        return set(rnd.randint(-n, n) for _ in range(n))
    return None


def make_args(types, example, n, rnd, sorted_hint):
    """첫 매개변수는 크기 n으로, 나머지는 예시 값 그대로 (예: top_n(scores, n)의 n)"""
    ex = None
    try:
        ex = ast.literal_eval(example) if example else None
    except Exception:
        ex = None
    if len(types) > 1 and not isinstance(ex, tuple):
        try:
            ex = ast.literal_eval("(" + example + ")") if example else None
        except Exception:
            ex = None
    args = []
    for i, t in enumerate(types):
        if i == 0:
            v = make_value(t, n, rnd, sorted_hint)
        else:
            v = ex[i] if isinstance(ex, tuple) and i < len(ex) else make_value(t, 3, rnd, sorted_hint)
        if v is None:
            raise ValueError("입력 '%s'는 자동으로 만들 수 없습니다" % t)
        args.append(v)
    return args


# ---------------------------------------------------------------- 실행·측정
class Timeout(Exception):
    pass


def measure(fn, args, limit, fname):
    """실행된 줄 수(학생 코드 안), 줄별 횟수, 걸린 시간 (줄 세기 실행 + 세지 않고 시간만 재는 실행)"""
    per = {}
    count = [0]
    end = time.perf_counter() + limit

    def local(frame, event, arg):
        if event == "line":
            count[0] += 1
            per[frame.f_lineno] = per.get(frame.f_lineno, 0) + 1
            if count[0] % 5000 == 0 and time.perf_counter() > end:
                raise Timeout()
        return local

    def glob(frame, event, arg):
        return local if frame.f_code.co_filename == fname else None
    sys.settrace(glob)
    try:
        fn(*[_copy(a) for a in args])
    finally:
        sys.settrace(None)
    best = None
    for _ in range(3):                                # 시간은 세 번 재서 가장 짧은 것 (잡음 줄이기)
        t0 = time.perf_counter()
        fn(*[_copy(a) for a in args])
        dt = time.perf_counter() - t0
        best = dt if best is None else min(best, dt)
    return count[0], per, best


def _copy(a):
    return list(a) if isinstance(a, list) else dict(a) if isinstance(a, dict) else set(a) if isinstance(a, set) else a


def _load(code, name, fname):
    g = {"__name__": "__probe__"}
    _armed[0] = True
    exec(compile(code, fname, "exec"), g)
    fn = g.get(name)
    if not callable(fn):
        raise ValueError("함수 '%s'를 찾지 못했습니다" % name)
    return fn


def _call(fn, args, limit):
    """한 번 실행 → (반환값 repr 또는 '예외: 종류', 출력) — 시간 제한은 줄 세기로"""
    buf = io.StringIO()
    old, sys.stdout = sys.stdout, buf
    end = time.perf_counter() + limit
    tick = [0]

    def local(frame, event, arg):
        tick[0] += 1
        if tick[0] % 5000 == 0 and time.perf_counter() > end:
            raise Timeout()
        return local
    sys.settrace(lambda f, e, a: local)
    try:
        r = fn(*[_copy(a) for a in args])
        val = repr(r)[:300]
    except Timeout:
        val = "시간 초과"
    except Exception as e:  # noqa: BLE001
        val = "예외: %s" % type(e).__name__
    finally:
        sys.settrace(None)
        sys.stdout = old
    return val, buf.getvalue()[:300]


def compare(req):
    """코드 수정 전·후의 같은 함수를 같은 입력으로 실행해 반환값·출력 비교 (옵션 B 동작 검증)"""
    try:
        tree = ast.parse(req["code"])
        funcs = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        name = req.get("func") or (funcs[0] if funcs else None)
        if not name:
            return {"error": "비교할 함수(def)가 없습니다"}
        types = split_types((req.get("input") or {}).get("type") or "")
        if not types:
            return {"error": "분석에 입력 형태가 없습니다"}
        try:
            before = _load(req["code"], name, "<before>")
        except Exception as e:  # noqa: BLE001
            return {"error": "수정 전 코드를 불러오지 못했습니다 — %s" % type(e).__name__}
        try:
            after = _load(req["code2"], name, "<after>")
        except ValueError:
            return {"same": False, "cases": [], "note": "수정 후 코드에 함수 '%s'가 없습니다 (이름이 바뀜)" % name}
        except Exception as e:  # noqa: BLE001
            return {"same": False, "cases": [], "note": "수정 후 코드를 불러오다 오류 — %s: %s" % (type(e).__name__, e)}
        rnd = random.Random(11)
        example = (req.get("input") or {}).get("example") or ""
        argsets = []
        try:
            ex = ast.literal_eval(example) if example else None
            if ex is not None:
                argsets.append(list(ex) if isinstance(ex, tuple) and len(types) > 1 else [ex])
        except Exception:
            pass
        sorted_hint = any(k in req["code"] for k in ("mid", "bisect", "lo <", "low <"))
        for n in (0, 1, 3, 8, 20):
            try:
                argsets.append(make_args(types, example, n, rnd, sorted_hint))
            except ValueError as e:
                if not argsets:
                    return {"error": str(e)}
        cases, same = [], True
        for a in argsets:
            b1, o1 = _call(before, a, 2)
            b2, o2 = _call(after, a, 2)
            eq = b1 == b2 and o1 == o2
            same = same and eq
            cases.append({"args": repr(a)[:120], "before": b1 + ("  (출력 %r)" % o1[:60] if o1 else ""),
                          "after": b2 + ("  (출력 %r)" % o2[:60] if o2 else ""), "same": eq})
        return {"same": same, "cases": cases, "func": name}
    except Blocked as e:
        return {"error": str(e)}
    finally:
        _armed[0] = False


def main():
    req = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    out = sys.stdout
    sys.stdout = io.StringIO()                       # 학생 코드의 print는 버림
    if not hasattr(sys, "addaudithook"):
        out.write(json.dumps({"error": "직접 확인해보기는 파이썬 3.8 이상에서만 됩니다 (안전장치 때문)"}))
        return
    sys.addaudithook(_hook)
    if req.get("mode") == "compare":
        out.write(json.dumps(compare(req)))
        _armed[0] = False
        return
    fname = "<student>"
    res = {"sizes": [], "ops": [], "time": [], "lines": [], "stopped": None}
    try:
        tree = compile(req["code"], fname, "exec", ast.PyCF_ONLY_AST)
        funcs = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        name = req.get("func") or (funcs[0] if funcs else None)
        if not name:
            raise ValueError("측정할 함수(def)가 없습니다 — 함수로 된 코드만 직접 확인할 수 있습니다")
        g = {"__name__": "__probe__"}
        _armed[0] = True
        exec(compile(tree, fname, "exec"), g)
        fn = g.get(name)
        if not callable(fn):
            raise ValueError("함수 '%s'를 찾지 못했습니다" % name)
        res["func"] = name
        types = split_types((req.get("input") or {}).get("type") or "")
        if not types:
            raise ValueError("분석에 입력 타입이 없어 입력을 만들 수 없습니다")
        sorted_hint = any(k in req["code"] for k in ("mid", "bisect", "lo <", "low <")) or "sorted" in name
        sys.setrecursionlimit(3000)                  # 너무 깊으면 RecursionError로 멈춤 (C 스택이 넘쳐 프로세스가 죽지 않게)
        rnd = random.Random(7)
        for n in req.get("sizes") or [10, 100, 1000, 10000]:
            try:
                args = make_args(types, (req.get("input") or {}).get("example") or "", n, rnd, sorted_hint)
                ops, per, sec = measure(fn, args, float(req.get("limit") or 3), fname)
            except Timeout:
                res["stopped"] = {"n": n, "why": "timeout"}
                break
            except RecursionError:
                res["stopped"] = {"n": n, "why": "recursion"}
                break
            res["sizes"].append(n)
            res["ops"].append(ops)
            res["time"].append(round(sec, 6))
            res["lines"].append({str(k): v for k, v in per.items()})
    except Blocked as e:
        res["error"] = str(e)
    except ValueError as e:
        res["error"] = str(e)
    except Exception as e:  # noqa: BLE001  (학생 코드의 오류)
        res["error"] = "실행 중 오류 — %s: %s" % (type(e).__name__, e)
    _armed[0] = False
    out.write(json.dumps(res))


if __name__ == "__main__":
    main()
