"""복잡도 직접 확인해보기 시험 — 실제로 별도 프로세스에서 짧게 실행한다 (AI 안 부름, 임시 DB).
실행: python -m unittest tests.test_explain_measure"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import explain_measure as em  # noqa: E402
import explain_schema as es  # noqa: E402

EVAL = Path(__file__).resolve().parent.parent / "fixtures" / "explain_eval"


def run(name, typ, ex="", ai=None):
    r = em.run(sys.executable, (EVAL / f"{name}.py").read_text(encoding="utf-8"), {"type": typ, "example": ex})
    return r, (em.analyze(r, ai) if not r.get("error") else None)


class ClassifyTest(unittest.TestCase):
    def test_classify(self):
        n = [10, 100, 1000, 10000]
        self.assertEqual(em.classify_series(n, [5, 5, 5, 5]), "O(1)")
        self.assertEqual(em.classify_series(n, [20, 35, 50, 65]), "O(log n)")
        self.assertEqual(em.classify_series(n, [23, 203, 2003, 20003]), "O(n)")
        self.assertEqual(em.classify_series(n, [100, 10000, 1000000]), "O(n²)")

    def test_norm_and_verdict(self):
        self.assertEqual(em.norm_class("O(m log m)"), "O(n log n)")
        self.assertEqual(em.norm_class("O(n^2)"), "O(n²)")
        self.assertEqual(em.verdict("O(n)", "O(n)"), "same")
        self.assertEqual(em.verdict("O(n)", "O(n log n)"), "close")       # 측정으로 가르기 어려운 이웃
        self.assertEqual(em.verdict("O(n)", "O(n²)"), "differ")
        self.assertEqual(em.verdict("O(log n)", "O(n)"), "differ")
        self.assertIsNone(em.verdict(None, "O(n)"))


class ProbeTest(unittest.TestCase):
    def test_linear(self):
        r, a = run("accumulate_sum", "list[int]", "[1,2]", "O(n)")
        self.assertEqual((a["measured"], a["verdict"]), ("O(n)", "same"))

    def test_quadratic_worst_case(self):                  # 서로 다른 값이라 중복 찾기가 끝까지 돈다
        r, a = run("nested_duplicate", "list[int]", "[1,2]", "O(n)")
        self.assertEqual(a["measured"], "O(n²)")
        self.assertEqual(a["verdict"], "differ")           # AI가 O(n)이라 했으면 알림

    def test_log(self):
        r, a = run("binary_search", "list[int], int", "[1,3,5], 3", "O(log n)")
        self.assertEqual(a["measured"], "O(log n)")

    def test_builtin_sort_by_time(self):
        r, a = run("sort_top3", "list[int]", "[3,1,2]", "O(n log n)")
        self.assertEqual(a["basis"], "time")
        self.assertIn(a["measured"], ("O(n)", "O(n log n)"))

    def test_chunk_series(self):
        code = (EVAL / "edge_average.py").read_text(encoding="utf-8")
        r = em.run(sys.executable, code, {"type": "list[int]", "example": "[1,2]"})
        a = em.analyze(r, "O(n)", {"id": "c3", "parentId": None, "startLine": 5, "endLine": 6, "complexity": {"time": "O(n)"}})
        self.assertEqual((a["chunk"]["measured"], a["chunk"]["verdict"]), ("O(n)", "same"))
        b = em.analyze(r, "O(n)", {"id": "c4", "parentId": "c3", "startLine": 6, "endLine": 6, "complexity": {"time": "O(1)"}})
        self.assertIsNone(b["chunk"]["verdict"])            # 안쪽 청크는 비교하지 않음

    def test_safety(self):
        inp = {"type": "list[int]", "example": "[1]"}
        for code, word in [("def f(xs):\n    open('x.txt', 'w').write('1')\n", "파일 쓰기"),
                           ("import os\ndef f(xs):\n    os.remove('x.txt')\n", "os.remove"),
                           ("import socket\ndef f(xs):\n    socket.create_connection(('example.com', 80))\n", "socket"),
                           ("import subprocess\ndef f(xs):\n    subprocess.run(['cmd'])\n", "subprocess"),
                           ("import os\nos.system('echo hi')\ndef f(xs):\n    return 1\n", "os.system")]:
            with self.subTest(word=word):
                self.assertIn(word, em.run(sys.executable, code, inp).get("error", ""))

    def test_timeout_and_errors(self):
        r = em.run(sys.executable, "def f(xs):\n    while True:\n        pass\n", {"type": "list[int]", "example": "[1]"})
        self.assertEqual(r["stopped"]["why"], "timeout")
        self.assertIn("함수", em.run(sys.executable, "x = 1\n", {"type": "list[int]"})["error"])
        self.assertIn("자동으로 만들 수 없습니다", em.run(sys.executable, "def f(g):\n    return g\n", {"type": "Graph"})["error"])


class MeasurableTest(unittest.TestCase):
    def test_measurable(self):
        f = "def f(xs):\n    return len(xs)\n"
        self.assertEqual(em.measurable(f, {"type": "list[int]", "example": "[1]"}), (True, ""))
        ok, why = em.measurable("def parse(page):\n    return page\n", {"type": "pdfplumber.Page", "example": ""})
        self.assertFalse(ok)
        self.assertIn("'pdfplumber.Page'", why)                      # 실제 파일·객체 입력은 미리 알림
        self.assertIn("함수(def)", em.measurable("x = 1\n", {"type": "int"})[1])
        self.assertIn("입력 형태가 없어", em.measurable(f, None)[1])
        self.assertTrue(em.measurable("def top(s, n):\n    return s\n", {"type": "dict[str, int], int", "example": "{'a': 1}, 2"})[0])


class ApiTest(unittest.TestCase):
    def setUp(self):
        import app
        self.app = app
        tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH)
        app.DB_PATH, app.CFG_PATH = tmp / "t.db", tmp / "c.json"
        app.CFG_PATH.write_text(json.dumps({"ai_shared": True}), encoding="utf-8")
        app.init_db()
        self.api = app.Api.__new__(app.Api)
        self.api._trace_python = lambda *a: (sys.executable, "테스트 파이썬")
        os.environ[es.FIXTURE_ENV] = "1"

    def tearDown(self):
        self.app.DB_PATH, self.app.CFG_PATH = self.saved
        os.environ.pop(es.FIXTURE_ENV, None)

    def test_measure_fixture(self):
        name, code, _ = es.fixtures()[0]                    # even_square_sum (정답 분석 = fixture)
        did = self.api.new_doc("t", code, "python")["id"]
        self.assertIn("먼저", self.api.explain_measure(self.api.new_doc("x", "def g(a):\n    return a\n", "python")["id"], "중급")["error"])
        r = self.api.explain_measure(did, "중급", "c1")
        self.assertEqual((r["measured"], r["verdict"], r["chunk"]["measured"]), ("O(n)", "same", "O(n)"))
        self.assertEqual(r["python"], "테스트 파이썬")
        g = self.api.explain_get(did, "중급")
        self.assertEqual(g["data"]["measure"], {"ok": True, "reason": ""})   # 화면이 버튼을 켤지 미리 앎


if __name__ == "__main__":
    unittest.main()
