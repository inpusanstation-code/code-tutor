"""AI 코드 해설 스키마·검증·캐시 시험.  실행: python -m unittest tests.test_explain_schema  (code_tutor 폴더에서)"""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import explain_schema as es  # noqa: E402


def base():
    """5줄 코드용 최소 유효 분석: init(1) / iterate(2~4) ⊃ filter(3~4) / return(5)"""
    return {
        "schemaVersion": 2, "level": "beginner", "summary": "짝수 합",
        "input": {"type": "list[int]", "example": "[1,2]"}, "output": {"type": "int", "example": "2"},
        "chunks": [
            {"id": "c0", "parentId": None, "kind": "support", "supportType": "init", "startLine": 1, "endLine": 1,
             "title": "그릇", "how": "0으로 준비", "dataChange": "total = 0", "role": "누적이 채움",
             "relatedChunkIds": ["c2"], "confidence": "high", "complexity": None, "application": None},
            {"id": "c1", "parentId": None, "kind": "pattern", "pattern": "iterate", "startLine": 2, "endLine": 4,
             "title": "순회", "how": "하나씩", "dataChange": "[1,2] → 1, 2", "role": "반복",
             "relatedChunkIds": [], "confidence": "high"},
            {"id": "c2", "parentId": "c1", "kind": "pattern", "pattern": "filter", "startLine": 3, "endLine": 4,
             "title": "짝수만", "how": "나머지 검사", "dataChange": "1, 2 → 2", "role": "거르기",
             "relatedChunkIds": ["c0"], "confidence": "medium"},
            {"id": "c3", "parentId": None, "kind": "support", "supportType": "return", "startLine": 5, "endLine": 5,
             "title": "반환", "how": "돌려줌", "dataChange": "", "role": "답",
             "relatedChunkIds": [], "confidence": "high"},
        ],
    }


class SchemaTest(unittest.TestCase):
    def ok(self, data, n=5):
        out, errs = es.validate(data, n)
        self.assertEqual(errs, [], errs)
        return out

    def bad(self, data, needle, n=5):
        out, errs = es.validate(data, n)
        self.assertIsNone(out)
        self.assertTrue(any(needle in e for e in errs), f"'{needle}' 오류가 없음: {errs}")
        return errs

    # ── 유효
    def test_valid(self):
        out = self.ok(base())
        self.assertEqual(out["schemaVersion"], 2)
        self.assertNotIn("supportType", out["chunks"][1])           # 패턴 청크엔 supportType 키 없음
        self.assertNotIn("pattern", out["chunks"][0])
        self.assertIsNone(out["chunks"][1]["complexity"])           # 없으면 null로 채움 (이후 단계 필드는 optional)

    def test_full_complexity_application(self):
        d = base()
        d["chunks"][1]["complexity"] = {"technique": "linear_scan", "time": "O(n)", "space": "O(1)", "why": "n번",
                                        "alternatives": [{"name": "sum()", "tradeoff": "짧다"}], "confidence": "high"}
        d["chunks"][1]["application"] = {"recognitionSignals": ["각각"], "variations": [{"change": "3의 배수", "before": "a", "after": "b"}],
                                         "transfer": {"domain": "쇼핑몰", "example": "e", "mapping": "m"}, "confidence": "low"}
        out = self.ok(d)
        self.assertEqual(out["chunks"][1]["complexity"]["technique"], "linear_scan")

    def test_technique_null_ok(self):
        d = base()
        d["chunks"][2]["complexity"] = {"technique": None, "time": "O(1)", "space": "O(1)", "confidence": "high"}
        self.ok(d)

    def test_korean_level_accepted(self):
        d = base(); d["level"] = "중급"
        self.assertEqual(self.ok(d)["level"], "intermediate")

    # ── 줄 범위
    def test_line_out_of_range(self):
        d = base(); d["chunks"][3]["endLine"] = 9
        self.bad(d, "코드 범위(1~5)")

    def test_line_zero(self):
        d = base(); d["chunks"][0]["startLine"] = 0
        self.bad(d, "코드 범위")

    def test_start_after_end(self):
        d = base(); d["chunks"][1]["startLine"] = 4; d["chunks"][1]["endLine"] = 2
        self.bad(d, "보다 큽니다")

    def test_line_not_int(self):
        d = base(); d["chunks"][1]["startLine"] = "2"
        self.bad(d, "정수여야")

    # ── enum·필수
    def test_bad_pattern_enum(self):
        d = base(); d["chunks"][1]["pattern"] = "filtr"
        self.bad(d, "'filtr'는 허용 값이 아닙니다")

    def test_bad_confidence(self):
        d = base(); d["chunks"][1]["confidence"] = "sure"
        self.bad(d, "confidence")

    def test_bad_technique(self):
        d = base()
        d["chunks"][1]["complexity"] = {"technique": "magic", "time": "O(1)", "space": "O(1)", "confidence": "high"}
        self.bad(d, "'magic'")

    def test_bad_level(self):
        d = base(); d["level"] = "expert"
        self.bad(d, "level")

    def test_missing_required(self):
        d = base(); del d["chunks"][1]["how"]
        self.bad(d, ".how: 필수")

    def test_empty_chunks(self):
        d = base(); d["chunks"] = []
        self.bad(d, "청크가 하나도 없습니다")

    def test_blank_only_chunk(self):                       # AI 줄 번호가 밀려 빈 줄을 가리키면 오류 (lines를 줄 때만)
        d = base(); d["chunks"][3]["startLine"] = d["chunks"][3]["endLine"] = 5
        lines = ["total = 0", "for x in a:", "  if x:", "    total += x", "   "]
        out, errs = es.validate(d, 5, lines)
        self.assertTrue(any("빈 줄만" in e for e in errs), errs)
        self.assertEqual(es.validate(d, 5)[1], [])           # lines를 안 주면 예전처럼

    def test_retry_hints(self):
        import explain_prompt as ep
        msg = ep.retry(["chunks(c4): 자식 범위 4~5가 부모 c3의 범위 3~4를 벗어났습니다", "chunks(c2,c5): 형제 청크 범위가 걸쳐 겹칩니다 (2~5 / 5~6)"])
        self.assertIn("부모의 endLine을 자식 끝까지", msg)
        self.assertIn("작은 쪽을 큰 쪽의 자식", msg)
        self.assertIn("코드는 1~3줄", ep.user("t", "   1| a\n   2| b\n   3| c"))

    def test_not_object(self):
        self.assertEqual(es.validate([1, 2], 5)[0], None)

    # ── kind 조합
    def test_pattern_needs_pattern(self):
        d = base(); del d["chunks"][1]["pattern"]
        self.bad(d, ".pattern: 필수")

    def test_pattern_forbids_support_type(self):
        d = base(); d["chunks"][1]["supportType"] = "init"
        self.bad(d, "패턴 청크에는 supportType")

    def test_support_needs_support_type(self):
        d = base(); del d["chunks"][0]["supportType"]
        self.bad(d, ".supportType: 필수")

    def test_support_forbids_pattern(self):
        d = base(); d["chunks"][0]["pattern"] = "filter"
        self.bad(d, "보조 청크에는 pattern")

    def test_bad_kind(self):
        d = base(); d["chunks"][0]["kind"] = "helper"
        self.bad(d, "'helper'")

    # ── 참조·겹침·중첩
    def test_parent_missing(self):
        d = base(); d["chunks"][2]["parentId"] = "zz"
        self.bad(d, "없는 청크 'zz'")

    def test_related_missing(self):
        d = base(); d["chunks"][0]["relatedChunkIds"] = ["c9"]
        self.bad(d, "없는 청크 'c9'")

    def test_duplicate_id(self):
        d = base(); d["chunks"][3]["id"] = "c0"
        self.bad(d, "중복")

    def test_child_outside_parent(self):
        d = base(); d["chunks"][2]["endLine"] = 5
        self.bad(d, "부모 c1의 범위")

    def test_parent_cycle(self):
        d = base(); d["chunks"][1]["parentId"] = "c2"
        errs = self.bad(d, "순환")

    def test_sibling_cross_overlap(self):
        d = base(); d["chunks"][0]["endLine"] = 2          # init 1~2 와 iterate 2~4 가 걸침
        self.bad(d, "걸쳐 겹칩니다")

    def test_sibling_nested_without_parent_ok(self):
        d = base()
        d["chunks"].append({"id": "c4", "parentId": None, "kind": "pattern", "pattern": "transform", "startLine": 3, "endLine": 3,
                            "title": "t", "how": "h", "dataChange": "", "role": "r", "relatedChunkIds": [], "confidence": "low"})
        self.ok(d)                                          # 2~4 안에 3~3: 품는 것은 허용

    def test_nested_child_ok(self):
        out = self.ok(base())
        self.assertEqual(out["chunks"][2]["parentId"], "c1")

    # ── 구버전 폴백
    def test_v1_without_kind(self):
        d = base()
        d["schemaVersion"] = 1
        d["chunks"] = [{k: v for k, v in c.items() if k not in ("kind", "supportType", "parentId", "relatedChunkIds")}
                       for c in d["chunks"] if c["kind"] == "pattern"]
        d["chunks"][1]["parentId"] = "c1"
        out = self.ok(d)
        self.assertEqual({c["kind"] for c in out["chunks"]}, {"pattern"})
        self.assertEqual(out["schemaVersion"], 2)

    def test_no_version_treated_as_v1(self):
        d = base(); del d["schemaVersion"]
        self.ok(d)

    def test_future_version_rejected(self):
        d = base(); d["schemaVersion"] = 9
        self.bad(d, "지원하지 않는 버전")

    def test_input_not_mutated(self):
        d = base(); before = copy.deepcopy(d)
        es.validate(d, 5)
        self.assertEqual(d, before)

    # ── 캐시 키·technique 설정
    def test_cache_key(self):
        k = es.cache_key("a = 1\n", "초급", "0")
        self.assertEqual(k, es.cache_key("a = 1\r\n", "beginner", "0"))     # 줄바꿈·레벨 표기 차이는 같은 키
        self.assertNotEqual(k, es.cache_key("a = 1\n", "고급", "0"))
        self.assertNotEqual(k, es.cache_key("a = 2\n", "초급", "0"))
        self.assertNotEqual(k, es.cache_key("a = 1\n", "초급", "1"))

    def test_techniques_file(self):
        t = es.techniques()
        for k in ("linear_scan", "hash_counting", "comparison_sort", "builtin_delegation"):
            self.assertIn(k, t)


class EnrichViewTest(unittest.TestCase):
    """4단계: 복잡도·응용 합치기, 레벨별로 보여 줄 필드"""

    def setUp(self):
        name, self.code, data = es.fixtures()[0]          # even_square_sum: 복잡도·응용·고급 필드까지 채워 둠
        self.n = len(self.code.split("\n"))
        self.full, errs = es.validate(data, self.n)
        self.assertEqual(errs, [])
        self.analysis = es.strip_enrich(self.full)

    def chunk(self, d, cid):
        return next(c for c in d["chunks"] if c["id"] == cid)

    def test_strip_and_merge_roundtrip(self):
        self.assertFalse(es.is_enriched(self.analysis))
        merged, errs = es.merge_enrich(self.analysis, es.enrich_part(self.full), self.n)
        self.assertEqual(errs, [])
        self.assertEqual(merged, self.full)

    def test_merge_unknown_chunk(self):
        part = es.enrich_part(self.full); part["chunks"].append({"id": "zz", "complexity": None, "application": None})
        self.assertIsNone(es.merge_enrich(self.analysis, part, self.n)[0])

    def test_merge_bad_technique(self):
        part = es.enrich_part(self.full); part["chunks"][1]["complexity"]["technique"] = "magic"
        out, errs = es.merge_enrich(self.analysis, part, self.n)
        self.assertTrue(any("'magic'" in e for e in errs))

    def test_init_return_complexity_forced_null(self):
        part = es.enrich_part(self.full)
        part["chunks"][0]["complexity"] = {"technique": None, "time": "O(1)", "space": "O(1)", "confidence": "high"}   # c0 = init
        merged, errs = es.merge_enrich(self.analysis, part, self.n)
        self.assertEqual(errs, [])
        self.assertIsNone(self.chunk(merged, "c0")["complexity"])

    def test_beginner_hides_bigo(self):
        v = es.level_view(self.full, "초급")
        cx, ap = self.chunk(v, "c1")["complexity"], self.chunk(v, "c1")["application"]
        for k in ("time", "space", "why", "pitfall", "implNotes", "scaling"):
            self.assertNotIn(k, cx)
        self.assertEqual(cx["badge"], "선형")                                # Big-O 대신 쉬운 말
        self.assertTrue(cx["easyExplain"])
        self.assertLessEqual(len(cx["alternatives"]), 1)
        self.assertEqual(set(ap), {"variations", "confidence"})              # 응용: 작은 변형만
        self.assertLessEqual(len(ap["variations"]), 2)
        self.assertNotIn("time", v["overall"])
        self.assertEqual(v["overall"]["easy"], "선형")

    def test_intermediate_fields(self):
        cx = self.chunk(es.level_view(self.full, "intermediate"), "c1")["complexity"]
        self.assertEqual((cx["time"], cx["badge"]), ("O(n)", "O(n)"))
        self.assertTrue(cx["why"] and cx["pitfall"])
        self.assertLessEqual(len(cx["alternatives"]), 2)
        self.assertNotIn("implNotes", cx)
        ap = self.chunk(es.level_view(self.full, "중급"), "c1")["application"]
        self.assertTrue(ap["transfer"] and ap["composition"])

    def test_advanced_fields(self):
        cx = self.chunk(es.level_view(self.full, "고급"), "c1")["complexity"]
        self.assertTrue(cx["implNotes"] and cx["scaling"] and cx["why"])
        self.assertEqual(cx["techniqueLabel"], "선형 탐색")

    def test_view_of_unenriched(self):
        v = es.level_view(self.analysis, "고급")
        self.assertFalse(v["enriched"])
        self.assertIsNone(self.chunk(v, "c1")["complexity"])

    def test_enrich_key_depends_on_analysis(self):
        k1 = es.enrich_key(self.code, "초급", "1", "1", self.analysis)
        moved = json.loads(json.dumps(self.analysis)); moved["chunks"][1]["endLine"] = 4; moved["chunks"][2]["endLine"] = 4
        self.assertNotEqual(k1, es.enrich_key(self.code, "초급", "1", "1", moved))   # 다시 분석해 청크가 바뀌면 다른 키
        self.assertNotEqual(k1, es.enrich_key(self.code, "초급", "1", "2", self.analysis))
        self.assertNotEqual(k1, es.cache_key(self.code, "초급", "1"))

    def test_easy_bigo(self):
        self.assertEqual(es.easy_bigo("O(n log n)"), "n·log n")
        self.assertEqual(es.easy_bigo("O(log n)"), "로그")
        self.assertIsNone(es.easy_bigo("O(2^n)"))


class FixtureTest(unittest.TestCase):
    def test_fixtures_valid(self):
        fx = es.fixtures()
        self.assertEqual(len(fx), 3)
        for name, code, data in fx:
            with self.subTest(name=name):
                out, errs = es.validate(data, len(code.split("\n")))
                self.assertEqual(errs, [], f"{name}: {errs}")
                kinds = {c.get("supportType") for c in out["chunks"] if c["kind"] == "support"}
                self.assertTrue({"init", "return"} <= kinds, f"{name}: init/return 보조 청크가 있어야 함")
                self.assertTrue(any(c["complexity"] and c["application"] for c in out["chunks"]), f"{name}: 복잡도·응용 채운 청크")

    def test_fixture_for(self):
        name, code, _ = es.fixtures()[0]
        self.assertEqual(es.fixture_for(code.replace("\n", "\r\n"))[0], name)
        self.assertIsNone(es.fixture_for("print('다른 코드')\n"))


class AppCacheTest(unittest.TestCase):
    """app.py 연동: 새 표만 추가되고 기존 표·기능은 그대로 (임시 DB)"""

    def setUp(self):
        import app
        self.app = app
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (app.DB_PATH, app.CFG_PATH)
        app.DB_PATH, app.CFG_PATH = self.tmp / "t.db", self.tmp / "c.json"
        app.CFG_PATH.write_text(json.dumps({"ai_shared": True}), encoding="utf-8")
        app.init_db()
        self.api = app.Api.__new__(app.Api)      # 백그라운드 스레드·ModViz 없이 메서드만 시험

    def tearDown(self):
        self.app.DB_PATH, self.app.CFG_PATH = self.saved
        os.environ.pop(es.FIXTURE_ENV, None)

    def test_existing_tables_kept(self):
        with self.app.db() as c:
            names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"docs", "qa", "quiz", "review", "explain_cache"} <= names)
        self.app.init_db()                        # 두 번 불러도 괜찮음 (기존 사용자 DB)

    def test_cache_roundtrip_and_miss(self):
        name, code, data = es.fixtures()[0]
        did = self.api.new_doc("t", code, "python")["id"]
        self.assertTrue(self.api.explain_get(did, "초급").get("miss"))
        out, _ = es.validate(data, len(code.split("\n")))
        key = es.cache_key(code, "beginner", self.app.EXPLAIN_PROMPT_VERSION)
        self.api._explain_cache_put(key, did, "beginner", out)
        r = self.api.explain_get(did, "초급")
        self.assertEqual(r["source"], "cache")
        self.assertEqual(len(r["data"]["chunks"]), len(out["chunks"]))
        self.assertTrue(self.api.explain_get(did, "고급").get("miss"))       # 레벨이 다르면 다른 캐시

    def test_broken_cache_is_miss(self):
        did = self.api.new_doc("t", "a = 1\n", "python")["id"]
        key = es.cache_key("a = 1\n", "beginner", self.app.EXPLAIN_PROMPT_VERSION)
        with self.app.db() as c:
            c.execute("INSERT INTO explain_cache VALUES(?,?,?,?,?,?,?)", (key, did, "beginner", 2, "0", "{깨진 json", 0))
        self.assertTrue(self.api.explain_get(did, "초급").get("miss"))

    def test_v1_cache_migrated(self):
        code = "a = 1\nb = 2\n"
        did = self.api.new_doc("t", code, "python")["id"]
        v1 = {"schemaVersion": 1, "level": "beginner", "summary": "s",
              "chunks": [{"id": "c1", "pattern": "transform", "startLine": 1, "endLine": 2, "title": "t", "how": "h",
                          "dataChange": "d", "role": "r", "confidence": "high"}]}
        key = es.cache_key(code, "beginner", self.app.EXPLAIN_PROMPT_VERSION)
        with self.app.db() as c:
            c.execute("INSERT INTO explain_cache VALUES(?,?,?,?,?,?,?)", (key, did, "beginner", 1, "0", json.dumps(v1), 0))
        r = self.api.explain_get(did, "초급")
        self.assertEqual(r["data"]["chunks"][0]["kind"], "pattern")

    def test_fixture_mode(self):
        name, code, _ = es.fixtures()[1]
        did = self.api.new_doc("t", code, "python")["id"]
        self.assertTrue(self.api.explain_get(did, "중급").get("miss"))      # 개발용 모드가 꺼져 있으면 fixture 안 씀
        os.environ[es.FIXTURE_ENV] = "1"
        r = self.api.explain_get(did, "중급")
        self.assertEqual((r["source"], r["name"], r["data"]["level"]), ("fixture", name, "intermediate"))
        self.assertFalse(r["data"]["enriched"])                              # 1차 분석만 → 복잡도·응용 탭은 '분석 생성하기'
        e = self.api.explain_enrich_start("j", did, "중급")                  # fixture: AI 없이 정답 그대로
        self.assertEqual(e["source"], "fixture")
        self.assertTrue(e["data"]["enriched"] and e["data"]["overall"]["time"])
        self.assertTrue(self.api.explain_get(did, "중급")["data"]["enriched"])   # 캐시에 남아 다시 열어도 그대로


class ControlBlocksTest(unittest.TestCase):
    CODE = ("def f(xs, k):\n    if not xs:\n        return 0\n    n = 0\n    while n < k:\n        n += 1\n"
            "    for x in xs:\n        if x > 0:\n            n += x\n        elif x == 0:\n            continue\n        else:\n            n -= 1\n    return n\n")

    def chunk(self, cid, s, e, **kw):
        return {"id": cid, "parentId": None, "kind": "pattern", "pattern": "iterate", "startLine": s, "endLine": e,
                "title": "t", "how": "h", "dataChange": "d", "role": "r", "relatedChunkIds": [], "confidence": "high", **kw}

    def data(self, *chunks):
        norm, errs = es.validate({"schemaVersion": 2, "level": "beginner", "summary": "s", "input": {"type": "list", "example": "[]"},
                                  "output": {"type": "int", "example": "0"}, "chunks": list(chunks)}, 15)
        self.assertEqual(errs, [])
        return norm

    def test_blocks(self):
        got = [(b["line"], b["end"], b["kind"]) for b in es.control_blocks(self.CODE)]
        self.assertEqual(got, [(2, 3, "if"), (5, 6, "while"), (7, 13, "for"), (8, 9, "if"), (10, 11, "elif")])
        self.assertEqual(es.control_blocks("def f(:\n"), [])                        # 문법 오류면 없음

    def test_auto_fill(self):
        norm = self.data(self.chunk("c1", 7, 13))
        self.assertEqual(len(es.coverage_errors(norm, self.CODE)), 4)
        out, k = es.add_control_chunks(norm, self.CODE)
        self.assertEqual(k, 4)
        self.assertEqual(es.coverage_errors(out, self.CODE), [])
        by = {c["startLine"]: c for c in out["chunks"]}
        self.assertEqual((by[2]["kind"], by[2]["supportType"]), ("support", "edge_case"))   # 몸통이 return 한 줄 → 경계 처리
        self.assertEqual((by[8]["parentId"], by[8]["pattern"]), ("c1", "filter"))
        self.assertEqual(by[5]["pattern"], "iterate")
        self.assertIn("n < k", by[5]["how"])

    def test_auto_skips_crossing(self):
        """AI 청크와 걸쳐 겹치는 자리는 건너뛰어 검증을 깨지 않음"""
        norm = self.data(self.chunk("c1", 1, 2, kind="support", pattern=None, supportType="setup"))
        out, k = es.add_control_chunks(norm, self.CODE)
        self.assertEqual(es.validate(out, 15)[1], [])
        self.assertEqual(k, 4)                                                      # if(2~3)는 c1(1~2)과 걸쳐서 빠짐
        self.assertNotIn(2, [c["startLine"] for c in out["chunks"] if c["id"] != "c1"])


if __name__ == "__main__":
    unittest.main()
