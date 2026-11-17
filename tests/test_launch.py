"""터미널 창 없이 켜는 실행기(launch.pyw): run.bat의 패키지 목록 읽기, 바뀌었을 때만 설치(가짜 uv), 지문 기록.
실행: python -m unittest tests.test_launch"""
import importlib.machinery
import importlib.util
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("launch", str(ROOT / "launch.pyw"))
_spec = importlib.util.spec_from_loader("launch", _loader)
launch = importlib.util.module_from_spec(_spec)
_loader.exec_module(launch)


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (launch.STAMP, launch.LOG, launch.find_uv, launch.packages)
        launch.STAMP, launch.LOG = self.tmp / "stamp.txt", self.tmp / "launch.log"
        self.calls = self.tmp / "calls.txt"

    def tearDown(self):
        launch.STAMP, launch.LOG, launch.find_uv, launch.packages = self.saved

    def fake_uv(self, code=0):
        f = self.tmp / "uv"
        f.write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\nexit {code}\n')
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
        launch.find_uv = lambda: str(f)

    def test_packages_from_run_bat(self):
        pk = launch.packages(ROOT / "run.bat")
        self.assertIn("pywebview", pk)
        self.assertIn("keyring", pk)
        self.assertNotIn("-q", pk)

    def test_gui_python(self):
        """원래 파이썬의 pythonw.exe(콘솔 없음) + __PYVENV_LAUNCHER__ — 가상환경의 pythonw.exe(대리 실행 파일)는 쓰지 않음"""
        home, venv = self.tmp / "Python312", self.tmp / ".venv"
        home.mkdir()
        (home / "pythonw.exe").write_text("")
        venv.mkdir()
        (venv / "pyvenv.cfg").write_text(f"home = {home}\nversion = 3.12.10\n")
        exe, env = launch.gui_python(venv, nt=True)
        self.assertEqual(exe, str(home / "pythonw.exe"))
        self.assertEqual(env, {"__PYVENV_LAUNCHER__": str(venv / "Scripts" / "pythonw.exe")})
        (home / "pythonw.exe").unlink()                               # 원래 파이썬을 못 찾으면 가상환경 것으로
        self.assertEqual(launch.gui_python(venv, nt=True), (str(venv / "Scripts" / "pythonw.exe"), {}))

    @unittest.skipIf(os.name == "nt", "가짜 uv는 sh 스크립트")
    def test_install_only_when_changed(self):
        launch.packages = lambda: ["pywebview", "keyring"]
        self.fake_uv()
        self.assertEqual(launch.ensure_packages(), "")
        self.assertIn("pip install -q", self.calls.read_text())
        self.assertIn("pywebview keyring", self.calls.read_text())
        self.assertEqual(launch.STAMP.read_text(), launch.stamp(["keyring", "pywebview"]))
        self.calls.unlink()
        self.assertEqual(launch.ensure_packages(), "")              # 같으면 설치 안 함
        self.assertFalse(self.calls.exists())
        launch.packages = lambda: ["pywebview", "keyring", "newpkg"]    # 업데이트로 패키지가 늘면 다시
        self.assertEqual(launch.ensure_packages(), "")
        self.assertIn("newpkg", self.calls.read_text())

    @unittest.skipIf(os.name == "nt", "가짜 uv는 sh 스크립트")
    def test_install_fail_and_no_uv(self):
        launch.packages = lambda: ["x"]
        self.fake_uv(code=1)
        self.assertIn("실패", launch.ensure_packages())
        self.assertFalse(launch.STAMP.exists())                       # 실패하면 다음에 다시 시도
        launch.find_uv = lambda: None
        self.assertIn("uv를 찾지 못해", launch.ensure_packages())


if __name__ == "__main__":
    unittest.main()
