"""AI 코드 해설 7단계: 실행 취소 기록을 앱을 다시 켜도 쓰게 (DB work_hist) — 임시 폴더·DB.
실행: python -m unittest tests.test_work_hist"""
import json
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import work_store as ws  # noqa: E402

CODE = "def f(xs):\n    total = 0\n    for x in xs:\n        total += x\n    return total\n"


def step(code, n=0, label="주석"):
    return {"code": code, "comments": [{"id": f"k{i}", "chunkId": "c", "line": 2, "text": f"주석 {i}"} for i in range(n)],
            "chunks": [{"id": "c1", "startLine": 2 + n, "endLine": 2 + n}], "label": label, "diffN": 0}


def rec(pos=2, saved=1):
    return {"hist": {"steps": [step(CODE, 0, "최초 원본"), step(CODE, 1), step(CODE, 2)], "pos": pos, "saved": saved, "max": 50},
            "orig": CODE, "mode": "cmt", "lang": "python"}


class StoreTest(unittest.TestCase):
    def test_pack_roundtrip(self):
        r = rec()
        self.assertEqual(ws.unpack(ws.pack(r)), r)

    def test_corrupt_ignored(self):
        self.assertIsNone(ws.unpack(b"not zlib"))
        self.assertIsNone(ws.unpack(ws.pack({"hist": {"steps": [], "pos": 0, "saved": 0}})))
        self.assertIsNone(ws.unpack(ws.pack({"hist": {"steps": [step(CODE)], "pos": 3, "saved": 0}})))
        bad = rec(); bad["hist"]["steps"][1]["comments"][0]["line"] = "2"
        self.assertIsNone(ws.unpack(ws.pack(bad)))

    def test_cap_keeps_base_and_current(self):
        rnd = random.Random(1)
        big = "".join(rnd.choice("abcdefghij가나다라") for _ in range(60000))   # 잘 안 줄어드는 내용
        r = {"hist": {"steps": [step(CODE, 0, "최초 원본")] + [step(CODE + f"# {i} " + big, 0, f"변경 {i}") for i in range(30)],
                      "pos": 20, "saved": 25, "max": 50}, "orig": CODE, "mode": "mod", "lang": "python"}
        blob, dropped = ws.pack_capped(r, cap=400_000)
        out = ws.unpack(blob)
        self.assertLessEqual(len(blob), 400_000)
        self.assertGreater(dropped, 0)
        h = out["hist"]
        self.assertEqual(h["steps"][0]["label"], "최초 원본")                 # 바닥 유지
        self.assertEqual(h["steps"][h["pos"]]["label"], "변경 19")            # 보고 있던 단계 유지
        self.assertTrue(h["saved"] == -1 or h["steps"][h["saved"]]["label"] == "변경 24")


class ApiTest(unittest.TestCase):
    def setUp(self):
        import app
        self.app = app
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH)
        app.DB_PATH, app.CFG_PATH = self.tmp / "t.db", self.tmp / "c.json"
        self.cfg({})
        app.init_db()
        self.f = self.tmp / "code.py"
        self.f.write_text(CODE, encoding="utf-8")
        self.api = self.restart()
        self.did = self.api._open_path(self.f, None, {"t": 1})["id"]

    def tearDown(self):
        self.app.DB_PATH, self.app.CFG_PATH = self.saved

    def cfg(self, extra):
        self.app.CFG_PATH.write_text(json.dumps({"ai_shared": False, **extra}), encoding="utf-8")

    def restart(self):
        """앱을 다시 켠 것처럼: 새 Api (화면 상태 없음), DB는 그대로"""
        self.app.init_db()
        return self.app.Api.__new__(self.app.Api)

    def test_restart_restores(self):
        base = self.api.work_hist_base(self.did)
        self.assertTrue(self.api.work_hist_save(self.did, rec(), base)["ok"])
        api2 = self.restart()
        r = api2.work_hist_load(self.did)
        self.assertEqual((r["hist"]["pos"], r["hist"]["saved"], r["mode"]), (2, 1, "cmt"))
        self.assertEqual(r["hist"]["steps"][2]["comments"][1]["text"], "주석 1")
        self.assertEqual(r["hist"]["steps"][1]["chunks"][0]["startLine"], 3)    # 청크 줄 번호도 함께

    def test_external_change_discards(self):
        self.api.work_hist_save(self.did, rec(), self.api.work_hist_base(self.did))
        self.f.write_text(CODE + "# VS Code에서 고침\n", encoding="utf-8")         # 앱 밖에서 수정
        api2 = self.restart()
        self.assertTrue(api2.work_hist_load(self.did).get("discarded"))
        self.assertEqual(api2.work_hist_load(self.did), {})                       # 폐기됨

    def test_save_then_reopen_same_base(self):
        """앱에서 저장하면 기준 지문을 새로 → 다시 켜도 그대로 쓸 수 있음 (.bak은 최초 원본 1개 그대로)"""
        shown = "def f(xs):\n    # 주석 0\n    total = 0\n    for x in xs:\n        total += x\n    return total\n"
        self.assertTrue(self.api.explain_save(self.did, shown)["ok"])
        self.api.work_hist_save(self.did, rec(pos=1, saved=1), self.api.work_hist_base(self.did))
        self.assertIn("hist", self.restart().work_hist_load(self.did))
        self.assertEqual((self.tmp / "code.py.bak").read_text(encoding="utf-8"), CODE)

    def test_corrupt_row_ignored(self):
        with self.app.db() as c:
            c.execute("INSERT OR REPLACE INTO work_hist VALUES(?,?,?,?,?,?)", (self.did, b"\x00broken", 7, "x", time.time(), time.time()))
        self.assertTrue(self.restart().work_hist_load(self.did).get("corrupt"))
        self.assertEqual(self.api.work_hist_load(self.did), {})

    def test_app_doc_base(self):
        did = self.api.new_doc("붙여넣기", CODE, "python")["id"]
        self.api.work_hist_save(did, rec(), self.api.work_hist_base(did))
        self.assertIn("hist", self.restart().work_hist_load(did))
        self.api.save_doc(did, CODE + "x = 1\n")                                   # 다른 경로로 내용이 바뀜
        self.assertTrue(self.restart().work_hist_load(did).get("discarded"))

    def test_cleanup_old_and_total(self):
        old = self.api.new_doc("옛것", CODE, "python")["id"]
        self.api.work_hist_save(old, rec(), self.api.work_hist_base(old))
        self.api.work_hist_save(self.did, rec(), self.api.work_hist_base(self.did))
        with self.app.db() as c:
            c.execute("UPDATE work_hist SET opened=? WHERE doc_id=?", (time.time() - 31 * 86400, old))
        self.restart()                                                            # 앱을 켤 때 정리
        with self.app.db() as c:
            ids = {r[0] for r in c.execute("SELECT doc_id FROM work_hist")}
        self.assertEqual(ids, {self.did})
        a, b = (self.api.new_doc(n, CODE, "python")["id"] for n in ("a", "b"))
        for d in (a, b):
            self.api.work_hist_save(d, rec(), self.api.work_hist_base(d))
        with self.app.db() as c:                                                  # 전체 상한: 가장 오래 안 연 것부터
            c.execute("UPDATE work_hist SET size=?, opened=? WHERE doc_id=?", (30 * 1024 * 1024, time.time() - 100, a))
            c.execute("UPDATE work_hist SET size=?, opened=? WHERE doc_id=?", (30 * 1024 * 1024, time.time(), b))
            self.app.work_hist_cleanup(c)
            ids = {r[0] for r in c.execute("SELECT doc_id FROM work_hist")}
        self.assertIn(b, ids)
        self.assertNotIn(a, ids)

    def test_delete_doc_removes(self):
        self.api.work_hist_save(self.did, rec(), self.api.work_hist_base(self.did))
        self.api.delete_doc(self.did)
        with self.app.db() as c:
            self.assertIsNone(c.execute("SELECT 1 FROM work_hist WHERE doc_id=?", (self.did,)).fetchone())

    def test_setting_off(self):
        self.cfg({"work_history": "off"})
        self.assertTrue(self.api.work_hist_save(self.did, rec(), "x").get("off"))
        self.assertEqual(self.api.work_hist_load(self.did), {})

    def test_bad_record_rejected(self):
        self.assertIn("error", self.api.work_hist_save(self.did, {"hist": {"steps": [], "pos": 0, "saved": 0}}, "x"))


if __name__ == "__main__":
    unittest.main()
