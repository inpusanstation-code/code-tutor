"""갑자기 꺼지는 문제 진단·완화 — 기록은 data/crash.log, 지난 실행이 정상 종료했는지는 data/session.json.

- 파이썬: 네이티브 충돌(faulthandler, 그 순간 모든 스레드 위치), 처리 안 된 예외(메인·스레드)를 기록
- .NET(pywebview Windows = WinForms + WebView2, pythonnet): UI 스레드 예외는 잡아서 기록하고 앱은 계속(CatchException),
  그 밖의 처리 안 된 예외는 기록 (프로세스가 꺼지는 것은 막을 수 없음)
- WebView2 화면 프로세스가 죽으면 기록하고 화면을 다시 불러옴 (흰 화면·멈춤 대신)
- 다음 실행 때 지난 실행이 정상 종료하지 않았으면 last_crash()가 그때 기록 끝부분을 돌려줌 → 화면이 알림
표준 라이브러리만 (.NET 부분은 pythonnet이 있을 때만).
"""
import atexit
import faulthandler
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

MAX_LOG = 512 * 1024            # crash.log가 이보다 커지면 뒷부분 절반만 남김
_state = {"file": None, "dir": None, "prev": None, "clean": False}
_crumbs, _crumb_lock = [], threading.Lock()     # 마지막 동작 (화면 → 백엔드 요청 이름 등) — data/last_actions.log에 1초마다
CRUMBS = 60
HEADER = "==== 시작 "


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    f = _state["file"]
    if f is None:
        return
    try:
        f.write(f"[{_now()}] {msg.rstrip()}\n")
        f.flush()
    except Exception:
        pass


def crumb(what):
    """마지막 동작 한 줄 (인자 값은 넣지 않는다 — 코드·키가 파일에 남지 않게)"""
    with _crumb_lock:
        _crumbs.append(f"{time.strftime('%H:%M:%S')} {what}")
        del _crumbs[:-CRUMBS]
        _state["crumb_dirty"] = True


def _usage():
    """메모리(작업 집합·커밋)·스레드 수 — 메모리가 계속 늘다 꺼지는지 보려고"""
    out = [f"스레드 {threading.active_count()}"]
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            m = PMC()
            m.cb = ctypes.sizeof(PMC)
            k, ps = ctypes.windll.kernel32, ctypes.windll.psapi
            k.GetCurrentProcess.restype = wintypes.HANDLE
            ps.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            if ps.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(m), m.cb):
                out.insert(0, f"메모리 {m.WorkingSetSize // 1048576}MB (커밋 {m.PagefileUsage // 1048576}MB)")
        except Exception:
            pass
    return " · ".join(out)


def _crumb_writer():
    beat, beats = time.time(), 0
    while True:
        time.sleep(1)
        if time.time() - beat >= 60:                  # 1분마다 '살아 있음' — 갑자기 꺼지면 언제였는지 1분 단위로
            beat, beats = time.time(), beats + 1
            u = _usage()
            crumb(f"살아 있음 · {u}")
            if beats % 5 == 0:                        # crash.log에도 5분마다 (파일 하나만 봐도 언제까지 살아 있었는지)
                log(f"살아 있음 · {u}")
        if not _state.get("crumb_dirty") or _state["dir"] is None:
            continue
        with _crumb_lock:
            text, _state["crumb_dirty"] = "\n".join(_crumbs) + "\n", False
        try:
            tmp = _state["dir"] / "last_actions.tmp"
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, _state["dir"] / "last_actions.log")
        except OSError:
            pass


def _in_job():
    """이 프로세스가 작업 묶음(Job object) 안에 있는지 — 묶음을 만든 쪽이 끝나면 같이 끝날 수 있다 ('예'/'아니오'/'?')"""
    if os.name != "nt":
        return "-"
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = wintypes.HANDLE                       # 64비트 핸들 (기본 int면 잘려서 실패했다)
        k.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        b = wintypes.BOOL(0)
        ok = k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(b))
        return ("예" if b.value else "아니오") if ok else f"? (오류 {ctypes.GetLastError()})"
    except Exception:
        return "?"


def _real_exe():
    """실제로 돌고 있는 실행 파일 (sys.executable은 __PYVENV_LAUNCHER__면 가상환경 경로로 보임)"""
    if os.name != "nt":
        return sys.executable
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetModuleFileNameW(None, buf, 1024)
        return buf.value
    except Exception:
        return "?"


def _pid_alive(pid):
    if not pid or pid == os.getpid():
        return False
    try:
        if os.name == "nt":
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259                                            # STILL_ACTIVE
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def _tail(path, chars):
    try:
        t = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return t[-chars:]


def setup(data_dir, app="Code Tutor"):
    """앱 시작할 때 한 번. 지난 실행이 정상 종료하지 않았으면 _state['prev']에 그때 정보"""
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    _state["dir"] = d
    path, sess = d / "crash.log", d / "session.json"
    try:                                                                       # 지난 실행
        prev = json.loads(sess.read_text(encoding="utf-8"))
        if not prev.get("clean") and not _pid_alive(prev.get("pid")):
            text = _tail(path, 200000)
            last = text.rsplit(HEADER, 1)[-1] if HEADER in text else text
            err = _tail(d / "app_err.log", 3000)
            _state["prev"] = {"start": prev.get("start", ""), "log": (HEADER + last)[-6000:] if last else "",
                              "stderr": err.strip()[-3000:], "actions": _tail(d / "last_actions.log", 4000).strip()}
    except Exception:
        pass
    try:                                                                       # 크면 뒷부분만
        if path.exists() and path.stat().st_size > MAX_LOG:
            keep = path.read_bytes()[-MAX_LOG // 2:]
            path.write_bytes(keep)
    except Exception:
        pass
    try:
        f = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    _state["file"] = f
    f.write(f"\n{HEADER}{_now()} pid={os.getpid()} python={sys.version.split()[0]} exe={sys.executable}\n"
            f"  실제 실행 파일={_real_exe()} 켠 방법={os.environ.get('CODETUTOR_LAUNCHED_BY') or '직접(run.bat의 pythonw 또는 가상환경 대리 실행 파일)'}"
            f" 부모 pid={os.getppid() if hasattr(os, 'getppid') else '?'} 작업 묶음(Job) 안={_in_job()}\n")
    f.flush()
    try:                                                                       # 지난 실행의 마지막 동작은 last_crash가 읽은 뒤 새로
        (d / "last_actions.log").replace(d / "last_actions.prev.log")
    except OSError:
        pass
    threading.Thread(target=_crumb_writer, name="crumbs", daemon=True).start()
    try:
        faulthandler.enable(file=f, all_threads=True)                          # 접근 위반 등 네이티브 충돌 때 모든 스레드 위치
    except Exception:
        pass

    def hook(t, v, tb):
        _state["main_error"] = True
        log("처리 안 된 예외 (메인)\n" + "".join(traceback.format_exception(t, v, tb)))
        sys.__excepthook__(t, v, tb)
    sys.excepthook = hook

    def thook(a):
        if a.exc_type is SystemExit:
            return
        log(f"처리 안 된 예외 (스레드 {getattr(a.thread, 'name', '?')})\n" + "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))
    threading.excepthook = thook
    try:
        sess.write_text(json.dumps({"pid": os.getpid(), "start": _now(), "clean": False, "app": app}), encoding="utf-8")
    except OSError:
        pass
    def at_exit():                     # 파이썬이 정상적으로 끝남 (네이티브 충돌·강제 종료면 여기 안 옴) — 메인 예외로 끝났으면 비정상으로 남김
        if _state.get("main_error"):
            log("처리 안 된 예외로 종료")
        else:
            mark_clean("파이썬 종료")
    atexit.register(at_exit)


def mark_clean(why="정상 종료"):
    """정상 종료할 때 (창을 닫아 webview.start()가 끝남, 업데이트 뒤 다시 시작 등)"""
    if _state["clean"]:
        return
    _state["clean"] = True
    log(why)
    d = _state["dir"]
    if d is None:
        return
    try:
        p = d / "session.json"
        s = json.loads(p.read_text(encoding="utf-8"))
        s.update(clean=True, end=_now())
        p.write_text(json.dumps(s), encoding="utf-8")
    except Exception:
        pass


def last_crash():
    """지난 실행이 갑자기 꺼졌으면 {start, log, stderr} (한 번만), 아니면 None"""
    p, _state["prev"] = _state["prev"], None
    return p


def install_dotnet():
    """WinForms·.NET 처리 안 된 예외 처리기 — 창을 만들기 전(webview.start 전)에 불러야 CatchException이 먹는다"""
    if os.name != "nt":
        return False
    try:
        try:                                    # pywebview(winforms.py)와 같은 순서로 런타임을 고름 — 다르면 pywebview가 못 불러올 수 있다
            import clr
        except Exception:
            os.environ["PYTHONNET_RUNTIME"] = "coreclr"
            import clr
        clr.AddReference("System.Windows.Forms")
        from System import AppDomain, UnhandledExceptionEventHandler
        from System.Threading import ThreadExceptionEventHandler
        from System.Windows.Forms import Application, UnhandledExceptionMode
    except Exception as e:  # noqa: BLE001
        log(f".NET 처리기를 걸지 못함: {e}")
        return False
    try:
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException)
    except Exception as e:  # noqa: BLE001  (이미 창이 있으면 안 됨)
        log(f"SetUnhandledExceptionMode 실패: {e}")

    def on_ui(sender, args):
        log(f".NET UI 스레드 예외 (잡음 — 앱은 계속): {args.Exception}")
    Application.ThreadException += ThreadExceptionEventHandler(on_ui)
    log(".NET 예외 처리기 걸림 (WinForms UI 스레드 예외는 잡아서 기록)")

    def on_any(sender, args):
        log(f".NET 처리 안 된 예외 (종료 중={args.IsTerminating}): {args.ExceptionObject}")
    AppDomain.CurrentDomain.UnhandledException += UnhandledExceptionEventHandler(on_any)
    _state["dotnet"] = (on_ui, on_any)          # 처리기가 쓰레기 수집되지 않게
    return True


def watch_webview(window):
    """WebView2 화면 프로세스가 죽으면 기록하고 다시 불러옴. window.events.loaded에서 부른다"""
    if os.name != "nt":
        return
    form = getattr(window, "native", None)
    wv = getattr(form, "webview", None)
    if wv is None or getattr(window, "_cg_watch", False):
        return
    try:
        from System import Action

        def attach():
            core = wv.CoreWebView2
            if core is None:
                return

            def failed(sender, args):
                kind = str(getattr(args, "ProcessFailedKind", "?"))
                log(f"WebView2 프로세스 실패: {kind} ({getattr(args, 'Reason', '')})")
                if "Render" in kind or "Frame" in kind:              # 화면(렌더러)만 죽음 → 다시 불러오기
                    try:
                        form.BeginInvoke(Action(lambda: wv.Reload()))
                        log("화면을 다시 불러옴")
                    except Exception as e:  # noqa: BLE001
                        log(f"다시 불러오기 실패: {e}")
            core.ProcessFailed += failed
            window._cg_watch = failed
            log("WebView2 감시 걸림")
        form.Invoke(Action(attach))
    except Exception as e:  # noqa: BLE001
        log(f"WebView2 감시를 걸지 못함: {e}")
