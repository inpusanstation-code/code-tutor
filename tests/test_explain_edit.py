"""AI 코드 해설 6단계(작업본·주석·저장·bak·복원) 시험 — 임시 폴더·DB.  실행: python -m unittest tests.test_explain_edit"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import explain_edit as ee  # noqa: E402
import explain_schema as es  # noqa: E402

PY = ("#", "")
CODE = "def f(nums):\n    total = 0\n    for x in nums:\n        if x % 2 == 0:\n            total += x\n    return total\n"
CHUNKS = [
    {"id": "c0", "parentId": None, "kind": "support", "supportType": "init", "startLine": 2, "endLine": 2, "title": "그릇", "how": "0으로", "dataChange": "total = 0", "role": "누적이 채움"},
    {"id": "c1", "parentId": None, "kind": "pattern", "pattern": "iterate", "startLine": 3, "endLine": 5, "title": "하나씩", "how": "차례로 꺼냄", "dataChange": "[1,2] → 1, 2", "role": "반복"},
    {"id": "c2", "parentId": "c1", "kind": "pattern", "pattern": "filter", "startLine": 4, "endLine": 5, "title": "짝수만", "how": "나머지 검사", "dataChange": "1,2 → 2", "role": "거르기"},
    {"id": "c3", "parentId": "c2", "kind": "pattern", "pattern": "accumulate", "startLine": 5, "endLine": 5, "title": "더하기", "how": "계속 더함", "dataChange": "0 → 2", "role": "합계"},
    {"id": "c4", "parentId": None, "kind": "support", "supportType": "return", "startLine": 6, "endLine": 6, "title": "반환", "how": "돌려줌", "dataChange": "2", "role": "답"},
]


def comments(items, only=None):
    return [{"id": f"k{i}", "chunkId": x["chunkId"], "line": x["line"], "text": x["text"]}
            for i, x in enumerate(items) if only is None or x["chunkId"] in only]


class CommentTest(unittest.TestCase):
    def test_roundtrip_identical(self):
        cs = comments(ee.comment_items(CHUNKS, "how", "beginner"))
        r, err = ee.verify(CODE, cs, PY, "python")
        self.assertEqual(err, "")
        self.assertEqual(ee.strip(r["shown"], r["commentLines"]), CODE)       # 주석을 빼면 원본과 같다
        self.assertEqual(len(r["commentLines"]), 5)                            # 보조 청크(init/return)에도 주석

    def test_position_and_indent(self):
        r = ee.render(CODE, comments(ee.comment_items(CHUNKS, "summary", "intermediate")), PY)
        lines = r["shown"].split("\n")
        self.assertEqual(lines[r["map"][4] - 2], "        # [필터] 짝수만")       # 중첩: 필터 주석은 if 줄 바로 위, 8칸
        self.assertEqual(lines[r["map"][5] - 2], "            # [누적] 더하기")   # 누적 주석은 바로 위, 12칸
        self.assertTrue(lines[r["map"][2] - 2].startswith("    # [준비]"))
        self.assertEqual(lines[r["map"][5] - 1], "            total += x")

    def test_line_remap_nested(self):
        r = ee.render(CODE, comments(ee.comment_items(CHUNKS)), PY)
        m = {c["id"]: (c["startLine"], c["endLine"]) for c in ee.remap_chunks(CHUNKS, r["map"])}
        shown = r["shown"].split("\n")
        self.assertEqual(m["c0"], (3, 3))                                      # 주석 1줄 → 1줄 밀림
        self.assertEqual(shown[m["c1"][0] - 1].strip(), "for x in nums:")      # 바뀐 번호가 그 코드 줄을 정확히 가리킴
        self.assertEqual(shown[m["c1"][1] - 1].strip(), "total += x")
        self.assertEqual(shown[m["c2"][0] - 1].strip(), "if x % 2 == 0:")
        self.assertEqual(shown[m["c3"][0] - 1].strip(), "total += x")
        self.assertEqual(shown[m["c4"][0] - 1].strip(), "return total")

    def test_partial_selection(self):
        cs = comments(ee.comment_items(CHUNKS), only={"c2", "c4"})
        r, err = ee.verify(CODE, cs, PY, "python")
        self.assertEqual((err, len(r["commentLines"])), ("", 2))
        self.assertEqual(r["map"][4], 5)
        self.assertEqual(r["map"][6], 8)

    def test_deep_indent_and_languages(self):
        js = "function f(a) {\n  for (const x of a) {\n    for (const y of a) {\n      if (x === y) return true;\n    }\n  }\n  return false;\n}\n"
        r = ee.render(js, [{"id": "a", "chunkId": "c", "line": 4, "text": "[필터] 같은지"}], ("//", ""))
        self.assertIn("      // [필터] 같은지\n      if (x === y)", r["shown"])
        css = ".a {\n  color: red;\n}\n"
        r = ee.render(css, [{"id": "a", "chunkId": "c", "line": 2, "text": "글자 */ 색"}], ("/*", "*/"))
        self.assertIn("  /* 글자 * / 색 */", r["shown"])                     # 닫는 기호가 안에 들어가지 않게

    def test_blank_line_uses_next_indent(self):
        r = ee.render("def f():\n\n    return 1\n", [{"id": "a", "chunkId": "c", "line": 2, "text": "x"}], PY)
        self.assertEqual(r["shown"].split("\n")[1], "    # x")

    def test_continuation_skipped(self):
        code = "x = 1 + \\\n    2\ny = 3\n"
        r = ee.render(code, [{"id": "a", "chunkId": "c", "line": 2, "text": "안 됨"}], PY)
        self.assertEqual((r["commentLines"], len(r["skipped"])), ([], 1))

    def test_text_one_line_and_levels(self):
        c = dict(CHUNKS[1], how="여러\n줄")
        self.assertNotIn("\n", ee.comment_text(c, "how", "beginner"))
        self.assertIn("왜:", ee.comment_text(c, "how", "beginner"))          # 초급: 왜(역할) 중심
        self.assertNotIn("왜:", ee.comment_text(c, "how", "advanced"))       # 고급: 핵심만
        self.assertIn("(예: [1,2] → 1, 2)", ee.comment_text(CHUNKS[1], "data", "intermediate"))
        self.assertEqual(ee.comment_text(CHUNKS[1], "summary", "advanced"), "[순회] 하나씩")
        c = dict(CHUNKS[0], role="아래 누적(c3)이 그릇(c0, c2)을 채움")
        self.assertIn("아래 누적이 그릇을 채움", ee.comment_text(c, "summary", "beginner"))   # 청크 id는 주석에 안 남김


class SaveTest(unittest.TestCase):
    """기존 [원본에 저장] 흐름 재사용: .bak은 최초 원본 1개만"""

    def setUp(self):
        import app
        self.app = app
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH)
        app.DB_PATH, app.CFG_PATH = self.tmp / "t.db", self.tmp / "c.json"
        self.set_backup("first")
        app.init_db()
        self.api = app.Api.__new__(app.Api)
        self.f = self.tmp / "code.py"
        self.code = "# 합계 구하기\n" + CODE                                 # 한글이 있는 cp949·CRLF 파일
        self.f.write_bytes(self.code.replace("\n", "\r\n").encode("cp949"))
        self.orig = self.f.read_bytes()
        self.did = self.api._open_path(self.f, None, {"t": 1})["id"]

    def tearDown(self):
        self.app.DB_PATH, self.app.CFG_PATH = self.saved

    def set_backup(self, mode):
        self.app.CFG_PATH.write_text(json.dumps({"ai_shared": False, "save_backup": mode}), encoding="utf-8")

    def code_with(self, n):
        cs = [{"id": f"k{i}", "chunkId": "c", "line": 3, "text": f"주석 {i}"} for i in range(n)]
        return self.api.explain_render("python", self.code, cs)["shown"]

    def test_three_saves_keep_first_bak(self):
        info = self.api.explain_save_info(self.did)
        self.assertEqual((info["kind"], info["bakExists"]), ("file", False))
        for n in (1, 2, 3):
            r = self.api.explain_save(self.did, self.code_with(n))
            self.assertTrue(r["ok"], r)
        bak = self.tmp / "code.py.bak"
        self.assertEqual(bak.read_bytes(), self.orig)                          # 세 번 저장해도 .bak = 첫 원본 (바이트 그대로)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if "code.py" in p.name), ["code.py", "code.py.bak"])   # 다른 백업 파일 없음
        self.assertIn("# 주석 2".encode("cp949"), self.f.read_bytes())
        self.assertIn(b"\r\n", self.f.read_bytes())                            # 원래 줄바꿈·인코딩 유지
        self.assertTrue(self.api.explain_save_info(self.did)["bakExists"])

    def test_existing_bak_untouched(self):
        bak = self.tmp / "code.py.bak"
        bak.write_bytes(b"older original")
        self.api.explain_save(self.did, self.code_with(1))
        self.assertEqual(bak.read_bytes(), b"older original")
        o = self.api.explain_origin(self.did)
        self.assertEqual((o["source"], o["code"]), ("bak", "older original"))

    def test_backup_off(self):
        self.set_backup("off")
        self.assertEqual(self.api.explain_save_info(self.did)["backup"], "off")
        self.assertTrue(self.api.explain_save(self.did, self.code_with(1))["ok"])
        self.assertFalse((self.tmp / "code.py.bak").exists())                  # 끄면 만들지도 건드리지도 않음
        self.assertIn("없습니다", self.api.explain_origin(self.did)["error"])  # 복원 비활성 이유

    def test_bak_failure_stops_save(self):
        with mock.patch.object(self.app.shutil, "copy2", side_effect=PermissionError("권한 없음")):
            r = self.api.explain_save(self.did, self.code_with(1))
        self.assertIn("백업", r["error"])
        self.assertEqual(self.f.read_bytes(), self.orig)                        # 원본 그대로
        self.assertEqual(self.api._doc(self.did)["content"], self.code)         # 앱 안 내용도 되돌림

    def test_write_failure_keeps_original(self):
        (self.tmp / "code.py.tmp-codetutor").mkdir()                            # 임시 파일 자리를 막아 쓰기 실패
        r = self.api.explain_save(self.did, self.code_with(1))
        self.assertIn("원본은 그대로", r["error"])
        self.assertEqual(self.f.read_bytes(), self.orig)

    def test_restore_from_bak(self):
        self.api.explain_save(self.did, self.code_with(2))
        o = self.api.explain_origin(self.did)
        self.assertEqual((o["source"], o["code"]), ("bak", self.code))         # .bak(cp949·CRLF)을 읽어 원래 코드로

    def test_app_doc_first_orig(self):
        did = self.api.new_doc("붙여넣기", self.code, "python")["id"]
        self.assertEqual(self.api.explain_save_info(did)["kind"], "app")
        self.assertIn("최초 원본", self.api.explain_origin(did)["error"])
        self.api.explain_save(did, self.code_with(1))
        self.api.explain_save(did, self.code_with(2))
        self.assertEqual(self.api.explain_origin(did)["code"], self.code)     # 처음 내용만 보관 (두 번째 저장에 안 바뀜)
        self.assertIn("# 주석 1", self.api._doc(did)["content"])

    def test_render_blocks_broken_python(self):
        bad = self.api.explain_render("python", "def f():\n    return (1 +\n        2)\n", [{"id": "a", "chunkId": "c", "line": 3, "text": "x"}])
        self.assertNotIn("error", bad)                                         # 괄호 안 주석 줄은 파이썬에서 허용
        s = 'x = """a\nb"""\n'
        r = self.api.explain_render("python", s, [{"id": "a", "chunkId": "c", "line": 2, "text": "문자열 안"}])
        self.assertIn("문자열", r["error"])                                    # 여러 줄 문자열 안 → 글자는 같아도 동작이 바뀌므로 차단


class HistoryTest(unittest.TestCase):
    def test_node_history(self):
        if not shutil.which("node"):
            self.skipTest("node 없음")
        r = subprocess.run(["node", str(ROOT / "tests" / "exhist_test.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
