"""Code Tutor 실행기 — 터미널 창 없이 켜기. 표준 라이브러리만 (원래 설치된 파이썬으로도, 가상환경 파이썬으로도 돈다).

uv가 만든 가상환경의 .venv\\Scripts\\pythonw.exe는 진짜 파이썬이 아니라 대리 실행 파일이라 콘솔 창이 붙을 수 있다.
그래서 앱은 .venv\\pyvenv.cfg의 home에 있는 **원래 파이썬의 pythonw.exe**(콘솔 없음)로 띄우고, 환경변수
__PYVENV_LAUNCHER__로 가상환경을 알려 준다 (가상환경 대리 실행 파일이 원래 하는 방식 — CPython getpath).

- 바로가기 'Code Tutor' = 원래 파이썬 pythonw.exe "…\\launch.pyw" (run.bat이 'launch.pyw --setup'으로 만든다)
- run.bat·업데이트 뒤 다시 시작도 이 실행기로 켠다
- run.bat의 'uv pip install' 줄(패키지 목록)이 지난번 설치 때와 다르면(업데이트로 패키지가 늘면) 창 없이 설치
- 앱이 켜지자마자 꺼지면 오류(data\\app_err.log 끝부분)를 메시지 상자로
처음 설치(가상환경 만들기·WebView2)는 run.bat이 한다.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
VENV = BASE / ".venv"
STAMP = BASE / "data" / "launch_pkgs.txt"       # 마지막으로 설치에 성공한 패키지 목록 지문
LOG = BASE / "data" / "launch.log"
ERR = BASE / "data" / "app_err.log"              # 앱의 표준 오류 (창이 없으니 파일로)
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
NEW_GROUP = 0x00000200 if os.name == "nt" else 0
BREAKAWAY = 0x01000000 if os.name == "nt" else 0   # CREATE_BREAKAWAY_FROM_JOB


def popen_free(args, **kw):
    """부모의 작업 묶음(Job object)에서 빠져나와 띄운다 — uv 가상환경의 python.exe(대리 실행 파일)는 자식을
    '내가 끝나면 같이 끝나는' 묶음에 넣어서, 그걸 거쳐 켠 앱이 아무 기록 없이 꺼질 수 있다. 묶음이 허락하지 않으면 그냥"""
    flags = kw.pop("creationflags", 0)
    if BREAKAWAY:
        try:
            return subprocess.Popen(args, creationflags=flags | BREAKAWAY, **kw)
        except OSError:
            pass
    return subprocess.Popen(args, creationflags=flags, **kw)


def packages(bat=None):
    """run.bat의 'uv pip install -q 패키지…' 줄 → 패키지 목록 (못 찾으면 [])"""
    try:
        text = (bat or BASE / "run.bat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    m = re.search(r"^\s*uv\s+pip\s+install\s+(?:-q\s+)?(.+?)\s*$", text, re.M)
    return [p for p in m.group(1).split() if not p.startswith("-")] if m else []


def stamp(pkgs):
    return hashlib.sha1(" ".join(sorted(pkgs)).encode()).hexdigest()


def venv_exe(name, venv=None):
    """가상환경 안의 실행 파일 (python.exe / pythonw.exe — 리눅스면 bin/python)"""
    return (venv or VENV) / ("Scripts" if os.name == "nt" else "bin") / (name if os.name == "nt" else "python")


def venv_home(venv=None):
    """pyvenv.cfg의 home (원래 파이썬이 있는 폴더) 또는 None"""
    try:
        for ln in ((venv or VENV) / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace").splitlines():
            k, _, v = ln.partition("=")
            if k.strip().lower() == "home" and v.strip():
                return Path(v.strip())
    except OSError:
        pass
    return None


def gui_python(venv=None, nt=None):
    """앱을 띄울 콘솔 없는 파이썬 → (실행 파일, 추가 환경변수). 원래 파이썬 pythonw.exe + __PYVENV_LAUNCHER__,
    못 찾으면 가상환경의 pythonw.exe (콘솔이 붙을 수 있음)"""
    venv = venv or VENV
    if not (os.name == "nt" if nt is None else nt):
        return str(venv / "bin" / "python"), {}
    home = venv_home(venv)
    if home and (home / "pythonw.exe").is_file():
        return str(home / "pythonw.exe"), {"__PYVENV_LAUNCHER__": str(venv / "Scripts" / "pythonw.exe")}
    return str(venv / "Scripts" / "pythonw.exe"), {}


def find_uv():
    uv = shutil.which("uv")
    if uv:
        return uv
    for d in (Path.home() / ".local" / "bin", Path.home() / ".cargo" / "bin"):
        for name in ("uv.exe", "uv"):
            if (d / name).is_file():
                return str(d / name)
    return None


def message(text):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Code Tutor", 0x30)
    except Exception:
        print(text, file=sys.stderr)


def ensure_packages():
    """패키지 목록이 바뀌었으면 창 없이 설치. 반환: 오류 문장 또는 ''"""
    pkgs = packages()
    if not pkgs:
        return ""
    want = stamp(pkgs)
    try:
        if STAMP.read_text(encoding="utf-8").strip() == want:
            return ""
    except OSError:
        pass
    uv = find_uv()
    if not uv:
        return "uv를 찾지 못해 새 패키지를 설치하지 못했습니다."
    STAMP.parent.mkdir(exist_ok=True)
    py = venv_exe("python.exe")
    target = ["--python", str(py)] if py.is_file() else []          # 없으면 run.bat처럼 앱 폴더의 .venv
    with open(LOG, "w", encoding="utf-8") as log:
        r = subprocess.run([uv, "pip", "install", "-q", *target, *pkgs], cwd=str(BASE),
                           stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    if r.returncode:
        return f"패키지 설치에 실패했습니다 (자세한 내용: {LOG})."
    STAMP.write_text(want, encoding="utf-8")
    return ""


SHORTCUT_PS = r"""
$w = New-Object -ComObject WScript.Shell
foreach ($p in $env:CT_LNKS.Split('|')) {
  if (-not $p) { continue }
  $s = $w.CreateShortcut($p)
  $s.TargetPath = $env:CT_PYW; $s.Arguments = '"' + $env:CT_LAUNCH + '"'; $s.WorkingDirectory = $env:CT_BASE
  $s.Description = 'Code Tutor - 코드·래더 학습 (터미널 창 없이 실행)'; $s.Save()
}
"""


def make_shortcuts():
    """'Code Tutor' 바로가기 — 앱 폴더(늘 새로: 예전 바로가기는 콘솔이 붙는 가상환경 pythonw를 가리켰다)와
    바탕화면(처음 한 번 + 예전 실행기가 만든 것이 남아 있으면 한 번 고침, 지우면 다시 만들지 않음)"""
    if os.name != "nt":
        return
    pyw, _ = gui_python()
    if not Path(pyw).is_file():
        return
    links = [str(BASE / "Code Tutor.lnk")]
    flag = BASE / "data" / "shortcut_desktop"
    try:
        made = flag.read_text(encoding="utf-8").strip()
    except OSError:
        made = ""
    if made != "2":
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                               capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
            desk = Path(r.stdout.strip()) if r.stdout.strip() else None
            if desk and desk.is_dir() and (made == "" or (desk / "Code Tutor.lnk").exists()):
                links.append(str(desk / "Code Tutor.lnk"))
        except Exception:
            pass
    env = {**os.environ, "CT_LNKS": "|".join(links), "CT_PYW": pyw, "CT_LAUNCH": str(BASE / "launch.pyw"), "CT_BASE": str(BASE)}
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", SHORTCUT_PS], env=env,
                       capture_output=True, timeout=30, creationflags=NO_WINDOW)
        flag.parent.mkdir(exist_ok=True)
        flag.write_text("2", encoding="utf-8")
    except Exception:
        pass


def setup():
    """run.bat이 설치를 마친 뒤 부른다: 지금 패키지 목록을 설치된 것으로 기록 + 바로가기"""
    pkgs = packages()
    if pkgs:
        STAMP.parent.mkdir(exist_ok=True)
        STAMP.write_text(stamp(pkgs), encoding="utf-8")
    make_shortcuts()


def start_app(wait=6.0):
    """앱을 콘솔 없는 파이썬으로 띄운다. wait초 안에 오류로 꺼지면 오류를 메시지 상자로. 반환: 종료 코드 또는 None(켜져 있음)"""
    exe, extra = gui_python()
    ERR.parent.mkdir(exist_ok=True)
    env = {**os.environ, **extra, "CODETUTOR_LAUNCHED_BY": "launch.pyw (원래 파이썬 pythonw)" if extra else "launch.pyw (가상환경 pythonw)"}
    env.pop("CODETUTOR_QUIET", None)
    try:                                                            # 이어 쓰되 커지면 뒷부분만 (꺼진 이유가 다음 실행에 지워지지 않게)
        if ERR.exists() and ERR.stat().st_size > 256 * 1024:
            ERR.write_bytes(ERR.read_bytes()[-128 * 1024:])
    except OSError:
        pass
    with open(ERR, "a", encoding="utf-8") as err:
        err.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} 실행\n")
        err.flush()
        p = popen_free([exe, str(BASE / "app.py")], cwd=str(BASE), env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=err, creationflags=NEW_GROUP | NO_WINDOW)
    t0 = time.time()
    while time.time() - t0 < wait:
        code = p.poll()
        if code is not None:
            if code:
                try:
                    tail = "\n".join(ERR.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-8:])
                except OSError:
                    tail = ""
                message(f"Code Tutor가 켜지자마자 꺼졌습니다 (종료 코드 {code}).\n\n{tail}\n\n"
                        "run.bat을 더블클릭하거나 '.venv\\Scripts\\python app.py'로 실행해 오류를 확인하세요.")
            return code
        time.sleep(0.25)
    return None


def spawn():
    """run.bat용: 이 실행기를 창 없이 다시 띄우고 바로 끝낸다 (앱이 켜지는지 지켜보는 동안 run.bat 창이 남지 않게)"""
    exe = gui_python()[0]                      # 원래 파이썬으로 (대리 실행 파일 python.exe의 작업 묶음을 물려받지 않게) — 실행기는 표준 라이브러리만
    if not Path(exe).is_file():
        exe = sys.executable
    popen_free([exe, str(BASE / "launch.pyw")], cwd=str(BASE), stdin=subprocess.DEVNULL,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NEW_GROUP | NO_WINDOW)


def main():
    os.chdir(BASE)
    if "--setup" in sys.argv[1:]:
        return setup()
    if "--spawn" in sys.argv[1:]:
        return spawn()
    err = ensure_packages()
    if err:
        message(err + "\n\n이미 깔린 패키지로 켜 봅니다. 안 켜지면 run.bat을 더블클릭해 메시지를 확인하세요.")
    start_app()


if __name__ == "__main__":
    main()
