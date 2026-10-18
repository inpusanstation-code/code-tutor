"""엑셀·워드 읽기 전용 (office_read + 앱 연결) — fixtures/office의 시험 파일, 임시 DB.
실행: python -m unittest tests.test_office"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402
import office_read as o  # noqa: E402

FX = ROOT / "fixtures" / "office"


class ReadTest(unittest.TestCase):
    def test_xlsx(self):
        t = o.xlsx_text(FX / "sample.xlsx")
        self.assertIn("## 시트: 성적  (6행 × 7열)", t)
        self.assertRegex(t, r"2 \| 김철수\s+\| 90\s+\| 85")
        self.assertIn("2026-03-02", t)                       # 날짜 서식 숫자 → 날짜
        self.assertIn("08:15:00", t)                         # 시각만
        self.assertIn("=B2+C2", t)                           # 계산 결과가 없는 수식은 수식 그대로
        self.assertIn("줄바꿈⏎있는 셀", t)                   # 셀 안 줄바꿈이 줄을 깨지 않음
        self.assertIn("병합 셀: G3:H3", t)
        self.assertIn("## 시트: 빈시트  (0행 × 0열)\n(빈 시트)", t)

    def test_docx(self):
        t = o.docx_text(FX / "sample.docx")
        for x in ("# 보고서 제목", "## 1. 개요", "- 첫 항목", "| 포트 | 5007 |", "### 2. 결론"):
            self.assertIn(x, t)

    def test_preview(self):
        r = o.office_preview(FX / "sample.xlsx")
        self.assertIn("성적(6행×7열: 이름, 국어", r["summary"])
        self.assertIn("국어", r["keys"])                     # 코드의 df['국어']가 미리보기에서 표시되게
        self.assertIn("표 1개", o.office_preview(FX / "sample.docx")["summary"])

    def test_bad_files(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "x.xlsx").write_bytes(b"not a zip")
        with self.assertRaises(o.OfficeError):
            o.xlsx_text(tmp / "x.xlsx")
        self.assertIn(".xlsx'로 다른 이름으로 저장", o.old_format_msg("a.xls"))


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH)
        app.DB_PATH, app.CFG_PATH = self.tmp / "t.db", self.tmp / "c.json"
        app.CFG_PATH.write_text(json.dumps({"ai_shared": False}), encoding="utf-8")
        app.init_db()
        self.api = app.Api.__new__(app.Api)
        self.x = self.tmp / "성적.xlsx"
        shutil.copy(FX / "sample.xlsx", self.x)

    def tearDown(self):
        app.DB_PATH, app.CFG_PATH = self.saved

    def test_open_readonly(self):
        did = self.api._open_path(self.x)["id"]
        d = self.api.get_doc(did)["doc"]
        self.assertEqual(d["office"], "xlsx")
        self.assertIn("김철수", d["content"])
        st = self.api.doc_status(did)
        self.assertEqual((st["can"], st["reload"]), (False, True))   # 원본에 저장 없음, 새로고침은 있음
        self.assertIn("error", self.api.save_to_original(did))
        before = self.x.read_bytes()
        self.api.save_doc(did, "앱에서 바꾼 내용")
        self.api.reload_from_disk(did)                                # 앱 안 변경은 버리고 원본을 다시 읽음
        self.assertIn("김철수", self.api._doc(did)["content"])
        self.assertEqual(self.x.read_bytes(), before)                 # 원본은 한 번도 쓰지 않음

    def test_old_and_broken(self):
        (self.tmp / "a.xls").write_bytes(b"x")
        self.assertIn("97-2003", self.api._open_path(self.tmp / "a.xls")["error"])
        (self.tmp / "b.docx").write_bytes(b"x")
        self.assertIn("손상", self.api._open_path(self.tmp / "b.docx")["error"])

    def test_export_text_only(self):
        did = self.api._open_path(self.x)["id"]
        out = {"path": str(self.tmp / "덮어쓰기.xlsx")}

        class Win:
            def create_file_dialog(_s, *a, **k):
                out["name"] = k.get("save_filename")
                return out["path"]
        self.api._window = Win()
        self.assertIn("error", self.api.export_doc(did))              # 엑셀 형식으로는 저장 거부
        self.assertEqual(out["name"], "성적.txt")
        out["path"] = str(self.tmp / "성적.txt")
        self.assertEqual(self.api.export_doc(did), out["path"])
        self.assertIn("김철수", Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(self.api._doc(did)["path"], str(self.x))      # 원본 연결은 그대로

    def test_code_reference_peek(self):
        code = "import pandas as pd\ndf = pd.read_excel('성적.xlsx', sheet_name='성적')\n"
        refs = app.file_refs(code)
        self.assertEqual(refs[0][4], "성적.xlsx")
        r = self.api.file_preview(str(self.x))
        self.assertIn("시트 3개", r["summary"])
        self.assertIn("김철수", r["preview"])
        did = self.api.open_found({"path": str(self.x)})["id"]
        self.assertEqual(self.api.get_doc(did)["doc"]["office"], "xlsx")


if __name__ == "__main__":
    unittest.main()
