"""질문 기록 제목·꼬리표: AI 답의 TITLE 줄, 질문한 범위가 걸친 함수·클래스·역할(symbols.scope_of), 예전 질문 채우기
(임시 DB·설정, 가짜 AI — 실제 키 안 씀). 실행: python -m unittest tests.test_qa_title"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import symbols  # noqa: E402

CODE = '''import os

class Robot:
    def move_home(self):
        for j in range(6):
            self.jog(j)
        if not self.ok:
            return 1

def load_cfg(path):
    cfg = {}
    with open(path) as f:
        cfg = f.read()
    return cfg

x = load_cfg("a")
'''


class ScopeTest(unittest.TestCase):
    def test_scope(self):
        s = lambda a, b: symbols.scope_of(CODE, "python", [a, b])
        self.assertEqual((s(5, 6)["where"], s(5, 6)["kind"], s(5, 6)["role"]), ("Robot.move_home()", "method", "for 반복"))
        self.assertEqual((s(3, 8)["where"], s(3, 8)["role"]), ("Robot", "정의 전체"))
        self.assertEqual((s(7, 7)["role"], s(12, 13)["role"], s(11, 11)["role"]), ("조건문", "with 블록", "cfg 대입"))
        self.assertEqual((s(16, 16)["kind"], s(16, 16)["role"]), ("module", "x 대입"))
        self.assertEqual((s(4, 13)["where"], s(4, 13)["kind"]), ("load_cfg() 외 1개".replace("load_cfg()", "Robot"), "multi"))
        self.assertEqual(s(1, 16)["role"], "코드 전체")
        self.assertEqual(symbols.scope_of("x", "javascript", [2, 3]), {"where": "", "kind": "", "role": "", "lines": [2, 3]})
        self.assertEqual(symbols.sel_lines(CODE, "    with open(path) as f:\n        cfg = f.read()"), [12, 13])
        self.assertIsNone(symbols.sel_lines(CODE, "없는 글"))


class QaTitleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH, app.stream_ai)
        app.DB_PATH, app.CFG_PATH = self.tmp / "t.db", self.tmp / "c.json"
        app.CFG_PATH.write_text(json.dumps({"ai_shared": False}), encoding="utf-8")
        app.init_db()
        self.api = app.Api.__new__(app.Api)
        self.api._stops, self.api._window = {}, None
        self.did = self.api.new_doc("t.py", CODE, "python")["id"]

    def tearDown(self):
        app.DB_PATH, app.CFG_PATH, app.stream_ai = self.saved

    def ask(self, answer, **kw):
        app.stream_ai = lambda cfg, system, msgs: iter([answer])
        qid = "q" + str(len(self.api.get_doc(self.did)["qa"]))
        self.errors = []
        self.api._js = lambda fn, *a: self.errors.append(a) if fn == "onError" else None
        kw.setdefault("parent_id", None)
        kw.setdefault("plc", None)
        kw.setdefault("focus", None)
        self.api._run_ask(qid, self.did, kw.pop("q", "선택한 부분이 무엇을 하는지 설명해줘"), "초급", **kw)
        self.assertEqual(self.errors, [])
        return next(x for x in self.api.get_doc(self.did)["qa"] if x["id"] == qid)

    def test_title_and_scope_saved(self):
        q = self.ask("[[L5-6]] 관절 6개를 하나씩 움직입니다.\n\nTITLE: 관절 6개 차례로 조그\nCATEGORY: 반복문", focus=[5, 6])
        self.assertEqual((q["title"], q["category"]), ("관절 6개 차례로 조그", "반복문"))
        self.assertNotIn("TITLE", q["answer"])
        self.assertEqual((q["scope"]["where"], q["scope"]["role"]), ("Robot.move_home()", "for 반복"))
        q2 = self.ask("설명\nCATEGORY: 파일", sel="    with open(path) as f:\n        cfg = f.read()")   # 드래그한 글로 위치
        self.assertIsNone(q2["title"])
        self.assertEqual((q2["scope"]["where"], q2["scope"]["role"], q2["scope"]["lines"]), ("load_cfg()", "with 블록", [12, 13]))
        q3 = self.ask("답\nTITLE: 이어서\nCATEGORY: 파일", q="그럼 f는?", parent_id=q2["id"])     # 범위 없는 이어서 질문 → 앞 질문 범위
        self.assertEqual(q3["scope"]["where"], "load_cfg()")

    def test_code_from_screen(self):
        """화면 코드(code)를 주면 AI에 그 코드로 줄 번호를 매겨 보냄 — 저장한 작업본 등으로 DB 내용과 달라도 줄이 맞게"""
        seen = []
        app.stream_ai = lambda cfg, system, msgs: (seen.append(system), iter(["답\nCATEGORY: x"]))[1]
        screen = "# 화면에만 있는 줄\n" + CODE
        self.api._js = lambda *a: None
        self.api._run_ask("qc", self.did, "질문", "초급", None, [6, 6], None, code=screen)
        self.assertIn("   6|         for j in range(6):", seen[0])               # DB(CODE)라면 5번째 줄
        q = next(x for x in self.api.get_doc(self.did)["qa"] if x["id"] == "qc")
        self.assertEqual(q["scope"]["role"], "for 반복")

    def test_backfill_old_rows(self):
        with app.db() as c:
            c.execute("INSERT INTO qa(id,doc_id,parent_id,level,category,question,answer,focus,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      ("old", self.did, None, "초급", "기타", "not을 붙인 이유", "답", json.dumps([7, 7]), 1.0))
        q = next(x for x in self.api.get_doc(self.did)["qa"] if x["id"] == "old")
        self.assertEqual((q["scope"]["where"], q["scope"]["role"]), ("Robot.move_home()", "조건문"))
        with app.db() as c:
            self.assertIn("조건문", c.execute("SELECT scope FROM qa WHERE id='old'").fetchone()[0])   # 한 번 계산해 저장


if __name__ == "__main__":
    unittest.main()
