"""ModViz 연동 안정성: 환경별 분석 프로세스 재사용(풀), 설치 여부 파일 확인 — 임시 ModViz 설정 (실제 ~/.modviz 안 씀).
실행: python -m unittest tests.test_mv_pool"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import modviz  # noqa: E402


class PoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (modviz.CONFIG_DIR, modviz.CONFIG_FILE)
        modviz.CONFIG_DIR, modviz.CONFIG_FILE = self.tmp, self.tmp / "config.json"
        modviz.CONFIG_FILE.write_text(json.dumps({"envs": []}), encoding="utf-8")
        self.mv = modviz.App()

    def tearDown(self):
        self.mv.close_all()
        modviz.CONFIG_DIR, modviz.CONFIG_FILE = self.saved

    def test_switch_back_reuses_process(self):
        eid = self.mv.env_add(sys.executable, "시험")["data"]["id"]
        self.assertTrue(self.mv.env_select(eid)["ok"])
        b1 = self.mv._backend
        pid = b1.proc.pid
        self.mv.env_select("local")
        self.assertIsNotNone(b1.proc)                      # 다른 환경으로 바꿔도 끄지 않음
        self.mv.env_select(eid)
        self.assertIs(self.mv._backend, b1)                # 돌아오면 같은 프로세스 (다시 import·목록 안 함)
        self.assertEqual(self.mv._backend.proc.pid, pid)
        self.assertEqual(json.loads(modviz.CONFIG_FILE.read_text(encoding="utf-8"))["active_env"], eid)

    def test_pool_limit_and_close_all(self):
        self.mv.POOL_MAX = 2
        ids = [self.mv.env_add(sys.executable, "e0")["data"]["id"]]
        self.mv.env_select(ids[0])
        self.mv.env_select("local")
        self.assertLessEqual(len(self.mv._pool), 2)
        procs = [b.proc for b in self.mv._pool.values() if getattr(b, "proc", None)]
        self.mv.close_all()
        self.assertEqual(len(self.mv._pool), 0)
        for p in procs:
            p.wait(timeout=10)                             # 정말 끝남


class ReturnTypeTest(unittest.TestCase):
    """x = MobileNetV2(...) 처럼 대문자 이름이 '객체를 돌려주는 함수'일 때 x.layers → 반환 타입(keras.Model)의 멤버로"""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "fakelib.py").write_text(
            'class Model:\n    """모델"""\n    @property\n    def layers(self):\n        """층 목록"""\n        return []\n\n'
            'def MakeNet(size=3):\n    """망을 만든다.\n\n    Returns:\n      A `fakelib.Model` instance.\n    """\n    return Model()\n\n'
            'def numpy_style():\n    """배열\n\n    Returns\n    -------\n    out : Model\n        결과\n    """\n\n'
            'def sphinx_style():\n    """:rtype: fakelib.Model"""\n\n'
            'def nothing():\n    """설명만"""\n', encoding="utf-8")
        sys.path.insert(0, str(self.tmp))

    def tearDown(self):
        sys.path.remove(str(self.tmp))
        sys.modules.pop("fakelib", None)

    def test_doc_return_types(self):
        import fakelib
        for f in (fakelib.MakeNet, fakelib.numpy_style, fakelib.sphinx_style):
            self.assertIs(modviz.return_type(f), fakelib.Model, f.__name__)
        self.assertIsNone(modviz.return_type(fakelib.nothing))

    def test_keras3_style_lowercase(self):
        """Keras 3: 'Returns: A model instance.' — 소문자, 백틱 없음, Model은 함수 모듈이 아니라 맨 위 패키지에 있음"""
        pkg = self.tmp / "fakepkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("from fakepkg.core import Model\n", encoding="utf-8")
        (pkg / "core.py").write_text("class Model:\n    @property\n    def output(self):\n        return 1\n", encoding="utf-8")
        (pkg / "apps.py").write_text('def Net():\n    """망\n\n    Returns:\n        A model instance.\n    """\n\n'
                                     'def Net2():\n    """망\n\n    Returns:\n        A Keras model instance.\n    """\n\n'
                                     'def Net3():\n    """망\n\n    Returns:\n        A Model instance.\n    """\n', encoding="utf-8")
        try:
            import fakepkg
            import fakepkg.apps as apps
            for f in (apps.Net, apps.Net2, apps.Net3):
                self.assertIs(modviz.return_type(f), fakepkg.Model, f.__name__)
            d = modviz.Core().lookup("fakepkg.apps.Net.output")
            self.assertEqual((d["member"], d["via"]["public"]), ("Model.output", "fakepkg.Model"))
        finally:
            for k in [k for k in sys.modules if k.startswith("fakepkg")]:
                sys.modules.pop(k)

    def test_lookup_through_return_type(self):
        d = modviz.Core().lookup("fakelib.MakeNet.layers")
        self.assertEqual((d["kind"], d["member"]), ("property", "Model.layers"))
        self.assertEqual(d["via"]["func"], "fakelib.MakeNet")
        self.assertEqual(d["via"]["public"], "fakelib.Model")
        with self.assertRaises(ValueError) as e:
            modviz.Core().lookup("fakelib.nothing.layers")
        self.assertIn("함수라서", str(e.exception))


class GuessTest(unittest.TestCase):
    """타입을 코드만으로는 모르는 값의 멤버(s.split, chain.invoke, .read().split) → 이 파일의 객체 타입 → 내장 타입 순으로 추정"""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "fakechain.py").write_text(
            'from __future__ import annotations\n\n'
            'class Message:\n    model_fields = {}\n\n'
            'class Runnable:\n    def invoke(self, x) -> "Message":\n        """실행"""\n\n    def __or__(self, other) -> "Runnable":\n        return self\n\n'
            'class Prompt(Runnable):\n    pass\n\n'
            'def make():\n    """설명뿐"""\n', encoding="utf-8")
        sys.path.insert(0, str(self.tmp))

    def tearDown(self):
        sys.path.remove(str(self.tmp))
        sys.modules.pop("fakechain", None)

    def test_symbols_marks_unknown(self):
        import symbols
        code = ("from fakechain import Prompt\np = Prompt()\nchain = p | p\nr = chain.invoke(1)\n"
                "def f(s: str):\n    return s.split()\ndef g(s):\n    return s.split()\nopen('x').read().split()\n")
        a = symbols.analyze(code, "python")
        lines = code.split("\n")
        got = {(ln, lines[ln - 1][s:e]): t for ln, s, e, k, t in a["syms"]}
        self.assertEqual(got[(4, "invoke")], "fakechain.Prompt.__or__().invoke")     # chain = p | p → __or__ 반환값
        self.assertEqual(got[(6, "split")], "builtins.str.split")                     # 매개변수 표기 s: str
        self.assertEqual(got[(8, "split")], "?.split")                                # 표기 없는 매개변수 → 찾을 때 추정
        self.assertEqual(got[(9, "split")], "io.TextIOWrapper.read().split")

    def test_lookup_guess_and_string_annotation(self):
        c = modviz.Core()
        d = c.lookup("fakechain.Prompt.__or__().invoke")                             # -> "Runnable" 문자열 표기
        self.assertEqual((d["member"], d.get("via")), ("Runnable.invoke", None))
        d = c.lookup("?.invoke", ["fakechain.Prompt"])                               # 이 파일에서 쓰는 객체가 먼저
        self.assertTrue(d["via"]["guess"])
        self.assertEqual(d["member"], "Runnable.invoke")
        d = c.lookup("?.split", ["fakechain.Prompt"])                                # 없으면 내장 타입
        self.assertEqual((d["module"], d["member"], d["via"]["public"]), ("builtins", "str.split", "str"))
        self.assertIn("bytes", d["via"]["others"])
        d = c.lookup("json.dumps().split")                                           # 반환 표기 없는 호출 뒤의 멤버
        self.assertEqual((d["member"], d["via"]["after"]), ("str.split", "json.dumps()"))
        with self.assertRaises(ValueError):
            c.lookup("?.전혀_없는_이름")

    def test_ann_class(self):
        import typing
        self.assertIs(modviz.ann_class(str | list[int]), str)
        self.assertIs(modviz.ann_class(typing.Optional[int]), int)
        self.assertIs(modviz.ann_class(list[str]), list)


class LazySelfTest(unittest.TestCase):
    """지연 import 패키지(__getattr__ + __all__)의 멤버, '-> Self' 메서드 뒤의 멤버(df.fillna().iterrows), 이모지 뒤 강조 위치"""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        pkg = self.tmp / "fakelazy"
        pkg.mkdir()
        (pkg / "__init__.py").write_text(
            '__all__ = ["Loader"]\n\ndef __getattr__(name):\n    if name == "Loader":\n'
            '        from fakelazy.impl import Loader\n        return Loader\n    raise AttributeError(name)\n', encoding="utf-8")
        (pkg / "impl.py").write_text(
            'from typing import Self\n\nclass Base:\n    def fill(self) -> Self:\n        """Returns Other or None"""\n\n'
            'class Frame(Base):\n    def rows(self):\n        pass\n\nclass Other:\n    pass\n\n'
            'class Loader:\n    pass\n\ndef read() -> Frame:\n    pass\n', encoding="utf-8")
        sys.path.insert(0, str(self.tmp))

    def tearDown(self):
        sys.path.remove(str(self.tmp))
        for k in [k for k in sys.modules if k.startswith("fakelazy")]:
            sys.modules.pop(k)

    def test_lazy_all_members(self):
        c = modviz.Core()
        names = [i["name"] for g in c.load("fakelazy")["groups"] for i in g["items"]]
        self.assertIn("Loader", names)

    def test_self_return(self):
        import fakelazy.impl as impl
        self.assertIs(modviz.return_type(impl.Frame.fill, impl.Frame), impl.Frame)
        d = modviz.Core().lookup("fakelazy.impl.read().fill().rows")
        self.assertEqual(d["member"], "Frame.rows")

    def test_emoji_columns(self):
        import app
        code = 'p = "x"\nprint(f"🐍 {p.upper()}")\n'
        r = app.Api.analyze_symbols(None, code, "python")
        line = code.split("\n")[1]
        got = {t: line.encode("utf-16-le")[s * 2:e * 2].decode("utf-16-le") for ln, s, e, k, t in r["syms"] if ln == 2}
        self.assertEqual(got["builtins.str.upper"], "upper")


class DocFieldsTest(unittest.TestCase):
    """'Output:' 아래 한 줄에 하나씩 쓴 항목(q -> float[])은 한 문장으로 잇지 않고 항목 목록으로 (neuromeka IndyDCP3)"""
    def test_fields(self):
        b = modviz.parse_docstring("Output:\n    q -> float[]\n    state -> OpState\n        OP_IDLE=5;\n    response -> {code, msg}\n")["blocks"]
        self.assertEqual(b[0]["t"], "fields")
        self.assertEqual(b[0]["rows"], [["q", "->", "float[]", []], ["state", "->", "OpState", ["OP_IDLE=5"]],
                                        ["response", "->", "{code, msg}", []]])

    def test_prose_stays(self):
        b = modviz.parse_docstring("Summary.\n\nTerm\n    a long sentence that wraps\n    onto a second line.\n")["blocks"]
        self.assertEqual(b[0], {"t": "dl", "term": "Term", "desc": "a long sentence that wraps onto a second line."})


class DeepSearchTest(unittest.TestCase):
    """구조 탭 거르기: 패키지 → 하위 패키지 → 모듈 → 클래스 → 중첩 클래스 → 메서드까지, import 안 되는 모듈은 소스로, 서로 참조해도 끝남"""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        pkg = self.tmp / "fakedeep"
        (pkg / "sub").mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "sub" / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "sub" / "robot.py").write_text(
            "class Robot:\n    class Arm:\n        def get_control_state(self):\n            pass\n    def move_home(self):\n        pass\n"
            "Robot.Self = Robot\n", encoding="utf-8")
        (pkg / "broken.py").write_text("import 없는_모듈_xyz\ndef get_control_data():\n    pass\n", encoding="utf-8")
        sys.path.insert(0, str(self.tmp))

    def tearDown(self):
        sys.path.remove(str(self.tmp))
        for k in [k for k in sys.modules if k.startswith("fakedeep")]:
            sys.modules.pop(k)

    def test_deep(self):
        c = modviz.Core()
        c.load("fakedeep")
        r = c.search("get_control")
        self.assertNotIn("__partial", r)
        flat = []

        def walk(ns, path):
            for n in ns:
                flat.append(path + [n["name"]])
                walk(n.get("hits") or [], path + [n["name"]])
        for v in r.values():
            walk(v, [])
        self.assertIn(["robot", "Robot", "Arm", "get_control_state"], flat)     # sub › robot › Robot › Arm › 메서드
        self.assertIn(["get_control_data"], flat)                               # import 안 되는 broken.py → 소스에서
        self.assertFalse(any("move_home" in p for p in flat))


class GenericInstTest(unittest.TestCase):
    """제네릭 반환 타입(-> T, class Client(Mixin[PDU])) 풀기 + __init__의 self.bits = … 인스턴스 속성 (pymodbus 꼴)"""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "fakegen.py").write_text(
            "from __future__ import annotations\nfrom typing import Generic, TypeVar\nT = TypeVar('T')\n\n"
            "class PDU:\n    def __init__(self, bits=None):\n        self.bits: list[bool] = bits or []\n    def isError(self):\n        return False\n\n"
            "class Mixin(Generic[T]):\n    def read_inputs(self, address) -> T:\n        pass\n\n"
            "class Client(Mixin[PDU]):\n    pass\n", encoding="utf-8")
        sys.path.insert(0, str(self.tmp))

    def tearDown(self):
        sys.path.remove(str(self.tmp))
        sys.modules.pop("fakegen", None)

    def test_generic_and_instance_attr(self):
        import fakegen
        self.assertIs(modviz.return_type(fakegen.Client.read_inputs, fakegen.Client), fakegen.PDU)
        c = modviz.Core()
        d = c.lookup("fakegen.Client.read_inputs().bits")
        self.assertEqual((d["member"], d["location"]["line"]), ("PDU.bits", 7))
        self.assertIn("인스턴스 속성", d["doc"])
        self.assertIn("list[bool]", d["doc"])
        self.assertEqual(c.lookup("fakegen.Client.read_inputs().isError")["member"], "PDU.isError")
        with self.assertRaises(ValueError):
            c.lookup("fakegen.Client.read_inputs().없는것")


class EnvHasTest(unittest.TestCase):
    def test_env_has(self):
        import app
        py = sys.executable
        self.assertTrue(app.Api._env_has(py, "json"))                    # 표준 라이브러리
        self.assertTrue(app.Api._env_has(py, "os"))
        self.assertFalse(app.Api._env_has(py, "없는_패키지_xyz"))
        tmp = Path(tempfile.mkdtemp())
        sp = tmp / "venv" / "Lib" / "site-packages"
        (sp / "numpy").mkdir(parents=True)
        (tmp / "venv" / "Scripts").mkdir()
        fake = tmp / "venv" / "Scripts" / "python.exe"
        self.assertTrue(app.Api._env_has(fake, "numpy"))
        self.assertFalse(app.Api._env_has(fake, "tensorflow"))           # 없는 환경은 프로세스를 띄우지 않고 건너뜀


class StaleTest(unittest.TestCase):
    def test_new_package_shows_without_restart(self):
        """창·환경 프로세스를 켜 둔 채 패키지를 깔아도(폴더에 새 모듈) 목록에 나온다"""
        import os
        import time
        d = tempfile.mkdtemp()
        sys.path.insert(0, d)
        try:
            core = modviz.Core()
            self.assertNotIn("zz_newpkg_cm", [r[0] for r in core.scan()["rows"]])
            self.assertFalse(core.stale())
            Path(d, "zz_newpkg_cm.py").write_text("x = 1\n", encoding="utf-8")
            os.utime(d, ns=(time.time_ns(), os.stat(d).st_mtime_ns + 10**9))   # 시각 해상도가 낮은 파일 시스템 대비
            self.assertTrue(core.stale())
            self.assertIn("zz_newpkg_cm", [r[0] for r in core.scan()["rows"]])
            self.assertFalse(core.stale())
        finally:
            sys.path.remove(d)


if __name__ == "__main__":
    unittest.main()
