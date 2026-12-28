"""앱 업데이트(updater.py): 가짜 GitHub(네트워크 안 씀)로 확인·zip 덮어쓰기·백업·git pull 확인.
실행: python -m unittest tests.test_updater"""
import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import updater  # noqa: E402

OLD, NEW = "a" * 40, "b" * 40


def zipball(files, root="inpusanstation-code-code-tutor-bbbbbbb/"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(root, "")
        for k, v in files.items():
            z.writestr(root + k, v)
    return buf.getvalue()


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class ZipModeTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        for k, v in {"app.py": "old app", "ui/index.html": "<html>", "run.bat": "old bat", "gone.py": "x",
                     "data/codetutor.db": "학생 기록", "keep_local.txt": "내 파일"}.items():
            (self.base / k).parent.mkdir(parents=True, exist_ok=True)
            (self.base / k).write_text(v, encoding="utf-8")
        self.u = updater.Updater(self.base, self.base / "data", lambda: "tok")
        self.zip = zipball({"app.py": "new app", "ui/index.html": "<html>", "run.bat": "new bat", "new.py": "n",
                            "data/codetutor.db": "덮어쓰면 안 됨", "__pycache__/x.pyc": "c", ".github/w.yml": "w"})
        self.calls = []

        def js(url):
            self.calls.append(url)
            if url.endswith("/commits/main"):
                return {"sha": NEW, "commit": {"message": "새 기능\n\n본문", "committer": {"date": "2026-11-16T00:00:00Z"}}}
            if "/compare/" in url:
                return {"status": "ahead", "commits": [{"sha": NEW, "commit": {"message": "새 기능", "committer": {"date": "d"}}}],
                        "files": [{"filename": "app.py", "status": "modified"}, {"filename": "gone.py", "status": "removed"},
                                  {"filename": "new.py", "status": "added"}]}
            raise AssertionError(url)
        self.u._json = js
        self.u._open = lambda url, accept=None, timeout=None: FakeResp(self.zip)

    def test_first_install_unknown_version(self):
        info = self.u.check()
        self.assertTrue(info["available"])
        self.assertEqual(info["current"], "")
        self.assertEqual(info["commits"][0]["msg"], "새 기능")
        r = self.u.apply(info)
        self.assertEqual(sorted(r["changed"]), ["app.py", "new.py", "run.bat"])
        self.assertEqual(r["removed"], [])                            # 지금 버전을 모르면 지우지 않음
        self.assertTrue(r["restart"] and r["deps"])
        self.assertEqual((self.base / "data/codetutor.db").read_text(encoding="utf-8"), "학생 기록")
        self.assertFalse((self.base / "__pycache__").exists())
        self.assertFalse((self.base / ".github").exists())
        self.assertEqual((self.base / "keep_local.txt").read_text(encoding="utf-8"), "내 파일")
        self.assertEqual(self.u.current(), NEW)
        self.assertEqual((Path(r["backup"]) / "app.py").read_text(encoding="utf-8"), "old app")
        self.assertFalse(self.u.check()["available"])                 # 받은 뒤에는 최신

    def test_known_version_removes_deleted_files(self):
        self.u._save(sha=OLD)
        info = self.u.check()
        self.assertEqual(info["removed"], ["gone.py"])
        r = self.u.apply(info)
        self.assertEqual(r["removed"], ["gone.py"])
        self.assertFalse((self.base / "gone.py").exists())
        self.assertTrue((Path(r["backup"]) / "gone.py").exists())
        self.assertTrue(any("/compare/" + OLD + "..." + NEW in c for c in self.calls))

    def test_rejects_wrong_zip(self):
        self.zip = zipball({"README.md": "다른 저장소"})
        with self.assertRaises(updater.UpdateError):
            self.u.apply()
        self.assertEqual((self.base / "app.py").read_text(encoding="utf-8"), "old app")

    def test_backup_prune(self):
        root = self.base / "data" / "update_backup"
        for n in ("1", "2", "3", "4", "5"):
            (root / n).mkdir(parents=True)
        self.u._prune_backups()
        self.assertEqual(sorted(d.name for d in root.iterdir()), ["3", "4", "5"])


class PublicRepoTest(unittest.TestCase):
    """공개 저장소: 토큰이 없거나 만료돼도 업데이트를 받는다"""
    def open_with(self, token, answer):
        """answer(토큰 헤더 또는 None) → 응답 또는 HTTPError 코드. 보낸 토큰 헤더 목록과 결과(또는 오류 글)를 돌려줌"""
        sent = []

        def urlopen(req, timeout=None):
            sent.append(req.get_header("Authorization"))
            r = answer(sent[-1])
            if isinstance(r, tuple):
                raise urllib.error.HTTPError(req.full_url, r[0], "", r[1], None)
            return r
        u = updater.Updater(tempfile.mkdtemp(), tempfile.mkdtemp(), lambda: token)
        with mock.patch.object(updater.urllib.request, "urlopen", urlopen):
            try:
                return sent, u._open("https://api.github.com/x")
            except updater.UpdateError as e:
                return sent, str(e)

    def test_no_token(self):
        sent, r = self.open_with("", lambda h: FakeResp(b"ok"))
        self.assertEqual((sent, r.read()), ([None], b"ok"))

    def test_expired_token_falls_back(self):
        for code in (401, 403, 404):
            sent, r = self.open_with("old", lambda h: (code, {}) if h else FakeResp(b"ok"))
            self.assertEqual((sent, r.read()), (["Bearer old", None], b"ok"))

    def test_good_token_used_once(self):
        sent, _ = self.open_with("good", lambda h: FakeResp(b"ok"))
        self.assertEqual(sent, ["Bearer good"])

    def test_messages(self):
        self.assertIn("한도", self.open_with("", lambda h: (403, {"X-RateLimit-Remaining": "0"}))[1])
        msg = self.open_with("", lambda h: (404, {}))[1]
        self.assertIn("404", msg)
        self.assertNotIn("비공개", msg)
        self.assertEqual(self.open_with("t", lambda h: (500, {})), (["Bearer t"], "GitHub 응답 오류 500"))

    def test_loop_checks_despite_old_flag_and_errors(self):
        """예전 판이 남긴 needs_token 표시나 한 번의 실패 때문에 자동 확인이 멈추지 않는다"""
        import app

        class Stop(BaseException):
            pass
        data = Path(tempfile.mkdtemp())
        (data / "update.json").write_text('{"needs_token": true}', encoding="utf-8")
        u = updater.Updater(data, data, lambda: "")
        checks, shown, naps = [], [], []

        def check():
            checks.append(1)
            if len(checks) == 1:
                raise updater.UpdateError("GitHub 토큰 …")
            return {"available": True, "latest": NEW, "dirty": True}
        u.check = check

        def sleep(s):
            naps.append(s)
            if len(naps) == 3:                       # 시작 20초 → 1번째 확인(실패) → 2번째 확인(새 버전) → 끝
                raise Stop
        api = types.SimpleNamespace(_updater=lambda: u, _upd=u, _js=lambda fn, v: shown.append((fn, v)), _upd_view=lambda info: info["latest"])
        with mock.patch.object(app, "time", types.SimpleNamespace(sleep=sleep)), \
                mock.patch.object(app, "load_cfg", lambda: {"update_interval": 30}), \
                mock.patch.object(app.keystore, "github_token", lambda: ""):
            with self.assertRaises(Stop):
                app.Api._update_loop(api)
        self.assertEqual(len(checks), 2)
        self.assertEqual(shown, [("onUpdate", NEW)])
        self.assertEqual(naps, [20, 1800, 1800])


class GitModeTest(unittest.TestCase):
    def git(self, cwd, *a):
        return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True).stdout.strip()

    def setUp(self):
        t = Path(tempfile.mkdtemp())
        self.origin, self.work, self.local = t / "origin.git", t / "work", t / "local"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True, capture_output=True)
        for d in (self.work,):
            self.git(d, "config", "user.email", "t@t"); self.git(d, "config", "user.name", "t")
        (self.work / "app.py").write_text("v1")
        self.git(self.work, "add", "."); self.git(self.work, "commit", "-qm", "v1"); self.git(self.work, "push", "-q", "origin", "HEAD:main")
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.local)], check=True, capture_output=True)
        (self.work / "app.py").write_text("v2")
        self.git(self.work, "commit", "-qam", "v2"); self.git(self.work, "push", "-q", "origin", "HEAD:main")
        self.new = self.git(self.work, "rev-parse", "HEAD")
        self.u = updater.Updater(self.local, self.local / "data", lambda: "")
        self.u._json = lambda url: ({"sha": self.new, "commit": {"message": "v2", "committer": {"date": "d"}}}
                                    if url.endswith("/commits/main") else {"status": "ahead", "commits": [], "files": []})

    def test_git_pull(self):
        self.assertEqual(self.u.mode(), "git")
        info = self.u.check()
        self.assertTrue(info["available"])
        self.assertFalse(info["dirty"])
        r = self.u.apply(info)
        self.assertEqual((r["sha"], r["changed"]), (self.new, ["app.py"]))
        self.assertEqual((self.local / "app.py").read_text(), "v2")


if __name__ == "__main__":
    unittest.main()
