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
import types

FN = "<student>"
MAX_VARS = 40
MAX_REPR = 120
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


def snap(ns):
    out = {}
    for k, v in ns.items():
        if k.startswith("__") or isinstance(v, SKIP_TYPES):
            continue
        out[k] = [short(v), tname(v)]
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
    result["stdout"] = out.getvalue()
    result["defs"] = defs(ns)
    real_out.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    real_out.flush()


if __name__ == "__main__":
    main()
