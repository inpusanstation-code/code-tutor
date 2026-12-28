"""Code Tutor 업데이트 — GitHub 저장소 main에 새 커밋이 올라오면 받아서 앱 폴더에 덮어쓴다 (Hearth 모바일의 🔔 업데이트와 같은 생각).

- 확인: GitHub API로 main의 최신 커밋과 지금 버전을 비교 (바뀐 커밋 목록·파일 목록).
- 받기: zip으로 설치한 앱(README 방식)은 그 커밋의 zip을 받아 바뀐 파일만 덮어쓰고, 저장소에서 지운 파일은 지운다.
  덮어쓰거나 지우는 파일은 data/update_backup/에 먼저 남긴다 (최근 3번). data/·.venv/는 건드리지 않는다.
  git으로 받은(clone) 폴더면 'git pull --ff-only'.
- 파이썬 파일은 이미 불러와 있으므로 앱을 다시 시작해야 적용된다 (run.bat으로 다시 시작 → 새 패키지도 설치).
공개 저장소라 토큰 없이 받는다. 토큰은 선택 — 넣으면 GitHub 요청 한도가 늘어난다 (Windows 자격 증명 관리자에 보관, keystore.github_token).
표준 라이브러리만 쓴다.
"""
import io
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = "inpusanstation-code/code-tutor"
BRANCH = "main"
API = f"https://api.github.com/repos/{REPO}"
SKIP_TOP = {"data", ".venv", ".git", ".github", ".claude"}   # 덮어쓰지도 지우지도 않는 맨 위 폴더
MUST = ("app.py", "ui/index.html", "run.bat")                # 받은 zip이 이 앱이 맞는지
BACKUP_KEEP = 3
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class UpdateError(Exception):
    pass


def _skip(rel):
    parts = rel.split("/")
    return parts[0] in SKIP_TOP or "__pycache__" in parts or rel.endswith((".pyc", ".bak"))


class Updater:
    def __init__(self, base, data, token_fn):
        self.base, self.data = Path(base), Path(data)
        self.token_fn = token_fn            # () → 토큰 문자열 ('' 이면 토큰 없이 시도)
        self.state_file = self.data / "update.json"
        self.lock = threading.Lock()

    # ── 상태 ─────────────────────────────────────────────
    def state(self):
        try:
            d = json.loads(self.state_file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def _save(self, **kw):
        d = {**self.state(), **kw}
        self.data.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def mode(self):
        return "git" if (self.base / ".git").exists() else "zip"

    def _git(self, *args, timeout=60):
        r = subprocess.run(["git", "-C", str(self.base), *args], capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        if r.returncode:
            raise UpdateError((r.stderr or r.stdout).strip()[:600] or f"git {args[0]} 실패")
        return r.stdout.strip()

    def current(self):
        """지금 앱 파일이 어느 커밋 것인가 ('' = 모름: zip으로 처음 설치하고 아직 한 번도 업데이트하지 않음)"""
        if self.mode() == "git":
            try:
                return self._git("rev-parse", "HEAD")
            except Exception:
                head = (self.base / ".git" / "HEAD")
                try:
                    t = head.read_text().strip()
                    if t.startswith("ref: "):
                        return (self.base / ".git" / t[5:]).read_text().strip()
                    return t
                except Exception:
                    return ""
        return self.state().get("sha", "")

    def git_dirty(self):
        try:
            return bool(self._git("status", "--porcelain", "--untracked-files=no"))
        except Exception:
            return False

    # ── GitHub ───────────────────────────────────────────
    def _open(self, url, accept="application/vnd.github+json", timeout=20):
        headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "CodeTutor-Updater"}
        tok = (self.token_fn() or "").strip()
        try:
            if tok:
                try:
                    return urllib.request.urlopen(urllib.request.Request(url, headers={**headers, "Authorization": f"Bearer {tok}"}), timeout=timeout)
                except urllib.error.HTTPError as e:
                    if e.code not in (401, 403, 404):
                        raise                    # 만료되거나 권한이 없는 토큰이면 → 공개 저장소라 토큰 없이 다시
            return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) and e.headers.get("X-RateLimit-Remaining") == "0":
                raise UpdateError("GitHub 요청 한도를 넘었습니다 — 잠시 뒤 다시 확인하세요 (토큰을 넣으면 한도가 늘어납니다).") from None
            if e.code in (401, 403, 404):
                raise UpdateError(f"GitHub에서 {REPO} 저장소를 읽지 못했습니다 ({e.code}) — 잠시 뒤 다시 확인하세요.") from None
            raise UpdateError(f"GitHub 응답 오류 {e.code}") from None
        except urllib.error.URLError as e:
            raise UpdateError(f"GitHub에 연결하지 못했습니다 — 인터넷 연결을 확인하세요 ({e.reason})") from None

    def _json(self, url):
        with self._open(url) as r:
            return json.loads(r.read().decode("utf-8"))

    # ── 확인 ─────────────────────────────────────────────
    def check(self):
        """{mode, current, latest, available, commits:[{sha,msg,date}], files:[…], removed:[…], ahead, error?, checked}"""
        with self.lock:
            return self._check()

    def _check(self):
        cur = self.current()
        c = self._json(f"{API}/commits/{BRANCH}")
        sha = c["sha"]
        out = {"mode": self.mode(), "current": cur, "latest": sha, "available": bool(sha != cur),
               "latest_msg": c["commit"]["message"].split("\n")[0], "latest_date": c["commit"]["committer"]["date"],
               "commits": [], "files": [], "removed": [], "checked": time.time(), "dirty": False}
        if out["available"] and cur:
            try:
                cmp = self._json(f"{API}/compare/{cur}...{sha}")
                if cmp.get("status") == "behind":       # 이 폴더가 GitHub보다 앞섬 (개발 중) → 받을 것 없음
                    out["available"], out["ahead"] = False, True
                for x in reversed(cmp.get("commits") or []):
                    out["commits"].append({"sha": x["sha"][:7], "msg": x["commit"]["message"].split("\n")[0],
                                           "date": x["commit"]["committer"]["date"]})
                for f in cmp.get("files") or []:
                    if f.get("status") == "removed":
                        out["removed"].append(f["filename"])
                    else:
                        out["files"].append(f["filename"])
                    if f.get("status") == "renamed" and f.get("previous_filename"):
                        out["removed"].append(f["previous_filename"])
            except UpdateError:
                pass                                    # 지금 커밋을 GitHub이 모름(올리지 않은 커밋 등) → 목록 없이
        if out["available"] and not out["commits"]:
            out["commits"].append({"sha": sha[:7], "msg": out["latest_msg"], "date": out["latest_date"]})
        if out["mode"] == "git":
            out["dirty"] = self.git_dirty()
        self._save(last_check=out["checked"], latest=sha, last=out)
        return out

    # ── 받기 ─────────────────────────────────────────────
    def apply(self, info=None):
        """새 버전을 받아 적용. 결과 {sha, changed:[…], removed:[…], restart, deps}"""
        with self.lock:
            info = info or self._check()
            if not info.get("available"):
                return {"sha": info["latest"], "changed": [], "removed": [], "restart": False, "deps": False}
            if self.mode() == "git":
                return self._apply_git(info)
            return self._apply_zip(info)

    def _apply_git(self, info):
        before = self.current()
        try:
            self._git("pull", "--ff-only", "origin", BRANCH, timeout=180)
        except FileNotFoundError:
            raise UpdateError("git이 설치돼 있지 않아 받을 수 없습니다 — 이 폴더는 git으로 받은 폴더입니다.") from None
        except UpdateError as e:
            raise UpdateError(f"git pull이 실패했습니다 (이 폴더에서 고친 파일이 있으면 먼저 정리하세요):\n{e}") from None
        after = self.current()
        changed = self._git("diff", "--name-only", before, after).splitlines() if before and after and before != after else []
        return {"sha": after, "changed": changed, "removed": [], "restart": bool(changed),
                "deps": "run.bat" in changed}

    def _apply_zip(self, info):
        sha = info["latest"]
        with self._open(f"{API}/zipball/{sha}", accept="application/vnd.github+json", timeout=120) as r:
            blob = r.read()
        try:
            z = zipfile.ZipFile(io.BytesIO(blob))
        except zipfile.BadZipFile:
            raise UpdateError("받은 파일이 zip이 아닙니다 — 다시 시도하세요.") from None
        files = {}
        for n in z.namelist():
            if n.endswith("/") or "/" not in n:
                continue
            rel = n.split("/", 1)[1]                    # 'owner-repo-sha/' 맨 위 폴더 빼기
            if rel and not _skip(rel) and ".." not in rel.split("/"):
                files[rel] = n
        if not all(m in files for m in MUST):
            raise UpdateError("받은 zip에 Code Tutor 파일(app.py 등)이 없습니다 — 저장소가 맞는지 확인하세요.")
        cur = info.get("current") or ""
        bak = self.data / "update_backup" / f"{time.strftime('%Y%m%d-%H%M%S')}_{cur[:7] or 'unknown'}"
        changed, removed = [], []

        def backup(rel, p):
            d = bak / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, d)

        for rel, n in sorted(files.items()):
            data = z.read(n)
            p = self.base / rel
            if p.is_file() and p.read_bytes() == data:
                continue
            if p.is_file():
                backup(rel, p)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".part")
            tmp.write_bytes(data)
            os.replace(tmp, p)
            changed.append(rel)
        for rel in info.get("removed") or []:           # 저장소에서 지운 파일 (지금 버전을 알 때만 목록이 있음)
            p = self.base / rel
            if rel in files or _skip(rel) or not p.is_file():
                continue
            backup(rel, p)
            p.unlink()
            removed.append(rel)
        self._save(sha=sha, applied=time.time())
        self._prune_backups()
        return {"sha": sha, "changed": changed, "removed": removed, "restart": bool(changed or removed),
                "deps": "run.bat" in changed, "backup": str(bak) if (changed or removed) else ""}

    def _prune_backups(self):
        root = self.data / "update_backup"
        if not root.is_dir():
            return
        dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name)
        for d in dirs[:-BACKUP_KEEP]:
            shutil.rmtree(d, ignore_errors=True)
