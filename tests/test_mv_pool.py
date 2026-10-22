"""ModViz 연동 안정성: 환경별 분석 프로세스 재사용(풀), 설치 여부 파일 확인 — 임시 ModViz 설정 (실제 ~/.modviz 안 씀).
실행: python -m unittest tests.test_mv_pool"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import modviz  # noqa: E402


class PoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (modviz.CONFIG_DIR, modviz.CONFIG_FILE)
        modviz.CONFIG_DIR, modviz.CONFIG_FILE = self.tmp, self.tmp / "config.json"
        modviz.CONFIG_FILE.write_text(json.dumps({"envs": []}), encoding="utf-8")
        self.mv = modviz.App()

    def tearDown(self):
        self.mv.close_all()
        modviz.CONFIG_DIR, modviz.CONFIG_FILE = self.saved

    def test_switch_back_reuses_process(self):
        eid = self.mv.env_add(sys.executable, "시험")["data"]["id"]
        self.assertTrue(self.mv.env_select(eid)["ok"])
        b1 = self.mv._backend
        pid = b1.proc.pid
        self.mv.env_select("local")
        self.assertIsNotNone(b1.proc)                      # 다른 환경으로 바꿔도 끄지 않음
        self.mv.env_select(eid)
        self.assertIs(self.mv._backend, b1)                # 돌아오면 같은 프로세스 (다시 import·목록 안 함)
        self.assertEqual(self.mv._backend.proc.pid, pid)
        self.assertEqual(json.loads(modviz.CONFIG_FILE.read_text(encoding="utf-8"))["active_env"], eid)

    def test_pool_limit_and_close_all(self):
        self.mv.POOL_MAX = 2
        ids = [self.mv.env_add(sys.executable, "e0")["data"]["id"]]
        self.mv.env_select(ids[0])
        self.mv.env_select("local")
        self.assertLessEqual(len(self.mv._pool), 2)
        procs = [b.proc for b in self.mv._pool.values() if getattr(b, "proc", None)]
        self.mv.close_all()
        self.assertEqual(len(self.mv._pool), 0)
        for p in procs:
            p.wait(timeout=10)                             # 정말 끝남


class ReturnTypeTest(unittest.TestCase):
    """x = MobileNetV2(...) 처럼 대문자 이름이 '객체를 돌려주는 함수'일 때 x.layers → 반환 타입(keras.Model)의 멤버로"""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "fakelib.py").write_text(
            'class Model:\n    """모델"""\n    @property\n    def layers(self):\n        """층 목록"""\n        return []\n\n'
            'def MakeNet(size=3):\n    """망을 만든다.\n\n    Returns:\n      A `fakelib.Model` instance.\n    """\n    return Model()\n\n'
            'def numpy_style():\n    """배열\n\n    Returns\n    -------\n    out : Model\n        결과\n    """\n\n'
            'def sphinx_style():\n    """:rtype: fakelib.Model"""\n\n'
            'def nothing():\n    """설명만"""\n', encoding="utf-8")
        sys.path.insert(0, str(self.tmp))

    def tearDown(self):
        sys.path.remove(str(self.tmp))
        sys.modules.pop("fakelib", None)

    def test_doc_return_types(self):
        import fakelib
        for f in (fakelib.MakeNet, fakelib.numpy_style, fakelib.sphinx_style):
            self.assertIs(modviz.return_type(f), fakelib.Model, f.__name__)
        self.assertIsNone(modviz.return_type(fakelib.nothing))

    def test_keras3_style_lowercase(self):
        """Keras 3: 'Returns: A model instance.' — 소문자, 백틱 없음, Model은 함수 모듈이 아니라 맨 위 패키지에 있음"""
        pkg = self.tmp / "fakepkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("from fakepkg.core import Model\n", encoding="utf-8")
        (pkg / "core.py").write_text("class Model:\n    @property\n    def output(self):\n        return 1\n", encoding="utf-8")
        (pkg / "apps.py").write_text('def Net():\n    """망\n\n    Returns:\n        A model instance.\n    """\n\n'
                                     'def Net2():\n    """망\n\n    Returns:\n        A Keras model instance.\n    """\n\n'
                                     'def Net3():\n    """망\n\n    Returns:\n        A Model instance.\n    """\n', encoding="utf-8")
        try:
            import fakepkg
            import fakepkg.apps as apps
            for f in (apps.Net, apps.Net2, apps.Net3):
                self.assertIs(modviz.return_type(f), fakepkg.Model, f.__name__)
            d = modviz.Core().lookup("fakepkg.apps.Net.output")
            self.assertEqual((d["member"], d["via"]["public"]), ("Model.output", "fakepkg.Model"))
        finally:
            for k in [k for k in sys.modules if k.startswith("fakepkg")]:
                sys.modules.pop(k)

    def test_lookup_through_return_type(self):
        d = modviz.Core().lookup("fakelib.MakeNet.layers")
        self.assertEqual((d["kind"], d["member"]), ("property", "Model.layers"))
        self.assertEqual(d["via"]["func"], "fakelib.MakeNet")
        self.assertEqual(d["via"]["public"], "fakelib.Model")
        with self.assertRaises(ValueError) as e:
            modviz.Core().lookup("fakelib.nothing.layers")
        self.assertIn("함수라서", str(e.exception))


class EnvHasTest(unittest.TestCase):
    def test_env_has(self):
        import app
        py = sys.executable
        self.assertTrue(app.Api._env_has(py, "json"))                    # 표준 라이브러리
        self.assertTrue(app.Api._env_has(py, "os"))
        self.assertFalse(app.Api._env_has(py, "없는_패키지_xyz"))
        tmp = Path(tempfile.mkdtemp())
        sp = tmp / "venv" / "Lib" / "site-packages"
        (sp / "numpy").mkdir(parents=True)
        (tmp / "venv" / "Scripts").mkdir()
        fake = tmp / "venv" / "Scripts" / "python.exe"
        self.assertTrue(app.Api._env_has(fake, "numpy"))
        self.assertFalse(app.Api._env_has(fake, "tensorflow"))           # 없는 환경은 프로세스를 띄우지 않고 건너뜀


if __name__ == "__main__":
    unittest.main()
