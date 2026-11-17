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

    @unittest.skipIf(os.name == "nt", "가짜 uv는 sh 스크립트")
    def test_install_only_when_changed(self):
        launch.packages = lambda: ["pywebview", "keyring"]
        self.fake_uv()
        self.assertEqual(launch.ensure_packages(), "")
        self.assertIn("pip install -q --python", self.calls.read_text())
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
