"""📝 전체 주석: 프롬프트(난이도·형식), 답 읽기, 넣을 수 있는 줄, 긴 코드 나누기, 가짜 AI로 받기 흐름
(임시 DB·설정, 가짜 AI — 실제 키 안 씀). 실행: python -m unittest tests.test_comment_all"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import explain_comment_prompt as P  # noqa: E402
import explain_edit  # noqa: E402

CODE = '''import time
# 이미 있는 주석
BROKER_IP = "192.168.3.42"

def on_connect(client, reason_code):
    """접속하면 불림
    여러 줄 문자열 안쪽"""
    if reason_code != 0:
        return
    client.subscribe("indy7/command")
'''


class PromptTest(unittest.TestCase):
    def test_levels_and_format(self):
        self.assertIn("초급", P.system("beginner"))
        self.assertIn("고급", P.system("advanced"))
        self.assertIn("왜", P.system("beginner"))
        self.assertIn("L줄번호: 주석", P.system("intermediate"))
        u = P.user("t.py", CODE, 5, 10)
        self.assertIn("주석 달 범위 (5~10줄)", u)
        self.assertIn("   1| import time", u)                       # 앞부분은 참고로

    def test_parse(self):
        txt = "머리말\nL1: 잠깐 기다리려고\n- L3: # 브로커 주소\nL3: 중복\nL99: 범위 밖\n**L8**: 실패면 멈춤\n`L10`: 명령 받으려고 구독"
        got = dict(P.parse(txt, 1, 10))
        self.assertEqual(got[1], "잠깐 기다리려고")
        self.assertEqual(got[3], "브로커 주소")                     # # 기호 정리, 줄당 처음 것만
        self.assertNotIn(99, got)
        self.assertEqual((got[8], got[10]), ("실패면 멈춤", "명령 받으려고 구독"))   # **L8**: · `L10`: 꼴도

    def test_comment_lines(self):
        ok = P.comment_lines(CODE)
        self.assertIn(1, ok)
        self.assertNotIn(2, ok)                                     # 주석만 있는 줄
        self.assertNotIn(4, ok)                                     # 빈 줄
        self.assertIn(6, ok)                                        # 여러 줄 문자열 첫 줄은 됨
        self.assertNotIn(7, ok)                                     # 그 안쪽은 안 됨
        self.assertIn(8, ok)

    def test_windows(self):
        self.assertEqual(P.windows(50), [(1, 50)])
        self.assertEqual(P.windows(250), [(1, 120), (121, 250)])   # 짧은 꼬리는 앞에 붙임
        self.assertEqual(P.windows(300), [(1, 120), (121, 240), (241, 300)])


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH, app.stream_ai)
        app.DB_PATH, app.CFG_PATH = self.tmp / "t.db", self.tmp / "c.json"
        app.CFG_PATH.write_text(json.dumps({"ai_shared": False}), encoding="utf-8")
        app.init_db()
        self.api = app.Api.__new__(app.Api)
        self.api._stops, self.api._window = {}, None
        self.ev, self.prompts = [], []
        self.api._js = lambda fn, *a: self.ev.append((fn, a))

    def tearDown(self):
        app.DB_PATH, app.CFG_PATH, app.stream_ai = self.saved

    def run_all(self, code, answer, level="초급", skip=None, lang="python"):
        did = self.api.new_doc("t.py", code, lang)["id"]

        def fake(cfg, system, msgs, **kw):
            self.prompts.append((system, msgs[0]["content"]))
            yield answer(msgs[0]["content"]) if callable(answer) else answer
        app.stream_ai = fake
        r = self.api.comment_all_start("j1", did, level, None, skip)
        if "error" in r:
            return r
        for _ in range(200):
            if any(e[0] in ("onCmtAllDone", "onCmtAllError") for e in self.ev):
                break
            __import__("time").sleep(0.01)
        return r

    def test_flow(self):
        r = self.run_all(CODE, "L1: 기다리려고\nL2: 주석 줄\nL3: 브로커 주소\nL7: 문자열 안\nL8: 실패면 멈춤\nL10: 명령 받으려고", skip=[3])
        self.assertEqual(r["total"], 1)
        done = next(a for fn, a in self.ev if fn == "onCmtAllDone")[1]
        self.assertEqual([x["line"] for x in done["items"]], [1, 8, 10])   # 주석 줄·문자열 안쪽·이미 주석 있는 줄(3) 빠짐
        self.assertIn("초급", self.prompts[0][0])
        cm = [{"id": str(i), "line": x["line"], "text": x["text"]} for i, x in enumerate(done["items"])]
        out, err = explain_edit.verify(CODE, cm, ("#", ""), "python")          # 작업본에 넣어도 안전
        self.assertEqual(err, "")
        self.assertIn("    # 실패면 멈춤\n    if reason_code != 0:", out["shown"])

    def test_long_code_windows(self):
        code = "\n".join(f"x{i} = {i}" for i in range(1, 301)) + "\n"
        ans = lambda u: "\n".join(f"L{n}: 값 {n}" for n in range(int(u.split("주석 달 범위 (")[1].split("~")[0]), 301))
        r = self.run_all(code, ans, level="고급")
        self.assertEqual(r["total"], 3)
        prog = [a[1] for fn, a in self.ev if fn == "onCmtAllProgress"]
        self.assertEqual([p["done"] for p in prog], [1, 2, 3])
        done = next(a for fn, a in self.ev if fn == "onCmtAllDone")[1]
        self.assertEqual(len(done["items"]), 300)                            # 창마다 그 범위 줄만 (겹침 없음)
        self.assertIn("고급", self.prompts[0][0])
        self.assertIn("앞부분 (참고만", self.prompts[1][1])

    def test_eol_placement(self):
        code = 'import time\ns = """여러\n줄"""\nx = 1  # 있음\ny = 2\nzz = 3\n'
        cm = [{"id": "a", "line": 1, "text": "잠깐 기다리려고", "pos": "auto"},
              {"id": "b", "line": 2, "text": "문자열 시작 줄", "pos": "auto"},
              {"id": "x", "line": 4, "text": "이미 주석 있는 줄", "pos": "auto"},
              {"id": "c", "line": 5, "text": "짧음", "pos": "auto"},
              {"id": "d", "line": 6, "text": "아주 긴 설명 " * 10, "pos": "auto"},
              {"id": "e", "line": 5, "text": "pos 없으면 위"}]
        r, err = explain_edit.verify(code, cm, ("#", ""), "python")
        self.assertEqual(err, "")
        lines = r["shown"].split("\n")
        self.assertEqual(lines[0], "import time  # 잠깐 기다리려고")                 # 짧으면 오른쪽
        self.assertEqual(lines[1], "# 문자열 시작 줄")                              # 여러 줄 문자열 시작 줄은 위에
        self.assertIn("y = 2  # 짧음", r["shown"])
        self.assertIn("# pos 없으면 위\ny = 2", r["shown"])
        self.assertIn("# 이미 주석 있는 줄\nx = 1  # 있음", r["shown"])             # 이미 주석이 있으면 위에
        self.assertTrue(lines[lines.index("zz = 3") - 1].startswith("# 아주 긴 설명"))   # 길면 위
        self.assertEqual(explain_edit.strip(r["shown"], r["commentLines"], r["eol"]), code)
        self.assertEqual(sorted(p["id"] for p in r["placed"] if p.get("eol")), ["a", "c"])
        r2, _ = explain_edit.verify("a = 1\nbb = 2\n", [{"id": "1", "line": 1, "text": "가", "pos": "auto"},
                                                        {"id": "2", "line": 2, "text": "나", "pos": "auto"}], ("#", ""), "python")
        self.assertEqual(r2["shown"], "a = 1   # 가\nbb = 2  # 나\n")             # 연달아 붙은 줄은 같은 칸에

    def test_errors(self):
        self.assertIn("Python", self.run_all("a = 1", "L1: x", lang="javascript")["error"])
        self.run_all(CODE, "주석을 못 달았습니다")
        self.assertTrue(any(fn == "onCmtAllError" for fn, a in self.ev))


if __name__ == "__main__":
    unittest.main()
