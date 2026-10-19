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
