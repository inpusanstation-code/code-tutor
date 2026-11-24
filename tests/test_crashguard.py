"""갑자기 꺼짐 진단(crashguard): 실제 네이티브 충돌을 일으킨 프로세스의 기록, 다음 실행에서 알아채기, 정상 종료 표시, 스레드 예외 기록.
실행: python -m unittest tests.test_crashguard"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(data, body):
    code = textwrap.dedent(f"""
        import sys, threading, time
        sys.path.insert(0, {str(ROOT)!r})
        import crashguard
        crashguard.setup({str(data)!r})
        info = crashguard.last_crash()
        print("PREV", bool(info), (info or {{}}).get("start", ""))
    """) + textwrap.dedent(body)
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)


class CrashGuardTest(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())

    def test_native_crash_then_next_run_knows(self):
        r = run(self.data, """
            t = threading.Thread(target=lambda: time.sleep(5), name="일하는스레드", daemon=True); t.start()
            import ctypes; ctypes.string_at(0)          # 접근 위반 → 프로세스가 그대로 꺼짐
        """)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("PREV False", r.stdout)                                  # 처음 실행이니 지난 충돌 없음
        log = (self.data / "crash.log").read_text(encoding="utf-8")
        self.assertIn("Fatal Python error", log)                               # faulthandler가 충돌 순간 기록
        self.assertIn("string_at", log)
        s = json.loads((self.data / "session.json").read_text(encoding="utf-8"))
        self.assertFalse(s["clean"])
        r2 = run(self.data, """
            import crashguard as cg
            print("AGAIN", cg.last_crash())                                    # 한 번만
            cg.mark_clean()
        """)
        self.assertIn("PREV True", r2.stdout)                                  # 다음 실행이 알아챔
        self.assertIn("AGAIN None", r2.stdout)
        r3 = run(self.data, "pass\n")
        self.assertIn("PREV False", r3.stdout)                                 # 정상 종료한 뒤에는 알림 없음

    def test_thread_exception_logged_and_info_text(self):
        r = run(self.data, """
            def boom(): raise ValueError("스레드에서 터짐")
            t = threading.Thread(target=boom, name="AI답변"); t.start(); t.join()
            crashguard.log("직접 남긴 줄")
            import os; os._exit(3)                                             # 정상 종료 표시 없이 끝남
        """)
        log = (self.data / "crash.log").read_text(encoding="utf-8")
        self.assertIn("처리 안 된 예외 (스레드 AI답변)", log)
        self.assertIn("ValueError: 스레드에서 터짐", log)
        (self.data / "app_err.log").write_text("Traceback ...\nRuntimeError: 예시\n", encoding="utf-8")
        r2 = run(self.data, """
            pass
        """)
        self.assertIn("PREV True", r2.stdout)
        r3 = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
            import sys; sys.path.insert(0, {str(ROOT)!r})
            import crashguard
            crashguard.setup({str(self.data)!r})
            i = crashguard.last_crash()
            print(repr(i))
        """)], capture_output=True, text=True, timeout=60)
        self.assertIn("None", r3.stdout)                                       # r2는 파이썬이 정상적으로 끝남(atexit) → 알림 없음

    def test_main_exception_counts_as_crash(self):
        run(self.data, "raise RuntimeError('메인에서 터짐')\n")
        self.assertIn("처리 안 된 예외로 종료", (self.data / "crash.log").read_text(encoding="utf-8"))
        self.assertIn("PREV True", run(self.data, "pass\n").stdout)

    def test_crumbs_in_next_run(self):
        run(self.data, """
            crashguard.crumb("ask"); crashguard.crumb("open_modviz")
            time.sleep(1.6)                                   # 1초마다 파일로
            import os; os._exit(1)
        """)
        self.assertIn("open_modviz", (self.data / "last_actions.log").read_text(encoding="utf-8"))
        r = run(self.data, """
            pass
        """)
        self.assertIn("PREV True", r.stdout)
        out = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
            import sys; sys.path.insert(0, {str(ROOT)!r})
            import crashguard
        """)], capture_output=True, text=True)
        self.assertTrue((self.data / "last_actions.prev.log").exists())          # 지난 실행의 마지막 동작은 따로 보관

    def test_crumb_api_keeps_signature(self):
        sys.path.insert(0, str(ROOT))
        import inspect
        import types
        import app
        C = type("FakeApi", (), {"ask": lambda self, qid, doc_id, question="": (qid, question), "_hidden": lambda self: 1,
                                 "st": staticmethod(lambda x: x)})
        app._crumb_api(C)
        self.assertEqual(list(inspect.signature(C.ask).parameters), ["self", "qid", "doc_id", "question"])
        self.assertEqual(C().ask("q", "d", question="x"), ("q", "x"))
        self.assertIsInstance(vars(C)["st"], staticmethod)                      # staticmethod·비공개는 그대로

    def test_log_trim(self):
        (self.data / "crash.log").write_bytes(b"x" * (600 * 1024))
        run(self.data, "crashguard.mark_clean()\n")
        self.assertLess((self.data / "crash.log").stat().st_size, 400 * 1024)


if __name__ == "__main__":
    unittest.main()
