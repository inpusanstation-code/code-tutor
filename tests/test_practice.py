"""ModViz 실습 모드: 실행·위험 코드 알림·저장·AI 가이드 프롬프트 (임시 ModViz 설정, 가짜 AI — 실제 키 안 씀).
실행: python -m unittest tests.test_practice"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import modviz  # noqa: E402


class PracticeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (modviz.CONFIG_DIR, modviz.CONFIG_FILE, modviz.STREAMERS.get("ollama"))
        modviz.CONFIG_DIR, modviz.CONFIG_FILE = self.tmp, self.tmp / "config.json"
        modviz.CONFIG_FILE.write_text(json.dumps({"envs": []}), encoding="utf-8")
        self.app = modviz.App()
        self.app._prov = lambda pid: {"base": "x", "key": "", "key_source": "", "model": "m"}
        self.seen = []

        def fake(base, key, model, system, user, opts=None):
            self.seen.append(user)
            yield "## 지금 상태\n좋아요"
        modviz.STREAMERS["ollama"] = fake

    def tearDown(self):
        self.app.close_all()
        modviz.CONFIG_DIR, modviz.CONFIG_FILE, modviz.STREAMERS["ollama"] = self.saved

    def wait(self, jid):
        for _ in range(100):
            st = self.app.ai_poll(jid, 0)["data"]
            if st["done"]:
                return st
            time.sleep(0.05)
        self.fail("AI 작업이 끝나지 않음")

    def test_run_ok_error_timeout(self):
        r = self.app.practice_run("print('안녕')\n")["data"]
        self.assertEqual((r["stdout"], r["code"], r["error_line"]), ("안녕\n", 0, None))
        r = self.app.practice_run("x = 1\ny = {1, 2}\nimport json\nprint(json.dumps(y))\n")["data"]
        self.assertNotEqual(r["code"], 0)
        self.assertIn("TypeError", r["stderr"])
        self.assertEqual(r["error_line"], 4)                       # 오류가 난 줄 → 편집기 줄 번호에 표시
        r = self.app.practice_run("x = input()\n")["data"]
        self.assertIn("EOFError", r["stderr"])                     # input()은 기다리지 않고 바로 끝남
        r = self.app.practice_run("import time\ntime.sleep(10)\n", 3)["data"]
        self.assertTrue(r["timeout"])

    def test_risks(self):
        code = "import os\nos.remove('a.txt')\n# os.remove('b')\nopen('x.txt', 'w').write('1')\nimport subprocess\nsubprocess.run(['ls'])\nprint(1)\n"
        r = self.app.practice_risks(code)["data"]
        self.assertEqual([x.split(":")[0] for x in r], ["L2", "L4", "L6"])   # 실제로 쓰는 줄만 (import·주석 줄은 빼고)

    def test_save_load_and_task(self):
        self.assertTrue(self.app.practice_save("json.dumps", "print(1)\n")["data"])
        self.assertEqual(self.app.practice_load("json.dumps")["data"]["code"], "print(1)\n")
        self.assertEqual(self.app.practice_load("없는.것")["data"], {})
        brief = "## 이걸로 무엇을\n가\n\n## 실습 과제\n1. dict 만들기\n2. 문자열로\n\n## 시작 코드\n```python\npass\n```"
        self.assertEqual(modviz.practice_task(brief), "1. dict 만들기\n2. 문자열로")

    def test_guide_prompt_has_code_task_and_error(self):
        modviz.practice_edit(lambda d: d.__setitem__("json.dumps", {"key": "json.dumps", "brief": "## 실습 과제\n1. set을 JSON으로\n", "ctx": "[소스 맥락]"}))
        run = {"stdout": "", "stderr": "TypeError: Object of type set is not JSON serializable", "code": 1}
        r = self.app.practice_guide("ollama", "m", "json.dumps", "import json\nprint(json.dumps({1}))\n", 2, run)["data"]
        self.wait(r["job"])
        p = self.seen[-1]
        self.assertIn("[소스 맥락]", p)
        self.assertIn("1. set을 JSON으로", p)
        self.assertIn("   2| print(json.dumps({1}))", p)            # 줄 번호 붙은 학생 코드
        self.assertIn("커서는 L2", p)
        self.assertIn("TypeError: Object of type set", p)
        self.assertIn("정답 전체 코드를 써 주지 말고", p)
        g = modviz.practice_all()["json.dumps"]["guides"]
        self.assertEqual(g[-1]["text"], "## 지금 상태\n좋아요")
        self.assertIn("error", self.app.practice_guide("ollama", "m", "json.dumps", "   ", 1))   # 빈 코드는 안내

    def test_ask_followup(self):
        """가이드에 이어서 묻기: 지금 코드·방금 가이드·앞 질문이 함께 가고, 답은 그 가이드의 qa에 쌓임"""
        modviz.practice_edit(lambda d: d.__setitem__("json.dumps", {"key": "json.dumps", "brief": "## 실습 과제\n1. set을 JSON으로\n", "ctx": "[맥락]",
                                                                    "guides": [{"at": "x", "text": "## 다음에 할 일\nL2를 list로", "lines": 2}]}))
        code = "import json\nx = {1, 2}\n"
        self.wait(self.app.practice_ask("ollama", "m", "json.dumps", "L2는 왜 오류야?", code)["data"]["job"])
        p = self.seen[-1]
        for want in ("L2를 list로", "   2| x = {1, 2}", "L2는 왜 오류야?", "1. set을 JSON으로", "과제 전체의 정답 코드는 쓰지 않는다"):
            self.assertIn(want, p)
        self.assertIn("(없음)", p.split("[앞서 주고받은 질문]")[1].split("[학생 질문]")[0])
        self.wait(self.app.practice_ask("ollama", "m", "json.dumps", "그럼 어떻게?", code)["data"]["job"])
        self.assertIn("Q: L2는 왜 오류야?", self.seen[-1])                  # 앞 질문·답을 이어서 보냄
        qa = modviz.practice_all()["json.dumps"]["guides"][-1]["qa"]
        self.assertEqual([x["q"] for x in qa], ["L2는 왜 오류야?", "그럼 어떻게?"])
        self.assertIn("error", self.app.practice_ask("ollama", "m", "json.dumps", "  ", code))
        r = self.app.practice_ask("ollama", "m", "새.멤버", "가이드 없이 질문", "")["data"]   # 가이드 전에도 물을 수 있음
        self.wait(r["job"])
        self.assertEqual(modviz.practice_all()["새.멤버"]["guides"][-1]["qa"][0]["q"], "가이드 없이 질문")


class FieldsTest(unittest.TestCase):
    """설명의 항목 목록(Output: q -> float[]) 뜻 풀이: 프롬프트(소스 맥락·항목), 답 파싱, 캐시"""
    setUp, tearDown, wait = PracticeTest.setUp, PracticeTest.tearDown, PracticeTest.wait

    def test_fields_ai_and_cache(self):
        def fake(base, key, model, system, user, opts=None):
            self.seen.append(user)
            yield "- `q`: 관절 6개의 현재 각도 (deg)\n**qdot**: 관절 속도\n엉뚱한: 무시\n"
        modviz.STREAMERS["ollama"] = fake
        m = self.app.load("json")["data"]
        mid = next(i["id"] for g in m["groups"] for i in g["items"] if i["name"] == "dumps")
        rows = [["q", "->", "float[]", []], ["qdot", "->", "float[]", []], ["tau", "->", "float[]", []]]
        r = self.app.ai_fields("ollama", "m", mid, "k1", "json.dumps", "Output:", rows)["data"]
        self.wait(r["job"])
        p = self.seen[-1]
        self.assertIn("def dumps", p)                                   # 소스 맥락
        self.assertIn("- q -> float[]", p)
        self.assertEqual(self.app.ai_fields_cached(["k1", "k2"])["data"],
                         {"k1": {"q": "관절 6개의 현재 각도 (deg)", "qdot": "관절 속도"}})

if __name__ == "__main__":
    unittest.main()

