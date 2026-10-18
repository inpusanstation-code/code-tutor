"""AI 코드 해설 6단계 B(코드 개선 제안) 시험 — 가짜 AI 서버·임시 DB, 동작 비교는 실제로 별도 프로세스 실행.
실행: python -m unittest tests.test_explain_fix"""
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import explain_edit as ee  # noqa: E402
import explain_schema as es  # noqa: E402

CODE = "def f(nums):\n    total = 0\n    for x in nums:\n        if x % 2 == 0:\n            total += x\n    return total\n"


class EditTest(unittest.TestCase):
    def test_validate(self):
        ok, errs = ee.validate_edits(CODE, [{"startLine": 5, "endLine": 5, "replacement": "            total = total + x", "reason": "r"},
                                            {"startLine": 2, "endLine": 2, "replacement": "    total = 0", "reason": "같음"}])
        self.assertEqual((len(ok), errs), (1, []))                    # 바뀌는 게 없는 덩어리는 버림
        self.assertTrue(ee.validate_edits(CODE, [{"startLine": 9, "endLine": 9, "replacement": "x"}])[1])
        _, errs = ee.validate_edits(CODE, [{"startLine": 3, "endLine": 5, "replacement": "a"}, {"startLine": 5, "endLine": 6, "replacement": "b"}])
        self.assertTrue(any("겹쳐" in e for e in errs))

    def test_apply_and_map(self):
        edits, _ = ee.validate_edits(CODE, [
            {"startLine": 3, "endLine": 5, "replacement": "    for x in nums:\n        if x % 2 == 0:\n            # 짝수\n            total += x", "reason": "r"},
            {"startLine": 6, "endLine": 6, "replacement": "", "reason": "지움"}])
        r = ee.apply_edits(CODE, edits)
        self.assertEqual(r["code"].split("\n")[4], "            # 짝수")
        self.assertEqual(r["map"][2], 2)          # 앞쪽 줄 그대로
        self.assertEqual(r["map"][3], 3)          # 바뀐 범위 첫 줄 → 새 범위 첫 줄
        self.assertEqual(r["map"][4], 0)          # 바뀐 범위 안 줄 → 사라짐
        self.assertEqual(r["map"][6], 0)          # 지운 줄
        self.assertEqual(r["map"][7], 7)          # 끝 빈 줄: 한 줄 늘고 한 줄 줄어 그대로
        kept, lost = ee.remap_comments([{"id": "a", "line": 2, "text": "x"}, {"id": "b", "line": 4, "text": "y"}, {"id": "c", "line": 3, "text": "z"}], r["map"])
        self.assertEqual(([k["line"] for k in kept], lost), ([2, 3], 1))

    def test_partial_accept_and_syntax(self):
        edits, _ = ee.validate_edits(CODE, [{"startLine": 1, "endLine": 1, "replacement": "def f(values):", "reason": "이름"},
                                            {"startLine": 3, "endLine": 3, "replacement": "    for x in values:", "reason": "이름"},
                                            {"startLine": 6, "endLine": 6, "replacement": "    return total +", "reason": "깨짐"}])
        self.assertEqual(ee.syntax_error(ee.apply_edits(CODE, edits[:2])["code"]), "")
        self.assertIn("L6", ee.syntax_error(ee.apply_edits(CODE, edits)["code"]))
        self.assertEqual(ee.count_hunks(CODE, ee.apply_edits(CODE, edits[:2])["code"]), 2)
        d = ee.edit_diff(CODE, edits[1])
        self.assertEqual(d[0], [" ", "    total = 0"])
        self.assertIn(["-", "    for x in nums:"], d)
        self.assertIn(["+", "    for x in values:"], d)


REPLIES, SEEN = [], []


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        SEEN.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        text = REPLIES.pop(0) if REPLIES else "{}"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\ndata: [DONE]\n\n".encode())


class FixApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        import app
        self.app = app
        tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH, app.load_cfg)
        app.DB_PATH, app.CFG_PATH = tmp / "t.db", tmp / "c.json"
        app.init_db()
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"
        app.load_cfg = lambda: {**app.DEFAULT_CFG, "provider": "openai", "openai_url": url, "openai_key": "x", "openai_model": "m"}
        self.api = app.Api.__new__(app.Api)
        self.api._stops, self.api._window = {}, None
        self.api._trace_python = lambda *a: (sys.executable, "테스트 파이썬")
        self.events = []
        self.api._js = lambda fn, *a: self.events.append((fn, a))
        name, self.code, _ = es.fixtures()[0]                       # even_square_sum (분석 = fixture → 입력 형태 있음)
        os.environ[es.FIXTURE_ENV] = "1"
        self.did = self.api.new_doc("t", self.code, "python")["id"]
        REPLIES.clear(); SEEN.clear()

    def tearDown(self):
        self.app.DB_PATH, self.app.CFG_PATH, self.app.load_cfg = self.saved
        os.environ.pop(es.FIXTURE_ENV, None)

    def run_fix(self, kind="refactor", scope=None, request=""):
        jid = f"f{time.time()}"
        self.assertTrue(self.api.explain_fix_start(jid, self.did, "중급", kind, request, scope)["started"])
        end = time.time() + 30
        while time.time() < end and not any(e[1][0] == jid and e[0] in ("onFixDone", "onFixError") for e in self.events):
            time.sleep(0.05)
        return next(e for e in self.events if e[1][0] == jid and e[0] in ("onFixDone", "onFixError"))

    def test_hunks_checked(self):
        REPLIES.append(json.dumps({"summary": "s", "edits": [
            {"startLine": 5, "endLine": 5, "replacement": "            total = total + x * x", "reason": "풀어 쓰기", "behaviorChange": False},
            {"startLine": 6, "endLine": 6, "replacement": "    return total * 2", "reason": "버그(?)", "behaviorChange": True},
            {"startLine": 4, "endLine": 4, "replacement": "        if x % 2 == 0", "reason": "깨진 것"}]}))
        fn, (jid, res) = self.run_fix()
        self.assertEqual(fn, "onFixDone")
        by = {e["startLine"]: e for e in res["edits"]}
        self.assertEqual(by[5]["behavior"]["status"], "same")        # 같은 동작 → 실제 실행으로 확인
        self.assertEqual(by[6]["behavior"]["status"], "differ")      # 동작이 달라짐
        self.assertTrue(by[4]["syntaxError"])                         # 문법 오류 덩어리
        self.assertEqual(by[4]["behavior"]["status"], "unknown")
        self.assertIn(["+", "    return total * 2"], by[6]["diff"])
        self.assertIn("1~6줄", SEEN[0]["messages"][-1]["content"])

    def test_retry_and_scope(self):
        REPLIES.extend([json.dumps({"edits": [{"startLine": 1, "endLine": 1, "replacement": "def g(nums):"}]}),
                        json.dumps({"edits": [{"startLine": 4, "endLine": 5, "replacement": "        if x % 2 == 0:\n            total += x * x  # 짝수만"}]})])
        fn, (jid, res) = self.run_fix(scope=[3, 5])
        self.assertEqual(fn, "onFixDone")
        self.assertTrue(res["retried"])
        self.assertIn("고칠 범위(3~5줄) 밖", SEEN[1]["messages"][-1]["content"])

    def test_apply_selected(self):
        e1 = {"startLine": 5, "endLine": 5, "replacement": "            total = total + x * x", "reason": "r"}
        r = self.api.explain_fix_apply(self.did, "중급", self.code, [e1])
        self.assertEqual((r["behavior"]["status"], r["hunks"]), ("same", 1))
        self.assertIn("total = total + x * x", r["code"])
        bad = self.api.explain_fix_apply(self.did, "중급", self.code, [{"startLine": 6, "endLine": 6, "replacement": "    return total +", "reason": "r"}])
        self.assertTrue(bad["syntax"])                                  # 문법 오류 → 적용 막음
        diff = self.api.explain_fix_apply(self.did, "중급", self.code, [{"startLine": 6, "endLine": 6, "replacement": "    return -total", "reason": "r"}])
        self.assertEqual(diff["behavior"]["status"], "differ")

    def test_unknown_without_input(self):
        os.environ.pop(es.FIXTURE_ENV, None)                           # 해설 분석이 없으면 입력 형태를 몰라 실행 비교 불가
        r = self.api.explain_fix_apply(self.did, "중급", self.code, [{"startLine": 6, "endLine": 6, "replacement": "    return -total", "reason": "r"}])
        self.assertEqual(r["behavior"]["status"], "unknown")

    def test_cache_key_follows_new_code(self):
        new = self.api.explain_fix_apply(self.did, "중급", self.code, [{"startLine": 5, "endLine": 5, "replacement": "            total = total + x * x", "reason": "r"}])["code"]
        self.assertNotEqual(es.cache_key(self.code, "중급", "2"), es.cache_key(new, "중급", "2"))
        os.environ.pop(es.FIXTURE_ENV, None)
        self.assertTrue(self.api.explain_get(self.did, "중급", new).get("miss"))   # 바뀐 코드는 새로 해설해야 함


if __name__ == "__main__":
    unittest.main()
