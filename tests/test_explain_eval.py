"""평가 스크립트(eval_explain.py) 채점 함수 시험 — AI 없이.  실행: python -m unittest tests.test_explain_eval"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_explain as ev  # noqa: E402

EXP = json.loads((ev.EVAL_DIR / "expected.json").read_text(encoding="utf-8"))["cases"]


def perfect(exp):
    """정답대로 만든 AI 결과"""
    chunks = []
    for i, e in enumerate(exp["chunks"]):
        t = e["type"][0]
        sup = t in ("init", "validate", "return", "edge_case", "setup")
        chunks.append({"id": f"c{i}", "kind": "support" if sup else "pattern", ("supportType" if sup else "pattern"): t,
                       "startLine": e["lines"][0], "endLine": e["lines"][1],
                       "complexity": {"technique": e["technique"][0], "time": e.get("time")} if "technique" in e or e.get("time") else None})
    ov = exp["overall"][0] if isinstance(exp["overall"], list) else exp["overall"]
    return {"chunks": chunks, "overall": {"time": ov}}


class EvalScoreTest(unittest.TestCase):
    def test_eval_set(self):
        self.assertGreaterEqual(len(EXP), 10)
        for name in EXP:
            self.assertTrue((ev.EVAL_DIR / f"{name}.py").is_file(), name)
            n = len((ev.EVAL_DIR / f"{name}.py").read_text(encoding="utf-8").split("\n"))
            for c in EXP[name]["chunks"]:
                self.assertTrue(1 <= c["lines"][0] <= c["lines"][1] <= n, f"{name} {c['lines']}")

    def test_perfect_scores(self):
        for name, exp in EXP.items():
            r = ev.score_case(exp, perfect(exp))
            with self.subTest(name=name):
                self.assertEqual((r["range"], r["type"], r["exact"]), (r["n"], r["n"], r["n"]), r["errors"])
                self.assertEqual(r["tech"], r["tech_n"])
                self.assertEqual(r["time"], r["time_n"])
                self.assertTrue(r["overall"])
                self.assertEqual(r["errors"], [])

    def test_categories(self):
        exp = EXP["nested_duplicate"]
        d = perfect(exp)
        d["chunks"][0]["complexity"]["time"] = "O(n)"            # 이중 루프를 O(n)으로
        d["overall"]["time"] = "O(n)"
        d["chunks"][3]["kind"], d["chunks"][3]["pattern"] = "pattern", "transform"   # return을 패턴으로
        d["chunks"].append({"id": "x1", "kind": "pattern", "pattern": "iterate", "startLine": 2, "endLine": 2, "complexity": None})
        d["chunks"].append({"id": "x2", "kind": "pattern", "pattern": "iterate", "startLine": 3, "endLine": 3, "complexity": None})
        cats = [c for c, _ in ev.score_case(exp, d)["errors"]]
        self.assertIn("복잡도 과소평가 (예: 이중 루프를 O(n)으로)", cats)
        self.assertIn("전체 복잡도 과소평가 (예: 이중 루프를 O(n)으로)", cats)
        self.assertIn("보조 코드를 패턴으로 오분류", cats)
        self.assertIn("청크를 너무 잘게 쪼갬 (정답에 없는 청크 2개 이상)", cats)

    def test_init_as_pattern_and_wide_range(self):
        exp = EXP["accumulate_sum"]
        d = perfect(exp)
        d["chunks"][0].update(kind="pattern", pattern="accumulate")
        d["chunks"][0].pop("supportType")
        d["chunks"][1]["endLine"] = 5; d["chunks"][1]["startLine"] = 2      # 순회 청크를 2~5줄로 크게
        cats = [c for c, _ in ev.score_case(exp, d)["errors"]]
        self.assertIn("초기화를 패턴으로 오분류", cats)

    def test_failure(self):
        r = ev.score_case(EXP["binary_search"], None)
        self.assertEqual(r["range"], 0)
        self.assertEqual(r["errors"][0][0], "분석 실패 (형식 검사 2회 탈락·오류)")

    def test_norm_bigo(self):
        self.assertEqual(ev.norm_bigo("O(m log m)"), ev.norm_bigo("O(n log n)"))
        self.assertEqual(ev.norm_bigo("O(n²)"), "o(n^2)")
        self.assertEqual(ev.norm_bigo("O(n + k)"), "o(n)")
        self.assertLess(ev.bigo_rank("O(n)"), ev.bigo_rank("O(n^2)"))

    def test_summary(self):
        res = {n: ev.score_case(e, perfect(e)) for n, e in EXP.items()}
        s, cats = ev.summarize(res)
        self.assertTrue(s["패턴·보조 유형 일치율"].startswith("100.0%"))
        self.assertEqual(cats, {})


if __name__ == "__main__":
    unittest.main()
