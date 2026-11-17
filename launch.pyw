"""Code Tutor 실행기 — 터미널 창 없이 켜기 (바로가기 'Code Tutor' → .venv\\Scripts\\pythonw.exe launch.pyw).

run.bat의 'uv pip install' 줄(패키지 목록)이 지난번 설치 때와 달라졌을 때만(업데이트로 패키지가 늘어난 경우 등)
창 없이 설치하고, 바로 app.py를 켠다. 설치가 안 되면 메시지 상자로 알리고 run.bat으로 안내한다.
처음 설치(가상환경 만들기·WebView2)는 run.bat이 한다. 표준 라이브러리만.
"""
import hashlib
import os
import re
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
STAMP = BASE / "data" / "launch_pkgs.txt"       # 마지막으로 설치에 성공한 패키지 목록 지문
LOG = BASE / "data" / "launch.log"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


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
    with open(LOG, "w", encoding="utf-8") as log:
        py = Path(sys.executable).with_name("python.exe" if os.name == "nt" else Path(sys.executable).name)
        target = ["--python", str(py)] if py.is_file() else []      # 없으면 run.bat처럼 앱 폴더의 .venv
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
  $s.TargetPath = $env:CT_PYW; $s.Arguments = '"launch.pyw"'; $s.WorkingDirectory = $env:CT_BASE
  $s.Description = 'Code Tutor - 코드·래더 학습 (터미널 창 없이 실행)'; $s.Save()
}
"""


def make_shortcuts():
    """앱 폴더의 'Code Tutor' 바로가기(없으면 만듦)와 바탕화면 바로가기(처음 한 번만 — 지우면 다시 만들지 않음)"""
    if os.name != "nt":
        return
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.is_file():
        return
    links = []
    if not (BASE / "Code Tutor.lnk").exists():
        links.append(str(BASE / "Code Tutor.lnk"))
    flag = BASE / "data" / "shortcut_desktop"
    if not flag.exists():
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                               capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
            desk = r.stdout.strip()
            if desk and Path(desk).is_dir():
                links.append(str(Path(desk) / "Code Tutor.lnk"))
        except Exception:
            pass
    if not links:
        return
    env = {**os.environ, "CT_LNKS": "|".join(links), "CT_PYW": str(pyw), "CT_BASE": str(BASE)}
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", SHORTCUT_PS], env=env,
                       capture_output=True, timeout=30, creationflags=NO_WINDOW)
        flag.parent.mkdir(exist_ok=True)
        flag.write_text("1", encoding="utf-8")
    except Exception:
        pass


def setup():
    """run.bat이 설치를 마친 뒤 부른다: 지금 패키지 목록을 설치된 것으로 기록 + 바로가기"""
    pkgs = packages()
    if pkgs:
        STAMP.parent.mkdir(exist_ok=True)
        STAMP.write_text(stamp(pkgs), encoding="utf-8")
    make_shortcuts()


def main():
    os.chdir(BASE)
    if "--setup" in sys.argv[1:]:
        return setup()
    err = ensure_packages()
    if err:
        message(err + "\n\n이미 깔린 패키지로 켜 봅니다. 안 켜지면 run.bat을 더블클릭해 메시지를 확인하세요.")
    sys.path.insert(0, str(BASE))
    sys.argv = [str(BASE / "app.py")]
    try:
        runpy.run_path(str(BASE / "app.py"), run_name="__main__")
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001  (창이 없으니 오류를 메시지 상자로)
        message(f"Code Tutor를 켜지 못했습니다:\n{type(e).__name__}: {e}\n\nrun.bat을 더블클릭하거나 '.venv\\Scripts\\python app.py'로 실행해 오류를 확인하세요.")
        raise


if __name__ == "__main__":
    main()
