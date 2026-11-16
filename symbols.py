"""코드 안의 이름을 '직접 정의 / 라이브러리(import) / 내장'으로 구분하고 위치를 계산 (정의 이동·색 구분용)."""
import ast
import builtins
import re

BUILTINS = {n for n in dir(builtins) if not n.startswith("_")}
BUILTIN_CLASSES = {n for n in BUILTINS if isinstance(getattr(builtins, n), type)}
BINOP_DUNDER = {ast.BitOr: "__or__", ast.Add: "__add__", ast.Sub: "__sub__", ast.Mult: "__mul__", ast.Div: "__truediv__",
                ast.MatMult: "__matmul__", ast.BitAnd: "__and__", ast.Mod: "__mod__", ast.RShift: "__rshift__"}
BUILTIN_RETURNS = {"open": "io.TextIOWrapper", "input": "builtins.str", "repr": "builtins.str", "format": "builtins.str",
                   "len": "builtins.int", "abs": "builtins.int", "round": "builtins.int", "sorted": "builtins.list",
                   "iter": "builtins.object", "vars": "builtins.dict", "globals": "builtins.dict", "dir": "builtins.list"}
LITERAL_TYPES = {ast.List: "list", ast.ListComp: "list", ast.Dict: "dict", ast.DictComp: "dict", ast.Set: "set",
                 ast.SetComp: "set", ast.Tuple: "tuple", ast.JoinedStr: "str"}
NON_CALL_BUILTINS = {"True", "False", "None", "Ellipsis", "NotImplemented"}


class ScopedTypes:
    """변수 타입을 함수(스코프)별로 따로 기억. 함수 안에서 못 찾고 그 함수가 대입한 적도 없는 이름이면 모듈 전역에서 찾음."""
    def __init__(self):
        self.data, self.locals, self.scope = {0: {}}, {}, 0

    def enter(self, fn):
        prev = self.scope
        k = id(fn)
        if k not in self.locals:
            names = {a.arg for a in fn.args.args + fn.args.kwonlyargs + fn.args.posonlyargs}
            names |= {x.arg for x in (fn.args.vararg, fn.args.kwarg) if x}
            stack = list(fn.body)
            while stack:
                n = stack.pop()
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    if not isinstance(n, ast.Lambda):
                        names.add(n.name)
                    continue
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                    names.add(n.id)
                stack.extend(ast.iter_child_nodes(n))
            self.locals[k] = names
            self.data.setdefault(k, {})
        self.scope = k
        return prev

    def get(self, name, default=None):
        d = self.data.get(self.scope, {})
        if name in d:
            return d[name]
        if self.scope and name in self.locals.get(self.scope, ()):
            return default          # 이 함수의 지역 변수인데 타입을 모름 → 바깥 같은 이름을 쓰면 안 됨
        return self.data[0].get(name, default)

    def __contains__(self, name):
        return self.get(name) is not None

    def __getitem__(self, name):
        v = self.get(name)
        if v is None:
            raise KeyError(name)
        return v

    def __setitem__(self, name, t):
        self.data.setdefault(self.scope, {})[name] = t

    def drop(self, names):
        for d in self.data.values():
            for n in names:
                d.pop(n, None)

    def merged(self):
        out = {}
        for d in self.data.values():
            out.update(d)
        out.update(self.data[0])
        return out


def analyze(code, lang):
    lang = (lang or "").lower()
    if lang in ("python", "py"):
        return _python(code)
    if lang in ("javascript", "typescript", "js", "ts"):
        return _js(code)
    return {"syms": [], "defs": {}, "imports": {}, "error": ""}


# ---------------------------------------------------------------- Python
def _notebook_safe(code):
    """Jupyter 노트북의 매직·셸 줄(%matplotlib, !pip, %%bash 셀, obj?)을 같은 길이의 빈 줄/pass로 바꾼다.
    분석할 때만 쓰므로 줄·글자 위치는 원본과 같게 유지한다."""
    out, skip = [], False
    for line in code.split("\n"):
        s = line.lstrip()
        ind = line[:len(line) - len(s)]
        if s.startswith("# %%"):
            skip = False
            out.append(line)
        elif skip or s.startswith(("%", "!")) or re.fullmatch(r"[\w.\[\]()]+\?{1,2}", s):
            skip = skip or s.startswith("%%")              # %%bash 같은 셀 매직 → 그 셀 끝까지
            out.append((ind + "pass").ljust(len(line)) if s else line)
        else:
            out.append(line)
    return "\n".join(out)


def _rel(node, name):
    """상대 import의 이름 경로 — from .models import X → '.models.X', from . import utils → '.utils'"""
    base = "." * node.level + (node.module or "")
    return f"{base}.{name}" if node.module else base + name


def _python(code):
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        safe = _notebook_safe(code)           # 노트북 매직 줄 때문이면 그 줄만 빼고 다시
        try:
            tree, code = ast.parse(safe), safe
        except SyntaxError:
            return {"syms": [], "defs": {}, "imports": {}, "error": f"문법 오류 L{e.lineno}: {e.msg}"}
    lines = code.split("\n")

    def ch(lineno, col):
        """ast의 col(UTF-8 바이트) → 글자 위치"""
        if lineno < 1 or lineno > len(lines):
            return col
        return len(lines[lineno - 1].encode("utf-8")[:col].decode("utf-8", "ignore"))

    imports, defs, assigned = {}, {}, set()
    syms = []

    def add(line, start, end, kind, target):
        if end > start:
            syms.append([line, start, end, kind, target])

    # 1단계: 정의·import·대입 수집
    def collect(node, cls=None):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = f"{cls}.{child.name}" if cls and not isinstance(child, ast.ClassDef) else child.name
                if isinstance(child, ast.ClassDef):
                    kind, sig = "class", ""
                    bases = [ast.unparse(b) for b in child.bases] if hasattr(ast, "unparse") else []
                    sig = f"({', '.join(bases)})" if bases else ""
                else:
                    kind = "method" if cls else "function"
                    sig = f"({ast.unparse(child.args)})" if hasattr(ast, "unparse") else "(…)"
                doc = ast.get_docstring(child) or ""
                info = {"line": child.lineno, "kind": kind, "name": child.name, "sig": sig,
                        "doc": doc.strip().splitlines()[0] if doc.strip() else "", "cls": cls or ""}
                defs.setdefault(q, info)
                if not cls:
                    defs.setdefault(child.name, info)
                collect(child, child.name if isinstance(child, ast.ClassDef) else cls)
                continue
            if isinstance(child, ast.Import):
                for a in child.names:
                    if a.asname:
                        imports[a.asname] = a.name
                    else:
                        top = a.name.split(".")[0]
                        imports[top] = top
            elif isinstance(child, ast.ImportFrom):
                if child.level == 0 and child.module:
                    for a in child.names:
                        if a.name != "*":
                            imports[a.asname or a.name] = f"{child.module}.{a.name}"
                elif child.level > 0:           # 상대 import: from .models import X → '.models.X' (파일에서 찾아 감)
                    for a in child.names:
                        if a.name != "*":
                            imports[a.asname or a.name] = _rel(child, a.name)
            elif isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
                assigned.add(child.id)
            elif isinstance(child, ast.arg):
                assigned.add(child.arg)
            collect(child, cls)

    collect(tree)
    for n in imports:
        assigned.discard(n)

    def chain(node):
        """a.b.c → ['a','b','c'] (뿌리가 Name일 때만)"""
        out = []
        while isinstance(node, ast.Attribute):
            out.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            out.append(node.id)
            return out[::-1]
        return None

    # 1.5단계: 변수 타입 추적 — plc = pymcprotocol.Type3E() → plc는 Type3E 객체
    var_types = ScopedTypes()   # 변수 이름 → ("lib", "pymcprotocol.Type3E") 또는 ("local", "Robot") — 함수별로 따로
    ret_types = {}              # 직접 정의한 함수 → 돌려주는 값의 타입 (def db(): return sqlite3.connect(..))
    attr_types = {}   # (클래스, 속성) → 같은 형식  (self.plc = Type3E())

    def member(t, names):
        """타입 t의 멤버 경로 → (종류, 대상)"""
        kind, base = t
        if kind == "builtin":
            return "builtin", ".".join([base] + names)
        if kind == "lib":
            return "lib", ".".join([base] + names)
        q = f"{base}.{names[0]}"
        return ("local", q) if len(names) == 1 and q in defs else (None, None)

    def value_type(expr, cls=None):
        """값 식의 타입 — 호출 결과 객체, 리터럴, 이미 타입을 아는 변수/속성."""
        for k, name in LITERAL_TYPES.items():
            if isinstance(expr, k):
                return ("builtin", f"builtins.{name}")
        if isinstance(expr, ast.Constant) and type(expr.value).__name__ in ("str", "bytes", "int", "float", "complex", "bool"):
            return ("builtin", f"builtins.{type(expr.value).__name__}")
        if isinstance(expr, ast.Name):
            return var_types.get(expr.id)
        if isinstance(expr, ast.BinOp):            # chain = prompt | llm → prompt.__or__(llm)이 돌려주는 값
            lt = value_type(expr.left, cls)
            dunder = BINOP_DUNDER.get(type(expr.op))
            if lt and dunder:
                return lt if lt[0] == "builtin" else (lt[0], f"{lt[1]}.{dunder}()") if lt[0] == "lib" else None
            return None
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name) and expr.value.id in ("self", "cls") and cls:
            return attr_types.get((cls, expr.attr))
        if not isinstance(expr, ast.Call):
            return None
        f = expr.func
        if isinstance(f, ast.Name) and f.id in BUILTINS and f.id not in assigned and f.id not in imports and f.id not in defs:
            if f.id in BUILTIN_CLASSES:
                return ("builtin", f"builtins.{f.id}")
            r = BUILTIN_RETURNS.get(f.id)
            return (("builtin" if r.startswith("builtins.") else "lib"), r) if r else None
        if isinstance(f, ast.Name) and f.id in ret_types and f.id not in assigned:
            return ret_types[f.id]
        t = type_of(expr, True)
        if t is None and isinstance(f, ast.Attribute):              # conn.cursor() → '그 메서드가 돌려준 값'
            ot = value_type(f.value, cls)
            if ot and ot[0] == "lib":
                k, dotted = member(ot, [f.attr])
                if k == "lib":
                    return ("lib", dotted + "()")
        return t

    def type_of(expr, is_call):
        """식이 가리키는 클래스. is_call=True면 '호출 결과(객체)', False면 타입 표기."""
        node = expr.func if is_call and isinstance(expr, ast.Call) else expr
        if is_call and not isinstance(expr, ast.Call):
            return None
        if isinstance(node, ast.Subscript):          # Optional[Type3E] 같은 표기
            node = node.slice
        if isinstance(node, ast.Constant) and isinstance(node.value, str):   # "Type3E" 문자열 표기
            try:
                node = ast.parse(node.value, mode="eval").body
            except SyntaxError:
                return None
        c = chain(node)
        if not c:
            return None
        root, rest = c[0], c[1:]
        if not rest and root in BUILTIN_CLASSES and root not in imports and root not in defs:   # def f(s: str) → str
            return ("builtin", f"builtins.{root}")
        if root in imports:
            dotted = ".".join([imports[root]] + rest)
            last = dotted.rsplit(".", 1)[-1]
            if not is_call or last[:1].isupper():
                return ("lib", dotted)
            # socket.socket(), sqlite3.connect() 처럼 소문자: '그 호출이 돌려준 값' — 실제 타입은 조회할 때 가상환경에서 확인
            return ("lib", dotted + "()")
        if not rest and root in defs and defs[root]["kind"] == "class":
            return ("local", root)
        if not rest and root in var_types and not is_call:
            return var_types[root]
        return None

    def collect_types(node, cls=None):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                collect_types(child, child.name)
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                prev = var_types.enter(child)
                for a in child.args.args + child.args.kwonlyargs + child.args.posonlyargs:
                    if a.annotation is not None:
                        t = type_of(a.annotation, False)
                        if t:
                            var_types[a.arg] = t
                collect_types(child, cls)
                # 돌려주는 값의 타입: 반환 표기 → 첫 return 식
                rt = type_of(child.returns, False) if child.returns is not None else None
                if rt is None:
                    stack = list(child.body)
                    while stack and rt is None:
                        n = stack.pop(0)
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                            continue
                        if isinstance(n, ast.Return) and n.value is not None:
                            rt = value_type(n.value, cls)
                        stack.extend(ast.iter_child_nodes(n))
                if rt and not cls:
                    ret_types[child.name] = rt
                var_types.scope = prev
                continue
            pairs = []
            if isinstance(child, ast.Assign):
                pairs = [(tg, child.value, True) for tg in child.targets]
            elif isinstance(child, ast.AnnAssign):
                pairs = [(child.target, child.annotation, False)]
                if child.value is not None:
                    pairs.append((child.target, child.value, True))
            elif isinstance(child, (ast.With, ast.AsyncWith)):
                pairs = [(it.optional_vars, it.context_expr, True) for it in child.items if it.optional_vars is not None]
            for tg, val, is_call in pairs:
                t = value_type(val, cls) if is_call else type_of(val, False)
                if not t:
                    continue
                if isinstance(tg, ast.Name):
                    var_types[tg.id] = t
                elif isinstance(tg, ast.Attribute) and isinstance(tg.value, ast.Name) and tg.value.id in ("self", "cls") and cls:
                    attr_types[(cls, tg.attr)] = t
            collect_types(child, cls)

    collect_types(tree)
    var_types.drop([n for n in var_types.merged() if n in imports or n in defs])


    # 2단계: 위치 표시
    def mark(node, cls=None):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                text = lines[child.lineno - 1]
                m = re.compile(r"(?:async\s+)?(?:def|class)\s+(\w+)").search(text, ch(child.lineno, child.col_offset))
                if m:
                    q = f"{cls}.{child.name}" if cls and not isinstance(child, ast.ClassDef) else child.name
                    add(child.lineno, m.start(1), m.end(1), "def", q)
                if isinstance(child, ast.ClassDef):
                    mark(child, child.name)
                else:
                    prev = var_types.enter(child)
                    mark(child, cls)
                    var_types.scope = prev
                continue
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                for a in child.names:
                    if getattr(a, "lineno", None) is None or a.name == "*":
                        continue
                    s = ch(a.lineno, a.col_offset)
                    if isinstance(child, ast.Import):
                        add(a.lineno, s, s + len(a.name), "lib", a.name)
                    elif child.level == 0 and child.module:
                        add(a.lineno, s, s + len(a.name), "lib", f"{child.module}.{a.name}")
                    elif child.level > 0:
                        add(a.lineno, s, s + len(a.name), "lib", _rel(child, a.name))
                if isinstance(child, ast.ImportFrom) and child.level > 0 and child.module:
                    text = lines[child.lineno - 1]
                    k = text.find(child.module, ch(child.lineno, child.col_offset))
                    if k >= 0:
                        add(child.lineno, k, k + len(child.module), "lib", "." * child.level + child.module)
                if isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                    text = lines[child.lineno - 1]
                    k = text.find(child.module, ch(child.lineno, child.col_offset))
                    if k >= 0:
                        add(child.lineno, k, k + len(child.module), "lib", child.module)
                continue
            if isinstance(child, ast.Attribute):
                c = chain(child)
                el = child.end_lineno
                end = ch(el, child.end_col_offset)
                start = end - len(child.attr)
                if lines[el - 1][start:end] != child.attr:      # 위치 계산이 안 맞는 특수한 경우(괄호 뒤 공백 등)는 건너뜀
                    mark(child, cls)
                    continue
                if not c:
                    t = value_type(child.value, cls)            # threading.Thread(...).start / "a,b".split / str(x).upper
                    if t:
                        k, tt = member(t, [child.attr])
                        if k:
                            add(el, start, end, k, tt)
                    elif not child.attr.startswith("__"):       # 타입을 모르는 값(.read().split 등)의 멤버 → 찾을 때 이름으로 추정
                        add(el, start, end, "lib", "?." + child.attr)
                if c:
                    root = c[0]
                    if root in imports and root not in assigned:
                        add(el, start, end, "lib", ".".join([imports[root]] + c[1:]))
                    elif root in ("self", "cls") and cls and f"{cls}.{c[1]}" in defs and len(c) == 2:
                        add(el, start, end, "local", f"{cls}.{c[1]}")
                    elif len(c) == 2 and root in defs and defs[root]["kind"] == "class" and f"{root}.{c[1]}" in defs:
                        add(el, start, end, "local", f"{root}.{c[1]}")
                    elif root in var_types:                                   # plc.batchwrite_bitunits
                        k, t = member(var_types[root], c[1:])
                        if k:
                            add(el, start, end, k, t)
                    elif (len(c) == 2 and root in assigned and root not in defs and root not in ("self", "cls")
                          and not c[1].startswith("__")):                       # s.split()·w.upper()·chain.invoke(): 타입을 모르는 변수 → 찾을 때 이름으로 추정
                        add(el, start, end, "lib", "?." + c[1])
                    elif root in ("self", "cls") and cls and (cls, c[1]) in attr_types:   # self.plc / self.plc.connect
                        t = attr_types[(cls, c[1])]
                        if len(c) == 2:
                            add(el, start, end, t[0], t[1])
                        else:
                            k, tt = member(t, c[2:])
                            if k:
                                add(el, start, end, k, tt)
            elif isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                s = ch(child.lineno, child.col_offset)
                e = s + len(child.id)
                if child.id in imports:
                    add(child.lineno, s, e, "lib", imports[child.id])
                elif child.id in defs and defs[child.id]["kind"] in ("function", "class"):
                    add(child.lineno, s, e, "local", child.id)
                elif child.id in var_types and var_types[child.id][0] != "builtin" and not var_types[child.id][1].endswith("()"):
                    add(child.lineno, s, e, var_types[child.id][0], var_types[child.id][1])
                elif child.id in BUILTINS and child.id not in assigned and child.id not in NON_CALL_BUILTINS:
                    add(child.lineno, s, e, "builtin", f"builtins.{child.id}")
            mark(child, cls)

    mark(tree)
    syms.sort(key=lambda x: (x[0], x[1]))
    clean, last = [], None
    for x in syms:  # 겹치는 범위 제거
        if last and x[0] == last[0] and x[1] < last[2]:
            continue
        clean.append(x)
        last = x
    types = {k: v[1] for k, v in var_types.merged().items()}
    return {"syms": clean, "defs": defs, "imports": imports, "types": types, "error": ""}


# ---------------------------------------------------------------- JavaScript (기본)
JS_DEF = [
    re.compile(r"\bfunction\s*\*?\s*([A-Za-z_$][\w$]*)\s*\("),
    re.compile(r"\bclass\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)"),
]
JS_IMPORT = [
    re.compile(r"""\bimport\s+([A-Za-z_$][\w$]*)\s*(?:,\s*\{([^}]*)\})?\s*from\s*['"]([^'"]+)['"]"""),
    re.compile(r"""\bimport\s*\{([^}]*)\}\s*from\s*['"]([^'"]+)['"]"""),
    re.compile(r"""\bimport\s*\*\s*as\s+([A-Za-z_$][\w$]*)\s*from\s*['"]([^'"]+)['"]"""),
    re.compile(r"""\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)"""),
]
JS_BUILTINS = {"console", "Math", "JSON", "Object", "Array", "String", "Number", "Promise", "Date", "Map", "Set",
               "parseInt", "parseFloat", "setTimeout", "setInterval", "fetch", "document", "window"}


def _strip_js(line):
    """문자열·주석을 같은 길이의 공백으로 바꿔 위치를 유지"""
    out, i, q = [], 0, None
    while i < len(line):
        c = line[i]
        if q:
            out.append(" ")
            if c == "\\":
                out.append(" ")
                i += 2
                continue
            if c == q:
                q = None
        elif c in "'\"`":
            q = c
            out.append(" ")
        elif line.startswith("//", i):
            out.append(" " * (len(line) - i))
            break
        else:
            out.append(c)
        i += 1
    return "".join(out)[:len(line)]


def _js(code):
    lines = code.split("\n")
    defs, imports, syms = {}, {}, []
    for n, raw in enumerate(lines, 1):
        for p in JS_DEF:
            for m in p.finditer(raw):
                defs.setdefault(m.group(1), {"line": n, "kind": "function", "name": m.group(1), "sig": "", "doc": "", "cls": ""})
        m = JS_IMPORT[0].search(raw)
        if m:
            imports[m.group(1)] = m.group(3)
            for part in (m.group(2) or "").split(","):
                bits = part.strip().split(" as ")
                if bits[0].strip():
                    imports[bits[-1].strip()] = f"{m.group(3)}:{bits[0].strip()}"
        m = JS_IMPORT[1].search(raw)
        if m:
            for part in m.group(1).split(","):
                bits = part.strip().split(" as ")
                if bits[0].strip():
                    imports[bits[-1].strip()] = f"{m.group(2)}:{bits[0].strip()}"
        for p in JS_IMPORT[2:]:
            m = p.search(raw)
            if m:
                imports[m.group(1)] = m.group(2)
    ident = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)")
    for n, raw in enumerate(lines, 1):
        text = _strip_js(raw)
        for m in ident.finditer(text):
            w = m.group(1)
            if w in defs:
                add_kind = "def" if defs[w]["line"] == n and re.search(rf"(function\s*\*?\s*|class\s+|(const|let|var)\s+){re.escape(w)}\b", text) else "local"
                syms.append([n, m.start(1), m.end(1), add_kind, w])
            elif w in imports:
                syms.append([n, m.start(1), m.end(1), "lib", imports[w]])
            elif w in JS_BUILTINS:
                syms.append([n, m.start(1), m.end(1), "builtin", w])
    return {"syms": syms, "defs": defs, "imports": imports, "error": "", "nolookup": True}


# ---------------------------------------------------------------- 질문 위치 꼬리표 (질문 기록 목록용)
_ROLE = ((ast.For, "for 반복"), (ast.AsyncFor, "for 반복"), (ast.While, "while 반복"), (ast.If, "조건문"),
         (ast.With, "with 블록"), (ast.AsyncWith, "with 블록"), (ast.Try, "예외 처리"),
         (ast.Import, "import"), (ast.ImportFrom, "import"), (ast.Return, "return"), (ast.Raise, "예외 발생"))


def sel_lines(code, sel):
    """드래그로 고른 글이 코드의 몇 번째 줄들인지 (처음 나오는 곳, 못 찾으면 None)"""
    s = (sel or "").strip("\n")
    if not s.strip():
        return None
    i = code.find(s)
    if i < 0:
        first = s.strip().split("\n")[0].strip()
        i = code.find(first) if len(first) >= 4 else -1
        if i < 0:
            return None
        s = first
    a = code.count("\n", 0, i) + 1
    return [a, a + s.count("\n")]


def scope_of(code, lang, lines):
    """질문한 범위 [시작, 끝]이 걸친 함수·클래스와 그 코드의 역할 → {where, kind, role, lines}
    where: 'Robot.move_home()' · 'Robot' · 'load_cfg() 외 2개' · '' (맨 위 코드), kind: method|function|class|multi|module"""
    if not lines:
        return None
    a, b = int(lines[0]), int(lines[1] if len(lines) > 1 else lines[0])
    a, b = min(a, b), max(a, b)
    out = {"where": "", "kind": "", "role": "", "lines": [a, b]}
    if (lang or "").lower() not in ("python", "py"):
        return out
    try:
        tree = ast.parse(code)
    except SyntaxError:
        try:
            tree = ast.parse(_notebook_safe(code))
        except SyntaxError:
            return out
    end = lambda n: getattr(n, "end_lineno", None) or n.lineno
    defs = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    path, node = [], tree
    while True:                                   # 범위를 통째로 품은 가장 안쪽 함수·클래스
        inner = next((c for c in ast.iter_child_nodes(node) if isinstance(c, defs)
                      and min([c.lineno] + [d.lineno for d in c.decorator_list]) <= a and end(c) >= b), None)
        if inner is None:
            break
        path.append(inner)
        node = inner
    if path:
        last = path[-1]
        names = [p.name for p in path]
        out["kind"] = "class" if isinstance(last, ast.ClassDef) else ("method" if len(path) > 1 and isinstance(path[-2], ast.ClassDef) else "function")
        out["where"] = ".".join(names) + ("" if out["kind"] == "class" else "()")
        if a <= last.lineno and b >= end(last) - 1:
            out["role"] = "정의 전체"
    elif a <= 3 and b >= len(code.rstrip("\n").split("\n")) - 2:
        out["kind"], out["role"] = "module", "코드 전체"
    else:
        over = [c for c in ast.iter_child_nodes(tree) if isinstance(c, defs) and c.lineno <= b and end(c) >= a]
        if over:
            n = lambda c: c.name + ("" if isinstance(c, ast.ClassDef) else "()")
            out["where"] = n(over[0]) + (f" 외 {len(over) - 1}개" if len(over) > 1 else "")
            out["kind"] = "multi" if len(over) > 1 else ("class" if isinstance(over[0], ast.ClassDef) else "function")
            if len(over) > 1:
                out["role"] = "여러 정의"
        else:
            out["kind"] = "module"
    if not out["role"]:                          # 범위를 품은 가장 작은 문장의 종류 (반복·조건 등)
        best = None
        for n in ast.walk(node):
            if isinstance(n, ast.stmt) and not isinstance(n, defs) and n.lineno <= a and end(n) >= b:
                if best is None or (end(n) - n.lineno) < (end(best) - best.lineno):
                    best = n
        if best is not None:
            role = next((r for t, r in _ROLE if isinstance(best, t)), "")
            if not role and isinstance(best, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                tg = best.targets[0] if isinstance(best, ast.Assign) else best.target
                nm = tg.id if isinstance(tg, ast.Name) else tg.attr if isinstance(tg, ast.Attribute) else ""
                role = f"{nm} 대입" if nm else "대입"
            elif not role and isinstance(best, ast.Expr) and isinstance(best.value, ast.Call):
                f = best.value.func
                nm = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                role = f"{nm}() 호출" if nm else "호출"
            out["role"] = role
    return out
