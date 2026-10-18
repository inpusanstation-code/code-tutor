"""실행 추적기 — 학생 코드를 한 줄씩 실행하며 변수·호출 스택·출력을 기록한다.

Code Tutor가 별도 프로세스로 실행한다 (학생이 고른 파이썬 환경에서 돌도록).
  입력(stdin JSON): {"code": "...", "stdin": "입력값", "max_steps": 2000}
  출력(stdout JSON): {"steps": [...], "stdout": "...", "error": "...", "truncated": bool}
학생 환경이 옛 파이썬일 수도 있어 3.6 문법만 쓴다.
"""
import base64
import builtins
import io
import json
import os
import sys
import traceback
import struct
import types
import zlib

FN = "<student>"
MAX_VARS = 40
MAX_REPR = 120
DETAIL_MAX = 20000         # 잘린 값의 '전체 보기' 한 개 최대 글자 수
DETAIL_TOTAL = 3000000     # 전체 보기 글자 합계 상한 (넘으면 더 모으지 않음)
DETAILS = {}               # 키 → 긴 글 (같은 글은 한 번만)
DETAIL_IMGS = {}           # 키 → [[이름, PNG base64], …] — 2차원 숫자 배열(그림처럼 생긴 것)
_PENDING_IMGS = []        # long_text가 만든 그림 → detail_key가 키에 붙임
SHOW_ITEMS = 3            # 3차원 이상 배열: 앞에서부터 이만큼은 생략 없이
_BY_TEXT = {}
_CACHE = {}                # (id, 짧은 글, 길이) → 키 — 단계마다 다시 만들지 않게
_TOTAL = [0]
SKIP_TYPES = (types.ModuleType, types.FunctionType, types.BuiltinFunctionType, type)


class StepLimit(BaseException):
    """학생 코드의 except Exception 에 잡히지 않도록 BaseException."""


def short(v):
    try:
        r = repr(v)
    except Exception as e:  # repr 자체가 실패하는 객체
        r = "<repr 실패: %s>" % type(e).__name__
    return r if len(r) <= MAX_REPR else r[:MAX_REPR - 1] + "…"


def tname(v):
    return type(v).__name__


def png(rows, w, h, color=False):
    """표준 라이브러리만으로 PNG (흑백 8비트 또는 RGB) — rows: 줄마다 bytes"""
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    raw = b"".join(b"\x00" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2 if color else 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def as_image(a):
    """2차원 숫자 배열(또는 H×W×1/3/4) → PNG base64. 그림으로 보기 어려운 모양·크기면 None"""
    import numpy as np
    if a.ndim == 3 and a.shape[-1] in (1, 3, 4):
        a = a[..., 0] if a.shape[-1] == 1 else a[..., :3]
    if a.ndim not in (2, 3) or a.dtype.kind not in "biuf" or not (2 <= a.shape[0] <= 512 and 2 <= a.shape[1] <= 512):
        return None
    if a.dtype.kind == "b":
        g = a.astype(np.uint8) * 255
    elif a.dtype == np.uint8:
        g = a
    else:                                                 # 값 범위를 0~255로 늘려서
        f = a.astype(np.float64)
        f = np.nan_to_num(f)
        lo, hi = f.min(), f.max()
        g = ((f - lo) / (hi - lo) * 255 if hi > lo else f * 0).astype(np.uint8)
    h, w = g.shape[0], g.shape[1]
    data = png([g[i].tobytes() for i in range(h)], w, h, color=g.ndim == 3)
    return base64.b64encode(data).decode("ascii")


def numpy_text(v):
    """numpy 배열 전체 보기: 모양·통계 → (3차원 이상이면) 앞 몇 개는 생략 없이, 2차원 숫자 배열은 그림도"""
    import numpy as np
    head = "shape=%s  dtype=%s  원소 %d개" % (tuple(v.shape), v.dtype, v.size)
    try:
        if v.size and v.dtype.kind in "biuf" and v.size <= 50000000:
            head += "\nmin=%s  max=%s  mean=%.6g" % (v.min(), v.max(), float(v.mean()))
    except Exception:
        pass
    imgs = []
    if v.ndim >= 3 and v.shape[0] and v[0].size <= 3000:     # 여러 장의 그림·표: 장 단위로 끊어 앞 몇 장은 전부
        n = min(SHOW_ITEMS, v.shape[0])
        parts = [head, ""]
        with np.printoptions(threshold=3001, linewidth=180):
            for k in range(n):
                parts += ["── [%d]  %s ──" % (k, "×".join(str(x) for x in v[k].shape)), repr(v[k]), ""]
                im = as_image(v[k])
                if im:
                    imgs.append(["[%d]" % k, im])
        if v.shape[0] > n:
            parts.append("… 나머지 [%d]~[%d] (%d개)는 생략 — 전체 모양·통계는 맨 위" % (n, v.shape[0] - 1, v.shape[0] - n))
        _PENDING_IMGS[:] = imgs
        return "\n".join(parts)
    if v.ndim in (2, 3):
        im = as_image(v)
        if im:
            imgs.append(["그림", im])
    _PENDING_IMGS[:] = imgs
    with np.printoptions(threshold=3000, edgeitems=300 if v.ndim == 1 else 8, linewidth=180):   # 1차원은 앞뒤 300개씩
        return head + "\n\n" + repr(v)


def long_text(v):
    """잘린 값의 전체 보기 글: numpy는 모양·통계 + 더 많은 원소(그림), pandas는 표, 목록·사전은 보기 좋게"""
    mod = type(v).__module__ or ""
    _PENDING_IMGS[:] = []
    if mod.startswith("numpy") and hasattr(v, "shape") and hasattr(v, "dtype"):
        return numpy_text(v)
    if mod.startswith("pandas") and hasattr(v, "to_string"):
        try:
            return "shape=%s\n\n%s" % (getattr(v, "shape", "?"), v.to_string(max_rows=200, max_cols=30))
        except Exception:
            pass
    if isinstance(v, (list, tuple, dict, set, frozenset)):
        import pprint
        n = "길이 %d\n\n" % len(v)
        return n + pprint.pformat(v, width=100, compact=True)
    return repr(v)


def detail_key(v, sh):
    """짧게 잘린 값이면 전체 보기 글을 모아 두고 키를 돌려줌.
    numpy·pandas는 repr이 짧아도 스스로 가운데를 '...'로 줄이고, 모양·통계도 볼 만하므로 늘 키를 둠"""
    if _TOTAL[0] >= DETAIL_TOTAL:
        return None
    if not sh.endswith("…") and not (type(v).__module__ or "").startswith(("numpy", "pandas")):
        return None
    try:
        ck = (id(v), sh, len(v) if hasattr(v, "__len__") else -1)
    except Exception:
        ck = (id(v), sh, -1)
    if ck in _CACHE:
        return _CACHE[ck]
    try:
        t = long_text(v)
    except Exception as e:
        t = "<전체 값을 만들지 못했습니다: %s>" % type(e).__name__
    if len(t) > DETAIL_MAX:
        t = t[:DETAIL_MAX] + "\n… (전체 %d글자 중 앞 %d글자)" % (len(t), DETAIL_MAX)
    key = _BY_TEXT.get(t)
    if key is None:
        key = "d%d" % len(DETAILS)
        DETAILS[key] = t
        if _PENDING_IMGS:
            DETAIL_IMGS[key] = list(_PENDING_IMGS)
            _TOTAL[0] += sum(len(b) for _n, b in _PENDING_IMGS)
        _BY_TEXT[t] = key
        _TOTAL[0] += len(t)
    _CACHE[ck] = key
    return key


def snap(ns):
    out = {}
    for k, v in ns.items():
        if k.startswith("__") or isinstance(v, SKIP_TYPES):
            continue
        sh = short(v)
        dk = detail_key(v, sh)
        out[k] = [sh, tname(v)] + ([dk] if dk else [])
        if len(out) >= MAX_VARS:
            break
    return out


def defs(ns):
    """전역에 정의된 함수·클래스 이름 (변수 표에는 안 넣고 따로 표시)."""
    return sorted(k for k, v in ns.items()
                  if not k.startswith("__") and isinstance(v, (types.FunctionType, type))
                  and getattr(v, "__module__", None) == "__main__")


def figures(limit=6):
    """프로그램이 만든 matplotlib 그림 → PNG(base64) 목록. 화면 없이(Agg) 그렸으므로 plt.show()가 창을 띄우고 기다리지 않는다"""
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is None:
        return []
    out = []
    try:
        for n in plt.get_fignums()[:limit]:
            buf = io.BytesIO()
            plt.figure(n).savefig(buf, format="png", dpi=80, bbox_inches="tight")
            out.append(base64.b64encode(buf.getvalue()).decode("ascii"))
    except Exception:  # 그림 저장 실패는 추적 결과에 영향 주지 않음
        pass
    return out


def main():
    os.environ["MPLBACKEND"] = "Agg"   # 창 없는 별도 프로세스 — plt.show()가 닫히지 않는 창을 기다리지 않게
    req = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    code = req["code"]
    max_steps = int(req.get("max_steps") or 2000)
    real_out = sys.stdout
    out = io.StringIO()
    steps = []
    result = {"steps": steps, "stdout": "", "error": "", "truncated": False}

    feed = io.StringIO(req.get("stdin") or "")

    def fake_input(prompt=""):
        out.write(str(prompt))
        line = feed.readline()
        if not line:
            raise EOFError("입력값이 부족합니다 — 실행 추적의 [입력값] 칸에 input()에 넣을 값을 한 줄에 하나씩 적으세요")
        out.write(line if line.endswith("\n") else line + "\n")
        return line.rstrip("\n")

    def stack_of(frame):
        st = []
        f = frame
        while f is not None:
            if f.f_code.co_filename == FN:
                st.append([f.f_code.co_name, f.f_lineno])
            f = f.f_back
        st.reverse()
        return st

    def record(frame, ev, extra=None):
        if len(steps) >= max_steps:
            result["truncated"] = True
            raise StepLimit()
        st = stack_of(frame)
        s = {"ev": ev, "l": frame.f_lineno, "f": frame.f_code.co_name, "d": len(st) - 1, "st": st,
             "o": len(out.getvalue())}
        if frame.f_code.co_name == "<module>":
            s["v"] = snap(frame.f_globals)
        else:
            s["v"] = snap(frame.f_locals)
            s["g"] = snap(frame.f_globals)
        if extra:
            s.update(extra)
        steps.append(s)

    def tracer(frame, event, arg):
        if frame.f_code.co_filename != FN:
            return None              # 라이브러리 내부는 따라가지 않음
        if event == "line":
            record(frame, "line")
        elif event == "call":
            if frame.f_code.co_name != "<module>":
                record(frame, "call")
        elif event == "return":
            record(frame, "return", {"r": short(arg)})
        elif event == "exception":
            record(frame, "exc", {"e": "%s: %s" % (arg[0].__name__, short(arg[1]))})
        return tracer

    ns = {"__name__": "__main__", "__builtins__": builtins}
    builtins.input = fake_input
    sys.stdin = feed
    sys.stdout = sys.stderr = out
    try:
        compiled = compile(code, FN, "exec")
        sys.settrace(tracer)
        try:
            exec(compiled, ns)
        finally:
            sys.settrace(None)
    except StepLimit:
        result["error"] = "실행 단계가 %d개를 넘어 멈췄습니다 (무한 반복일 수 있음)" % max_steps
    except SyntaxError as e:
        result["error"] = "SyntaxError: %s (L%s)" % (e.msg, e.lineno)
        result["error_type"] = type(e).__name__
        result["error_line"] = e.lineno
    except SystemExit as e:
        if e.code not in (None, 0):
            result["error"] = "SystemExit: %s" % e.code
    except BaseException as e:
        tb = traceback.extract_tb(sys.exc_info()[2])
        lines = [t.lineno for t in tb if t.filename == FN]
        result["error"] = "%s: %s" % (type(e).__name__, e)
        result["error_type"] = type(e).__name__
        result["error_frames"] = [[t.lineno, t.name] for t in tb if t.filename == FN][-8:]   # 오류까지 거쳐 온 학생 코드 줄 (오류 해설용)
        if lines:
            result["error_line"] = lines[-1]
    finally:
        sys.stdout = real_out
    result["figures"] = figures()
    result["details"] = DETAILS
    result["detail_imgs"] = DETAIL_IMGS
    result["stdout"] = out.getvalue()
    result["defs"] = defs(ns)
    real_out.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    real_out.flush()


if __name__ == "__main__":
    main()
