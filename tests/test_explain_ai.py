"""AI 코드 해설 2단계: AI 분석 호출 → 검증 → 1회 재시도 → 캐시 (가짜 OpenAI 호환 서버, 임시 DB — 실제 키·설정 안 씀).
실행: python -m unittest tests.test_explain_ai"""
import http.server
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import explain_schema as es  # noqa: E402

REPLIES = []      # 앞으로 돌려줄 AI 답(문자열)
SEEN = []         # 받은 요청 본문


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        SEEN.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        text = REPLIES.pop(0) if REPLIES else "{}"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(text), 40):
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': text[i:i + 40]}}]})}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


CODE = "def f(nums):\n    total = 0\n    for x in nums:\n        total += x\n    return total\n"
GOOD = {"schemaVersion": 2, "level": "beginner", "summary": "합계",
        "input": {"type": "list[int]", "example": "[1,2]"}, "output": {"type": "int", "example": "3"},
        "chunks": [
            {"id": "c0", "parentId": None, "kind": "support", "supportType": "init", "startLine": 2, "endLine": 2,
             "title": "그릇", "how": "0으로", "dataChange": "total = 0", "role": "누적이 채움", "relatedChunkIds": ["c2"], "confidence": "high"},
            {"id": "c1", "parentId": None, "kind": "pattern", "pattern": "iterate", "startLine": 3, "endLine": 4,
             "title": "하나씩", "how": "차례로", "dataChange": "[1,2] → 1, 2", "role": "반복", "relatedChunkIds": [], "confidence": "high",
             "complexity": {"technique": "linear_scan", "time": "O(n)", "space": "O(1)", "confidence": "high"}},
            {"id": "c2", "parentId": "c1", "kind": "pattern", "pattern": "accumulate", "startLine": 4, "endLine": 4,
             "title": "더하기", "how": "계속 더함", "dataChange": "0 → 1 → 3", "role": "합계", "relatedChunkIds": ["c0"], "confidence": "high"},
            {"id": "c3", "parentId": None, "kind": "support", "supportType": "return", "startLine": 5, "endLine": 5,
             "title": "반환", "how": "돌려줌", "dataChange": "3", "role": "답", "relatedChunkIds": ["c2"], "confidence": "high"}]}


class ExplainAITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH, app.load_cfg)
        app.DB_PATH, app.CFG_PATH = tmp / "t.db", tmp / "c.json"
        app.init_db()
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"
        app.load_cfg = lambda: {**app.DEFAULT_CFG, "provider": "openai", "openai_url": url, "openai_key": "x", "openai_model": "m"}
        self.api = app.Api.__new__(app.Api)
        self.api._stops, self.api._window = {}, None
        self.events = []
        self.api._js = lambda fn, *a: self.events.append((fn, a))
        self.did = self.api.new_doc("f.py", CODE, "python")["id"]
        REPLIES.clear(); SEEN.clear()

    def tearDown(self):
        app.DB_PATH, app.CFG_PATH, app.load_cfg = self.saved

    def run_job(self, level="초급", force=False):
        jid = f"j{time.time()}"
        r = self.api.explain_start(jid, self.did, level, force)
        if r.get("started"):
            end = time.time() + 10
            while time.time() < end and not any(e[0] in ("onExplainDone", "onExplainError") and e[1][0] == jid for e in self.events):
                time.sleep(0.02)
            ev = [e for e in self.events if e[1][0] == jid and e[0] in ("onExplainDone", "onExplainError")]
            return ev[-1] if ev else None
        return ("direct", (jid, r))

    def test_ok_and_cached(self):
        REPLIES.append("```json\n" + json.dumps(GOOD, ensure_ascii=False) + "\n```")
        fn, (jid, res) = self.run_job()
        self.assertEqual(fn, "onExplainDone")
        self.assertEqual(res["source"], "ai")
        self.assertIsNone(res["data"]["chunks"][1]["complexity"])          # 이번 단계에서는 복잡도를 비움
        sent = SEEN[0]["messages"]
        self.assertIn("   3|     for x in nums:", sent[-1]["content"])      # 줄 번호를 붙여 보냄
        self.assertIn("초급", sent[0]["content"])
        fn, (jid, r2) = self.run_job()                                        # 두 번째는 캐시 (AI 안 부름)
        self.assertEqual((fn, r2["source"]), ("direct", "cache"))
        self.assertEqual(len(SEEN), 1)

    def test_retry_with_errors(self):
        bad = json.loads(json.dumps(GOOD))
        bad["chunks"][1]["pattern"] = "loop"                                  # enum 오류
        REPLIES.extend([json.dumps(bad), json.dumps(GOOD)])
        fn, (jid, res) = self.run_job()
        self.assertEqual(fn, "onExplainDone")
        self.assertTrue(res["retried"])
        self.assertIn("'loop'는 허용 값이 아닙니다", SEEN[1]["messages"][-1]["content"])   # 검증 오류를 AI에 알려 줌

    def _ctrl_doc(self):
        """for 안에 if가 있는 코드 + 그 if를 빠뜨린 분석"""
        code = "def f(nums):\n    total = 0\n    for x in nums:\n        if x > 0:\n            total += x\n    return total\n"
        self.did = self.api.new_doc("g.py", code, "python")["id"]
        g = json.loads(json.dumps(GOOD))
        g["chunks"][1]["endLine"] = 5
        g["chunks"][2]["startLine"] = g["chunks"][2]["endLine"] = 5
        g["chunks"][3]["startLine"] = g["chunks"][3]["endLine"] = 6
        return json.dumps(g)

    def test_control_coverage_retry_then_auto(self):
        """반복문·조건문이 빠지면 목록을 주고 한 번 더 → 그래도 빠지면 코드 문장 풀이 태그로 채움"""
        g = self._ctrl_doc()
        REPLIES.extend([g, g])
        fn, (jid, res) = self.run_job()
        self.assertEqual(fn, "onExplainDone")
        self.assertIn("L4-5 조건문: if x > 0:", SEEN[0]["messages"][-1]["content"])          # 처음부터 목록을 줌
        self.assertIn("L4 'if x > 0:': 조건문에 청크가 없습니다", SEEN[1]["messages"][-1]["content"])
        self.assertEqual(res["autoCtrl"], 1)
        auto = [c for c in res["data"]["chunks"] if c["startLine"] == 4]
        self.assertEqual((auto[0]["parentId"], auto[0]["confidence"]), ("c1", "low"))
        self.assertIn("x > 0", auto[0]["how"])

    def test_control_second_reply_broken_uses_first(self):
        REPLIES.extend([self._ctrl_doc(), "JSON 아님"])
        fn, (jid, res) = self.run_job()
        self.assertEqual((fn, res["autoCtrl"]), ("onExplainDone", 1))     # 형식이 맞던 첫 답 + 자동 태그

    def test_fail_twice(self):
        REPLIES.extend(["설명만 하고 JSON은 없음", json.dumps({**GOOD, "chunks": []})])
        fn, (jid, res) = self.run_job()
        self.assertEqual(fn, "onExplainError")
        self.assertTrue(res["errors"])
        self.assertEqual(len(SEEN), 2)                                        # 재시도는 1회만

    def test_level_keys_and_force(self):
        REPLIES.extend([json.dumps(GOOD), json.dumps(GOOD), json.dumps(GOOD)])
        self.run_job("초급")
        fn, (jid, res) = self.run_job("고급")                                 # 다른 레벨 → 새로 분석
        self.assertEqual(res["data"]["level"], "advanced")
        self.assertIn("고급", SEEN[1]["messages"][0]["content"])
        fn, _ = self.run_job("초급", force=True)                              # 다시 분석
        self.assertEqual(len(SEEN), 3)

    # ── 3단계: 해설 화면에서 추가 질문 (기존 ask에 mode='explain')
    def ask(self, mode, level="초급", hint=None, focus=None):
        SEEN.clear()
        REPLIES.append("[[L4]] 여기서 더합니다.\nCATEGORY: 누적")
        qid = f"q{time.time()}"
        self.api.ask(qid, self.did, "더 쉽게 설명해줘", level, None, focus, None, None, None, hint, None, mode)
        end = time.time() + 10
        while time.time() < end and not any(e[0] in ("onDone", "onError") for e in self.events):
            time.sleep(0.02)
        done = [e for e in self.events if e[0] in ("onDone", "onError")]
        self.events.clear()
        return done[-1], SEEN[0]["messages"]

    def test_explain_question_context(self):
        hint = "[해설 청크 — 이 청크에 대한 질문입니다]\n줄: L4-L4\n패턴: accumulate (누적)\n방식(how): 계속 더함"
        (fn, (qa,)), msgs = self.ask("explain", hint=hint, focus=[4, 4])
        self.assertEqual(fn, "onDone")
        self.assertEqual(qa["focus"], [4, 4])                                  # 기존 대화 기록에 그대로 남음
        self.assertIn("[해설] 화면에서 왔습니다", msgs[0]["content"])          # 해설 답변 원칙
        self.assertIn("[질문 대상 범위: L4-L4]", msgs[-1]["content"])          # 청크 줄 범위
        self.assertIn("패턴: accumulate", msgs[-1]["content"])                  # 청크 분석 내용

    def test_trace_error_question(self):
        """실행 추적 오류 해설: 정해진 다섯 제목 원칙 + 오류 순간의 실제 값이 AI에 감"""
        hint = "오류: KeyError: 'lee'\n오류 줄: L2\n오류 순간 변수:\n  k = 'lee'  (str)"
        (fn, (qa,)), msgs = self.ask("trace_error", hint=hint, focus=[2, 2])
        self.assertEqual(fn, "onDone")
        self.assertIn("[실행 추적]에서 난 오류의 해설 요청", msgs[0]["content"])
        for h in ("### 무슨 오류인가요", "### 왜 여기서 났나요", "### 어떻게 고치나요", "### 다시 만나지 않으려면", "### 스스로 확인해 보기"):
            self.assertIn(h, msgs[0]["content"])
        self.assertIn("k = 'lee'", msgs[-1]["content"])
        self.assertNotIn("[해설] 화면에서 왔습니다", msgs[0]["content"])

    def test_normal_question_unchanged(self):
        (fn, _), msgs = self.ask(None)
        self.assertEqual(fn, "onDone")
        self.assertNotIn("[해설] 화면에서 왔습니다", msgs[0]["content"])       # 일반 대화는 그대로
        self.assertNotIn("[실행 추적]에서 난 오류", msgs[0]["content"])

    def test_explain_question_level(self):
        _, beg = self.ask("explain", "초급")
        _, adv = self.ask("explain", "고급")
        self.assertIn("학생 수준(초급)", beg[0]["content"])
        self.assertIn("학생 수준(고급)", adv[0]["content"])

    # ── 4단계: 복잡도·응용 (2차 분석)
    def enrich(self, level="초급", force=False):
        jid = f"e{time.time()}"
        r = self.api.explain_enrich_start(jid, self.did, level, force)
        if not r.get("started"):
            return ("direct", r)
        end = time.time() + 10
        while time.time() < end and not any(e[0] in ("onEnrichDone", "onEnrichError") and e[1][0] == jid for e in self.events):
            time.sleep(0.02)
        ev = [e for e in self.events if e[1][0] == jid and e[0] in ("onEnrichDone", "onEnrichError")]
        return (ev[-1][0], ev[-1][1][1])

    ENRICH = {"overall": {"time": "O(n)", "space": "O(1)", "oneLineTip": "한 번만 훑습니다"},
              "chunks": [{"id": "c1", "complexity": {"technique": "linear_scan", "time": "O(n)", "space": "O(1)", "why": "n번",
                                                     "easyExplain": "10배면 10배", "alternatives": [{"name": "sum()", "tradeoff": "짧다"}],
                                                     "pitfall": "p", "implNotes": "이터레이터", "scaling": "스트리밍", "confidence": "low"},
                          "application": {"recognitionSignals": ["각각"], "variations": [{"change": "c", "before": "a", "after": "b"}],
                                          "transfer": {"domain": "d", "example": "e", "mapping": "m"}, "composition": "x", "confidence": "high"}},
                         {"id": "c0", "complexity": {"technique": None, "time": "O(1)", "space": "O(1)", "confidence": "high"}, "application": None}]}

    def test_enrich_needs_analysis(self):
        self.assertIn("먼저", self.enrich()[1]["error"])

    def test_enrich_flow_and_cache(self):
        REPLIES.extend([json.dumps(GOOD), json.dumps(self.ENRICH)])
        self.run_job("고급")
        fn, res = self.enrich("고급")
        self.assertEqual(fn, "onEnrichDone")
        c1 = next(c for c in res["data"]["chunks"] if c["id"] == "c1")
        self.assertEqual((c1["complexity"]["time"], c1["complexity"]["implNotes"]), ("O(n)", "이터레이터"))
        self.assertIsNone(next(c for c in res["data"]["chunks"] if c["id"] == "c0")["complexity"])   # init은 늘 null
        self.assertIn("고급:", SEEN[1]["messages"][0]["content"])                                    # 레벨별 깊이 규칙
        self.assertIn("c1 [pattern=iterate]", SEEN[1]["messages"][-1]["content"])                   # 청크 목록을 보냄
        fn, r2 = self.enrich("고급")                                                                  # 두 번째는 캐시
        self.assertEqual(fn, "direct")
        self.assertEqual(len(SEEN), 2)
        g = self.api.explain_get(self.did, "고급")                                                   # 해설을 다시 열어도 합쳐서
        self.assertTrue(g["data"]["enriched"])
        self.assertEqual(g["data"]["overall"]["time"], "O(n)")

    def test_enrich_level_view_beginner(self):
        REPLIES.extend([json.dumps(GOOD), json.dumps(self.ENRICH)])
        self.run_job("초급")
        fn, res = self.enrich("초급")
        cx = next(c for c in res["data"]["chunks"] if c["id"] == "c1")["complexity"]
        self.assertNotIn("time", cx)
        self.assertEqual(cx["badge"], "선형")

    def test_enrich_retry_then_error(self):
        REPLIES.extend([json.dumps(GOOD), json.dumps({"chunks": [{"id": "zz"}]}), "JSON 아님"])
        self.run_job()
        fn, res = self.enrich()
        self.assertEqual(fn, "onEnrichError")
        self.assertIn("1차 분석에 없는 청크 'zz'", SEEN[2]["messages"][-1]["content"])           # 오류를 알려 재시도
        self.assertEqual(len(SEEN), 3)

    def test_old_cache_without_enrich_still_works(self):
        REPLIES.append(json.dumps(GOOD))
        self.run_job()
        g = self.api.explain_get(self.did, "초급")
        self.assertFalse(g["data"]["enriched"])
        self.assertEqual(len(g["data"]["chunks"]), 4)

    def test_prefetch_default_off(self):
        self.assertEqual(app.DEFAULT_CFG["explain_prefetch"], "off")

    def test_not_python(self):
        did = self.api.new_doc("a.js", "let a = 1\n", "javascript")["id"]
        self.assertIn("Python", self.api.explain_start("j", did, "초급")["error"])


if __name__ == "__main__":
    unittest.main()
