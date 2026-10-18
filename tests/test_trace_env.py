"""실행 추적 환경 고르기: 파일 근처 가상환경 자동 → 문서별 직접 고르기 → 모듈 없음 안내 (임시 폴더·DB, 실제 가상환경을 임시로 만듦).
실행: python -m unittest tests.test_trace_env"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402


class TraceEnvTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.proj = cls.tmp / "proj"
        (cls.proj / "src" / "deep").mkdir(parents=True)
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(cls.proj / ".venv")], check=True)

    def setUp(self):
        self.saved = (app.DB_PATH, app.CFG_PATH)
        app.DB_PATH, app.CFG_PATH = self.tmp / "t.db", self.tmp / "c.json"
        app.CFG_PATH.write_text(json.dumps({"ai_shared": False}), encoding="utf-8")
        app.init_db()
        self.api = app.Api.__new__(app.Api)
        self.api._mv_envs = lambda: []                      # 실제 ModViz 설정은 안 읽음

    def tearDown(self):
        app.DB_PATH, app.CFG_PATH = self.saved

    def doc(self, rel, code="import sys\nprint(sys.prefix)\n"):
        f = self.proj / rel if rel else self.tmp / "loose.py"
        f.write_text(code, encoding="utf-8")
        return self.api._open_path(f, None, {"t": 1})["id"]

    def test_near_venv_from_subfolder(self):
        did = self.doc("src/deep/a.py")
        r = self.api.trace_run(self.api._doc(did)["content"], "", did)
        self.assertEqual(r["env"]["source"], "near")
        self.assertIn("proj/.venv", r["python"])
        self.assertIn(str(self.proj / ".venv"), r["stdout"])           # 정말 그 가상환경으로 실행됨

    def test_fallback_mv_then_app(self):
        did = self.doc(None)                                            # 근처에 가상환경 없음
        self.assertEqual(self.api._trace_env(self.api._doc(did))["source"], "app")
        fake = {"id": "e1", "name": "다른 프로젝트", "python": sys.executable}
        self.api._mv_envs = lambda: [(fake, True)]
        self.assertEqual(self.api._trace_env(self.api._doc(did))["name"], "다른 프로젝트")

    def test_pick_per_doc_and_auto(self):
        did = self.doc("src/b.py")
        info = self.api.trace_env_set(did, "app")
        self.assertEqual(info["current"]["source"], "app")
        self.assertEqual(self.api._doc(did)["content"], (self.proj / "src" / "b.py").read_text(encoding="utf-8"))
        self.assertEqual(self.api.trace_env_set(did, "auto")["current"]["source"], "near")
        self.assertIn("error", self.api.trace_env_set(did, "rm -rf"))
        info = self.api.trace_env_set(did, "py:" + str(self.tmp / "없는" / "python.exe"))
        self.assertEqual(info["current"]["source"], "near")              # 없어진 환경 → 자동, 알림
        self.assertIn("찾을 수 없어", info["current"]["note"])
        names = [o["choice"] for o in info["options"]]
        self.assertEqual((names[0], names[-1]), ("auto", "app"))

    def test_missing_module_hint(self):
        did = self.doc("src/c.py", "import numpy_없는_모듈\n")
        r = self.api.trace_run(self.api._doc(did)["content"], "", did)
        self.assertIn("'numpy_없는_모듈' 모듈이 없습니다", r.get("hint", ""))
        self.assertIn("uv sync", r["hint"])

    def test_pasted_code(self):
        did = self.api.new_doc("p", "print(1)\n", "python")["id"]
        r = self.api.trace_run("print(1)\n", "", did)
        self.assertEqual((r["stdout"], r["env"]["source"]), ("1\n", "app"))


if __name__ == "__main__":
    unittest.main()
