"""앱 업데이트(updater.py): 가짜 GitHub(네트워크 안 씀)로 확인·zip 덮어쓰기·백업·git pull 확인.
실행: python -m unittest tests.test_updater"""
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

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
