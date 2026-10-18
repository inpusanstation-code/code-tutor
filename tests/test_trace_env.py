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

    @unittest.skipUnless(__import__("importlib").util.find_spec("matplotlib"), "matplotlib 없음")
    def test_plt_show_does_not_block(self):
        """plt.show()가 창을 기다리지 않고, 그린 그림은 PNG로 돌아옴"""
        code = "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])\nplt.show()\nprint('끝')\n"
        did = self.api.new_doc("p", code, "python")["id"]
        self.api._trace_env = lambda d=None: {"python": sys.executable, "label": "시험", "name": "시험", "why": "", "source": "app", "choice": "auto", "note": ""}
        r = self.api.trace_run(code, "", did)
        self.assertEqual((r["error"], r["stdout"]), ("", "끝\n"))
        self.assertEqual(len(r["figures"]), 1)
        self.assertTrue(__import__("base64").b64decode(r["figures"][0]).startswith(b"\x89PNG"))

    def test_heavy_import_timeout(self):
        self.assertTrue(app.Api.HEAVY_RE.search("import numpy\nimport tensorflow as tf\n"))
        self.assertTrue(app.Api.HEAVY_RE.search("from sklearn.model_selection import train_test_split\n"))
        self.assertFalse(app.Api.HEAVY_RE.search("import os\n# import torch\n"))
        r = self.api._run_tracer(sys.executable, "import time\n# import pandas\ntime.sleep(5)\n", timeout=1)
        self.assertIn("1초 안에 끝나지 않아", r["error"])

    def test_long_value_details(self):
        """잘린(…) 변수 값은 전체 보기 글을 따로 — 같은 값은 한 번만, 짧은 값은 없음"""
        code = "nums = list(range(300))\nx = 1\ny = 2\n"
        r = self.api._run_tracer(sys.executable, code)
        last = r["steps"][-1]["v"]
        self.assertTrue(last["nums"][0].endswith("…"))
        full = r["details"][last["nums"][2]]
        self.assertIn("길이 300", full)
        self.assertIn("299", full)                                     # 끝 값까지
        self.assertEqual(len(last["x"]), 2)                            # 짧은 값은 키 없음
        self.assertEqual(len(r["details"]), 1)                          # 여러 단계에 같은 값 → 하나

    @unittest.skipUnless(__import__("importlib").util.find_spec("numpy"), "numpy 없음")
    def test_numpy_short_repr_has_details(self):
        """numpy가 스스로 '...'로 줄인 짧은 repr(label_train 같은 것)도 전체 보기"""
        r = self.api._run_tracer(sys.executable, "import numpy as np\nlab = np.arange(5000) % 10\nsmall = np.array([1, 2])\n")
        v = r["steps"][-1]["v"]
        self.assertIn("...", v["lab"][0])
        self.assertFalse(v["lab"][0].endswith("…"))
        self.assertIn("shape=(5000,)", r["details"][v["lab"][2]])
        self.assertIn("min=0  max=9", r["details"][v["lab"][2]])
        self.assertEqual(len(v["small"]), 3)                          # 작은 배열도 모양·통계 보기

    @unittest.skipUnless(__import__("importlib").util.find_spec("numpy"), "numpy 없음")
    def test_numpy_stack_slices_and_images(self):
        """여러 장짜리 배열(500×28×28): 앞 3장은 생략 없이 + 흑백 그림, 2차원 배열도 그림"""
        r = self.api._run_tracer(sys.executable, "import numpy as np\nimgs = (np.arange(500 * 28 * 28) % 256).astype(np.uint8).reshape(500, 28, 28)\n"
                                                 "one = imgs[1].astype(float) / 255\n")
        v = r["steps"][-1]["v"]
        t = r["details"][v["imgs"][2]]
        self.assertIn("── [0]  28×28 ──", t)
        self.assertIn("── [2]  28×28 ──", t)
        self.assertIn("나머지 [3]~[499] (497개)는 생략", t)
        first = t.split("── [0]  28×28 ──")[1].split("── [1]")[0]
        self.assertNotIn("...", first)                                 # 한 장 안에서는 생략 없음
        ims = r["detail_imgs"][v["imgs"][2]]
        self.assertEqual([n for n, _ in ims], ["[0]", "[1]", "[2]"])
        png = __import__("base64").b64decode(ims[0][1])
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(__import__("struct").unpack(">II", png[16:24]), (28, 28))   # 가로·세로
        self.assertEqual([n for n, _ in r["detail_imgs"][v["one"][2]]], ["그림"])   # 실수 배열도 0~255로 늘려 그림

    def test_pasted_code(self):
        did = self.api.new_doc("p", "print(1)\n", "python")["id"]
        r = self.api.trace_run("print(1)\n", "", did)
        self.assertEqual((r["stdout"], r["env"]["source"]), ("1\n", "app"))


if __name__ == "__main__":
    unittest.main()
