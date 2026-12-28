#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ModViz 2 — 로컬 파이썬 라이브러리/모듈 구조 탐색·시각화 도구

  설치:  pip install pywebview
  실행:  python modviz.py            # 앱 실행
         python modviz.py requests   # requests를 바로 열기
         python modviz.py --debug    # 개발자 도구 활성화

  AI 해설: OpenAI · Anthropic(Claude) · Google Gemini · OpenAI 호환(OpenRouter, Groq, LM Studio 등) · Ollama
  API 키는 앱의 [AI 설정]에서 입력하거나 환경변수(OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY,
  OPENROUTER_API_KEY)로 지정합니다. 입력한 키는 Windows 자격 증명 관리자(keyring)에 저장하고
  설정 파일(~/.modviz/config.json)에는 쓰지 않습니다 (pip install keyring 필요).
"""
from __future__ import annotations

import argparse
import ast
import atexit
import collections
import contextlib
import doctest
import importlib
import importlib.machinery
import importlib.metadata as md
import inspect
import io
import json
import keyword
import os
import pkgutil
import platform
import pydoc
import queue
import re
import reprlib
import subprocess
import sys
import tempfile
import sysconfig
import textwrap
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

KINDS = {
    "module": "서브모듈", "class": "클래스", "exception": "예외", "function": "함수",
    "method": "메서드", "property": "프로퍼티", "data": "상수/객체",
}
GROUP_ORDER = ["module", "class", "exception", "function", "data"]
CLASS_ORDER = ["class", "exception", "method", "property", "data"]
DANGEROUS = {"antigravity", "this", "__hello__", "__phello__", "idlelib.idle",
             "turtledemo", "turtledemo.__main__"}
KEEP_DUNDER = {"__init__", "__call__", "__enter__", "__exit__", "__iter__",
               "__getitem__", "__len__"}
CONFIG_DIR = Path.home() / ".modviz"
CONFIG_FILE = CONFIG_DIR / "config.json"

_repr = reprlib.Repr()
_repr.maxstring = 80
_repr.maxother = 80
_repr.maxlist = 6
_repr.maxdict = 4
_repr.maxset = 6
_repr.maxtuple = 6
_repr_long = reprlib.Repr()
_repr_long.maxstring = 600
_repr_long.maxother = 600
_repr_long.maxlist = 30
_repr_long.maxdict = 20
_repr_long.maxset = 30
_repr_long.maxtuple = 30


# ---------- WebView2 런타임 확인 (pywebview는 런타임이 없으면 오류 없이 IE 엔진으로 바꿔 띄워 화면이 깨진다) ----------
WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
WEBVIEW2_KEYS = ("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",   # 런타임, 베타
                 "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}", "{65C35B14-6C1D-4122-AC46-7148CC9D6497}")   # 개발, 카나리


def webview2_version():
    """설치된 WebView2 런타임 버전 ('' = 없음) — pywebview와 같은 레지스트리 키를 본다. Windows가 아니면 '-'."""
    if sys.platform != "win32":
        return "-"
    import winreg
    for key in WEBVIEW2_KEYS:
        for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"),
                          (winreg.HKEY_CURRENT_USER, "Software")):
            try:
                with winreg.OpenKey(root, rf"{sub}\Microsoft\EdgeUpdate\Clients\{key}") as k:
                    v = str(winreg.QueryValueEx(k, "pv")[0])
                if v and v != "0.0.0.0":
                    return v
            except OSError:
                pass
    return ""


WEBVIEW2_SETUP_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"   # Microsoft 공식 Evergreen Bootstrapper(약 2MB)


def install_webview2():
    """WebView2 설치 프로그램을 Microsoft에서 받아 조용히 설치한다. 관리자 권한이 없으면 이 사용자에게만 설치된다.
    run.bat이 먼저 설치해 두므로, 이건 app.py를 직접 실행했을 때의 대비책. 설치되면 True."""
    import subprocess
    import tempfile
    import urllib.request
    exe = os.path.join(tempfile.gettempdir(), "MicrosoftEdgeWebview2Setup.exe")
    try:
        urllib.request.urlretrieve(WEBVIEW2_SETUP_URL, exe)
        subprocess.run([exe, "/silent", "/install"], timeout=900, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            os.remove(exe)
        except OSError:
            pass
    return bool(webview2_version())


def require_webview2(app_name):
    """WebView2가 없으면(깨진 화면 대신) 자동 설치를 제안하고, 설치되면 그대로 실행한다. 안 되면 안내하고 종료.
    pythonw로 실행돼 콘솔이 없으므로 안내는 Windows 메시지 창으로."""
    if webview2_version():
        return
    import ctypes
    import webbrowser
    box = ctypes.windll.user32.MessageBoxW
    title = f"{app_name} — WebView2 런타임 필요"
    msg = (f"{app_name}은(는) 화면을 그리는 데 Microsoft Edge WebView2 런타임이 필요한데, 이 PC에서 찾지 못했습니다.\n\n"
           "지금 Microsoft에서 받아 자동으로 설치할까요? (인터넷 필요, 1~2분, 관리자 권한 없이도 됩니다)\n"
           "설치하는 동안 창이 따로 뜨지 않습니다. 끝나면 앱이 바로 열립니다.")
    if box(None, msg, title, 0x24) == 6:   # 예/아니오 + 물음표 아이콘, 6 = 예
        if install_webview2():
            return
        if box(None, "자동 설치에 실패했습니다. 인터넷 연결을 확인하거나, 설치 페이지에서 'Evergreen Bootstrapper'를 받아 "
                     "설치한 뒤 다시 실행하세요.\n\n지금 설치 페이지를 열까요?", title, 0x34) == 6:
            webbrowser.open(WEBVIEW2_URL)
    sys.exit(1)


# ════════════════════════════════════════════════════════════════════
#  모듈 분석
# ════════════════════════════════════════════════════════════════════
@dataclass(eq=False)
class Member:
    name: str
    qualname: str
    kind: str
    obj: object = None
    module: str = ""
    owner_cls: object = None
    external: bool = False
    in_all: bool = False
    ispkg: bool = False
    static_kind: str = ""
    inherited_from: str = ""     # 상속 멤버면 정의된 부모 클래스 이름 (직접 정의면 "")
    inherited_module: str = ""   #   그 부모 클래스의 모듈 (keras.src.engine.training 같은 내부 모듈일 수 있음)
    sig: str = ""
    summary: str = ""
    import_from: str = ""
    access: str = ""
    id: str = ""
    src: object = None          # import하지 않고 소스에서 읽은 항목: {file, line, end, doc, note}


@dataclass
class ModInfo:
    name: str
    mod: object
    members: list
    submodules: list
    imports: list
    category: str
    dists: list
    version: str
    meta: dict
    requires: list
    rdeps: list
    stats: dict
    captured: str = ""


_QUIET_LOCK = threading.RLock()


@contextlib.contextmanager
def quiet(buf=None):
    """모듈을 가져오는 동안 출력은 buf로 모으고, 브라우저 열기(antigravity 등)는 막고 기록만 한다.
    sys.stdout·webbrowser는 프로세스 전체에 하나뿐이라, 여러 요청이 겹치면 서로의 '원래 값'을 덮어써
    출력이 영영 버퍼로 새고 브라우저 열기가 막힌 채로 남는다 → 한 번에 하나씩만"""
    with _QUIET_LOCK:
        with _quiet(buf) as b:
            yield b


@contextlib.contextmanager
def _quiet(buf=None):
    buf = buf if buf is not None else io.StringIO()
    saved = {f: getattr(webbrowser, f) for f in ("open", "open_new", "open_new_tab")}

    def block(url, *a, **k):
        buf.write(f"[ModViz] 모듈이 브라우저로 이 주소를 열려고 해서 막았습니다: {url}\n")
        return False
    for f in saved:
        setattr(webbrowser, f, block)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                yield buf
    finally:
        for f, fn in saved.items():
            setattr(webbrowser, f, fn)


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name or "").lower()


def first_line(doc: str) -> str:
    for line in (doc or "").strip().splitlines():
        if line.strip():
            return line.strip()
    return ""


def safe_doc(obj) -> str:
    try:
        return inspect.getdoc(obj) or ""
    except Exception:
        return ""


def safe_repr(o, long=False) -> str:
    try:
        s = (_repr_long if long else _repr).repr(o)
    except Exception:
        s = f"<{type(o).__name__}>"
    return s if long else s.replace("\n", " ")[:120]


def safe_sig(obj) -> str:
    try:
        return str(inspect.signature(obj)).replace("\n", " ")[:400]
    except Exception:
        pass
    m = re.match(r"^\s*[\w.]+\s*(\(.*?\))", safe_doc(obj))
    return m.group(1)[:400] if m else ""


def classify(obj) -> str:
    if inspect.ismodule(obj):
        return "module"
    if inspect.isclass(obj):
        try:
            return "exception" if issubclass(obj, BaseException) else "class"
        except Exception:
            return "class"
    if isinstance(obj, property) or type(obj).__name__ == "cached_property":
        return "property"
    if inspect.isroutine(obj):
        return "function"
    try:
        if callable(obj):
            return "function"
    except Exception:
        pass
    return "data"


def fill_meta(m: Member):
    o = m.obj
    if m.kind == "data":
        m.sig = f"{type(o).__name__} = {safe_repr(o)}"
        m.summary = f"{type(o).__name__} 값"
    elif m.kind == "property":
        m.sig = ""
        m.summary = first_line(safe_doc(getattr(o, "fget", o)))
    elif m.kind == "module":
        m.summary = first_line(safe_doc(o))
    else:
        m.sig = safe_sig(o)
        m.summary = first_line(safe_doc(o))


def module_members(mod, private=False, reexport=True):
    modname = mod.__name__
    try:
        names = sorted(set(dir(mod)))
    except Exception:
        names = sorted(getattr(mod, "__dict__", {}))
    all_ = getattr(mod, "__all__", None)
    try:
        all_ = set(all_) if all_ is not None else None
    except TypeError:
        all_ = None
    if all_ and hasattr(mod, "__getattr__"):     # 지연 import 모듈(langchain_community 등): dir()에 없고 __all__에만 있는 이름도 (꺼낼 때 불러옴)
        names = sorted(set(names) | {n for n in all_ if isinstance(n, str)})
    members, imports = [], []
    for n in names:
        if n.startswith("__") and n.endswith("__"):
            continue
        if n.startswith("_") and not private and not (all_ and n in all_):
            continue
        try:
            obj = getattr(mod, n)
        except Exception:
            continue
        kind = classify(obj)
        if kind == "module":
            sub = getattr(obj, "__name__", n)
            if not sub.startswith(modname + "."):
                imports.append(sub)
            continue
        owner = getattr(obj, "__module__", None) if kind != "data" else None
        external = bool(isinstance(owner, str) and owner != modname
                        and not owner.startswith(modname + "."))
        if external and not reexport:
            continue
        m = Member(n, f"{modname}.{n}", kind, obj, module=modname, external=external,
                   in_all=bool(all_ and n in all_), import_from=modname, access=n)
        fill_meta(m)
        members.append(m)
    return members, sorted(set(imports))


def find_module_file(qualname):
    """import하지 않고 서브모듈 파일 찾기 (상위 패키지의 __path__에서). (파일, 컴파일된 확장 모듈인지)"""
    parent, _, short = qualname.rpartition(".")
    pm = sys.modules.get(parent)
    for d in getattr(pm, "__path__", None) or []:
        d = Path(d)
        for f in (d / (short + ".py"), d / short / "__init__.py"):
            if f.is_file():
                return f, False
        for suf in importlib.machinery.EXTENSION_SUFFIXES:
            if (d / (short + suf)).is_file():
                return d / (short + suf), True
    return None, False


def static_members(f, modname, private=False):
    """소스 파일을 실행하지 않고 ast로 읽은 맨 위 함수·클래스·값. (멤버 목록, 모듈 docstring)"""
    try:
        tree = ast.parse(Path(f).read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return [], ""
    out = []

    def add(name, kind, node, sig="", doc=""):
        if name.startswith("_") and not private:
            return
        out.append(Member(name, f"{modname}.{name}", kind, None, module=modname, sig=sig, summary=first_line(doc),
                          import_from=modname, access=name,
                          src={"file": str(f), "line": node.lineno, "end": getattr(node, "end_lineno", node.lineno), "doc": doc}))
    for node in tree.body:
        try:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
                add(node.name, "function", node, f"({ast.unparse(node.args)}){ret}", ast.get_docstring(node) or "")
            elif isinstance(node, ast.ClassDef):
                bases = [ast.unparse(b) for b in node.bases]
                kind = "exception" if any(b.endswith(("Error", "Exception", "Warning")) for b in bases) else "class"
                add(node.name, kind, node, f"({', '.join(bases)})" if bases else "", ast.get_docstring(node) or "")
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                val = ast.unparse(node.value)
                for t in targets:
                    if isinstance(t, ast.Name):
                        add(t.id, "data", node, "= " + (val if len(val) <= 90 else val[:87] + "…"))
        except Exception:
            continue
    return out, ast.get_docstring(tree) or ""


def list_submodules(mod, private=False):
    path = getattr(mod, "__path__", None)
    if not path:
        return []
    try:
        found = list(pkgutil.iter_modules(path, mod.__name__ + "."))
    except Exception:
        return []
    out = []
    for mi in sorted(found, key=lambda x: x.name.lower()):
        short = mi.name.rsplit(".", 1)[-1]
        if short.startswith("_") and not private:
            continue
        out.append(Member(short, mi.name, "module", None, module=mod.__name__,
                          ispkg=mi.ispkg, sig="패키지" if mi.ispkg else "모듈",
                          import_from=mod.__name__, access=short))
    return out


def unwrapped(f):
    """functools.wraps로 감싼 함수 → 원래 함수 (getsourcelines는 풀어 보는데 getsourcefile은 안 풀어서 파일·줄이 엇갈림)"""
    try:
        return inspect.unwrap(f) if f is not None else f
    except Exception:
        return f


def class_members(cls, private=False, inherited=False, parent: Member | None = None):
    try:
        names = dir(cls) if inherited else list(vars(cls))
    except Exception:
        return []
    mro = getattr(cls, "__mro__", (cls,))
    out = []
    for n in sorted(set(names)):
        # 정의한 클래스 = MRO에서 처음 나오는 곳 (오버라이드는 가장 가까운 자식 것 하나만)
        owner = next((b for b in mro if n in getattr(b, "__dict__", {})), cls)
        if owner is object:                       # object의 멤버는 빼기
            continue
        if n.startswith("__") and n.endswith("__"):
            if n not in KEEP_DUNDER or (owner is not cls and n != "__init__"):   # 상속한 내부용 __x__는 빼고 __init__만
                continue
        elif n.startswith("_") and not private:
            continue
        try:
            raw = inspect.getattr_static(cls, n)
        except Exception:
            continue
        static_kind = ("staticmethod" if isinstance(raw, staticmethod)
                       else "classmethod" if isinstance(raw, classmethod) else "")
        if isinstance(raw, property) or type(raw).__name__ == "cached_property":
            kind, obj = "property", raw
        else:
            try:
                obj = getattr(cls, n)
            except Exception:
                obj = raw
            k = classify(obj)
            kind = {"function": "method", "module": "data"}.get(k, k)
            if static_kind:
                kind = "method"
        m = Member(n, f"{cls.__module__}.{cls.__qualname__}.{n}", kind, obj,
                   module=cls.__module__, owner_cls=cls, static_kind=static_kind,
                   inherited_from="" if owner is cls else owner.__qualname__,
                   inherited_module="" if owner is cls else (owner.__module__ or ""))
        if parent is not None:
            m.import_from = parent.import_from or parent.module
            m.access = f"{parent.access or parent.name}.{n}"
        else:
            m.import_from = cls.__module__
            m.access = f"{cls.__qualname__}.{n}"
        fill_meta(m)
        out.append(m)
    out.sort(key=lambda x: (CLASS_ORDER.index(x.kind) if x.kind in CLASS_ORDER else 9,
                            x.name.lower()))
    return out


def public_methods(cls):
    out = []
    try:
        items = list(vars(cls).items())
    except Exception:
        return out
    for n, raw in items:
        if n.startswith("_"):
            continue
        is_static = isinstance(raw, (staticmethod, classmethod))
        if is_static or inspect.isroutine(raw):
            try:
                out.append((n, getattr(cls, n), is_static))
            except Exception:
                pass
    return out


# ── 사용 예시 생성 ───────────────────────────────────────────────────
P = inspect.Parameter


def fmt_ann(a) -> str:
    if isinstance(a, str):
        return a
    try:
        return inspect.formatannotation(a)
    except Exception:
        return repr(a)


def call_args(obj, drop_self=False):
    """(호출 인자 문자열 | None, 매개변수 설명 리스트)"""
    try:
        sig = inspect.signature(obj)
    except Exception:
        return None, []
    params = list(sig.parameters.values())
    if drop_self and params and params[0].name in ("self", "cls"):
        params = params[1:]
    parts, notes = [], []
    for p in params:
        ann = "" if p.annotation is P.empty else f": {fmt_ann(p.annotation)}"
        if p.kind is P.VAR_POSITIONAL:
            notes.append(f"*{p.name}{ann} — 가변 위치 인자")
            continue
        if p.kind is P.VAR_KEYWORD:
            notes.append(f"**{p.name}{ann} — 가변 키워드 인자")
            continue
        if p.default is not P.empty and p.name.startswith("_"):
            continue
        if p.default is P.empty:
            parts.append(f"{p.name}={p.name}" if p.kind is P.KEYWORD_ONLY else p.name)
            notes.append(f"{p.name}{ann} — 필수")
        else:
            notes.append(f"{p.name}{ann} = {safe_repr(p.default)} — 선택")
    return ", ".join(parts), notes


def param_comments(notes):
    return (["# 매개변수:"] + [f"#   {n}" for n in notes]) if notes else []


def var_name(cls_name: str) -> str:
    v = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_",
               cls_name).lower().strip("_") or "obj"
    return v + "_obj" if keyword.iskeyword(v) else v


def example_for(m: Member) -> str:
    if m.kind == "module":
        short = m.qualname.rsplit(".", 1)[-1]
        if "." in m.qualname:
            lines = [f"from {m.qualname.rsplit('.', 1)[0]} import {short}"]
        else:
            lines = [f"import {m.qualname}"]
        lines.append(f"print(dir({short}))")
        return "\n".join(lines)

    src = m.import_from or m.module
    access = m.access or m.name
    lines = [f"from {src} import {access.split('.')[0]}"]

    if m.owner_cls is None:
        if m.kind == "class":
            args, notes = call_args(m.obj)
            var = var_name(m.name)
            lines += param_comments(notes)
            lines.append(f"{var} = {access}({args or ''})")
            for mn, fn, is_static in public_methods(m.obj)[:3]:
                a, _ = call_args(fn, drop_self=not is_static)
                lines.append(f"{access if is_static else var}.{mn}({a or ''})")
        elif m.kind == "exception":
            lines += ["try:", f'    raise {access}("예시 오류")',
                      f"except {access} as e:", "    print(type(e).__name__, e)"]
        elif m.kind == "function":
            args, notes = call_args(m.obj)
            lines += param_comments(notes)
            if args is None:
                lines.append(f"result = {access}{m.sig.split(' -> ')[0] if m.sig.startswith('(') else '()'}")   # 반환 타입 표시는 빼고
            else:
                lines.append(f"result = {access}({args})")
            lines.append("print(result)")
        else:
            lines.append(f"print({access})")
        return "\n".join(lines)

    owner = access.rsplit(".", 1)[0]
    cls = m.owner_cls
    if m.kind == "method" and m.static_kind:
        args, notes = call_args(m.obj)
        lines += param_comments(notes)
        lines.append(f"result = {owner}.{m.name}({args or ''})")
    elif m.kind in ("class", "exception"):
        args, _ = call_args(m.obj)
        lines.append(f"inner = {access}({args or ''})")
    elif m.kind == "data":
        lines.append(f"print({owner}.{m.name})")
    else:
        cargs, cnotes = call_args(cls)
        var = var_name(cls.__name__)
        if m.name == "__init__":
            lines += param_comments(cnotes)
            lines.append(f"{var} = {owner}({cargs or ''})")
        else:
            lines.append(f"{var} = {owner}({cargs or ''})")
            if m.kind == "method":
                args, notes = call_args(m.obj, drop_self=True)
                lines += param_comments(notes)
                if m.name == "__call__":
                    lines.append(f"result = {var}({args or ''})")
                else:
                    lines.append(f"result = {var}.{m.name}({args or ''})")
            elif m.kind == "property":
                lines.append(f"value = {var}.{m.name}")
    return "\n".join(lines)


def doctest_snippets(doc, limit=12) -> str:
    try:
        exs = doctest.DocTestParser().get_examples(doc or "")
    except Exception:
        return ""
    out = []
    for ex in exs[:limit]:
        src = ex.source.rstrip("\n").split("\n")
        out.append(">>> " + src[0])
        out += ["... " + s for s in src[1:]]
        if ex.want:
            out += ex.want.rstrip("\n").split("\n")
    return "\n".join(out)


def build_cheatsheet(info: ModInfo) -> list:
    """[{title, code}] 섹션 목록"""
    name = info.name
    alias = name.rsplit(".", 1)[-1]
    secs = []
    imp = f"import {name}" if "." not in name else f"import {name} as {alias}"
    secs.append({"title": "가져오기", "code": imp})

    key = lambda m: (m.external, m.name.lower())
    funcs = sorted([m for m in info.members if m.kind == "function"], key=key)
    classes = sorted([m for m in info.members if m.kind == "class"], key=key)
    excs = sorted([m for m in info.members if m.kind == "exception"], key=key)
    datas = sorted([m for m in info.members if m.kind == "data"], key=key)

    first_call = None
    if funcs:
        L = []
        for m in funcs[:80]:
            args, _ = call_args(m.obj)
            if m.summary:
                L.append(f"# {m.summary[:110]}")
            if args is None:
                call = f"{alias}.{m.name}{m.sig if m.sig.startswith('(') else '()'}"
            else:
                call = f"{alias}.{m.name}({args})"
            first_call = first_call or call
            L += [f"result = {call}", ""]
        secs.append({"title": f"함수 ({len(funcs)})", "code": "\n".join(L).rstrip()})
    if classes:
        L = []
        for m in classes[:40]:
            args, _ = call_args(m.obj)
            var = var_name(m.name)
            if m.summary:
                L.append(f"# {m.summary[:110]}")
            L.append(f"{var} = {alias}.{m.name}({args or ''})")
            for mn, fn, is_static in public_methods(m.obj)[:6]:
                a, _ = call_args(fn, drop_self=not is_static)
                target = f"{alias}.{m.name}" if is_static else var
                L.append(f"{target}.{mn}({a or ''})")
            L.append("")
        secs.append({"title": f"클래스 ({len(classes)})", "code": "\n".join(L).rstrip()})
    if excs:
        secs.append({"title": f"예외 처리 ({len(excs)})", "code": "\n".join([
            "try:", f"    {first_call or 'pass'}",
            f"except ({', '.join(f'{alias}.{e.name}' for e in excs[:6])},) as e:",
            "    print(type(e).__name__, e)"])})
    if datas:
        secs.append({"title": f"상수/객체 ({len(datas)})", "code": "\n".join(
            f"print({alias}.{m.name})  # {m.sig[:80]}" for m in datas[:40])})
    if info.submodules:
        secs.append({"title": f"서브모듈 ({len(info.submodules)})", "code": "\n".join(
            f"import {s.qualname}" for s in info.submodules[:60])})

    tests, total = [], 0
    mod_dt = doctest_snippets(safe_doc(info.mod), 6)
    if mod_dt:
        tests += [f"# {name}", mod_dt, ""]
        total += mod_dt.count(">>>")
    for m in sorted(info.members, key=key):
        if total >= 25:
            break
        if m.external or m.kind == "data":
            continue
        dt = doctest_snippets(safe_doc(m.obj), 4)
        if dt:
            tests += [f"# {m.name}", dt, ""]
            total += dt.count(">>>")
    if tests:
        secs.append({"title": "문서에 포함된 예제 (doctest)", "code": "\n".join(tests).rstrip()})
    return secs


# ── docstring 구조 파서 (Google · NumPy · Sphinx · 일반 텍스트) ─────────
_SECTIONS = {
    "args": "params", "arguments": "params", "parameters": "params", "params": "params",
    "other parameters": "params", "keyword arguments": "params", "keyword args": "params",
    "kwargs": "params",
    "returns": "returns", "return": "returns", "yields": "yields", "yield": "yields",
    "raises": "raises", "raise": "raises", "exceptions": "raises", "except": "raises",
    "warns": "raises",
    "attributes": "attrs",
    "examples": "examples", "example": "examples",
    "notes": "notes", "note": "notes", "see also": "seealso", "warning": "warning",
    "warnings": "warning", "references": "refs", "todo": "notes", "methods": "notes",
}
_SECTION_TITLES = {"examples": "예제", "notes": "참고", "seealso": "함께 보기",
                   "warning": "주의", "refs": "참고 문헌"}
_ITEM_KEYS = {"params", "returns", "yields", "raises", "attrs"}
_FIELD_RE = re.compile(r"^:(\w+)(?:\s+([^:]+?))?:\s*(.*)$")
_FIELD_NAMES = {"param", "parameter", "arg", "argument", "key", "keyword", "type", "returns",
                "return", "rtype", "raises", "raise", "except", "exception", "var", "ivar",
                "cvar", "vartype", "yields", "yield", "ytype"}
_GOOGLE_HDR = re.compile(r"^([A-Za-z][A-Za-z ]{1,30}):\s*$")
_UNDERLINE = re.compile(r"^\s*([-=~^*+#`])\1{2,}\s*$")


def _ind(s: str) -> int:
    return len(s) - len(s.lstrip())


def _join_desc(lines) -> str:
    paras, cur = [], []
    for s in lines:
        if not s.strip():
            if cur:
                paras.append(" ".join(cur))
                cur = []
        elif re.match(r"^[-*+•]\s+", s.strip()) and cur:
            paras.append(" ".join(cur))
            cur = [s.strip()]
        else:
            cur.append(s.strip())
    if cur:
        paras.append(" ".join(cur))
    return "\n\n".join(paras)


def _dedent(lines):
    return textwrap.dedent("\n".join(lines)).split("\n") if lines else []


def _parse_items(lines, numpy: bool, key: str):
    lines = _dedent(lines)
    items, cur = [], None
    for ln in lines:
        s = ln.strip()
        if not s:
            if cur:
                cur["_d"].append("")
            continue
        if _ind(ln) == 0:
            if numpy:
                m = re.match(r"^(\*{0,2}[\w.]+(?:\s*,\s*\*{0,2}[\w.]+)*)\s*:\s*(.*)$", s)
                if m:
                    name, typ = m.group(1), m.group(2)
                elif key in ("returns", "yields"):
                    name, typ = "", s
                else:
                    name, typ = s, ""
                cur = {"name": name, "type": typ, "_d": []}
                items.append(cur)
                continue
            m = re.match(r"^(\*{0,2}[\w.]+)\s*(?:\(([^)]*)\))?\s*:\s*(.*)$", s)
            if key in ("returns", "yields"):
                if m and not m.group(2) and not items:
                    cur = {"name": "", "type": m.group(1), "_d": [m.group(3)]}
                    items.append(cur)
                elif cur is None:
                    cur = {"name": "", "type": "", "_d": [s]}
                    items.append(cur)
                else:
                    cur["_d"].append(s)
                continue
            if m:
                cur = {"name": m.group(1), "type": m.group(2) or "", "_d": [m.group(3)]}
                items.append(cur)
            elif cur is not None:
                cur["_d"].append(s)
            else:
                cur = {"name": "", "type": "", "_d": [s]}
                items.append(cur)
        else:
            if cur is None:
                cur = {"name": "", "type": "", "_d": []}
                items.append(cur)
            cur["_d"].append(s)
    for it in items:
        it["desc"] = _join_desc(it.pop("_d"))
    return items


_CODEISH = re.compile(r"^(>>>|\$ |[\w.]+\s*\(|[\w.]+\s*=|import |from |def |class |for |if |"
                      r"return |print\(|@|#)")


_FIELD_LINE = re.compile(r"^([A-Za-z_][\w.\[\]]*)\s*(->|=>|:|=)\s*(.*?);?$")


def _field_rows(body):
    """'Output:' 아래 'q -> float[]' / 'name: 설명' / 'OP_IDLE=5;' 처럼 한 줄에 하나씩 쓴 항목 → [[이름, 기호, 값, [아래 줄들]]]
    (한 문장으로 이어 붙이면 읽기 어려움). 맨 앞 들여쓰기 줄의 대부분이 이런 꼴이고 2줄 이상일 때만, 아니면 None"""
    lines = [x for x in body.split("\n") if x.strip()]
    if len(lines) < 2:
        return None
    base = min(_ind(x) for x in lines)
    top = [x for x in lines if _ind(x) == base]
    hits = [_FIELD_LINE.match(x.strip()) for x in top]
    if len(top) < 2 or sum(1 for m in hits if m) < max(2, len(top) * 0.7):
        return None
    rows = []
    for x in lines:
        m = _FIELD_LINE.match(x.strip()) if _ind(x) == base else None
        if m:
            rows.append([m.group(1), m.group(2), m.group(3).strip(), []])
        elif rows and _ind(x) > base:
            rows[-1][3].append(x.strip().rstrip(";"))
        else:
            rows.append([x.strip(), "", "", []])
    return rows


def _blocks(lines):
    lines = _dedent(lines)
    out, para = [], []
    n, i = len(lines), 0

    def flush():
        if para:
            out.append({"t": "p", "text": " ".join(s.strip() for s in para)})
            para.clear()

    def take_indented(start, base):
        blk, j = [], start
        while j < n and (not lines[j].strip() or _ind(lines[j]) > base):
            blk.append(lines[j])
            j += 1
        while blk and not blk[-1].strip():
            blk.pop()
        return textwrap.dedent("\n".join(blk)), j

    while i < n:
        ln = lines[i]
        s = ln.strip()
        if not s:
            flush()
            i += 1
            continue
        base = _ind(ln)
        if s.startswith(">>>"):
            flush()
            blk = []
            while i < n and lines[i].strip():
                blk.append(lines[i])
                i += 1
            out.append({"t": "code", "lang": "pycon", "text": textwrap.dedent("\n".join(blk))})
            continue
        m = re.match(r"^\.\.\s+([\w-]+)::\s*(.*)$", s)
        if m:
            flush()
            d, arg = m.group(1).lower(), m.group(2)
            j = i + 1
            while j < n and re.match(r"^\s+:\w[\w-]*:", lines[j]):
                j += 1
            body, j = take_indented(j, base)
            if d in ("code-block", "code", "sourcecode", "highlight", "doctest", "testcode"):
                out.append({"t": "code", "lang": arg or "python", "text": body})
            elif d in ("note", "warning", "tip", "important", "caution", "attention", "danger",
                       "hint", "seealso", "versionadded", "versionchanged", "deprecated", "todo"):
                text = " ".join(x for x in [arg, " ".join(body.split())] if x)
                out.append({"t": "note", "kind": d, "text": text})
            i = j
            continue
        if s.startswith(".. "):
            flush()
            _, i = take_indented(i + 1, base)
            continue
        if i + 1 < n and _UNDERLINE.match(lines[i + 1]) and not para and len(s) < 80:
            flush()
            out.append({"t": "h", "text": s})
            i += 2
            continue
        bm = re.match(r"^([-*+•]|\d+[.)]|[a-z#][.)])\s+(.*)$", s)
        if bm and not para:
            ordered = not bm.group(1) in "-*+•"
            items = []
            while i < n:
                cur = lines[i]
                cs = cur.strip()
                if not cs:
                    if i + 1 < n and re.match(r"^([-*+•]|\d+[.)])\s+", lines[i + 1].strip()) \
                            and _ind(lines[i + 1]) == base:
                        i += 1
                        continue
                    break
                im = re.match(r"^([-*+•]|\d+[.)]|[a-z#][.)])\s+(.*)$", cs)
                if im and _ind(cur) == base:
                    items.append(im.group(2))
                elif _ind(cur) > base and items:
                    items[-1] += " " + cs
                else:
                    break
                i += 1
            out.append({"t": "list", "ordered": ordered, "items": items})
            continue
        if para and base > _ind(para[0]):
            # 바로 앞 한 줄짜리 용어 + 들여쓴 설명 → 정의 목록
            if len(para) == 1 and not para[0].rstrip().endswith("::"):
                term = para.pop().strip()
                body, i = take_indented(i, _ind(ln) - 1)
                rows = _field_rows(body)
                out.append({"t": "fields", "term": term, "rows": rows} if rows else
                           {"t": "dl", "term": term, "desc": " ".join(body.split())})
                continue
        if not para and out and base >= 2 and i > 0 and not lines[i - 1].strip():
            body, i = take_indented(i, base - 1)
            lang = "pycon" if body.lstrip().startswith(">>>") else \
                "python" if _CODEISH.match(body.lstrip()) else "text"
            out.append({"t": "code", "lang": lang, "text": body})
            continue
        para.append(ln)
        i += 1
        if s.endswith("::"):
            last = para[-1].rstrip()
            para[-1] = last[:-1] if len(last.strip()) > 2 else ""
            if not "".join(para).strip():
                para.clear()
            flush()
            j = i
            while j < n and not lines[j].strip():
                j += 1
            if j < n and _ind(lines[j]) > base:
                body, i = take_indented(j, base)
                out.append({"t": "code", "lang": "python" if _CODEISH.match(body.lstrip()) else "text",
                            "text": body})
    flush()
    return out


def parse_docstring(doc: str) -> dict:
    res = {"summary": "", "blocks": [], "params": [], "returns": [], "yields": [],
           "raises": [], "attrs": [], "style": "plain"}
    if not doc or not doc.strip():
        return res
    lines = doc.expandtabs(4).splitlines()

    # 1) Sphinx 필드 (:param x: ...) 추출
    body, i, types, rtype = [], 0, {}, ""
    while i < len(lines):
        ln = lines[i]
        m = _FIELD_RE.match(ln.strip())
        if m and m.group(1) in _FIELD_NAMES:
            base = _ind(ln)
            desc = [m.group(3)]
            j = i + 1
            while j < len(lines) and lines[j].strip() and _ind(lines[j]) > base:
                desc.append(lines[j].strip())
                j += 1
            f, arg, text = m.group(1), (m.group(2) or "").strip(), _join_desc(desc)
            if f in ("param", "parameter", "arg", "argument", "key", "keyword"):
                parts = arg.split()
                res["params"].append({"name": parts[-1] if parts else "",
                                      "type": " ".join(parts[:-1]), "desc": text})
            elif f == "type":
                types[arg] = text
            elif f in ("returns", "return"):
                res["returns"].append({"name": "", "type": "", "desc": text})
            elif f == "rtype":
                rtype = text
            elif f in ("raises", "raise", "except", "exception"):
                res["raises"].append({"name": arg, "type": "", "desc": text})
            elif f in ("yields", "yield"):
                res["yields"].append({"name": "", "type": "", "desc": text})
            elif f in ("var", "ivar", "cvar"):
                res["attrs"].append({"name": arg, "type": "", "desc": text})
            res["style"] = "sphinx"
            i = j
            continue
        body.append(ln)
        i += 1
    for p in res["params"]:
        if not p["type"] and p["name"] in types:
            p["type"] = types[p["name"]]
    if rtype:
        if res["returns"]:
            res["returns"][0]["type"] = rtype
        else:
            res["returns"].append({"name": "", "type": rtype, "desc": ""})

    # 2) Google / NumPy 섹션 분리 (등장 순서 유지)
    flow, cur_text, sec = [], [], None
    i = 0
    while i < len(body):
        ln = body[i]
        s = ln.strip()
        low = s.rstrip(":").strip().lower()
        if s and _ind(ln) == 0 and low in _SECTIONS and i + 1 < len(body) \
                and _UNDERLINE.match(body[i + 1]):
            if cur_text:
                flow.append(("text", cur_text))
                cur_text = []
            sec = {"key": _SECTIONS[low], "title": s, "lines": [], "numpy": True}
            flow.append(("sec", sec))
            res["style"] = "numpy"
            i += 2
            continue
        g = _GOOGLE_HDR.match(s) if _ind(ln) == 0 else None
        if g and g.group(1).lower() in _SECTIONS:
            if cur_text:
                flow.append(("text", cur_text))
                cur_text = []
            sec = {"key": _SECTIONS[g.group(1).lower()], "title": g.group(1), "lines": [],
                   "numpy": False}
            flow.append(("sec", sec))
            if res["style"] == "plain":
                res["style"] = "google"
            i += 1
            continue
        if sec is not None and not sec["numpy"] and s and _ind(ln) == 0:
            sec = None
        if sec is not None:
            sec["lines"].append(ln)
        else:
            cur_text.append(ln)
        i += 1
    if cur_text:
        flow.append(("text", cur_text))

    blocks = []
    for kind, val in flow:
        if kind == "text":
            blocks += _blocks(val)
            continue
        key = val["key"]
        if key in _ITEM_KEYS:
            res[key] += _parse_items(val["lines"], val["numpy"], key)
        else:
            title = _SECTION_TITLES.get(key, val["title"])
            sb = _blocks(val["lines"])
            if key == "seealso":
                sb = [{"t": "p", "text": " ".join(
                    b.get("text", "") if b["t"] != "list" else ", ".join(b["items"]) for b in sb)}]
            if sb:
                blocks.append({"t": "section", "title": title, "key": key, "blocks": sb})
    if blocks and blocks[0]["t"] == "p":
        res["summary"] = blocks.pop(0)["text"]
    res["blocks"] = blocks
    return res


def merge_params(obj, pd: dict, drop_self=False):
    try:
        sig = inspect.signature(obj)
    except Exception:
        sig = None
    docmap = {p["name"].lstrip("*"): p for p in pd.get("params", []) if p.get("name")}
    used, out = set(), []
    tags = {P.POSITIONAL_ONLY: "위치 전용", P.KEYWORD_ONLY: "키워드 전용",
            P.VAR_POSITIONAL: "가변 위치", P.VAR_KEYWORD: "가변 키워드"}
    if sig is not None:
        params = list(sig.parameters.values())
        if drop_self and params and params[0].name in ("self", "cls"):
            params = params[1:]
        for p in params:
            dp = docmap.get(p.name)
            if dp:
                used.add(p.name)
            prefix = "*" if p.kind is P.VAR_POSITIONAL else "**" if p.kind is P.VAR_KEYWORD else ""
            out.append({
                "name": prefix + p.name,
                "type": fmt_ann(p.annotation) if p.annotation is not P.empty else (dp or {}).get("type", ""),
                "default": None if p.default is P.empty else safe_repr(p.default),
                "required": p.default is P.empty and p.kind not in (P.VAR_POSITIONAL, P.VAR_KEYWORD),
                "tag": "내부용" if p.name.startswith("_") else tags.get(p.kind, ""),
                "desc": (dp or {}).get("desc", ""),
            })
    for k, dp in docmap.items():
        if k not in used:
            out.append({"name": dp["name"], "type": dp.get("type", ""), "default": None,
                        "required": False, "tag": "문서에만 있음", "desc": dp.get("desc", "")})
    return out


# ── 패키지 메타데이터 ────────────────────────────────────────────────
def build_pkg_dist_map():
    try:
        return {k: list(dict.fromkeys(v)) for k, v in md.packages_distributions().items()}
    except Exception:
        pass
    m = {}
    for d in md.distributions():
        try:
            name = d.metadata.get("Name")
            tl = d.read_text("top_level.txt")
            if tl:
                tops = tl.split()
            else:
                tops = {f.parts[0].split(".")[0] for f in (d.files or [])
                        if f.parts and not f.parts[0].endswith((".dist-info", ".egg-info"))
                        and f.parts[0] != ".."}
            for t in tops:
                m.setdefault(t, [])
                if name not in m[t]:
                    m[t].append(name)
        except Exception:
            continue
    return m


def req_name(r: str) -> str:
    return re.split(r"[\s<>=!~;\[\(]", r.strip(), maxsplit=1)[0]


def dist_requires(dist):
    try:
        reqs = md.requires(dist) or []
    except Exception:
        return []
    return [r.split(";")[0].strip() for r in reqs if not re.search(r"extra\s*==", r)]


def build_reverse_deps():
    rev = {}
    for d in md.distributions():
        try:
            name = d.metadata.get("Name") or "?"
            for r in d.requires or []:
                if re.search(r"extra\s*==", r):
                    continue
                rev.setdefault(norm(req_name(r)), set()).add(name)
        except Exception:
            continue
    return rev


def dist_meta(dist):
    try:
        m = md.metadata(dist)
    except Exception:
        return {}
    urls = m.get_all("Project-URL") or []
    home = m.get("Home-page") or (urls[0].split(",", 1)[-1].strip() if urls else "")
    lic = (m.get("License-Expression") or m.get("License") or "").strip()
    out = {
        "요약": m.get("Summary") or "",
        "홈페이지": home or "",
        "라이선스": first_line(lic)[:80],
        "작성자": m.get("Author") or m.get("Author-email") or "",
        "요구 파이썬": m.get("Requires-Python") or "",
    }
    return {k: v for k, v in out.items() if v and v != "UNKNOWN"}


def human_size(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def package_stats(mod):
    roots = list(getattr(mod, "__path__", None) or [])
    files = []
    if roots:
        for r in roots:
            for dp, dn, fn in os.walk(r):
                dn[:] = [d for d in dn if d != "__pycache__"]
                files += [os.path.join(dp, f) for f in fn]
                if len(files) > 20000:
                    break
    else:
        f = getattr(mod, "__file__", None)
        if f:
            files = [f]
    if not files:
        return {}
    py = [f for f in files if f.endswith(".py")]
    ext = [f for f in files if f.endswith((".pyd", ".so", ".dll"))]
    lines = 0
    for f in py[:3000]:
        try:
            with open(f, "rb") as fh:
                lines += sum(1 for _ in fh)
        except Exception:
            pass
    size = 0
    for f in files:
        try:
            size += os.path.getsize(f)
        except Exception:
            pass
    return {"전체 파일": f"{len(files):,}", "파이썬 파일": f"{len(py):,}",
            "확장 모듈": f"{len(ext):,}", "코드 라인": f"{lines:,}", "용량": human_size(size)}


class Catalog:
    """설치된 모듈 목록 + 배포판/의존성 정보"""

    def __init__(self):
        self.pkg2dist = build_pkg_dist_map()
        self.rev = build_reverse_deps()
        self.stdlib = set(getattr(sys, "stdlib_module_names", ()))
        sp = sysconfig.get_paths().get("stdlib", "")
        self.stdlib_dir = os.path.normcase(os.path.realpath(sp)) if sp else ""
        # Windows 파이썬은 표준 확장 모듈(_testcapi 등)을 Lib가 아닌 DLLs 폴더에 둔다
        dl = os.path.join(sys.base_prefix, "DLLs")
        self.dlls_dir = os.path.normcase(os.path.realpath(dl)) if os.path.isdir(dl) else ""
        self.dist2mod = {}
        for mod, ds in self.pkg2dist.items():
            for d in ds:
                k = norm(d)
                cur = self.dist2mod.get(k)
                if cur is None or (cur.startswith("_") and not mod.startswith("_")) \
                        or (norm(mod) == k):
                    self.dist2mod[k] = mod
        self.rows = self.scan()

    def category(self, top, path=None):
        if top in sys.builtin_module_names:
            return "빌트인"
        if top in self.stdlib:
            return "표준"
        if top in self.pkg2dist:
            return "서드파티"
        if path and self.stdlib_dir:
            p = os.path.normcase(os.path.realpath(path))
            low = p.lower()
            if p.startswith(self.stdlib_dir) and "site-packages" not in low \
                    and "dist-packages" not in low:
                return "표준"
            if self.dlls_dir and (p == self.dlls_dir or p.startswith(self.dlls_dir + os.sep)):
                return "표준"
        return "로컬"

    def dist_info(self, top):
        dists = self.pkg2dist.get(top, [])
        for d in dists:
            try:
                return dists, md.version(d)
            except Exception:
                continue
        return dists, ""

    def scan(self):
        rows = {}
        for b in sys.builtin_module_names:
            if b != "__main__":
                rows[b] = (b, "빌트인", "", "")
        for mi in pkgutil.iter_modules():
            n = mi.name
            if n in rows:
                continue
            path = getattr(mi.module_finder, "path", "") or ""
            dists, ver = self.dist_info(n)
            rows[n] = (n, self.category(n, path), ", ".join(dists), ver)
        return sorted(rows.values(), key=lambda r: r[0].lower())


def analyze(name, private, reexport, catalog):
    buf = io.StringIO()
    with quiet(buf):
        mod = importlib.import_module(name)
        members, imports = module_members(mod, private, reexport)
        subs = list_submodules(mod, private)
    catalog = catalog or Catalog()
    top = name.split(".")[0]
    dists, ver = catalog.dist_info(top)
    ver = ver or str(getattr(mod, "__version__", "") or "")
    d0 = dists[0] if dists else None
    return ModInfo(
        name=name, mod=mod, members=members, submodules=subs, imports=imports,
        category=catalog.category(top, getattr(mod, "__file__", None)),
        dists=dists, version=ver,
        meta=dist_meta(d0) if d0 else {},
        requires=dist_requires(d0) if d0 else [],
        rdeps=sorted(catalog.rev.get(norm(d0), [])) if d0 else [],
        stats=package_stats(mod), captured=buf.getvalue()[:4000])


def render_pydoc(mod):
    with quiet():
        return pydoc.render_doc(mod, renderer=pydoc.plaintext)


# ════════════════════════════════════════════════════════════════════
#  AI 프로바이더 (표준 라이브러리 urllib만 사용, 스트리밍)
# ════════════════════════════════════════════════════════════════════
def _default_ollama():
    h = os.environ.get("OLLAMA_HOST", "").strip() or "http://localhost:11434"
    if not h.startswith("http"):
        h = "http://" + h
    h = h.replace("0.0.0.0", "localhost").rstrip("/")
    if re.match(r"^https?://[^:/]+$", h):
        h += ":11434"
    return h


PROVIDERS = {
    "openai": {"label": "OpenAI", "base": "https://api.openai.com/v1",
               "env": ["OPENAI_API_KEY"], "needs_key": True,
               "hint": "platform.openai.com 에서 발급한 API 키"},
    "anthropic": {"label": "Anthropic", "base": "https://api.anthropic.com/v1",
                  "env": ["ANTHROPIC_API_KEY"], "needs_key": True,
                  "hint": "console.anthropic.com 에서 발급한 API 키"},
    "gemini": {"label": "Google Gemini", "base": "https://generativelanguage.googleapis.com/v1beta",
               "env": ["GEMINI_API_KEY", "GOOGLE_API_KEY"], "needs_key": True,
               "hint": "aistudio.google.com 에서 발급한 API 키"},
    "openrouter": {"label": "OpenRouter", "base": "https://openrouter.ai/api/v1",
                   "env": ["OPENROUTER_API_KEY"], "needs_key": True,
                   "hint": "openrouter.ai/keys 에서 발급한 키 하나로 여러 회사 모델 · 이름 끝이 :free면 무료(분당·하루 한도)"},
    "compat": {"label": "OpenAI 호환", "base": "https://openrouter.ai/api/v1",
               "env": ["OPENROUTER_API_KEY"], "needs_key": False,
               "hint": "OpenRouter · Groq · DeepSeek · LM Studio 등 /chat/completions 를 지원하는 서버"},
    "ollama": {"label": "Ollama", "base": _default_ollama(), "env": [], "needs_key": False,
               "hint": "로컬 Ollama 서버 (키 불필요)"},
}
OPENAI_SKIP = ("embedding", "whisper", "tts", "dall-e", "moderation", "audio", "realtime",
               "transcribe", "image", "davinci", "babbage", "search", "computer-use", "sora")


class AIError(Exception):
    pass


class AIBusy(AIError):
    """서버가 잠깐 몰려 받지 못함(503 등) — 토큰·요금 한도와 달리 기다리면 풀린다"""
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


BUSY_CODES = (502, 503, 504, 529)
BUSY_DELAYS = (3, 5, 8, 12, 20, 30)      # 재시도 간격(초) — 이후로는 30초마다


try:                                   # API 키는 설정 파일 대신 OS 자격 증명 저장소에
    import keyring as _keyring
except ImportError:
    _keyring = None
KEY_SERVICE = "ModViz"


def key_get(pid):
    if _keyring is None:
        return ""
    try:
        return _keyring.get_password(KEY_SERVICE, pid) or ""
    except Exception:
        return ""


def key_put(pid, value):
    if _keyring is None:
        raise AIError("keyring 패키지가 없어 키를 안전하게 저장할 수 없습니다. "
                      "pip install keyring 후 다시 저장하거나 환경변수로 지정하세요.")
    _keyring.set_password(KEY_SERVICE, pid, value)


def key_del(pid):
    if _keyring is None:
        return
    try:
        _keyring.delete_password(KEY_SERVICE, pid)
    except Exception:
        pass


def migrate_keys(cfg):
    """예전 버전이 설정 파일에 평문으로 저장한 키를 자격 증명 저장소로 옮기고 파일에서 지운다."""
    if _keyring is None:
        return False
    moved = False
    for pid, c in (cfg.get("providers") or {}).items():
        if isinstance(c, dict) and c.get("key"):
            try:
                if not key_get(pid):
                    key_put(pid, c["key"])
                c.pop("key")
                moved = True
            except Exception:
                pass
    return moved


def load_config():
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_FILE, 0o600)
    except Exception:
        pass


_CFG_LOCK = threading.RLock()
UI_KEYS = ("drag_scroll", "drag_scroll_speed", "ai_scroll")      # 화면 설정 — Code Tutor와 같은 값을 쓴다 (이 설정 파일을 같이 읽고 씀)


def ui_prefs_norm(p):
    """화면 설정을 올바른 값으로 — drag_scroll: grab | follow | off, drag_scroll_speed: 0.5~10배,
    ai_scroll: follow(AI 답변이 나오는 끝을 따라감) | top(답변 첫 부분에 멈춰 둠)"""
    p = p or {}
    ds = p.get("drag_scroll") if p.get("drag_scroll") in ("grab", "follow", "off") else "grab"
    try:
        sp = min(10.0, max(0.5, float(p.get("drag_scroll_speed") or 1.5)))
    except (TypeError, ValueError):
        sp = 1.5
    return {"drag_scroll": ds, "drag_scroll_speed": sp, "ai_scroll": "top" if p.get("ai_scroll") == "top" else "follow"}
HIST_MAX = 150                  # 이력에 남길 해설 수 (열린 탭은 넘어도 남김)
HIST_CTX = 16000                # 해설마다 저장하는 소스 맥락 (나중에 그 탭에서 이어서 물을 때 씀)
_HIST_LOCK = threading.RLock()
HIST_SUMMARY = ("id", "key", "module", "kind", "label", "model", "style", "level", "at", "ts", "open", "stopped", "error")


def _hist_file():
    return CONFIG_DIR / "ai_history.json"


def hist_load():
    """AI 해설 이력 [{id, key, module, text, ctx, qa:[{q,a}], open, …}] — 창을 닫아도 남는다."""
    try:
        d = json.loads(_hist_file().read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []


def hist_edit(fn):
    """이력 파일을 다시 읽어 fn(list)로 고친 뒤 저장. 오래된 닫힌 해설부터 HIST_MAX개를 넘는 만큼 지운다."""
    with _HIST_LOCK:
        h = hist_load()
        r = fn(h)
        h.sort(key=lambda e: e.get("ts", 0))
        extra = len(h) - HIST_MAX
        if extra > 0:
            drop = {e["id"] for e in h if not e.get("open")}
            drop = set(list(e["id"] for e in h if e["id"] in drop)[:extra])
            h = [e for e in h if e["id"] not in drop]
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _hist_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _hist_file())
        return r


def _hist_find(h, hid):
    return next((e for e in h if e.get("id") == hid), None)


# ════════════════════════════════════════════════════════════════════
#  실습 모드: 고른 멤버로 직접 코드를 짜 보며 배우기 — AI는 가이드(무엇을·왜)와 코드 읽어 주기(Ctrl+/)만, 정답 코드는 쓰지 않음
#  ~/.modviz/practice.json  {멤버 경로: {code, brief, ctx, guides:[{at,text,code}], level, ts}}
# ════════════════════════════════════════════════════════════════════
PRACTICE_MAX = 100             # 기억할 실습(멤버) 수 — 넘으면 오래 안 연 것부터
PRACTICE_CODE_MAX = 200_000    # 실습 코드 한 개 최대 글자
_PRACTICE_LOCK = threading.RLock()
PRACTICE_LEVELS = {"beginner": "입문 — 함수·클래스 정도만 아는 학생. 용어는 처음 나올 때 풀어서, 한 번에 한 가지씩",
                   "intermediate": "중급 — 파이썬에 익숙한 개발자. 문법 설명은 빼고 설계·연계·함정 중심으로"}

PRACTICE_BRIEF = """너는 학생이 `{title}`을(를) 직접 코드로 써 보며 익히도록 돕는 코딩 코치다.
위 소스 맥락(시그니처·docstring·소스)을 근거로 쓰고, 맥락에 없는 내용은 추측이라고 밝힌다. 학생 수준: {level}
아래 제목을 그대로(## 제목) 이 순서로 쓴다.

## 이걸로 무엇을 만들 수 있나
이 멤버로 만들 수 있는 결과물 2~3가지와, 실행하면 나오는 결과(출력 예시).

## 현업에서는 이렇게 쓴다
실제 업무·프로젝트에서 자주 쓰는 방식 2~3가지와 그렇게 쓰는 이유.

## 인자: 어떤 타입을 넣어야 하나
표(매개변수 | 넣을 타입 | 예시 값 | 왜 그 타입인가). 잘못된 타입·값을 넣으면 무슨 일이 나는지.

## 반환값: 무엇이 돌아오나
반환 타입과 그 이유, 받은 값을 다음 코드에서 어떻게 이어서 쓰는지.

## 반복문·조건문은 이렇게
이 멤버를 쓸 때 반복문·조건문을 어디에, 왜, 어떤 모양으로 두면 좋은지 — 짧은 코드 조각과 함께.

## 함께 쓰는 함수
앞뒤로 같이 쓰는 함수·메서드와 연결 순서 (예: A로 준비 → 이 멤버 → B로 결과 처리)와 짧은 예시.

## 자주 나는 오류와 버그
오류 이름과 메시지 예, 어디서 왜 나는지, 고치는 법. 오류는 안 나지만 결과가 틀리는 버그도.

## 실습 과제
학생이 직접 짤 과제 하나를 단계 3~5개로 (단계마다 무엇을, 왜). 정답 코드는 쓰지 않는다.

## 시작 코드
```python 블록 하나만: 필요한 import, 함수·변수 틀, 단계마다 `# TODO 1: …` 주석. TODO 자리는 pass나 빈 값으로 두어 그대로 실행해도 오류가 나지 않게. 20~40줄.
"""

PRACTICE_GUIDE = """너는 학생 옆에서 코드를 읽어 주는 코딩 코치다. 학생은 `{title}`을(를) 익히려고 아래 과제를 직접 짜는 중이다.
정답 전체 코드를 써 주지 말고, 학생이 다음 한 걸음을 스스로 쓰게 이끈다. 줄을 가리킬 때는 L12처럼 쓴다. 학생 수준: {level}

[과제]
{task}

[학생 코드 — 줄 번호 붙음, 커서는 L{cursor}]
{code}

[마지막 실행 결과]
{run}

아래 제목을 그대로(## 제목) 이 순서로, 짧고 구체적으로 쓴다.
## 지금 상태
지금 코드가 하는 일과 과제 중 어디까지 왔는지 (✅ 된 단계 / ⬜ 남은 단계).
## 다음에 할 일
바로 다음에 쓸 것 1~2가지와 왜 필요한지. 필요하면 3줄 이하의 힌트 조각만.
## 부족하거나 틀린 부분
인자 타입·반환값·반복문·조건문·함께 쓰는 함수 관점에서 고칠 곳과 이유 (줄 번호). 없으면 '없음'.
## 오류·버그
실행 결과에 오류가 있으면: 무슨 오류인지, 어느 줄에서 왜 났는지, 어떻게 고치는지. 오류가 없거나 실행 전이면 실행하면 날 수 있는 버그를 미리 짚는다.
## 스스로 확인해 보기
학생이 실행해서 확인할 것 하나.
"""

PRACTICE_ASK = """너는 학생 옆에서 코드를 읽어 주는 코딩 코치다. 학생은 `{title}`을(를) 익히려고 아래 과제를 짜는 중이고, 방금 받은 가이드에 대해 질문했다.
학생 수준: {level}

[과제]
{task}

[지금 학생 코드 — 줄 번호 붙음]
{code}

[방금 준 가이드]
{guide}

[앞서 주고받은 질문]
{qa}

[학생 질문]
{question}

규칙:
- 질문에 바로, 구체적으로 답한다. 학생 코드의 줄을 가리킬 때는 L12처럼 쓴다.
- 개념 설명과 5줄 이하의 짧은 예시 코드는 괜찮지만, 과제 전체의 정답 코드는 쓰지 않는다.
  학생이 정답을 보여 달라고 하면 먼저 한 단계 더 구체적인 힌트로 이끌고, 그래도 막히면 막힌 부분의 핵심 몇 줄만 보여 준다.
- 질문이 오류에 관한 것이면 무슨 오류인지·왜 났는지·어떻게 고치는지 순서로.
"""

# 실행 전에 알릴 코드 (파일 삭제·프로그램 실행·네트워크·장비 통신 등) — 실제로 실행되므로
PRACTICE_RISKS = [
    (r"\b(os\.(remove|unlink|rmdir|removedirs|rename|replace)|shutil\.(rmtree|move|copy\w*))\s*\(", "파일·폴더를 지우거나 옮깁니다"),
    (r"\.(unlink|rmdir|write_text|write_bytes)\s*\(", "파일을 지우거나 덮어씁니다"),
    (r"open\s*\([^)]*['\"][wax]b?\+?['\"]", "파일을 새로 쓰거나 덮어씁니다"),
    (r"\b(subprocess\.|os\.system|os\.popen|os\.exec\w*|os\.spawn\w*)", "다른 프로그램을 실행합니다"),
    (r"\b(socket\.|requests\.(post|put|delete|patch)|urllib\.request\.urlopen|smtplib|ftplib|paramiko)", "네트워크로 보내거나 받습니다"),
    (r"\b(pymcprotocol|pymodbus|serial\.Serial|snap7|opcua|pyads)", "장비(PLC·시리얼)와 통신합니다"),
]


FIELDS_MAX = 400                # 항목 뜻 풀이 캐시 (멤버·제목·항목 이름 묶음마다 하나)
_FIELDS_LOCK = threading.RLock()


def _fields_file():
    return CONFIG_DIR / "ai_fields.json"


def fields_all():
    try:
        d = json.loads(_fields_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def fields_put(key, desc):
    with _FIELDS_LOCK:
        d = fields_all()
        d[key] = {"desc": desc, "ts": time.time()}
        for k in sorted(d, key=lambda k: d[k].get("ts", 0))[:max(0, len(d) - FIELDS_MAX)]:
            d.pop(k, None)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _fields_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _fields_file())


FIELDS_LINE = re.compile(r"^[\s\-*•`]*([A-Za-z_][\w.\[\]]*)`?\s*(?:\*\*)?\s*[:：]\s*(.+?)\s*$")


def fields_parse(text, names):
    """AI 답 'q: 관절 위치…' 줄들 → {이름: 설명} (주어진 이름만)"""
    want, out = set(names), {}
    for ln in (text or "").splitlines():
        m = FIELDS_LINE.match(ln)
        if m and m.group(1) in want and m.group(1) not in out:
            out[m.group(1)] = m.group(2).strip().strip("*").strip()
    return out


def fields_ask(qualname, term, rows, level):
    items = "\n".join(f"- {n}" + (f" {op} {v}" if v else "") + (f"  (아래: {', '.join(sub[:8])})" if sub else "") for n, op, v, sub in rows)
    return (f"아래는 `{qualname}`의 설명(docstring)에서 '{term}' 아래 한 줄에 하나씩 적힌 항목들이다.\n"
            f"위 소스·문서 맥락을 근거로 각 항목이 무엇을 뜻하는지 {AI_LEVELS.get(level, '입문')} 학생이 알아듣게 한국어 한 줄(40자 안팎)로 설명해. "
            "단위나 값의 모양(예: 관절 6개 → 길이 6 리스트)을 알 수 있으면 함께 쓰고, 소스에 근거가 없고 이름만 보고 짐작한 것이면 문장 끝에 '(추정)'을 붙여.\n"
            "형식: 주어진 순서대로 한 줄에 하나씩 `이름: 설명` 만 쓴다. 머리말·마크다운·빈 줄 없이.\n\n항목:\n" + items)


def _practice_file():
    return CONFIG_DIR / "practice.json"


def practice_all():
    try:
        d = json.loads(_practice_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def practice_edit(fn):
    with _PRACTICE_LOCK:
        d = practice_all()
        r = fn(d)
        if len(d) > PRACTICE_MAX:
            for k in sorted(d, key=lambda k: d[k].get("ts", 0))[:len(d) - PRACTICE_MAX]:
                d.pop(k, None)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _practice_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _practice_file())
        return r


def practice_task(brief):
    """실습 가이드에서 '## 실습 과제' 부분만 (Ctrl+/ 가이드에 넘길 과제)"""
    m = re.search(r"^##\s*실습 과제\s*\n(.*?)(?=^##\s|\Z)", brief or "", re.S | re.M)
    return (m.group(1).strip() if m else (brief or "").strip())[:3000] or "(아직 과제가 없음 — 학생이 이 멤버를 자유롭게 써 보는 중)"


def practice_risks(code):
    out = []
    for i, line in enumerate((code or "").split("\n"), 1):
        if line.lstrip().startswith("#"):
            continue
        for pat, why in PRACTICE_RISKS:
            if re.search(pat, line):
                out.append(f"L{i}: {why} — {line.strip()[:80]}")
                break
    return out[:20]



def _hist_summary(e):
    d = {k: e.get(k) for k in HIST_SUMMARY}
    d["nqa"] = len(e.get("qa") or [])
    return d


def update_config(fn):
    """설정 파일을 새로 읽어 fn(cfg)로 고친 뒤 저장. 이 파일은 Code Tutor와 같이 쓰므로
    (AI 공급자·키 출처·모델, 가상환경 목록) 메모리에 들고 있던 옛 내용으로 덮어쓰지 않게 한다."""
    with _CFG_LOCK:
        cfg = load_config()
        fn(cfg)
        save_config(cfg)
        return cfg


def _http(url, data=None, headers=None, timeout=30, method=None):
    body = json.dumps(data).encode() if data is not None else None
    h = {"Content-Type": "application/json", "User-Agent": "ModViz/2"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            pass
        msg = raw[:400]
        try:
            j = json.loads(raw)
            err = j.get("error", j)
            if isinstance(err, dict):
                msg = err.get("message") or err.get("error") or json.dumps(err, ensure_ascii=False)
            elif isinstance(err, str):
                msg = err
            elif isinstance(j.get("message"), str):
                msg = j["message"]
        except Exception:
            pass
        if e.code == 429 and re.search(r"limit:\s*0\b", msg):
            mm = re.search(r"model:\s*([\w.\-]+)", msg)
            raise AIError(f"HTTP 429: 이 모델{f'({mm.group(1)})' if mm else ''}은 현재 요금제(무료 등급)에서 사용할 수 없습니다 — 한도가 0입니다.\n"
                          "모델 입력칸에서 다른 모델(예: 이름에 flash가 들어간 모델)을 고르세요. "
                          "결제를 연결한 키라면 Google AI Studio의 사용량 페이지에서 한도를 확인하세요.") from None
        retry = re.search(r"retry in ([\d.]+)s", msg)
        hint = {401: "API 키가 올바른지 확인하세요.", 403: "이 키로 접근 권한이 없습니다.",
                404: "모델 이름이나 서버 주소를 확인하세요.",
                429: (f"요청 한도를 잠시 초과했습니다. {float(retry.group(1)):.0f}초 뒤 다시 시도하세요." if retry
                      else "요청 한도 또는 잔액을 초과했습니다. 잠시 후 다시 시도하세요."),
                529: "서버가 과부하 상태입니다. 잠시 후 다시 시도하세요."}.get(e.code, "")
        if e.code in BUSY_CODES:
            raise AIBusy(e.code, f"HTTP {e.code}: {msg}") from None
        raise AIError(f"HTTP {e.code}: {msg}" + (f"\n{hint}" if hint else "")) from None
    except urllib.error.URLError as e:
        raise AIError(f"서버에 연결할 수 없습니다 ({url.split('?')[0]}): {e.reason}") from None


def _sse(resp):
    for raw in resp:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("data:"):
            yield line[5:].strip()


def stream_openai(base, key, model, system, user, opts=None):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {"model": model, "stream": True,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]}
    with _http(base.rstrip("/") + "/chat/completions", body, headers, timeout=600) as r:
        for data in _sse(r):
            if data == "[DONE]":
                break
            d = json.loads(data)
            if d.get("error"):
                e = d["error"]
                raise AIError(e.get("message") if isinstance(e, dict) else str(e))
            ch = d.get("choices") or []
            if ch:
                c = (ch[0].get("delta") or {}).get("content")
                if c:
                    yield c


def stream_anthropic(base, key, model, system, user, opts=None):
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    body = {"model": model, "max_tokens": 4096, "system": system, "stream": True,
            "messages": [{"role": "user", "content": user}]}
    with _http(base.rstrip("/") + "/messages", body, headers, timeout=600) as r:
        for data in _sse(r):
            d = json.loads(data)
            t = d.get("type")
            if t == "content_block_delta" and d.get("delta", {}).get("type") == "text_delta":
                yield d["delta"]["text"]
            elif t == "error":
                raise AIError(d.get("error", {}).get("message", "알 수 없는 오류"))
            elif t == "message_stop":
                break


def stream_gemini(base, key, model, system, user, opts=None):
    url = f"{base.rstrip('/')}/models/{urllib.parse.quote(model)}:streamGenerateContent?alt=sse"
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}]}
    with _http(url, body, {"x-goog-api-key": key}, timeout=600) as r:
        for data in _sse(r):
            d = json.loads(data)
            if d.get("error"):
                raise AIError(d["error"].get("message", "알 수 없는 오류"))
            for cand in d.get("candidates") or []:
                for part in (cand.get("content") or {}).get("parts") or []:
                    if part.get("text") and not part.get("thought"):
                        yield part["text"]


def stream_ollama(base, key, model, system, user, opts=None):
    body = {"model": model, "stream": True, "options": dict(opts or {}),
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]}
    with _http(base.rstrip("/") + "/api/chat", body, timeout=900) as r:
        for line in r:
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("error"):
                raise AIError(d["error"])
            c = (d.get("message") or {}).get("content")
            if c:
                yield c
            if d.get("done"):
                break


# 텍스트 해설에 쓸 수 없거나 무료 등급에서 막힌 특수 모델
GEMINI_SKIP = ("embedding", "aqa", "imagen", "veo", "tts", "computer-use", "image", "native-audio",
               "live", "robotics", "learnlm", "nano-banana", "lyria", "gemini-exp")


def _gemini_rank(name):
    """정식 버전 → 미리보기, flash → flash-lite → pro → 기타 → gemma, 최신 버전 우선"""
    n = name.lower()
    m = re.match(r"gemini-(\d+(?:\.\d+)?)", n)
    ver = float(m.group(1)) if m else 0.0
    preview = any(t in n for t in ("preview", "exp"))
    if n.startswith("gemma"):
        tier = 4
    elif "flash" in n and "lite" not in n:
        tier = 0
    elif "lite" in n:
        tier = 1
    elif "pro" in n:
        tier = 2
    else:
        tier = 3
    return (preview, tier, -ver, "latest" in n, n)


STREAMERS = {"openai": stream_openai, "compat": stream_openai, "openrouter": stream_openai, "anthropic": stream_anthropic,
             "gemini": stream_gemini, "ollama": stream_ollama}


def list_models(pid, base, key):
    base = base.rstrip("/")
    if pid == "openrouter":   # 키 없이 받는다. 무료(:free) 먼저, 글을 내는 모델만
        with _http(base + "/models", None, {}, timeout=15) as r:
            data = json.load(r).get("data", [])
        data = [m for m in data if "text" in ((m.get("architecture") or {}).get("output_modalities") or ["text"])]
        free = lambda m: str((m.get("pricing") or {}).get("prompt")) in ("0", "0.0")
        return [m["id"] for m in sorted(data, key=lambda m: (not free(m), m["id"]))]
    if pid in ("openai", "compat"):
        with _http(base + "/models", None, {"Authorization": f"Bearer {key}"} if key else {},
                   timeout=15) as r:
            data = json.load(r).get("data", [])
        data.sort(key=lambda m: -(m.get("created") or 0))
        ids = [m["id"] for m in data if "id" in m]
        if pid == "openai":
            ids = [i for i in ids if not any(s in i for s in OPENAI_SKIP)]
        return ids
    if pid == "anthropic":
        with _http(base + "/models?limit=100", None,
                   {"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=15) as r:
            return [m["id"] for m in json.load(r).get("data", [])]
    if pid == "gemini":
        with _http(base + "/models?pageSize=1000", None, {"x-goog-api-key": key}, timeout=15) as r:
            ms = json.load(r).get("models", [])
        out = [m["name"].split("/", 1)[-1] for m in ms
               if "generateContent" in (m.get("supportedGenerationMethods") or [])]
        out = [n for n in out if not any(t in n.lower() for t in GEMINI_SKIP)]
        return sorted(out, key=_gemini_rank)
    if pid == "ollama":
        with _http(base + "/api/tags", None, timeout=6) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    return []


SYSTEM_PROMPT = """너는 파이썬을 가르치는 친절하고 꼼꼼한 강사다. 학생이 자기 컴퓨터에 설치된 라이브러리를 이해하고, 직접 코드에 활용할 수 있게 돕는다.

원칙
1. 정보를 나열하지 말고 '왜 있는지, 언제 쓰는지, 어떻게 쓰는지'를 설명한다. 목록보다 이어지는 문장으로 풀어 쓰고, 목록은 꼭 필요할 때만 쓴다.
2. 함께 주는 분석 정보(시그니처, docstring, 소스 코드, 사용 관계)를 근거로 한다. 소스 코드가 있으면 직접 읽고 실제 동작을 파악해서 설명한다. 근거 없이 추측한 문장 끝에는 '(추정)'을 붙인다.
3. 메서드나 함수를 하나씩 나열하지 말고, 하는 일이 비슷한 것끼리 묶어서 묶음마다 역할을 설명한다.
4. 자연스러운 한국어 문장으로 쓴다. 영어 단어에 한국어 조사나 어미를 붙인 혼용체('calling하는', 'getting하는', 'Pass', 'implementing하는')는 쓰지 않는다. 함수·클래스 이름 같은 코드 이름만 `백틱`으로 원래대로 쓴다.
5. 제목은 ## 로 쓰고, 코드는 ```python 블록에 넣고, 코드의 각 줄에는 한국어 주석을 단다.
6. 서론과 맺음말 없이 바로 본론을 쓴다.

좋은 설명의 말투 예시 (collections.Counter)
## 한마디로
`Counter`는 '개수 세기 전용 사전'입니다. 투표함에서 표를 한 장씩 꺼내 후보별로 바를 정(正) 자를 긋는 일을 대신 해 준다고 생각하면 됩니다.
## 언제 쓰면 좋을까
로그에서 가장 자주 나온 오류를 찾고 싶을 때처럼 '무엇이 몇 번 나왔는지'가 궁금하면 `Counter(오류목록).most_common(3)` 한 줄로 끝납니다. 반대로 순서나 시간 정보까지 필요하다면 리스트나 딕셔너리를 직접 쓰는 편이 낫습니다."""

AI_STYLES = {"learn": "학습 가이드", "brief": "간단 요약", "ref": "API 레퍼런스"}
AI_LEVELS = {"beginner": "입문", "intermediate": "중급"}
_LEVEL_TEXT = {
    "beginner": "독자는 함수와 클래스 정도만 아는 파이썬 입문자다. 전문 용어는 처음 나올 때 쉬운 말로 풀고, 일상적인 비유를 적극적으로 쓴다.",
    "intermediate": "독자는 파이썬에 익숙한 개발자다. 기초 문법 설명은 생략하고 설계 의도, 다른 구성요소와의 관계, 실전 활용 패턴과 주의점에 집중한다.",
}


def build_ask(style, level, kind, title):
    who = f"`{title}`"
    lv = _LEVEL_TEXT[level]
    if style == "brief":
        return (f"{lv}\n위 정보를 바탕으로 {who}을(를) 짧게 정리해줘. 아래 제목을 그대로 써.\n"
                "## 한 줄 요약\n## 무엇에 쓰나 (2~3문장)\n## 핵심 구성요소 (| 이름 | 하는 일 | 표, 5개 이내)\n## 예시 코드 (1개, 각 줄에 주석)")
    if style == "ref":
        return (f"{lv}\n위 정보를 바탕으로 {who}의 API 레퍼런스를 만들어줘. 아래 제목을 그대로 써.\n"
                "## 개요\n## 시그니처와 매개변수 (| 이름 | 타입 | 기본값 | 의미 | 표)\n## 반환값과 예외\n"
                + ("## 구성요소 (| 이름 | 종류 | 하는 일 | 표)\n" if kind == "module" else "")
                + ("## 메서드 (| 메서드 | 하는 일 | 표)\n" if kind in ("class", "exception") else "")
                + "## 예시")
    if kind == "module":
        return (f"{lv}\n위 정보를 바탕으로 학생이 이 모듈을 공부하고 직접 써 볼 수 있는 교재를 써줘. "
                "아래 제목과 순서를 그대로 쓰고, 각 제목 아래 안내를 따라 써.\n\n"
                "## 한마디로\n이 모듈이 무엇인지 비유를 하나 들어 2~3문장으로.\n\n"
                "## 이 모듈이 해결하는 문제\n이 모듈이 없으면 무엇이 번거로운지, 이 모듈이 그것을 어떻게 덜어 주는지. "
                "상위 패키지와 다른 모듈들 사이에서 이 모듈이 맡은 몫도 설명.\n\n"
                "## 구성요소 지도\n클래스와 함수를 하는 일이 비슷한 것끼리 3~5개 묶음으로 나누고, 묶음마다 대표 구성요소와 역할을 문장으로. "
                "구성요소끼리 어떻게 함께 쓰이는지(무엇이 무엇을 만들고 부르는지)도.\n\n"
                "## 언제 쓰면 좋을까\n구체적인 상황 3가지를 '이럴 때 → 이렇게 쓴다' 형식으로. 쓰지 않는 게 나은 경우도 1가지.\n\n"
                "## 어디서부터 공부할까\n처음 볼 구성요소 3개를 순서대로, 왜 그 순서인지와 함께.\n\n"
                "## 따라 해보기\n가장 기본적인 사용 흐름을 처음부터 끝까지 이어지는 예제 코드 하나로. 각 줄에 한국어 주석. "
                "실제 시그니처만 쓰고, 값을 알 수 없는 인자에는 그럴듯한 값을 넣고 주석에 '(예시값)'이라고 표시.\n\n"
                "## 스스로 해보기\n쉬운 것부터 연습 과제 3개. 과제마다 힌트 한 줄.\n\n"
                "## 자주 하는 실수\n2~3개와 피하는 방법.")
    noun = {"class": "클래스", "exception": "예외", "method": "메서드", "function": "함수",
            "property": "프로퍼티", "data": "값"}.get(kind, "구성요소")
    role_hint = ("메서드를 하나씩 나열하지 말고 하는 일이 비슷한 메서드끼리 묶어서 설명하고, " if kind in ("class", "exception") else "")
    return (f"{lv}\n위 정보를 바탕으로 학생이 이 {noun}를 이해하고 직접 활용할 수 있도록 교재처럼 설명해줘. "
            "아래 제목과 순서를 그대로 쓰고, 각 제목 아래 안내를 따라 써.\n\n"
            "## 한마디로\n무엇인지 비유를 하나 들어 2~3문장으로.\n\n"
            f"## 라이브러리 안에서의 역할\n왜 존재하는지, 어떤 문제를 해결하는지. {role_hint}"
            "'이것을 사용하는 곳'과 '내부에서 사용하는 구성요소' 정보를 근거로 누가 이것을 부르고 이것은 무엇에 기대는지 흐름으로 설명.\n\n"
            "## 동작 원리\n소스 코드를 읽고, 호출하면 내부에서 어떤 순서로 무슨 일이 일어나는지 단계별로 쉽게.\n\n"
            "## 언제 쓰면 좋을까\n구체적인 상황 3가지를 '이럴 때 → 이렇게 쓴다' 형식으로. 쓰지 않는 게 나은 경우나 대안도 1가지.\n\n"
            "## 꼭 알아야 할 개념\n처음 보는 사람이 막힐 용어나 매개변수 2~4개를 쉬운 말로 풀이.\n\n"
            "## 따라 해보기\n기본 사용 흐름을 이어지는 예제 코드 하나로. 각 줄에 한국어 주석. 실제 시그니처만 쓰고, "
            "값을 알 수 없는 인자에는 그럴듯한 값을 넣고 주석에 '(예시값)'이라고 표시.\n\n"
            "## 스스로 해보기\n쉬운 것부터 연습 과제 3개. 과제마다 힌트 한 줄.\n\n"
            "## 자주 하는 실수\n2~3개와 피하는 방법.")


def build_follow(level, title, follow):
    """해설을 읽은 학생의 후속 질문용 요청. follow = {base: 앞선 해설, qa: [{q, a}], q: 새 질문}"""
    L = [f"[앞서 학생에게 보여 준 `{title}` 해설]\n{follow.get('base', '')[:12000]}"]
    for x in (follow.get("qa") or [])[-4:]:
        L.append(f"[학생의 이전 질문]\n{x.get('q', '')}\n[너의 이전 답변]\n{x.get('a', '')[:4000]}")
    L.append(f"{_LEVEL_TEXT[level]}\n위 해설을 읽은 학생이 질문했다. 해설을 처음부터 다시 쓰지 말고 질문에만 답해줘. "
             "필요하면 짧은 예제 코드(각 줄에 한국어 주석)를 곁들이고, 소스와 시그니처에 근거해 답하고 모르는 것은 모른다고 말해.\n"
             f"학생의 질문: {follow.get('q', '').strip()}")
    return "\n\n".join(L)


def prompt_sig(obj, fallback=""):
    """프롬프트용 시그니처: _로 시작하는 내부용 기본값 인자를 뺀다."""
    try:
        sig = inspect.signature(obj)
    except Exception:
        return (fallback or "")[:200]
    ps = [p for p in sig.parameters.values() if not (p.name.startswith("_") and p.default is not P.empty)]
    try:
        return str(sig.replace(parameters=ps)).replace("\n", " ")[:200]
    except Exception:
        return (fallback or "")[:200]


def _refs(node, name):
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id == name:
            return True
        if isinstance(n, ast.Attribute) and n.attr == name:
            return True
    return False


def source_excerpt(obj, limit=6000):
    try:
        src = textwrap.dedent(inspect.getsource(obj))
    except Exception:
        return ""
    if len(src) <= limit:
        return src.rstrip()
    cut = src[:limit]
    cut = cut[:cut.rfind("\n")]
    return cut.rstrip() + f"\n# … (이하 {len(src) - len(cut):,}자 생략)"


def ollama_ctx(system, prompt):
    need = (len(system) + len(prompt)) // 2 + 3500
    for n in (4096, 8192, 12288, 16384, 24576, 32768):
        if n >= need:
            return n
    return 32768


# ════════════════════════════════════════════════════════════════════
#  분석 엔진
# ════════════════════════════════════════════════════════════════════
KNOWN_RETURNS = {  # 반환 타입 표기가 없는 C 함수들
    "sqlite3.connect": "sqlite3.Connection", "sqlite3.Connection.cursor": "sqlite3.Cursor",
    "sqlite3.Connection.execute": "sqlite3.Cursor", "sqlite3.Cursor.execute": "sqlite3.Cursor",
    "builtins.open": "io.TextIOWrapper", "io.open": "io.TextIOWrapper", "re.compile": "re.Pattern",
    "re.match": "re.Match", "re.search": "re.Match", "re.fullmatch": "re.Match", "re.Pattern.match": "re.Match",
    "re.Pattern.search": "re.Match", "re.Pattern.fullmatch": "re.Match", "socket.create_connection": "socket.socket",
    "socket.socket.accept": "builtins.tuple", "datetime.datetime.now": "datetime.datetime",
    "subprocess.run": "subprocess.CompletedProcess", "subprocess.Popen": "subprocess.Popen",
    "threading.current_thread": "threading.Thread", "pathlib.Path.open": "io.TextIOWrapper",
}


def _resolve_dotted(d):
    mod, _, rest = d.partition(".")
    o = importlib.import_module(mod)
    for a in rest.split(".") if rest else []:
        o = getattr(o, a)
    return o


DOC_RET_SKIP = {"a", "an", "the", "instance", "instances", "object", "objects", "of", "or", "and", "with", "for", "that", "this",
                "which", "new", "if", "is", "are", "be", "to", "in", "on", "by", "as", "it", "its", "one", "each", "returns", "return"}


def doc_return_type(fn):
    """docstring의 반환 설명에서 클래스 찾기 — Google('Returns:\n  A `keras.Model` instance.'), NumPy('Returns\n---\nout : ndarray'),
    Sphinx(':rtype: pandas.DataFrame'), 그리고 Keras 3처럼 'A model instance.'(소문자)·'A Model instance.'·'A Keras model instance.'.
    백틱 안 이름 → 'x : 타입' → 점이 든 이름·대문자 이름 → 소문자 낱말 순으로, 그 함수의 모듈·맨 위 패키지(keras)·내장에서
    실제 클래스로 풀리는 첫 것 (소문자는 대소문자 무시: model → keras.Model)"""
    doc = inspect.getdoc(fn) or ""
    m = re.search(r"^:r(?:eturn)?type:\s*(.+)$", doc, re.M)
    sec = m.group(1) if m else ""
    if not sec:
        m = re.search(r"^(?:Returns?|Yields?)\s*:?\s*\n(?:\s*-{3,}\s*\n)?(.*?)(?:\n\s*\n|\n\S[^\n]*:\s*\n|\Z)", doc, re.S | re.M)
        sec = m.group(1) if m else ""
    if not sec:
        return None
    cands = re.findall(r"`+~?([\w.]+)`+", sec)
    cands += re.findall(r"^\s*\w+\s*:\s*([\w.]+)", sec, re.M)
    cands += re.findall(r"\b([A-Za-z_][\w]*\.[\w.]*[A-Za-z_]\w*|[A-Z][A-Za-z0-9_]+)\b", sec)
    cands += [w for w in re.findall(r"\b([a-z][a-z0-9_]{2,})\b", sec) if w not in DOC_RET_SKIP]
    modname = getattr(fn, "__module__", "") or ""
    home = sys.modules.get(modname)
    top = sys.modules.get(modname.split(".")[0]) if modname else None
    spaces = [x for x in (home, top, importlib.import_module("builtins")) if x is not None]
    is_cls = lambda t: isinstance(t, type) and t is not type(None)

    def resolve(c):
        if "." in c:
            for d in (c, f"{modname.split('.')[0]}.{c}"):
                try:
                    t = _resolve_dotted(d)
                    if is_cls(t):
                        return t
                except Exception:
                    pass
            return None
        for ns in spaces:
            t = getattr(ns, c, None)
            if is_cls(t):
                return t
        if c.islower():                                 # 'model' → Model (그 모듈·맨 위 패키지에서 대소문자 무시)
            for ns in spaces[:2]:
                for k in dir(ns):
                    if k.lower() == c and is_cls(getattr(ns, k, None)):
                        return getattr(ns, k)
        return None
    for c in dict.fromkeys(cands):
        t = resolve(c)
        if t is not None:
            return t
    return None


def resolve_typevar(tv, owner):
    """제네릭 타입 변수 T → owner 클래스가 상속할 때 정한 실제 타입 (class C(Mixin[ModbusPDU]) → ModbusPDU), 모르면 None"""
    import typing
    if not isinstance(owner, type):
        return None
    for c in owner.__mro__:
        for base in getattr(c, "__orig_bases__", ()) or ():
            origin, args = typing.get_origin(base), typing.get_args(base)
            params = getattr(origin, "__parameters__", ()) or ()
            if tv in params and len(args) == len(params):
                got = args[params.index(tv)]
                return resolve_typevar(got, owner) if isinstance(got, typing.TypeVar) and got is not tv else got
    return None


class InstAttr:
    """클래스 속성이 아니라 메서드 안에서 self.이름 = … 으로 만드는 인스턴스 속성 (lookup에서 pydantic 필드처럼 보여 줌)"""
    def __init__(self, cls, name, method, value, ann, file, line, fn):
        self.cls, self.name, self.method, self.value, self.annotation, self.fn = cls, name, method, value, ann or "표기 없음", fn
        self.description = f"{cls.__qualname__}.{method}()에서 만드는 인스턴스 속성 — self.{name} = {value}"
        self.note = "인스턴스 속성"
        self.loc = {"file": file, "line": line} if file else None

    def __repr__(self):
        return f"self.{self.name} = {self.value}"


_INST_CACHE = {}


def instance_attr(cls, name):
    """cls(와 부모 클래스)의 메서드 소스에서 self.name = … 를 찾는다 (__init__ 먼저) → InstAttr | None"""
    key = (cls, name)
    if key in _INST_CACHE:
        return _INST_CACHE[key]
    found = None
    for c in getattr(cls, "__mro__", ())[:-1]:
        if c.__module__ == "builtins":
            continue
        fns = [(k, v) for k, v in vars(c).items() if inspect.isfunction(unwrapped(v))]
        fns.sort(key=lambda kv: kv[0] != "__init__")
        for mname, fn in fns:
            fn = unwrapped(fn)
            try:
                lines, start = inspect.getsourcelines(fn)
                tree = ast.parse(textwrap.dedent("".join(lines)))
            except Exception:
                continue
            for n in ast.walk(tree):
                tg = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AnnAssign, ast.AugAssign)) else []
                for t in tg:
                    if isinstance(t, ast.Attribute) and t.attr == name and isinstance(t.value, ast.Name) and t.value.id == "self":
                        ann = ast.unparse(n.annotation) if isinstance(n, ast.AnnAssign) and hasattr(ast, "unparse") else ""
                        val = ast.unparse(n.value)[:120] if getattr(n, "value", None) is not None and hasattr(ast, "unparse") else "…"
                        try:
                            f = inspect.getsourcefile(fn)
                        except Exception:
                            f = None
                        found = InstAttr(c, name, mname, val, ann, f, start + n.lineno - 1, fn)
                        break
                if found:
                    break
            if found:
                break
        if found:
            break
    _INST_CACHE[key] = found
    return found


SELF_RE = re.compile(r"\s*(?:typing(?:_extensions)?\.)?Self\s*(?:\|\s*None\s*)?")


def return_type(fn, owner=None):
    """호출 결과의 타입: 클래스면 그 클래스, 함수면 반환 타입 표기 → 알려진 표.
    owner: 메서드를 꺼낸 클래스 — '-> Self'(pandas DataFrame.fillna 등)면 그 클래스"""
    if isinstance(fn, type):
        return fn
    raw = getattr(unwrapped(fn), "__annotations__", None)
    raw = raw.get("return") if isinstance(raw, dict) else None
    if raw is not None and SELF_RE.fullmatch(raw if isinstance(raw, str) else repr(raw)):
        oc = owner if isinstance(owner, type) else getattr(fn, "__objclass__", None)
        if isinstance(oc, type):
            return oc
    q = f"{getattr(fn, '__module__', '') or ''}.{getattr(fn, '__qualname__', '')}"
    oname = getattr(getattr(fn, "__objclass__", None), "__qualname__", None)     # (owner 인자를 덮어쓰지 않게 다른 이름)
    cands = [q]
    if oname:
        cands.append(f"{getattr(fn.__objclass__, '__module__', '')}.{oname}.{fn.__name__}")
    for c in cands:
        for k, v in KNOWN_RETURNS.items():
            if c == k or c.endswith("." + k.split(".", 1)[-1]) and c.split(".")[0] in (k.split(".")[0], "_" + k.split(".")[0]):
                try:
                    return _resolve_dotted(v)
                except Exception:
                    pass
    ann = None
    try:
        import typing
        ann = typing.get_type_hints(fn).get("return")
    except Exception:
        try:
            ann = inspect.signature(fn).return_annotation
        except Exception:
            ann = None
    if isinstance(ann, str):                            # -> "T" 문자열 표기인데 그 이름이 타입 변수면
        g = getattr(unwrapped(fn), "__globals__", None) or {}
        tv = g.get(ann.strip())
        if type(tv).__name__ == "TypeVar":
            ann = tv
    if type(ann).__name__ == "TypeVar":                 # -> T (제네릭): 메서드를 꺼낸 클래스가 정한 실제 타입으로
        ann = resolve_typevar(ann, owner if isinstance(owner, type) else getattr(fn, "__objclass__", None))
        if ann is None:
            return doc_return_type(fn)
    if isinstance(ann, str):                            # -> "AIMessage" (from __future__ import annotations 등): 그 함수의 모듈에서 이름 풀기
        ann = _ann_from_str(ann, fn)
    if ann is None or ann is inspect.Signature.empty:
        return doc_return_type(fn)                      # 표기가 없으면 docstring의 Returns 부분
    return ann_class(ann)


def _ann_from_str(text, fn):
    """문자열 타입 표기 → 클래스 ('AIMessage', 'Optional[Foo]', 'pkg.Bar | None')"""
    names = [x for x in re.findall(r"[A-Za-z_][\w.]*", text) if x not in ("Optional", "Union", "None", "typing", "List", "Dict")]
    g = getattr(unwrapped(fn), "__globals__", None) or vars(sys.modules.get(getattr(fn, "__module__", "") or "") or object())
    for n in names:
        try:
            t = _resolve_dotted(n) if "." in n else g.get(n)
        except Exception:
            t = None
        if isinstance(t, type):
            return t
    return None


def ann_class(ann):
    """타입 표기 → 클래스 하나: Optional[X]/X | None → X, list[int] → list, str | list[...] → str"""
    import typing
    if ann is None or ann is inspect.Signature.empty:
        return None
    origin = typing.get_origin(ann)
    args = [a for a in typing.get_args(ann) if a is not type(None)]
    if origin is typing.Union or (origin is not None and type(origin).__name__ == "type" and origin.__name__ == "UnionType"):
        return ann_class(args[0]) if args else None     # Optional[X] / X | None / str | list → 앞의 것
    if isinstance(origin, type):
        return origin                                   # list[int] → list
    return ann if isinstance(ann, type) else None


class Core:
    """모듈 분석 엔진 — ModViz 프로세스 안에서, 또는 가상환경의 파이썬(작업 프로세스)에서 실행된다."""
    def __init__(self):
        self._lock = threading.RLock()
        self._catalog = None
        self._cur: ModInfo | None = None
        self._reg = {}
        self._cls = {}
        self._cls_rev = {}
        self._n = 0
        self._pydoc = {}

    # ── 내부 도우미 ──────────────────────────────────────────────
    def _register(self, m: Member):
        with self._lock:
            self._n += 1
            m.id = f"m{self._n}"
            self._reg[m.id] = m
        return m

    def _cls_id(self, cls):
        with self._lock:
            k = id(cls)
            if k not in self._cls_rev:
                self._n += 1
                cid = f"c{self._n}"
                self._cls[cid] = cls
                self._cls_rev[k] = cid
            return self._cls_rev[k]

    def _node(self, m: Member):
        if not m.id:
            self._register(m)
        expandable = (m.kind in ("class", "exception") and inspect.isclass(m.obj)) or m.kind == "module"
        sig = m.sig if m.kind != "module" else ("패키지" if m.ispkg else "모듈")
        return {"id": m.id, "name": m.name, "qualname": m.qualname, "kind": m.kind,
                "label": KINDS.get(m.kind, m.kind), "sig": sig, "summary": m.summary,
                "external": m.external, "in_all": m.in_all, "ispkg": m.ispkg,
                "static": m.static_kind, "inherited": m.inherited_from, "inherited_mod": m.inherited_module,
                "expandable": expandable}

    def _get(self, mid) -> Member:
        m = self._reg.get(mid)
        if m is None:
            raise KeyError("항목을 찾을 수 없습니다. 모듈을 다시 열어보세요.")
        return m

    @staticmethod
    def _path_sig():
        """sys.path 폴더들의 수정 시각 — 패키지를 깔거나 지우면 site-packages 폴더 시각이 바뀐다"""
        sig = []
        for d in sys.path:
            try:
                sig.append((d, os.stat(d or ".").st_mtime_ns))
            except OSError:
                sig.append((d, 0))
        return tuple(sig)

    def stale(self):
        """목록을 읽은 뒤 패키지가 설치·삭제됐는지 (창을 켜 둔 채 uv add / pip install 한 경우)"""
        with self._lock:
            return self._catalog is not None and getattr(self, "_cat_sig", None) != self._path_sig()

    def _catalog_ready(self):
        with self._lock:
            if self.stale():                      # 환경 프로세스를 재사용하므로 그 사이 설치한 패키지가 안 보이던 것 → 다시 읽음
                importlib.invalidate_caches()
                self._catalog = None
            if self._catalog is None:
                sig = self._path_sig()
                self._catalog = Catalog()
                self._cat_sig = sig
            return self._catalog

    @staticmethod
    def _opts(o):
        o = o or {}
        return bool(o.get("private")), bool(o.get("reexport", True)), bool(o.get("inherited"))

    def _groups(self, members, submodules=()):
        groups = []
        for kind in GROUP_ORDER:
            items = list(submodules) if kind == "module" else \
                sorted([m for m in members if m.kind == kind], key=lambda m: (m.external, m.name.lower()))
            if items:
                groups.append({"kind": kind, "label": KINDS[kind],
                               "items": [self._node(m) for m in items]})
        return groups

    # ── 모듈 목록/로드 ───────────────────────────────────────────
    def scan(self, refresh=False):
        if refresh:
            importlib.invalidate_caches()
            with self._lock:
                self._catalog = None
        cat = self._catalog_ready()
        return {"rows": [list(r) for r in cat.rows], "python": platform.python_version(),
                "executable": sys.executable, "prefix": sys.prefix, "builtins": self._builtin_names()}

    def _builtin_names(self):
        """[[이름, 종류]] — min·sorted·str 같은 내장 함수·클래스 (이 환경의 파이썬 기준)"""
        b = importlib.import_module("builtins")
        out = []
        for n in sorted(dir(b), key=str.lower):
            if n.startswith("_"):
                continue
            try:
                out.append([n, classify(getattr(b, n))])
            except Exception:
                pass
        return out

    def load(self, name, opts=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("모듈 이름을 입력하세요.")
        priv, rex, _ = self._opts(opts)
        cat = self._catalog_ready()
        info = analyze(name, priv, rex, cat)
        with self._lock:
            self._cur = info
            self._reg.clear()
            self._cls.clear()
            self._cls_rev.clear()
        mod = info.mod
        f = getattr(mod, "__file__", None)
        if hasattr(mod, "__path__"):
            kind = "패키지"
        elif f and f.endswith(".py"):
            kind = "단일 모듈"
        elif f:
            kind = "확장 모듈 (컴파일됨)"
        else:
            kind = "빌트인 모듈"
        counts = {k: 0 for k in GROUP_ORDER}
        counts["module"] = len(info.submodules)
        for m in info.members:
            counts[m.kind] = counts.get(m.kind, 0) + 1

        def deps(names):
            return [{"text": r, "module": cat.dist2mod.get(norm(req_name(r)))} for r in names]

        groups = self._groups(info.members, info.submodules)
        return {
            "name": name, "version": info.version, "category": info.category, "kind": kind,
            "path": f or ", ".join(getattr(mod, "__path__", []) or []) or "",
            "dists": info.dists, "meta": [[k, v] for k, v in info.meta.items()],
            "doc": parse_docstring(safe_doc(mod)),
            "counts": counts, "n_external": sum(1 for m in info.members if m.external),
            "has_all": getattr(mod, "__all__", None) is not None,
            "groups": groups, "requires": deps(info.requires), "rdeps": deps(info.rdeps),
            "imports": info.imports[:120], "stats": [[k, v] for k, v in info.stats.items()],
            "captured": info.captured, "parent": name.rsplit(".", 1)[0] if "." in name else None,
        }

    def children(self, mid, opts=None):
        m = self._get(mid)
        priv, rex, inh = self._opts(opts)
        if m.kind in ("class", "exception"):
            cache = self.__dict__.setdefault("_cls_kids", {})   # 클래스별 멤버 목록 (상속 멤버를 MRO로 모으는 비용을 한 번만)
            key = (mid, priv, inh)
            if key not in cache:
                if len(cache) > 400:
                    cache.clear()
                cache[key] = [self._node(x) for x in class_members(m.obj, priv, inh, parent=m)]
            return cache[key]
        if m.kind == "module":
            try:
                with quiet():
                    mod = importlib.import_module(m.qualname)
                    mem, _ = module_members(mod, priv, rex)
                    subs = list_submodules(mod, priv)
            except BaseException as e:               # 직접 import하면 안 되는 모듈 (설정 스크립트, 상위 패키지가 불러 주는 확장 모듈 등)
                if isinstance(e, KeyboardInterrupt):
                    raise
                return self._static_children(m, priv, e)
            m.obj = mod
            m.summary = first_line(safe_doc(mod))
            mem.sort(key=lambda x: (GROUP_ORDER.index(x.kind), x.external, x.name.lower()))
            return [self._node(x) for x in subs + mem]
        return []

    def _static_children(self, m, priv, err):
        """import에 실패한 서브모듈 → 소스 파일을 읽어 멤버를 보여 주거나(.py), 안내만 (컴파일된 모듈)"""
        reason = f"{type(err).__name__}: {str(err).strip().splitlines()[0] if str(err).strip() else ''}"[:300]
        f, binary = find_module_file(m.qualname)
        parent = m.qualname.rpartition(".")[0]
        if f and not binary:
            mem, doc = static_members(f, m.qualname, priv)
            note = (f"이 모듈은 직접 import하면 오류가 납니다 ({reason}). 실행하지 않고 소스 파일을 읽어 보여 줍니다 — "
                    f"보통 {parent} 패키지가 내부에서 쓰는 파일입니다.")
            m.src = {"file": str(f), "line": 1, "end": None, "doc": doc, "note": note}
            m.summary = first_line(doc)
            mem.sort(key=lambda x: (GROUP_ORDER.index(x.kind), x.name.lower()))
            return [{"note": note, "kind": "src"}] + [self._node(x) for x in mem]
        note = (f"이 모듈은 직접 import할 수 없습니다 ({reason}). "
                + (f"컴파일된 확장 모듈이라 읽을 소스가 없습니다. " if binary else "")
                + f"보통 상위 패키지 {parent}를 통해 쓰므로 {parent}의 멤버를 보세요.")
        m.src = {"file": str(f) if f else "", "line": 1, "end": None, "doc": "", "note": note, "binary": True}
        return [{"note": note, "kind": "none"}]

    SEARCH_DEPTH = 6          # 하위 모듈 → 클래스 → 메서드 → 중첩 클래스 … 몇 단계까지
    SEARCH_SECONDS = 5.0      # 한 번에 찾는 시간 (넘으면 일부만 — 읽은 하위 목록은 기억해 두므로 다시 찾으면 더 깊이)
    SEARCH_MAX_HITS = 600

    def _search_kids(self, m, priv, rex, inh, cache):
        """검색용 자식 Member 목록 (기억해 둠) — 클래스는 멤버, 모듈은 하위 모듈 + 멤버 (import가 안 되면 소스 파일에서)"""
        k = (m.id, priv, rex, inh)
        if k in cache:
            return cache[k]
        out = []
        try:
            if m.kind in ("class", "exception") and inspect.isclass(m.obj):
                out = class_members(m.obj, priv, inh, parent=m)
            elif m.kind == "module":
                try:
                    mod = m.obj if inspect.ismodule(m.obj) else importlib.import_module(m.qualname)
                    mem, _ = module_members(mod, priv, rex)
                    out = list_submodules(mod, priv) + sorted(mem, key=lambda x: (GROUP_ORDER.index(x.kind), x.external, x.name.lower()))
                except BaseException as e:  # noqa: BLE001
                    if isinstance(e, KeyboardInterrupt):
                        raise
                    f, binary = find_module_file(m.qualname)
                    out = static_members(f, m.qualname, priv)[0] if f and not binary else []
        except Exception:
            out = []
        cache[k] = [self._register(x) if not x.id else x for x in out]
        return cache[k]

    def search(self, query, opts=None):
        """구조 탭 거르기: 하위 모듈·클래스 안쪽까지(SEARCH_DEPTH단계) 이름으로 찾기 — 얕은 곳부터(너비 우선), SEARCH_SECONDS초까지.
        반환: {맨 위 항목 id: [일치하거나 일치하는 것을 품은 자식 노드(그 아래는 'hits')]}, 다 못 찾았으면 '__partial': True"""
        q = (query or "").strip().lower()
        if not q or self._cur is None:
            return {}
        priv, rex, inh = self._opts(opts)
        cache = getattr(self, "_kid_cache", None)
        if cache is None or cache.get("_cur") is not self._cur:
            cache = self._kid_cache = {"_cur": self._cur}
        roots = [m for m in list(self._cur.submodules) + list(self._cur.members)
                 if m.id in self._reg and ((m.kind in ("class", "exception") and inspect.isclass(m.obj)) or m.kind == "module")]
        parent, seen, hits = {}, set(), []
        queue = collections.deque((m, 1) for m in roots)
        t0, partial = time.time(), False
        with quiet():
            while queue:
                if time.time() - t0 > self.SEARCH_SECONDS or len(hits) >= self.SEARCH_MAX_HITS:
                    partial = True
                    break
                m, depth = queue.popleft()
                key = id(m.obj) if m.obj is not None and m.kind != "module" else m.qualname
                if key in seen:                       # 여러 곳에 다시 내보낸 같은 클래스·모듈, 서로 참조하는 클래스는 한 번만
                    continue
                seen.add(key)
                for c in self._search_kids(m, priv, rex, inh, cache):
                    parent[c.id] = m
                    if q in c.name.lower():
                        hits.append(c)
                    if depth < self.SEARCH_DEPTH and ((c.kind in ("class", "exception") and inspect.isclass(c.obj)) or c.kind == "module"):
                        queue.append((c, depth + 1))
        root_ids = {m.id for m in roots}
        res, nodes = {}, {}

        def node_of(m):
            if m.id not in nodes:
                nodes[m.id] = self._node(m)
            return nodes[m.id]
        for c in hits:                                # 맨 위 항목까지 거슬러 올라가며 이어 붙이기
            chain, cur = [c], parent.get(c.id)
            while cur is not None and cur.id not in root_ids:
                chain.append(cur)
                cur = parent.get(cur.id)
            if cur is None:
                continue
            kids = res.setdefault(cur.id, [])
            for m in reversed(chain):
                n = node_of(m)
                if not any(x is n for x in kids):
                    kids.append(n)
                kids = n.setdefault("hits", []) if m is not c else kids
        for n in nodes.values():                      # 일치한 것 자체가 품은 것이 없으면 hits 빈 목록 지움
            if not n.get("hits"):
                n.pop("hits", None)
        if partial:
            res["__partial"] = True
        return res

    # ── 상세 ─────────────────────────────────────────────────────
    def detail(self, mid, opts=None):
        m = self._get(mid)
        priv, _, _ = self._opts(opts)
        d = self._node(m)
        d["example"] = example_for(m)
        o = m.obj
        if m.src is not None:                        # import하지 않고 소스에서 읽은 항목
            sc = m.src
            d["static_note"] = sc.get("note") or "직접 import할 수 없는 모듈이라 소스 파일을 읽어 보여 줍니다 (실행하지 않음)."
            d["no_open"] = m.kind == "module"
            d["loaded"] = True
            d["doc"] = parse_docstring(sc.get("doc") or "")
            d["has_source"] = bool(sc.get("file")) and not sc.get("binary")
            d["location"] = {"file": sc["file"], "line": sc.get("line") or 1} if sc.get("file") else None
            d["defined_in"] = m.module
            if m.kind in ("function", "class", "exception"):
                d["signature"] = f"{m.name}{m.sig or ''}"
            elif m.kind == "data":
                d["value"] = {"type": "소스에 적힌 값", "repr": m.sig[2:] if m.sig.startswith("= ") else m.sig}
            return d
        if m.kind == "module":
            d["loaded"] = o is not None
            d["doc"] = parse_docstring(safe_doc(o)) if o is not None else None
            d["has_source"] = False
            if o is not None:
                try:
                    d["location"] = {"file": inspect.getsourcefile(o), "line": 1}
                    d["has_source"] = True
                except Exception:
                    pass
            return d
        target = getattr(o, "fget", None) if m.kind == "property" else o
        target = unwrapped(target)                   # 데코레이터로 감싼 함수(keras compile 등)는 원래 정의 위치로
        d["has_source"] = False
        try:
            d["location"] = {"file": inspect.getsourcefile(target),
                             "line": inspect.getsourcelines(target)[1]}
            d["has_source"] = True
        except Exception:
            d["location"] = None
        d["defined_in"] = (getattr(o, "__module__", None) if m.kind != "data" else None) or m.module
        doc = safe_doc(target) if m.kind != "data" and target is not None else ""
        pd = parse_docstring(doc)
        d["doc"] = pd

        if m.kind in ("function", "method", "class", "exception"):
            d["signature"] = f"{m.name}{m.sig or '(…)'}"
            if m.kind in ("class", "exception") and inspect.isclass(o):
                init_pd = parse_docstring(safe_doc(getattr(o, "__init__", None)))
                if init_pd["params"]:
                    pd = dict(pd, params=pd["params"] + init_pd["params"])
            d["params"] = merge_params(o, pd, drop_self=(m.kind == "method" and not m.static_kind))
            ret = []
            try:
                ra = inspect.signature(o).return_annotation
                if ra is not inspect.Signature.empty and m.kind in ("function", "method"):
                    ret.append({"type": fmt_ann(ra), "desc": ""})
            except Exception:
                pass
            for r in pd["returns"] + pd["yields"]:
                if ret and not ret[0]["desc"]:
                    ret[0]["desc"] = r["desc"]
                    ret[0]["type"] = ret[0]["type"] or r["type"]
                else:
                    ret.append({"type": r["type"] or r["name"], "desc": r["desc"]})
            d["returns"] = ret
            d["raises"] = pd["raises"]
        elif m.kind == "property":
            d["signature"] = f"{m.name}  # property"
            d["writable"] = getattr(o, "fset", None) is not None
            ret = []
            try:
                ra = inspect.signature(o.fget).return_annotation
                if ra is not inspect.Signature.empty:
                    ret.append({"type": fmt_ann(ra), "desc": ""})
            except Exception:
                pass
            d["returns"] = ret
        elif m.kind == "data":
            t = type(o)
            d["value"] = {"type": f"{t.__module__}.{t.__qualname__}", "repr": safe_repr(o, long=True)}
            d["type_doc"] = first_line(safe_doc(t))

        if m.kind in ("class", "exception") and inspect.isclass(o):
            d["mro"] = [{"id": self._cls_id(k), "name": k.__qualname__, "module": k.__module__}
                        for k in o.__mro__]
            meths = [x for x in class_members(o, priv, False, parent=m) if x.kind in ("method", "property")]
            d["methods"] = [self._node(x) for x in meths[:120]]
            try:
                d["n_subclasses"] = len(o.__subclasses__())
            except Exception:
                d["n_subclasses"] = 0
        if m.owner_cls is not None:
            d["owner"] = {"id": self._cls_id(m.owner_cls), "name": m.owner_cls.__qualname__}
        return d

    GUESS_BUILTINS = ("str", "list", "dict", "bytes", "tuple", "set", "int", "float", "frozenset", "bytearray")

    def _hint_type(self, path):
        """힌트 경로('langchain_openai.ChatOpenAI', 'x.ChatPromptTemplate.from_template()') → 클래스 | None (조용히, 기억해 둠)"""
        cache = self.__dict__.setdefault("_hint_cache", {})
        if path in cache:
            return cache[path]
        t = None
        try:
            parts, obj, rest = path.split("."), None, []
            with quiet():
                for i in range(len(parts), 0, -1):
                    if any(p.endswith("()") for p in parts[:i]):
                        continue
                    try:
                        obj, rest = importlib.import_module(".".join(parts[:i])), parts[i:]
                        break
                    except Exception:
                        continue
                if obj is not None:
                    for a in rest:
                        prev, obj = obj, getattr(obj, a[:-2] if a.endswith("()") else a)
                        if a.endswith("()"):
                            obj = return_type(obj, prev)
                            if obj is None:
                                break
            t = obj if isinstance(obj, type) else None
        except Exception:
            t = None
        cache[path] = t
        return t

    def _guess(self, attr, hints):
        """타입을 모르는 값의 멤버 attr → 그 이름을 가진 타입 (이 파일에서 쓰는 객체의 타입 먼저, 그다음 내장 타입) + 같은 이름을 가진 다른 타입들"""
        found = []
        for h in hints or []:
            t = self._hint_type(h)
            if t is not None and t not in found and hasattr(t, attr):
                found.append(t)
        for n in self.GUESS_BUILTINS:
            t = getattr(importlib.import_module("builtins"), n)
            if t not in found and attr in getattr(t, "__dict__", {}):
                found.append(t)
        if not found:
            return None, []
        name = lambda t: t.__qualname__ if t.__module__ == "builtins" else f"{t.__module__.split('.')[0]}.{t.__qualname__}"
        return found[0], [name(t) for t in found[1:6]]

    def _guess_note(self, attr, t, others, after=""):
        pub = t.__qualname__ if t.__module__ == "builtins" else next(
            (f"{top}.{t.__qualname__}" for top in [t.__module__.split(".")[0]] if getattr(sys.modules.get(top), t.__qualname__, None) is t),
            f"{t.__module__}.{t.__qualname__}")
        return {"guess": True, "attr": attr, "after": after, "type": f"{t.__module__}.{t.__qualname__}", "public": pub, "others": others, "func": after}

    def lookup(self, dotted, hints=None):
        """'numpy.linalg.norm', 'os.path.join', 'builtins.print' 같은 경로의 객체 요약 (Code Tutor 정의 탐색용).
        hints: 그 파일에서 쓰는 객체들의 타입 경로 — '?.split'(받는 쪽 타입을 모름)이나 반환 타입을 알 수 없는 호출 뒤의 멤버를 추정할 때 씀"""
        dotted = (dotted or "").strip().strip(".")
        if not dotted:
            raise ValueError("찾을 이름이 없습니다.")
        guess_via = None
        if dotted.startswith("?."):                  # s.split() — s의 타입을 코드만으로는 모름 → 그 이름을 가진 타입으로 추정
            attr = dotted[2:].split(".")[0]
            t, others = self._guess(attr, hints)
            if t is None:
                raise ValueError(f"'{attr}'이(가) 어떤 객체의 멤버인지 코드만으로는 알 수 없습니다 — 그 변수에 무엇을 넣었는지(대입한 줄)를 확인해 보세요.")
            guess_via = self._guess_note(attr, t, others)
            dotted = f"{t.__module__}.{t.__qualname__}.{dotted[2:]}"
        parts = dotted.split(".")
        mod, modname, rest, err = None, "", [], ""
        with quiet():
            for i in range(len(parts), 0, -1):
                name = ".".join(parts[:i])
                try:
                    mod = importlib.import_module(name)
                    modname, rest = name, parts[i:]
                    break
                except Exception as e:  # noqa: BLE001
                    err = err or f"{type(e).__name__}: {e}"
        if mod is None and hasattr(importlib.import_module("builtins"), parts[0]):   # 'min', 'str.join' → builtins
            mod, modname, rest = importlib.import_module("builtins"), "builtins", parts
        if mod is None:
            raise ValueError(f"'{dotted}'을(를) 이 환경에서 찾지 못했습니다 — 설치되지 않았거나 import에 실패했습니다.\n{err}")
        obj = mod
        via = guess_via
        field = None
        for k, a in enumerate(rest):
            call = a.endswith("()")
            name = a[:-2] if call else a
            fields = getattr(obj, "model_fields", None) if isinstance(obj, type) else None
            if not isinstance(fields, dict) and isinstance(obj, type):
                fields = getattr(obj, "__fields__", None)          # pydantic v1
            if isinstance(fields, dict) and name in fields and not hasattr(obj, name):
                f = fields[name]                                     # 필드는 클래스 속성이 아니라 model_fields에만 있음
                if k + 1 < len(rest):                                # .content.split → 필드 타입(str | list → str)으로 이어서
                    t = ann_class(getattr(f, "annotation", None) or getattr(f, "outer_type_", None))
                    if t is not None:
                        obj = t
                        continue
                field = (obj, name, f)                               # 표시·이동은 필드를 가진 클래스 기준으로
                obj = f
                continue
            owner = obj                                  # '-> Self' 메서드의 결과 타입용
            try:
                obj = getattr(obj, name)
            except AttributeError:
                ia = instance_attr(obj, name) if isinstance(obj, type) else None   # __init__ 등에서 self.bits = … 로 만드는 속성
                if ia is not None:
                    if k + 1 < len(rest) and ia.annotation != "표기 없음":        # .bits.count 처럼 이어지면 타입 표기로
                        t = _ann_from_str(ia.annotation, ia.fn)
                        if isinstance(t, type):
                            obj = t
                            continue
                    field = (ia.cls, name, ia)
                    obj = ia
                    continue
                # x = MobileNetV2(...) 처럼 대문자 이름이 사실 '객체를 만들어 돌려주는 함수'면 → 그 함수가 돌려주는 타입에서 찾기
                rt = return_type(obj) if callable(obj) and not isinstance(obj, type) and not inspect.ismodule(obj) else None
                if (rt is None or not hasattr(rt, name)) and k > 0 and not inspect.ismodule(obj):   # 타입을 모르는 값의 멤버 → 이름으로 추정
                    g, others = self._guess(name, hints)
                    if g is not None:
                        via = self._guess_note(name, g, others, ".".join([modname] + rest[:k]))
                        obj = getattr(g, name)
                        continue
                if rt is None or not hasattr(rt, name):
                    raise ValueError(f"'{'.'.join([modname] + rest[:k])}'에 '{name}'이(가) 없습니다."
                                     + (f"\n'{'.'.join([modname] + rest[:k])}'은(는) 함수라서, 그 결과에 '{name}'이 있는지는 실행해 봐야 알 수 있습니다." if callable(obj) and not isinstance(obj, type) else "")) from None
                via = {"func": ".".join([modname] + rest[:k]), "type": f"{rt.__module__}.{rt.__qualname__}",
                       "public": next((f"{top}.{rt.__qualname__}" for top in [modname.split(".")[0]] if getattr(sys.modules.get(top), rt.__qualname__, None) is rt), "")}
                owner, obj = rt, getattr(rt, name)
            if call:  # 'sqlite3.connect()' — 그 호출이 돌려주는 값의 타입으로 이동
                rt = return_type(obj, owner)
                if rt is None and k + 1 < len(rest):      # 돌려주는 타입을 모르면 다음 이름(.split 등)을 가진 타입으로 추정
                    nxt = rest[k + 1].rstrip("()")
                    g, others = self._guess(nxt, hints)
                    if g is not None:
                        via = self._guess_note(nxt, g, others, ".".join([modname] + rest[:k + 1]))
                        rt = g
                if rt is None:
                    raise ValueError(f"'{'.'.join([modname] + rest[:k + 1])}'이(가) 돌려주는 값의 타입을 알 수 없습니다 "
                                     f"(반환 타입 표기가 없는 함수). '{name}' 자체를 확인해 보세요.")
                obj = rt
        kind = classify(obj)
        target = unwrapped(getattr(obj, "fget", obj) if kind == "property" else obj)   # 데코레이터로 감싼 함수는 원래 정의 위치로
        doc = safe_doc(target) if kind != "data" else safe_doc(type(obj))
        if field is not None and obj is field[2]:            # pydantic 필드: 설명(description)·타입 표기
            fd = getattr(field[2], "description", None) or ""
            fa = getattr(field[2], "annotation", None)
            doc = (fd + "\n\n" if fd else "") + f"{field[0].__qualname__}의 {getattr(field[2], 'note', '필드')} — 타입: {fa.__name__ if isinstance(fa, type) else str(fa).replace('typing.', '')}"
        loc = None
        try:
            f = inspect.getsourcefile(target)
            line = 1 if inspect.ismodule(target) else inspect.getsourcelines(target)[1]
            if f:
                loc = {"file": f, "line": line or 1}
        except Exception:
            pass
        if field is not None and obj is field[2] and getattr(field[2], "loc", None):   # 인스턴스 속성: self.x = … 줄로
            loc = field[2].loc
        defined_in = getattr(obj, "__module__", None) if kind not in ("module", "data") else None
        if loc is None:  # frozen 표준 모듈(os, posixpath, ntpath …): 표준 라이브러리 폴더의 .py에서 찾기
            src_mod = target.__name__ if inspect.ismodule(target) else (defined_in or modname)
            cand = Path(sysconfig.get_paths()["stdlib"]) / (src_mod.replace(".", os.sep) + ".py")
            if not cand.exists():
                cand = cand.with_suffix("") / "__init__.py"
            if cand.exists():
                line = 1
                if not inspect.ismodule(target) and not hasattr(target, "__objclass__"):  # C 클래스 메서드는 .py에 정의가 없음
                    pat = re.compile(rf"^\s*(?:async\s+)?(?:def|class)\s+{re.escape(getattr(target, '__name__', parts[-1]))}\b")
                    for k, text in enumerate(cand.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if pat.match(text):
                            line = k
                            break
                loc = {"file": str(cand), "line": line}
        version = ""
        try:
            top = (defined_in or modname).split(".")[0]
            dists = md.packages_distributions().get(top) or []
            if dists:
                version = f"{dists[0]} {md.version(dists[0])}"
        except Exception:
            pass
        member = ".".join(rest)
        if field is not None and obj is field[2]:
            modname, member, defined_in = field[0].__module__, f"{field[0].__qualname__}.{field[1]}", field[0].__module__
        elif "()" in dotted or via:  # 호출 결과를 거친 경로 → ModViz에서 열 수 있는 실제 위치(모듈 + 클래스.멤버)로
            oc = getattr(target, "__objclass__", None)
            rm = getattr(oc, "__module__", None) or getattr(target, "__module__", None)
            qn = getattr(target, "__qualname__", None)
            if rm and qn and "<" not in qn:
                modname, member = rm, qn
                defined_in = defined_in or rm
        return {
            "query": dotted, "module": modname, "member": member, "kind": kind,
            "label": KINDS.get(kind, kind), "name": parts[-1],
            "sig": safe_sig(obj) if kind in ("function", "class", "exception") else "",
            "value": safe_repr(obj, long=True) if kind == "data" else "",
            "summary": first_line(doc), "doc": doc[:4000], "location": loc,
            "defined_in": defined_in or modname, "version": version,
            "builtin": modname == "builtins", "python": platform.python_version(), "executable": sys.executable,
            "via": via,      # 함수의 반환 타입을 거쳐 찾았으면 {func, type, public}
        }

    def source(self, mid):
        m = self._get(mid)
        o = m.obj
        target = unwrapped(getattr(o, "fget", o) if m.kind == "property" else o)
        if m.src is not None and m.src.get("file") and not m.src.get("binary"):     # 소스에서 읽은 항목
            path = m.src["file"]
            all_lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            start = m.src.get("line") or 1
            end = m.src.get("end") or len(all_lines)
            code = "".join(all_lines[start - 1:end]) if m.kind != "module" else "".join(all_lines)
            if m.kind == "module":
                start = 1
            return {"path": path, "start": start, "code": code[:600_000], "title": m.qualname}
        if m.kind == "module":
            path = inspect.getsourcefile(o)
            code = Path(path).read_text(encoding="utf-8", errors="replace")
            start = 1
        else:
            lines, start = inspect.getsourcelines(target)
            path = inspect.getsourcefile(target) or ""
            code = "".join(lines)
        if len(code) > 600_000:
            code = code[:600_000] + "\n# … (이하 생략)"
        return {"path": path, "start": start or 1, "code": code, "title": m.qualname}

    # ── 맵 / 상속 / 치트시트 / 문서 ──────────────────────────────
    def map_data(self, mid=None, opts=None):
        info = self._cur
        if info is None:
            raise RuntimeError("열린 모듈이 없습니다.")
        priv, _, inh = self._opts(opts)
        if not mid:
            nodes = {}
            for n in self._reg.values():
                nodes[id(n)] = n
            groups = []
            for kind in GROUP_ORDER:
                items = info.submodules if kind == "module" else sorted(
                    [m for m in info.members if m.kind == kind], key=lambda m: (m.external, m.name.lower()))
                if items:
                    groups.append({"kind": kind, "label": KINDS[kind], "items": [self._node(m) for m in items]})
            return {"title": info.name, "kind": "module", "focus": None, "groups": groups}
        m = self._get(mid)
        if not inspect.isclass(m.obj):
            raise ValueError("클래스만 맵으로 펼칠 수 있습니다.")
        mem = class_members(m.obj, priv, inh, parent=m)
        groups = []
        for k in CLASS_ORDER:
            items = [x for x in mem if x.kind == k]
            if items:
                groups.append({"kind": k, "label": KINDS[k], "items": [self._node(x) for x in items]})
        return {"title": m.qualname, "kind": m.kind, "focus": m.id, "groups": groups}

    def inherit(self, ref):
        if ref in self._cls:
            cls = self._cls[ref]
        else:
            m = self._get(ref)
            cls = m.obj if inspect.isclass(m.obj) else m.owner_cls
        if cls is None:
            raise ValueError("클래스가 아닙니다.")

        def kind_of(k):
            try:
                return "exception" if issubclass(k, BaseException) else "class"
            except Exception:
                return "class"

        def info(k):
            return {"id": self._cls_id(k), "name": k.__qualname__, "module": k.__module__,
                    "kind": kind_of(k), "summary": first_line(safe_doc(k))[:160],
                    "bases": [self._cls_id(b) for b in getattr(k, "__bases__", ())]}
        mro = list(getattr(cls, "__mro__", (cls,)))
        try:
            subs = sorted(cls.__subclasses__(), key=lambda k: k.__qualname__)
        except Exception:
            subs = []
        return {"current": self._cls_id(cls), "mro": [info(k) for k in mro],
                "subs": [info(k) for k in subs[:60]], "n_subs": len(subs)}

    def cheatsheet(self):
        if self._cur is None:
            raise RuntimeError("열린 모듈이 없습니다.")
        return build_cheatsheet(self._cur)

    def pydoc_text(self):
        info = self._cur
        if info is None:
            raise RuntimeError("열린 모듈이 없습니다.")
        if info.name not in self._pydoc:
            txt = render_pydoc(info.mod)
            self._pydoc[info.name] = txt[:2_000_000]
        return self._pydoc[info.name]

    # ── AI 해설용 맥락 수집 ─────────────────────────────────────
    def _ast(self, modname):
        cache = self.__dict__.setdefault("_ast_cache", {})
        if modname in cache:
            return cache[modname]
        tree = None
        mod = sys.modules.get(modname)
        if mod is not None:
            try:
                src = inspect.getsource(mod)
                if len(src) < 600_000:
                    tree = ast.parse(src)
            except Exception:
                tree = None
        cache[modname] = tree
        return tree

    def _related_modules(self, defining):
        names = [defining]
        if self._cur and self._cur.name not in names:
            names.append(self._cur.name)
        top = defining.split(".")[0]
        for n in sorted(sys.modules):
            if (n == top or n.startswith(top + ".")) and n not in names:
                names.append(n)
            if len(names) >= 30:
                break
        return names

    def _used_by(self, name, defining, self_qual):
        out = []
        for mn in self._related_modules(defining):
            tree = self._ast(mn)
            if tree is None:
                continue

            def visit(node, prefix):
                for ch in ast.iter_child_nodes(node):
                    if isinstance(ch, ast.ClassDef):
                        q = prefix + ch.name
                        if mn == defining and q == self_qual:
                            continue
                        if any(_refs(b, name) for b in ch.bases):
                            out.append(f"{mn}.{q}  (상속해서 확장)")
                        visit(ch, q + ".")
                    elif isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        q = prefix + ch.name
                        if mn == defining and (q == self_qual or q.startswith(self_qual + ".")):
                            continue
                        if _refs(ch, name):
                            out.append(f"{mn}.{q}")
            visit(tree, "")
            if len(out) >= 20:
                break
        return out[:20]

    @staticmethod
    def _uses(obj, defining_mod, own_cls=None):
        try:
            tree = ast.parse(textwrap.dedent(inspect.getsource(obj)))
        except Exception:
            return [], []
        names, attrs = set(), set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Name):
                names.add(n.id)
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in ("self", "cls"):
                attrs.add(n.attr)
        mod = sys.modules.get(defining_mod)
        same = []
        if mod is not None:
            for n in sorted(names):
                o = getattr(mod, n, None)
                if o is not None and o is not obj and (inspect.isclass(o) or inspect.isroutine(o)) \
                        and getattr(o, "__module__", "") == defining_mod:
                    same.append(n)
        own = sorted(a for a in attrs if own_cls is not None and inspect.isroutine(getattr(own_cls, a, None)))
        return same[:20], own[:25]

    @staticmethod
    def _method_lines(cls, cap=40):
        L = []
        for n, fn, is_static in public_methods(cls)[:cap]:
            doc = first_line(safe_doc(fn))
            L.append(f"    - {n}{prompt_sig(fn, safe_sig(fn))}" + (f" : {doc[:100]}" if doc else ""))
        return L

    def _module_ctx(self, info):
        L = [f"[분석 대상] 모듈 `{info.name}`"]
        if "." in info.name:
            parent = info.name.rsplit(".", 1)[0]
            L.append(f"- 상위 패키지: {parent}")
            pm = sys.modules.get(parent)
            if pm is not None:
                sib = [s.name for s in list_submodules(pm) if s.qualname != info.name][:30]
                if sib:
                    L.append(f"- 같은 패키지의 다른 모듈: {', '.join(sib)}")
        L.append(f"- 분류: {info.category}" + (f", 버전 {info.version}" if info.version else ""))
        if info.meta.get("요약"):
            L.append(f"- 패키지 소개: {info.meta['요약']}")
        doc = safe_doc(info.mod)
        L.append(f"\n[모듈 설명(docstring)]\n{doc[:2500] if doc else '(없음)'}")
        if info.submodules:
            L.append("\n[하위 모듈] " + ", ".join(s.name for s in info.submodules[:50]))
        if info.imports:
            L.append("[이 모듈이 사용하는 외부 모듈] " + ", ".join(info.imports[:30]))
        own = [m for m in info.members if not m.external]
        documented = sum(1 for m in own if m.summary and m.kind != "data")
        for kind in ("class", "exception", "function", "data"):
            items = [m for m in own if m.kind == kind][:12 if kind == "data" else 30]
            if not items:
                continue
            L.append(f"\n[{KINDS[kind]}]")
            for m in items:
                if kind == "data":
                    L.append(f"- {m.name} = {safe_repr(m.obj)[:60]}")
                    continue
                L.append(f"- {m.name}{prompt_sig(m.obj, m.sig)}" + (f" : {m.summary[:120]}" if m.summary else " : (설명 없음)"))
                if kind == "class" and inspect.isclass(m.obj):
                    bases = [b.__name__ for b in m.obj.__bases__ if b is not object]
                    if bases:
                        L.append(f"    부모 클래스: {', '.join(bases)}")
                    L += self._method_lines(m.obj, 25)
        ext = [m.name for m in info.members if m.external][:25]
        if ext:
            L.append("\n[다른 모듈에서 가져와 다시 내보내는 것] " + ", ".join(ext))
        callable_own = [m for m in own if m.kind != "data"]
        if callable_own and documented < max(1, len(callable_own)) * 0.5:
            src = source_excerpt(info.mod, 7000)
            if src:
                L.append("\n[소스 코드 일부 — 문서가 부족하므로 코드를 읽고 실제 동작을 파악할 것]\n```python\n" + src + "\n```")
        return "\n".join(L)

    def _member_ctx(self, m, info):
        o = m.obj
        target = getattr(o, "fget", o) if m.kind == "property" else o
        defining = (getattr(o, "__module__", None) if m.kind != "data" else None) or m.module
        L = [f"[분석 대상] {KINDS.get(m.kind, m.kind)} `{m.qualname}`",
             f"- 정의된 모듈: {defining}" + (f" (사용자는 `{info.name}` 모듈을 보는 중)" if defining != info.name else "")]
        dm = sys.modules.get(defining)
        if dm is not None and first_line(safe_doc(dm)):
            L.append(f"- 그 모듈의 역할: {first_line(safe_doc(dm))[:200]}")
        if m.owner_cls is not None:
            L.append(f"- 소속 클래스: {m.owner_cls.__qualname__} — {first_line(safe_doc(m.owner_cls))[:160] or '설명 없음'}")
        if m.kind in ("function", "method", "class", "exception"):
            L.append(f"- 시그니처: {m.name}{prompt_sig(o, m.sig)}")
        elif m.kind == "data":
            L.append(f"- 값: {safe_repr(o, long=True)[:400]} (타입 {type(o).__name__})")
        doc = safe_doc(target) if m.kind != "data" and target is not None else ""
        L.append(f"\n[docstring]\n{doc[:3000] if doc else '(없음 — 아래 소스 코드로 동작을 파악할 것)'}")
        if m.kind in ("class", "exception") and inspect.isclass(o):
            bases = [f"{b.__module__}.{b.__qualname__}" for b in o.__mro__[1:] if b is not object]
            if bases:
                L.append(f"\n[부모 클래스(상속 순서)] {' → '.join(bases[:8])}")
            try:
                subs = [s.__qualname__ for s in o.__subclasses__()][:15]
            except Exception:
                subs = []
            if subs:
                L.append(f"[이 클래스를 상속한 클래스] {', '.join(subs)}")
            ml = self._method_lines(o, 45)
            if ml:
                L.append("[공개 메서드]")
                L += ml
        rel_name = m.name if m.owner_cls is None else m.name
        self_qual = getattr(target, "__qualname__", m.name) if m.kind != "data" else m.name
        users = self._used_by(rel_name, defining, self_qual) if m.kind != "data" else []
        if users:
            L.append("\n[이것을 사용하는 곳 — 라이브러리 안에서의 역할을 설명할 근거]")
            L += [f"- {u}" for u in users]
        if m.kind in ("function", "method", "class", "exception", "property") and target is not None:
            same, own = self._uses(target, defining, m.owner_cls if m.owner_cls is not None else
                                   (o if inspect.isclass(o) else None))
            if same:
                L.append("[이것이 내부에서 사용하는 같은 모듈의 구성요소] " + ", ".join(same))
            if own:
                L.append("[내부에서 호출하는 자기 클래스의 메서드] " + ", ".join(own))
            src = source_excerpt(target, 6500)
            if src:
                L.append("\n[소스 코드]\n```python\n" + src + "\n```")
        L.append(f"\n[자동 생성 호출 예시 — 시그니처 기준]\n```python\n{example_for(m)}\n```")
        return "\n".join(L)

    def ai_prompt(self, mid=None, question="", style="learn", level="beginner", follow=None):
        info = self._cur
        if info is None:
            raise RuntimeError("열린 모듈이 없습니다.")
        style = style if style in AI_STYLES else "learn"
        level = level if level in AI_LEVELS else "beginner"
        if not mid:
            ctx, title, kind = self._module_ctx(info), info.name, "module"
        else:
            m = self._get(mid)
            ctx, title, kind = self._member_ctx(m, info), m.qualname, m.kind
        if follow:
            return {"title": title, "prompt": ctx + "\n\n" + "─" * 30 + "\n" + build_follow(level, title, follow), "system": SYSTEM_PROMPT}
        ask = build_ask(style, level, kind, title)
        if question and question.strip():
            ask += f"\n\n마지막에 '## 추가 질문' 제목으로 학생의 질문에도 답해줘.\n학생의 질문: {question.strip()}"
        return {"title": title, "prompt": ctx + "\n\n" + "─" * 30 + "\n" + ask, "system": SYSTEM_PROMPT,
                "ctx": ctx, "module": info.name, "kind": kind}


# ════════════════════════════════════════════════════════════════════
#  가상환경 (uv · venv · virtualenv) 지원
#   선택한 환경의 python으로 "작업 프로세스"를 띄워 그 안에서 분석한다.
#   → 그 환경의 파이썬 버전·컴파일된 확장 모듈까지 정확하게 읽힌다.
# ════════════════════════════════════════════════════════════════════
SCRIPT_PATH = os.path.abspath(__file__)
IS_WIN = platform.system() == "Windows"
CORE_METHODS = {"scan", "load", "children", "detail", "source", "map_data", "inherit",
                "cheatsheet", "pydoc_text", "ai_prompt", "lookup", "search", "stale"}
TIMEOUTS = {"load": 300, "scan": 180, "pydoc_text": 180, "children": 180, "search": 180}


def read_pyvenv_cfg(venv_dir: Path) -> dict:
    out = {}
    try:
        for line in (venv_dir / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k.strip().lower()] = v.strip()
    except Exception:
        pass
    return out


def find_interpreter(path: str):
    """프로젝트 폴더 / .venv 폴더 / python 실행 파일 → (python 경로, venv 폴더, 프로젝트 폴더)"""
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("경로를 입력하세요.")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not p.exists():
        raise ValueError(f"경로가 없습니다: {p}")
    if p.is_file():
        if p.name.lower() == "pyvenv.cfg":
            p = p.parent
        else:
            venv = p.parent.parent if p.parent.name.lower() in ("scripts", "bin") else p.parent
            if (venv / "pyvenv.cfg").exists():
                root = venv.parent if venv.name.lower() in (".venv", "venv", "env", ".env") else venv
            else:
                venv, root = None, p.parent
            return p, venv, root
    bases = [p] + [p / n for n in (".venv", "venv", "env", ".env") if (p / n).is_dir()]
    linux_only = False
    for b in bases:
        for c in (b / "Scripts" / "python.exe", b / "bin" / "python3", b / "bin" / "python"):
            try:
                ok = c.is_file()
            except OSError:
                ok = False
            if ok:
                root = b.parent if b != p else (p.parent if (p / "pyvenv.cfg").exists() and
                                                p.name.lower() in (".venv", "venv", "env", ".env") else p)
                return c, b, root
        if IS_WIN and (b / "bin").is_dir() and (b / "pyvenv.cfg").exists():
            linux_only = True
    if linux_only or (IS_WIN and str(p).lower().startswith(("\\\\wsl", "//wsl"))):
        raise ValueError("이 가상환경은 리눅스(WSL)용이라 Windows 파이썬으로 실행할 수 없습니다.\n"
                         "WSL 안에서 ModViz를 실행하세요:  python3 modviz.py")
    raise ValueError("이 폴더에서 가상환경을 찾지 못했습니다.\n"
                     "uv 프로젝트 폴더(.venv가 들어 있는 폴더), .venv 폴더, 또는 python 실행 파일을 지정하세요.\n"
                     "아직 만들지 않았다면 프로젝트 폴더에서  uv venv  또는  uv sync  를 먼저 실행하세요.")


_PROBE = ("import sys,json;print(json.dumps({'v':sys.version.split()[0],'exe':sys.executable,"
          "'prefix':sys.prefix,'base':sys.base_prefix,'ok':sys.version_info>=(3,8)}))")


def _popen_flags():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WIN else {}


def _clean_env():
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "__PYVENV_LAUNCHER__"):
        env.pop(k, None)
    return env


def probe_interpreter(py: Path) -> dict:
    try:
        r = subprocess.run([str(py), "-c", _PROBE], capture_output=True, timeout=30,
                           env=_clean_env(), **_popen_flags())
    except Exception as e:
        raise ValueError(f"파이썬을 실행할 수 없습니다: {py}\n{e}") from None
    if r.returncode != 0:
        raise ValueError(f"파이썬 실행 실패: {py}\n{r.stderr.decode('utf-8', 'replace')[-600:]}")
    info = json.loads(r.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    if not info["ok"]:
        raise ValueError(f"Python {info['v']}은(는) 지원하지 않습니다. 3.8 이상이 필요합니다.")
    return info


def worker_main(root: str):
    """--worker 모드: 표준입력으로 요청(JSON 한 줄)을 받아 표준출력으로 응답한다."""
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    try:
        os.dup2(2, 1)                 # import 중 print 등이 프로토콜을 깨지 않도록 stdout→stderr
    except OSError:
        pass
    sys.stdout = sys.stderr
    # `python modviz.py --worker`로 떴으므로 sys.path 맨 앞에 ModViz 폴더가 들어가 있다. 그대로 두면 고른 파이썬이
    # 실제로는 불러올 수 없는 ModViz 옆 파일(app, ladder …)까지 목록에 섞이므로 뺀다 (그 폴더가 프로젝트 폴더면 아래서 다시 넣음)
    here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p or os.curdir)) != here]
    if root and os.path.isdir(root) and root not in sys.path:
        sys.path.append(root)         # 프로젝트 폴더 자체의 모듈도 보이게
    core = Core()

    def send(obj):
        proto.write(json.dumps(obj) + "\n")
        proto.flush()

    send({"hello": {"python": platform.python_version(), "executable": sys.executable,
                    "prefix": sys.prefix}})
    for raw in sys.stdin.buffer:
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception:
            continue
        rid, m, args = req.get("id"), req.get("m"), req.get("a") or []
        if m not in CORE_METHODS:
            send({"id": rid, "ok": False, "error": f"알 수 없는 요청: {m}"})
            continue
        try:
            send({"id": rid, "ok": True, "r": getattr(core, m)(*args)})
        except BaseException as e:  # noqa: BLE001  (import 중 SystemExit 포함)
            send({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}",
                  "trace": "\n".join(traceback.format_exc().strip().splitlines()[-6:])})


class BackendError(Exception):
    pass


class LocalBackend:
    """ModViz를 실행 중인 파이썬 그대로 분석"""

    def __init__(self):
        self.core = Core()
        self.info = {"python": platform.python_version(), "executable": sys.executable,
                     "prefix": sys.prefix}

    def call(self, method, args):
        return getattr(self.core, method)(*args)

    def close(self):
        pass


def self_python():
    """ModViz(또는 Code Tutor)를 실행한 파이썬 — pythonw.exe면 옆의 python.exe"""
    p = Path(sys.executable)
    if p.name.lower() == "pythonw.exe" and (p.parent / "python.exe").is_file():
        p = p.parent / "python.exe"
    return str(p)


def bring_to_front(w):
    """pywebview 창을 앞으로. Windows에서는 반드시 그 창의 UI 스레드에서(BeginInvoke, 기다리지 않음) —
    다른 스레드에서 on_top(TopMost)·restore를 바꾸면 마우스 입력이 한 창에 붙잡히거나 UI 스레드와 엉켜 '응답 없음'이 될 수 있다.
    최소화된 창만 되돌리고(최대화는 그대로), 항상 위(TopMost)는 건드리지 않는다."""
    form = getattr(w, "native", None)
    if form is not None and IS_WIN:
        try:
            from System import Action  # pythonnet (pywebview Windows)
            from System.Windows.Forms import FormWindowState

            def act():
                if form.WindowState == FormWindowState.Minimized:
                    form.WindowState = FormWindowState.Normal
                form.Activate()
                form.BringToFront()
            form.BeginInvoke(Action(act))
            return
        except Exception:
            pass
    try:
        w.show()
    except Exception:
        pass


def local_backend():
    """'기본 파이썬' 분석기. 창이 있는 이 프로세스 안에서 모듈을 import하면, import가 멈추거나 오래 붙잡는 모듈
    (GUI·하드웨어·무거운 확장 모듈)에 창까지 '응답 없음'이 되고 import한 것이 계속 쌓인다 → 같은 파이썬을 별도
    작업 프로세스로 띄워 맡긴다 (멈추면 시간 제한 뒤 다시 시작). 작업 프로세스를 못 띄우면 예전처럼 이 프로세스에서."""
    return SelfWorker(self_python(), "")


class WorkerBackend:
    """가상환경의 python으로 띄운 작업 프로세스에 분석을 맡긴다"""

    def __init__(self, python, root):
        self.python, self.root = str(python), str(root or "")
        self.proc = None
        self.lock = threading.Lock()
        self.q = queue.Queue()
        self.err = collections.deque(maxlen=80)
        self.n = 0
        self.info = {}

    def _start(self):
        self.q = queue.Queue()
        self.err.clear()
        self.proc = subprocess.Popen(
            [self.python, "-u", SCRIPT_PATH, "--worker", "--root", self.root],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.root if os.path.isdir(self.root) else None, env=_clean_env(), **_popen_flags())
        proc, q = self.proc, self.q

        def rd_out():
            for line in proc.stdout:
                try:
                    q.put(json.loads(line.decode("utf-8", "replace")))
                except Exception:
                    pass
            q.put(None)

        def rd_err():
            for line in proc.stderr:
                self.err.append(line.decode("utf-8", "replace").rstrip())
        threading.Thread(target=rd_out, daemon=True).start()
        threading.Thread(target=rd_err, daemon=True).start()
        try:
            msg = q.get(timeout=60)
        except queue.Empty:
            self.close()
            raise BackendError("가상환경의 파이썬이 60초 안에 응답하지 않았습니다.") from None
        if not msg or "hello" not in msg:
            tail = "\n".join(list(self.err)[-12:])
            self.close()
            raise BackendError(f"가상환경에서 분석 프로세스를 시작하지 못했습니다.\n{tail}")
        self.info = msg["hello"]

    def call(self, method, args):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            self.n += 1
            rid = self.n
            try:
                self.proc.stdin.write((json.dumps({"id": rid, "m": method, "a": args}) + "\n").encode("utf-8"))
                self.proc.stdin.flush()
            except OSError:
                self.close()
                raise BackendError("분석 프로세스와 연결이 끊겼습니다. 다시 시도하세요.") from None
            limit = TIMEOUTS.get(method, 120)
            end = time.time() + limit
            while True:
                try:
                    msg = self.q.get(timeout=max(0.1, end - time.time()))
                except queue.Empty:
                    self.close()
                    raise BackendError(f"{limit}초 안에 응답이 없어 분석 프로세스를 다시 시작합니다. "
                                       "import가 멈추는 모듈일 수 있습니다.") from None
                if msg is None:
                    tail = "\n".join(list(self.err)[-12:])
                    self.proc = None
                    raise BackendError(f"분석 프로세스가 종료됐습니다 (모듈이 프로세스를 끝냈거나 충돌).\n{tail}")
                if msg.get("id") != rid:
                    continue
                if msg.get("ok"):
                    return msg["r"]
                e = BackendError(msg.get("error", "알 수 없는 오류"))
                e.trace = msg.get("trace", "")
                raise e

    def close(self):
        p, self.proc = self.proc, None
        if p is not None:
            try:
                p.stdin.close()
            except Exception:
                pass
            try:
                p.kill()
            except Exception:
                pass


class SelfWorker(WorkerBackend):
    """같은 파이썬의 작업 프로세스. 시작부터 안 되면(권한·백신 등) 이 프로세스 안 분석(LocalBackend)으로 넘어간다"""

    def __init__(self, python, root):
        super().__init__(python, root)
        self._fallback = None
        self._started = False       # 한 번이라도 떴으면, 그 뒤의 오류는 넘기지 않고 그대로 (모듈 오류·시간 초과 등)
        self.info = {"python": platform.python_version(), "executable": sys.executable, "prefix": sys.prefix}

    def _start(self):
        super()._start()
        self._started = True

    def call(self, method, args):
        if self._fallback is None:
            try:
                return super().call(method, args)
            except (BackendError, OSError):
                if self._started:
                    raise
                self._fallback = LocalBackend()
        return self._fallback.call(method, args)


# ════════════════════════════════════════════════════════════════════
#  pywebview JS API  (공개 메서드 = JS에서 window.pywebview.api.<이름>)
#  상태 속성은 모두 _ 로 시작해야 pywebview가 탐색하지 않는다.
# ════════════════════════════════════════════════════════════════════
def _wrap(fn):
    def inner(self, *a):
        try:
            return {"ok": True, "data": fn(self, *a)}
        except BaseException as e:  # noqa: BLE001
            msg = str(e) if isinstance(e, (AIError, BackendError, ValueError)) else f"{type(e).__name__}: {e}"
            return {"ok": False, "error": msg,
                    "trace": getattr(e, "trace", "") or "\n".join(traceback.format_exc().strip().splitlines()[-6:])}
    inner.__name__ = fn.__name__
    inner.__doc__ = fn.__doc__
    return inner


class App:
    def __init__(self):
        self._lock = threading.RLock()
        self._cfg = load_config()
        if migrate_keys(self._cfg):
            save_config(self._cfg)
        self._jobs = {}
        self._host = None       # Code Tutor 안에서 열면 {"name": "Code Tutor", "focus": 그 창을 앞으로 가져오는 함수}
        self._window = None
        self._env_id = "local"
        self._backend = local_backend()
        self._pool = collections.OrderedDict([("local", self._backend)])
        self._act_lock = threading.RLock()   # 환경 켜기는 한 번에 하나씩 (_activate)   # 환경 id → 분석 프로세스 (최근 것 POOL_MAX개)
        self._pending_env = self._cfg.get("active_env") or None
        atexit.register(self.close_all)

    POOL_MAX = 3      # 환경을 오가도 다시 띄우지 않고 쓰는 분석 프로세스 수 (무거운 라이브러리를 불러 둔 프로세스는 메모리를 많이 씀)

    def close_all(self):
        """이 엔진의 분석 프로세스 모두 끄기 (창을 닫거나 앱을 끝낼 때)"""
        for b in list(self._pool.values()) + [self._backend]:
            try:
                b.close()
            except Exception:
                pass
        self._pool.clear()

    def _fresh(self):
        """설정을 파일에서 새로 읽는다 (Code Tutor 등 다른 곳에서 바꿨을 수 있음)."""
        self._cfg = load_config()
        return self._cfg

    def _edit(self, fn):
        self._cfg = update_config(fn)
        return self._cfg

    # ── 환경 ─────────────────────────────────────────────────────
    def _envs(self):
        return self._fresh().setdefault("envs", [])

    def _env_by_id(self, eid):
        return next((e for e in self._envs() if e["id"] == eid), None)

    def _activate(self, eid):
        # 동시에 두 곳에서 환경을 켜면(파일 열 때 자동 연결 + 바로 이름 조회 등) 같은 환경 프로세스를 두 개 띄우고
        # 하나를 끄면서 그걸 쓰던 조회가 '분석 프로세스가 종료됐습니다'로 실패 → 한 번에 하나씩, 뒤에 온 쪽은 먼저 띄운 것을 재사용
        with self._act_lock:
            return self._activate_locked(eid)

    def _activate_locked(self, eid):
        eid = "local" if eid in (None, "", "local") else eid
        if eid == self._env_id and self._backend is self._pool.get(eid):
            return
        new = self._pool.get(eid)                # 전에 쓴 환경이면 그 프로세스를 그대로 (import·목록을 다시 하지 않음)
        if eid != "local":
            env = self._env_by_id(eid)
            if env is None:
                raise ValueError("등록되지 않은 환경입니다.")
            if not Path(env["python"]).exists():
                raise ValueError(f"파이썬을 찾을 수 없습니다: {env['python']}\n가상환경을 지웠거나 옮겼다면 환경을 다시 추가하세요.")
            if new is not None and getattr(new, "python", None) != str(env["python"]):
                new = None                       # 같은 id인데 파이썬이 바뀜
            if new is None:
                new = WorkerBackend(env["python"], env.get("root"))
                new.call("scan", [False])        # 시작 + 목록 준비 (실패하면 예외)
        elif new is None:
            new = local_backend()
        with self._lock:
            old, self._backend, self._env_id = self._backend, new, eid
            try:
                self._edit(lambda c: c.__setitem__("active_env", None if eid == "local" else eid))
            except Exception:
                pass
            self._pool[eid] = new
            self._pool.move_to_end(eid)
            drop = []
            while len(self._pool) > self.POOL_MAX:   # 오래 안 쓴 환경의 프로세스부터 끔 (지금 것은 남김)
                k, b = next(iter(self._pool.items()))
                if b is new:
                    self._pool.move_to_end(k)
                    continue
                drop.append(self._pool.pop(k))
        if old is not new and all(b is not old for b in self._pool.values()):
            drop.append(old)
        for b in drop:
            try:
                b.close()
            except Exception:
                pass

    def _call(self, method, *args):
        with self._act_lock:     # 환경을 켜는 중이면(저장된 환경·env_select) 다 켜질 때까지 기다렸다가 새 프로세스를 씀 — 분석 호출 자체는 잠그지 않음
            if self._pending_env:
                eid, self._pending_env = self._pending_env, None
                try:
                    self._activate(eid)
                except Exception as e:
                    self._cfg["active_env"] = None
                    self._startup_warning = f"저장된 가상환경을 시작하지 못해 기본 파이썬으로 열었습니다.\n{e}"
            backend = self._backend
        return backend.call(method, list(args))

    @_wrap
    def env_list(self):
        envs = [{"id": "local", "name": "기본 파이썬", "python": sys.executable,
                 "version": platform.python_version(), "root": "", "uv": False, "builtin": True}]
        for e in self._envs():
            # 폴더를 지우거나 옮겨 파이썬이 없어진 환경 → 화면에 '찾을 수 없음' 표시
            envs.append(dict(e, builtin=False, missing=not Path(e["python"]).is_file()))
        active = self._pending_env or self._env_id
        return {"active": active if any(e["id"] == active for e in envs) else "local", "envs": envs}

    @_wrap
    def env_add(self, path, name=""):
        py, venv, root = find_interpreter(path)
        info = probe_interpreter(py)
        cfg = read_pyvenv_cfg(venv) if venv else {}
        root = Path(root)
        with self._lock:
            for e in self._envs():
                if os.path.normcase(e["python"]) == os.path.normcase(str(py)):
                    return {"id": e["id"], "existing": True}
            eid = uuid.uuid4().hex[:8]
            ent = {"id": eid, "name": (name or "").strip() or root.name or str(root),
                   "python": str(py), "venv": str(venv or ""), "root": str(root),
                   "version": info["v"], "uv": bool(cfg.get("uv")),
                   "kind": "uv" if cfg.get("uv") else ("venv" if venv else "인터프리터")}
            self._edit(lambda c: c.setdefault("envs", []).append(ent))
        return {"id": eid, "existing": False}

    @_wrap
    def env_remove(self, eid):
        with self._lock:
            self._edit(lambda c: c.__setitem__("envs", [e for e in c.get("envs") or [] if e["id"] != eid]))
        if self._env_id == eid:
            self._activate("local")
        return True

    @_wrap
    def env_select(self, eid):
        self._pending_env = None
        self._activate(eid)
        return self._backend.info

    @_wrap
    def env_pick_folder(self):
        w = self._window
        if w is None:
            return None
        import webview
        ft = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if ft is None:
            ft = getattr(webview, "FOLDER_DIALOG")
        r = w.create_file_dialog(ft)
        if not r:
            return ""
        return r[0] if isinstance(r, (list, tuple)) else str(r)

    # ── 분석 (활성 환경으로 전달) ────────────────────────────────
    @_wrap
    def lookup(self, dotted, hints=None):
        return self._call("lookup", dotted, hints)

    @_wrap
    def scan(self, refresh=False):
        self._startup_warning = None
        d = self._call("scan", refresh)
        d["env"] = self._env_id
        d["warning"] = getattr(self, "_startup_warning", None)
        return d

    @_wrap
    def stale(self):
        return self._call("stale")

    @_wrap
    def load(self, name, opts=None):
        return self._call("load", name, opts)

    @_wrap
    def children(self, mid, opts=None):
        return self._call("children", mid, opts)

    @_wrap
    def search(self, query, opts=None):
        return self._call("search", query, opts)

    @_wrap
    def detail(self, mid, opts=None):
        return self._call("detail", mid, opts)

    @_wrap
    def source(self, mid):
        return self._call("source", mid)

    @_wrap
    def map_data(self, mid=None, opts=None):
        return self._call("map_data", mid, opts)

    @_wrap
    def inherit(self, ref):
        return self._call("inherit", ref)

    @_wrap
    def cheatsheet(self):
        return self._call("cheatsheet")

    @_wrap
    def pydoc_text(self):
        return self._call("pydoc_text")

    @_wrap
    def open_url(self, url):
        if re.match(r"^https?://", url or ""):
            webbrowser.open(url)
        return True

    # ── AI ───────────────────────────────────────────────────────
    def _prov(self, pid):
        if pid not in PROVIDERS:
            raise ValueError(f"알 수 없는 공급자: {pid}")
        p = PROVIDERS[pid]
        c = (self._fresh().get("providers") or {}).get(pid, {})
        key, src = key_get(pid), "자격 증명 관리자"
        if not key and c.get("key"):           # keyring이 없을 때 예전 방식으로 남아 있는 키
            key, src = c["key"], "설정 파일(평문)"
        if not key:
            src = ""
        if not key:
            for e in p["env"]:
                if os.environ.get(e):
                    key, src = os.environ[e], f"환경변수 {e}"
                    break
        return {"base": c.get("base") or p["base"], "key": key, "key_source": src,
                "model": c.get("model", "")}

    @_wrap
    def host_info(self):
        """이 ModViz 창을 연 앱(Code Tutor) — 없으면(단독 실행) None. 왼쪽 위 전환 버튼용"""
        return {"name": self._host["name"]} if self._host else None

    @_wrap
    def host_focus(self):
        if not self._host:
            raise ValueError("이 ModViz는 단독으로 실행되어 전환할 창이 없습니다.")
        self._host["focus"]()
        return True

    @_wrap
    def ui_prefs(self):
        """화면 설정 — 오른쪽 버튼 끌기 스크롤 방향·속도. Code Tutor와 공유 (어느 쪽에서 바꿔도 같이 바뀜)."""
        return ui_prefs_norm(self._fresh())

    @_wrap
    def ui_save(self, prefs):
        p = ui_prefs_norm({**self._fresh(), **(prefs or {})})     # 보낸 것만 바꾸고 나머지는 그대로
        with self._lock:
            self._edit(lambda c: c.update(p))
        return p

    @_wrap
    def ai_config(self):
        out = {}
        for pid, p in PROVIDERS.items():
            r = self._prov(pid)
            k = r["key"]
            out[pid] = {"label": p["label"], "hint": p["hint"], "base": r["base"],
                        "default_base": p["base"], "model": r["model"],
                        "needs_key": p["needs_key"], "has_key": bool(k),
                        "key_source": r["key_source"],
                        "masked": ("…" + k[-4:]) if len(k) > 12 else ("설정됨" if k else ""),
                        "env": p["env"]}
        return {"providers": out, "active": self._cfg.get("provider") or "openai",
                "config_path": str(CONFIG_FILE), "keyring": _keyring is not None}

    @_wrap
    def ai_save(self, pid, data):
        if pid not in PROVIDERS:
            raise ValueError(pid)
        data = data or {}
        if data.get("clear_key"):
            key_del(pid)
        elif data.get("key"):
            key_put(pid, data["key"].strip())

        def fn(cfg):
            c = cfg.setdefault("providers", {}).setdefault(pid, {})
            if data.get("clear_key") or data.get("key"):
                c.pop("key", None)
            if "base" in data:
                b = (data.get("base") or "").strip().rstrip("/")
                if b and b != PROVIDERS[pid]["base"]:
                    c["base"] = b
                else:
                    c.pop("base", None)
            if data.get("model") is not None:
                c["model"] = data["model"].strip()
            if data.get("activate"):
                cfg["provider"] = pid
        with self._lock:
            self._edit(fn)
        return True

    @_wrap
    def ai_models(self, pid):
        r = self._prov(pid)
        if PROVIDERS[pid]["needs_key"] and not r["key"]:
            raise AIError("API 키가 없습니다. [AI 설정]에서 키를 입력하세요.")
        ms = list_models(pid, r["base"], r["key"])
        saved = r["model"]
        if pid == "gemini" and saved and any(t in saved.lower() for t in GEMINI_SKIP):
            with self._lock:
                try:
                    self._edit(lambda c: c.setdefault("providers", {}).setdefault(pid, {}).pop("model", None))
                except Exception:
                    pass
        return ms

    @_wrap
    def ai_start(self, pid, model, mid=None, question="", style="learn", level="beginner"):
        model = (model or "").strip()
        if not model:
            raise AIError("모델을 선택하거나 입력하세요.")
        r = self._prov(pid)
        if PROVIDERS[pid]["needs_key"] and not r["key"]:
            raise AIError("API 키가 없습니다. [AI 설정]에서 키를 입력하세요.")
        tp = self._call("ai_prompt", mid, question, style, level)
        title, hid = tp["title"], uuid.uuid4().hex[:10]

        def save(job):          # 해설 하나 = 탭 하나. 소스 맥락도 함께 저장해 나중에 그 탭에서 이어서 물을 수 있게
            ent = {"id": hid, "key": title, "module": tp.get("module", ""), "kind": tp.get("kind", ""), "qa": [],
                   "provider": pid, "label": PROVIDERS[pid]["label"], "model": model,
                   "style": AI_STYLES.get(style, ""), "level": AI_LEVELS.get(level, ""),
                   "text": job["text"], "ctx": (tp.get("ctx") or "")[:HIST_CTX],
                   "at": time.strftime("%Y-%m-%d %H:%M"), "ts": time.time(), "open": True,
                   "stopped": job["stop"].is_set(), "error": job["error"]}
            hist_edit(lambda h: h.append(ent))
        return {"job": self._spawn(pid, model, r, tp, save), "title": title, "hid": hid}

    @_wrap
    def ai_ask(self, pid, model, hid, question, level="beginner"):
        """해설 탭(hid)에 이어서 묻는다. 그 해설을 만들 때 저장한 소스 맥락을 쓰므로
        지금 열린 모듈·가상환경과 상관없이 지난 탭에서도 물을 수 있다. 답은 그 해설의 qa에 붙는다."""
        model, question = (model or "").strip(), (question or "").strip()
        if not model:
            raise AIError("모델을 선택하거나 입력하세요.")
        if not question:
            raise ValueError("질문을 입력하세요.")
        ent = _hist_find(hist_load(), hid)
        if ent is None:
            raise ValueError("질문할 해설을 찾을 수 없습니다. 이력에서 지웠다면 해설을 다시 생성하세요.")
        r = self._prov(pid)
        if PROVIDERS[pid]["needs_key"] and not r["key"]:
            raise AIError("API 키가 없습니다. [AI 설정]에서 키를 입력하세요.")
        level = level if level in AI_LEVELS else "beginner"
        ctx = ent.get("ctx") or f"[해설 대상: `{ent['key']}` (모듈 {ent.get('module', '')}) — 소스 맥락이 저장돼 있지 않음]"
        tp = {"title": ent["key"], "system": SYSTEM_PROMPT,
              "prompt": ctx + "\n\n" + "─" * 30 + "\n" + build_follow(
                  level, ent["key"], {"base": ent["text"], "qa": ent.get("qa") or [], "q": question})}

        def save(job):
            item = {"q": question, "a": job["text"], "model": model, "at": time.strftime("%H:%M"),
                    "stopped": job["stop"].is_set(), "error": job["error"]}
            hist_edit(lambda h: (_hist_find(h, hid) or {}).setdefault("qa", []).append(item))
        return {"job": self._spawn(pid, model, r, tp, save), "title": ent["key"], "hid": hid}

    @_wrap
    def ai_fields_cached(self, keys):
        d = fields_all()
        return {k: d[k]["desc"] for k in keys or [] if k in d}

    @_wrap
    def ai_fields(self, pid, model, mid, key, qualname, term, rows, level="beginner"):
        """설명의 'Output:' 같은 항목 목록 → 항목마다 한 줄 뜻 풀이 (AI). 끝나면 key로 캐시"""
        model = (model or "").strip()
        if not model:
            raise AIError("모델을 선택하거나 입력하세요.")
        r = self._prov(pid)
        if PROVIDERS[pid]["needs_key"] and not r["key"]:
            raise AIError("API 키가 없습니다. [AI 설정]에서 키를 입력하세요.")
        rows = [x for x in rows or [] if isinstance(x, list) and len(x) == 4][:80]
        if not rows:
            raise ValueError("풀이할 항목이 없습니다.")
        level = level if level in AI_LEVELS else "beginner"
        tp = self._call("ai_prompt", mid, "", "learn", level)
        tp = {"title": qualname, "system": SYSTEM_PROMPT,
              "prompt": (tp.get("ctx") or "") + "\n\n" + "─" * 30 + "\n" + fields_ask(qualname, term, rows, level)}
        names = [x[0] for x in rows]

        def save(job):
            got = fields_parse(job["text"], names)
            if got and not job["error"] and not job["stop"].is_set():
                fields_put(key, got)
        return {"job": self._spawn(pid, model, r, tp, save)}

    @_wrap
    def ai_qa_remove(self, hid, qi):
        def fn(h):
            e = _hist_find(h, hid)
            if e and 0 <= qi < len(e.get("qa") or []):
                e["qa"].pop(qi)
        hist_edit(fn)
        return True

    # ── 해설 탭·이력 ───────────────────────────────────────────────
    @_wrap
    def ai_tabs(self):
        """열린 탭 (만든 순서)"""
        return [_hist_summary(e) for e in sorted(hist_load(), key=lambda e: e.get("ts", 0)) if e.get("open")]

    @_wrap
    def ai_entry(self, hid):
        e = _hist_find(hist_load(), hid)
        if e is None:
            raise ValueError("이 해설은 이력에서 지워졌습니다.")
        d = {k: v for k, v in e.items() if k != "ctx"}
        d["has_ctx"] = bool(e.get("ctx"))
        return d

    def _set_open(self, hid, on):
        hist_edit(lambda h: (_hist_find(h, hid) or {}).__setitem__("open", on))
        return True

    @_wrap
    def ai_tab_close(self, hid):
        return self._set_open(hid, False)

    @_wrap
    def ai_tab_open(self, hid):
        return self._set_open(hid, True)

    @_wrap
    def ai_history_list(self):
        """모든 해설 (최근 것부터) — 닫은 탭 다시 열기·지우기용"""
        return {"items": [_hist_summary(e) for e in sorted(hist_load(), key=lambda e: e.get("ts", 0), reverse=True)],
                "path": str(_hist_file()), "max": HIST_MAX}

    @_wrap
    def ai_history_delete(self, hid):
        hist_edit(lambda h: h.__setitem__(slice(None), [e for e in h if e.get("id") != hid]))
        return True

    def _spawn(self, pid, model, r, tp, save):
        """AI 스트리밍 작업을 스레드로 시작한다. 끝나면 글자가 있을 때 save(job)으로 기록."""
        prompt, system = tp["prompt"], tp.get("system") or SYSTEM_PROMPT
        opts = {"num_ctx": ollama_ctx(system, prompt), "temperature": 0.4} if pid == "ollama" else {}
        job = {"text": "", "done": False, "error": None, "stop": threading.Event(),
               "lock": threading.Lock(), "started": time.time()}
        jid = uuid.uuid4().hex[:12]
        self._jobs[jid] = job
        def remember(cfg):
            cfg.setdefault("providers", {}).setdefault(pid, {})["model"] = model
            cfg["provider"] = pid
        with self._lock:
            try:
                self._edit(remember)
            except Exception:
                pass

        def run():
            try:
                attempt = 0
                while True:
                    try:
                        for chunk in STREAMERS[pid](r["base"], r["key"], model, system, prompt, opts):
                            if job["stop"].is_set():
                                break
                            if job.get("wait"):
                                job["wait"] = None
                            with job["lock"]:
                                job["text"] += chunk
                        break
                    except AIBusy as e:      # 서버 붐빔: 아직 받은 글이 없으면 기다렸다가 다시 연결 ([중지]로 그만)
                        if job["text"]:
                            raise
                        attempt += 1
                        delay = BUSY_DELAYS[min(attempt, len(BUSY_DELAYS)) - 1]
                        job["wait"] = {"attempt": attempt, "code": e.code, "until": time.time() + delay, "msg": str(e)[:300]}
                        if job["stop"].wait(delay):
                            raise AIError(f"AI 서버 연결이 불안정해(HTTP {e.code}) 다시 연결을 기다리다가 취소했습니다.") from None
                job["wait"] = None
            except BaseException as e:  # noqa: BLE001
                job["error"] = str(e) if isinstance(e, AIError) else f"{type(e).__name__}: {e}"
            finally:
                if job["text"].strip():
                    save(job)      # done보다 먼저 기록해야 화면이 바로 기록을 읽을 수 있다
                job["done"] = True
        threading.Thread(target=run, daemon=True).start()
        return jid

    # ── 실습 모드 ───────────────────────────────────────────────
    @_wrap
    def practice_load(self, key):
        e = practice_all().get(key)
        if e:
            practice_edit(lambda d: d.get(key, {}).__setitem__("ts", time.time()))
        return {k: v for k, v in (e or {}).items() if k != "ctx"}

    @_wrap
    def practice_save(self, key, code):
        if not key:
            return False
        code = (code or "")[:PRACTICE_CODE_MAX]
        practice_edit(lambda d: d.setdefault(key, {"key": key}).update(code=code, ts=time.time()))
        return True

    @_wrap
    def practice_brief(self, pid, model, mid=None, level="beginner"):
        """고른 멤버(없으면 모듈)의 실습 가이드: 무엇을 만들 수 있나·현업 활용·인자/반환 타입과 이유·반복문·조건문·연계 함수·오류와 버그·과제·시작 코드"""
        model = (model or "").strip()
        if not model:
            raise AIError("모델을 선택하거나 입력하세요.")
        r = self._prov(pid)
        if PROVIDERS[pid]["needs_key"] and not r["key"]:
            raise AIError("API 키가 없습니다. [AI 설정]에서 키를 입력하세요.")
        level = level if level in PRACTICE_LEVELS else "beginner"
        tp0 = self._call("ai_prompt", mid, "", "learn", level)
        title, ctx = tp0["title"], tp0.get("ctx") or ""
        tp = {"title": title, "system": SYSTEM_PROMPT,
              "prompt": ctx + "\n\n" + "─" * 30 + "\n" + PRACTICE_BRIEF.format(title=title, level=PRACTICE_LEVELS[level])}

        def save(job):
            practice_edit(lambda d: d.setdefault(title, {"key": title}).update(
                brief=job["text"], ctx=ctx[:HIST_CTX], module=tp0.get("module", ""), kind=tp0.get("kind", ""),
                level=level, model=model, at=time.strftime("%Y-%m-%d %H:%M"), ts=time.time()))
        return {"job": self._spawn(pid, model, r, tp, save), "key": title}

    @_wrap
    def practice_guide(self, pid, model, key, code, cursor=1, run=None, level="beginner"):
        """Ctrl+/ — 학생이 지금까지 쓴 코드와 마지막 실행 결과를 읽고 다음 할 일·부족한 점·오류를 짚는다 (정답은 쓰지 않음)"""
        model = (model or "").strip()
        if not model:
            raise AIError("모델을 선택하거나 입력하세요.")
        if not (code or "").strip():
            raise ValueError("아직 쓴 코드가 없습니다 — 시작 코드를 넣거나 몇 줄 써 본 뒤 Ctrl+/를 누르세요.")
        r = self._prov(pid)
        if PROVIDERS[pid]["needs_key"] and not r["key"]:
            raise AIError("API 키가 없습니다. [AI 설정]에서 키를 입력하세요.")
        level = level if level in PRACTICE_LEVELS else "beginner"
        ent = practice_all().get(key) or {}
        ctx = ent.get("ctx") or f"[실습 대상: `{key}` — 소스 맥락 없음]"
        lines = (code or "")[:PRACTICE_CODE_MAX].split("\n")
        numbered = "\n".join(f"{i:>4}| {l}" for i, l in enumerate(lines, 1))
        if run:
            out = (run.get("stdout") or "")[-2500:]
            err = (run.get("stderr") or "")[-3000:]
            run_txt = (f"종료 코드 {run.get('code')}{' (시간 초과로 멈춤)' if run.get('timeout') else ''}"
                       f"{' · 실행한 뒤 코드를 고침' if run.get('stale') else ''}\n[출력]\n{out or '(없음)'}\n[오류]\n{err or '(없음)'}")
        else:
            run_txt = "(아직 실행하지 않음)"
        tp = {"title": key, "system": SYSTEM_PROMPT,
              "prompt": ctx + "\n\n" + "─" * 30 + "\n" + PRACTICE_GUIDE.format(
                  title=key, level=PRACTICE_LEVELS[level], task=practice_task(ent.get("brief")),
                  cursor=int(cursor or 1), code=numbered, run=run_txt)}

        def save(job):
            def f(d):
                e = d.setdefault(key, {"key": key})
                e.setdefault("guides", []).append({"at": time.strftime("%m-%d %H:%M"), "text": job["text"], "lines": len(lines)})
                e["guides"] = e["guides"][-20:]
                e["ts"] = time.time()
            practice_edit(f)
        return {"job": self._spawn(pid, model, r, tp, save), "key": key}

    @_wrap
    def practice_ask(self, pid, model, key, question, code="", level="beginner"):
        """실습 AI 가이드에 이어서 묻기 — 지금 코드·방금 가이드·앞 질문을 함께 보냄. 답은 그 가이드의 qa에 붙는다"""
        model, question = (model or "").strip(), (question or "").strip()
        if not model:
            raise AIError("모델을 선택하거나 입력하세요.")
        if not question:
            raise ValueError("질문을 입력하세요.")
        r = self._prov(pid)
        if PROVIDERS[pid]["needs_key"] and not r["key"]:
            raise AIError("API 키가 없습니다. [AI 설정]에서 키를 입력하세요.")
        level = level if level in PRACTICE_LEVELS else "beginner"
        ent = practice_all().get(key) or {}
        guides = ent.get("guides") or []
        g = guides[-1] if guides else {}
        gi = len(guides) - 1 if guides else None           # 이 가이드에 답을 붙임 (그 사이 새 가이드가 생겨도)
        prev = "\n\n".join(f"Q: {x['q']}\nA: {x['a'][:1500]}" for x in (g.get("qa") or [])[-6:]) or "(없음)"
        numbered = "\n".join(f"{i:>4}| {l}" for i, l in enumerate((code or "")[:PRACTICE_CODE_MAX].split("\n"), 1)) if (code or "").strip() else "(아직 코드 없음)"
        ctx = ent.get("ctx") or f"[실습 대상: `{key}` — 소스 맥락 없음]"
        tp = {"title": key, "system": SYSTEM_PROMPT,
              "prompt": ctx + "\n\n" + "─" * 30 + "\n" + PRACTICE_ASK.format(
                  title=key, level=PRACTICE_LEVELS[level], task=practice_task(ent.get("brief")), code=numbered,
                  guide=(g.get("text") or "(아직 AI 가이드를 받지 않음)")[:6000], qa=prev, question=question)}

        def save(job):
            def f(d):
                e = d.setdefault(key, {"key": key})
                gs = e.setdefault("guides", [])
                if gi is None or gi >= len(gs):
                    gs.append({"at": time.strftime("%m-%d %H:%M"), "text": "", "lines": 0})
                    tgt = gs[-1]
                else:
                    tgt = gs[gi]
                tgt.setdefault("qa", []).append({"q": question, "a": job["text"], "at": time.strftime("%H:%M")})
                tgt["qa"] = tgt["qa"][-30:]
                e["ts"] = time.time()
            practice_edit(f)
        return {"job": self._spawn(pid, model, r, tp, save), "key": key}

    @_wrap
    def practice_risks(self, code):
        return practice_risks(code)

    @_wrap
    def practice_run(self, code, timeout=30):
        """실습 코드를 지금 탐색 환경의 파이썬으로 실행 (임시 폴더, 화면 없는 matplotlib, input() 없음, 시간 제한)"""
        py = getattr(self._backend, "python", None) or self_python()
        d = Path(tempfile.gettempdir()) / "modviz_practice"
        d.mkdir(exist_ok=True)
        f = d / "practice.py"
        f.write_text(code or "", encoding="utf-8")
        env = dict(_clean_env(), MPLBACKEND="Agg")
        t0 = time.time()
        try:
            r = subprocess.run([py, "-u", str(f)], cwd=str(d), input=b"", capture_output=True, timeout=max(3, min(int(timeout or 30), 120)),
                               env=env, **_popen_flags())
            out, err, rc, to = r.stdout, r.stderr, r.returncode, False
        except subprocess.TimeoutExpired as e:
            out, err, rc, to = e.stdout or b"", e.stderr or b"", None, True
        dec = lambda b: (b or b"").decode("utf-8", "replace").replace("\r\n", "\n")
        err_s = dec(err)
        lines = re.findall(r'File "[^"]*practice\.py", line (\d+)', err_s)
        return {"stdout": dec(out)[-20000:], "stderr": err_s[-20000:], "code": rc, "timeout": to,
                "secs": round(time.time() - t0, 2), "python": py, "error_line": int(lines[-1]) if lines else None}

    @_wrap
    def ai_poll(self, jid, offset=0):
        job = self._jobs.get(jid)
        if job is None:
            raise KeyError("작업이 없습니다.")
        with job["lock"]:
            text = job["text"]
        w = job.get("wait")
        return {"chunk": text[offset:], "offset": len(text), "done": job["done"],
                "error": job["error"], "elapsed": round(time.time() - job["started"], 1),
                "wait": {"attempt": w["attempt"], "code": w["code"], "left": max(0, round(w["until"] - time.time()))} if w and not job["done"] else None}

    @_wrap
    def ai_stop(self, jid):
        job = self._jobs.get(jid)
        if job:
            job["stop"].set()
        return True



Api = App   # 이전 이름 호환


# ════════════════════════════════════════════════════════════════════
#  UI (HTML/CSS/JS) — pywebview 창에 그대로 로드됨
# ════════════════════════════════════════════════════════════════════
HTML = r'''<!doctype html>
<html lang="ko" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ModViz</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&display=swap">
<style>
:root{
  --font-ui:"Pretendard Variable",Pretendard,"Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR","Noto Sans CJK KR",system-ui,sans-serif;
  --font-mono:"JetBrains Mono","D2Coding","Cascadia Code",Consolas,"Noto Sans Mono","DejaVu Sans Mono",monospace;
  --r-sm:6px; --r-md:10px; --r-lg:14px;
}
:root[data-theme="dark"]{
  --bg:#0f1218; --panel:#141821; --raised:#1a1f2b; --sunk:#0c0f14; --line:#252b39; --line-soft:#1d2230;
  --text:#e7eaf2; --muted:#9097ab; --faint:#5f6779;
  --accent:#5aa0d8; --accent-ink:#0b1622; --accent-soft:rgba(90,160,216,.14);
  --hl:#ffd43b; --hl-soft:rgba(255,212,59,.22);
  --k-module:#6aa9ff; --k-class:#b892ff; --k-exception:#ff7f93; --k-function:#4fd1a5; --k-method:#4fd1a5; --k-property:#f5b75a; --k-data:#9ba6bc;
  --t-k:#c6a0ff; --t-s:#9fe0a6; --t-n:#f5b75a; --t-c:#6b7489; --t-f:#7cc7ff; --t-b:#ffd479; --t-d:#f5b75a; --t-pr:#ff7f93; --t-call:#9ccfff;
  --ok:#4fd1a5; --warn:#f5b75a; --err:#ff7f93;
  --shadow:0 18px 50px rgba(0,0,0,.45);
}
:root[data-theme="light"]{
  --bg:#f2f4f8; --panel:#ffffff; --raised:#f7f8fb; --sunk:#f4f6fa; --line:#dfe3ec; --line-soft:#eceff5;
  --text:#1a2030; --muted:#5b6377; --faint:#9aa1b2;
  --accent:#2f6fa3; --accent-ink:#ffffff; --accent-soft:rgba(47,111,163,.10);
  --hl:#e0b100; --hl-soft:rgba(255,212,59,.45);
  --k-module:#2563c9; --k-class:#7a4bd6; --k-exception:#cc3352; --k-function:#13865e; --k-method:#13865e; --k-property:#b86e0a; --k-data:#5b6577;
  --t-k:#7a3fd1; --t-s:#1a7f37; --t-n:#b35900; --t-c:#8a93a6; --t-f:#0b63b6; --t-b:#9a6700; --t-d:#b35900; --t-pr:#cc3352; --t-call:#0b63b6;
  --ok:#13865e; --warn:#b86e0a; --err:#cc3352;
  --shadow:0 18px 50px rgba(30,40,70,.16);
}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font-family:var(--font-ui);font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased}
#dsCover{position:fixed;inset:0;z-index:2147483647;cursor:ns-resize;user-select:none;background:transparent}
#dsCover.xy{cursor:move}
input.clr.has-val{padding-right:28px!important;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2 2l8 8M10 2l-8 8' stroke='%23626a7c' stroke-width='1.7' stroke-linecap='round'/%3E%3C/svg%3E")!important;background-repeat:no-repeat!important;background-position:right 9px center!important;background-size:11px 11px!important} input.clr.has-val.clr-hot{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2 2l8 8M10 2l-8 8' stroke='%23c8cfdc' stroke-width='1.7' stroke-linecap='round'/%3E%3C/svg%3E")!important}
:root[data-theme="light"] input.clr.has-val{padding-right:28px!important;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2 2l8 8M10 2l-8 8' stroke='%23a2a9b8' stroke-width='1.7' stroke-linecap='round'/%3E%3C/svg%3E")!important;background-repeat:no-repeat!important;background-position:right 9px center!important;background-size:11px 11px!important} :root[data-theme="light"] input.clr.has-val.clr-hot{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2 2l8 8M10 2l-8 8' stroke='%23353c4d' stroke-width='1.7' stroke-linecap='round'/%3E%3C/svg%3E")!important}
button,input,textarea,select{font:inherit;color:inherit}
button{cursor:pointer}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.mono{font-family:var(--font-mono)}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:var(--line);border-radius:10px;border:2px solid transparent;background-clip:padding-box}
::-webkit-scrollbar-thumb:hover{background:var(--faint);background-clip:padding-box;border:2px solid transparent}
::-webkit-scrollbar-track,::-webkit-scrollbar-corner{background:transparent}
::selection{background:var(--accent-soft)}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
code{font-family:var(--font-mono);font-size:.88em;background:var(--raised);border:1px solid var(--line-soft);padding:.08em .38em;border-radius:5px}

#app{display:grid;grid-template-columns:300px 1fr;height:100vh;overflow:hidden}

/* ── sidebar ── */
#side{display:flex;flex-direction:column;background:var(--panel);border-right:1px solid var(--line);min-height:0}
.brand{display:flex;align-items:center;gap:10px;padding:18px 18px 14px;font-weight:700;font-size:17px;letter-spacing:-.01em}
.brand svg{flex:none}
.brand small{font-weight:500;color:var(--faint);font-size:12px;margin-left:auto;white-space:nowrap}
.hostbtn{display:inline-flex;align-items:center;gap:4px;height:22px;padding:0 7px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--muted);font:600 11px var(--font-ui);letter-spacing:0;cursor:pointer;white-space:nowrap}
.hostbtn:hover{color:var(--text);border-color:var(--accent)} .hostbtn[hidden]{display:none}
.envwrap{position:relative;margin:0 14px 10px}
.envbtn{display:flex;align-items:center;gap:9px;width:100%;padding:8px 10px;border-radius:var(--r-md);border:1px solid var(--line);background:var(--sunk);text-align:left}
.envbtn:hover{border-color:var(--faint)}
.envbtn .ei{width:26px;height:26px;border-radius:7px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent);flex:none}
.envbtn .et{flex:1;min-width:0;display:flex;flex-direction:column;line-height:1.3}
.envbtn .et b{font-size:13px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.envbtn .et span{font-size:11.5px;color:var(--faint);font-family:var(--font-mono);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.envbtn .chev{color:var(--faint);flex:none}
.uvtag{font-family:var(--font-mono);font-size:10.5px;font-weight:600;color:var(--hl);border:1px solid color-mix(in srgb,var(--hl) 45%,transparent);border-radius:4px;padding:0 4px;margin-left:5px;vertical-align:1px}
.misstag{font-size:10.5px;font-weight:650;color:var(--err);background:color-mix(in srgb,var(--err) 14%,transparent);border:1px solid color-mix(in srgb,var(--err) 45%,transparent);border-radius:4px;padding:0 5px;margin-left:5px;vertical-align:1px}
.envitem.missing .en,.envitem.missing .ev{opacity:.6} .envitem.missing .ep{color:var(--err);text-decoration:line-through;text-decoration-color:color-mix(in srgb,var(--err) 50%,transparent)}
.envmenu{position:absolute;left:0;right:0;top:calc(100% + 6px);z-index:30;background:var(--panel);border:1px solid var(--line);border-radius:var(--r-lg);box-shadow:var(--shadow);padding:6px;display:none;max-height:60vh;overflow:auto}
.envmenu.on{display:block}
.envitem{display:grid;grid-template-columns:16px minmax(0,1fr) auto;gap:2px 9px;align-items:center;padding:8px 8px;border-radius:var(--r-sm);cursor:pointer}
.envitem:hover{background:var(--raised)}
.envitem .ck{color:var(--accent);font-weight:700;font-size:13px}
.envitem .en{font-size:13px;font-weight:600;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.envitem .ep{grid-column:2/4;font-family:var(--font-mono);font-size:11px;color:var(--faint);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.envitem .ev{font-family:var(--font-mono);font-size:11.5px;color:var(--muted)}
.envitem .rm{grid-row:1;grid-column:3;border:0;background:transparent;color:var(--faint);width:22px;height:22px;border-radius:5px;display:none}
.envitem:hover .rm{display:inline-grid;place-items:center}
.envitem:hover .ev{display:none}
.envitem .rm:hover{background:var(--line);color:var(--err)}
.envmenu hr{border:0;border-top:1px solid var(--line-soft);margin:6px 2px}
.envadd{display:flex;align-items:center;gap:8px;width:100%;border:0;background:transparent;padding:8px;border-radius:var(--r-sm);color:var(--accent);font-weight:600;font-size:13px;text-align:left}
.envadd:hover{background:var(--raised)}
.form-row{display:flex;flex-direction:column;gap:6px;margin-bottom:16px}
.form-row > span{font-size:12.5px;color:var(--muted);font-weight:600}
.examples{margin:6px 0 0;padding:0;list-style:none;font-size:12.5px;color:var(--muted);display:grid;grid-template-columns:max-content 1fr;gap:4px 14px}
.examples code{font-size:12px}
.search{display:flex;align-items:center;gap:8px;margin:0 14px;padding:0 10px;height:36px;background:var(--sunk);border:1px solid var(--line);border-radius:var(--r-md)}
.search:focus-within{border-color:var(--accent)}
.search input{flex:1;border:0;background:transparent;outline:0;min-width:0}
.search svg{color:var(--faint);flex:none}
.cats{display:flex;flex-wrap:wrap;gap:4px;padding:10px 14px 6px}
.chip{border:1px solid var(--line);background:transparent;border-radius:999px;padding:3px 10px;font-size:12.5px;color:var(--muted)}
.chip:hover{color:var(--text);border-color:var(--faint)}
.chip.on{background:var(--accent);border-color:var(--accent);color:var(--accent-ink);font-weight:600}
.list-meta{display:flex;align-items:center;justify-content:space-between;padding:4px 18px 6px;color:var(--faint);font-size:12px}
.list{flex:1;overflow:auto;padding:2px 8px 10px;min-height:0}
.mi{display:flex;align-items:center;gap:9px;width:100%;border:0;background:transparent;text-align:left;padding:6px 10px;border-radius:var(--r-sm);color:var(--text)}
.mi:hover{background:var(--raised)}
.mi.on{background:var(--accent-soft);box-shadow:inset 2px 0 0 var(--accent)}
.mi .dot{width:7px;height:7px;border-radius:50%;flex:none;background:var(--faint)}
.li-sec{padding:10px 12px 4px;font-size:11.5px;color:var(--faint);font-weight:600}
.mi .dot.c-서드파티{background:var(--accent)} .mi .dot.c-빌트인{background:var(--k-class)} .mi .dot.c-로컬{background:var(--k-property)}
.mi .nm{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:var(--font-mono);font-size:13px}
.mi .vr{color:var(--faint);font-size:11.5px;font-family:var(--font-mono)}
.side-foot{padding:10px 18px;border-top:1px solid var(--line);color:var(--faint);font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

/* ── main ── */
#main{display:flex;flex-direction:column;min-width:0;min-height:0;position:relative}
#top{display:flex;align-items:center;gap:10px;padding:10px 18px;border-bottom:1px solid var(--line);min-height:58px}
.icon{display:inline-grid;place-items:center;width:34px;height:34px;border-radius:var(--r-md);border:1px solid transparent;background:transparent;color:var(--muted);flex:none}
.icon:hover{background:var(--raised);color:var(--text);border-color:var(--line)}
.icon:disabled{opacity:.35;pointer-events:none}
.crumbs{display:flex;align-items:baseline;gap:2px;font-family:var(--font-mono);font-size:16px;min-width:0;overflow:hidden;white-space:nowrap}
.crumbs button{border:0;background:transparent;padding:2px 3px;border-radius:5px;color:var(--muted)}
.crumbs button:hover{color:var(--text);background:var(--raised)}
.crumbs .cur{color:var(--text);font-weight:600}
.crumbs .sep{color:var(--faint);padding:0 1px}
.pill{display:inline-flex;align-items:center;gap:5px;border-radius:999px;padding:2px 9px;font-size:12px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.pill.v{font-family:var(--font-mono);color:var(--text)}
.pill.env{color:var(--hl);border-color:color-mix(in srgb,var(--hl) 40%,transparent)}
.badges{display:flex;gap:6px;flex:none}
.spacer{flex:1}
#openform input{width:230px;height:34px;padding:0 12px;border-radius:var(--r-md);border:1px solid var(--line);background:var(--sunk);outline:0;font-family:var(--font-mono);font-size:13px}
#openform input:focus{border-color:var(--accent)}
.toggles{display:flex;gap:4px;padding:3px;border:1px solid var(--line);border-radius:var(--r-md);background:var(--sunk)}
.tg{position:relative}
.tg input{position:absolute;opacity:0;pointer-events:none}
.tg span{display:block;padding:4px 10px;border-radius:7px;font-size:12.5px;color:var(--muted);cursor:pointer;user-select:none}
.tg span:hover{color:var(--text)}
.tg input:checked + span{background:var(--raised);color:var(--text);box-shadow:0 0 0 1px var(--line)}
.tg input:focus-visible + span{outline:2px solid var(--accent)}
#progress{position:absolute;left:0;right:0;top:57px;height:2px;overflow:hidden;opacity:0;transition:opacity .2s;z-index:5}
#progress.on{opacity:1}
#progress::after{content:"";position:absolute;inset:0;width:35%;background:linear-gradient(90deg,transparent,var(--accent),var(--hl),transparent);animation:slide 1.1s ease-in-out infinite}
@keyframes slide{from{transform:translateX(-100%)}to{transform:translateX(300%)}}

.tabs{display:flex;gap:2px;padding:0 14px;border-bottom:1px solid var(--line)}
.tab{position:relative;border:0;background:transparent;padding:11px 12px 10px;color:var(--muted);font-weight:500}
.tab:hover{color:var(--text)}
.tab.on{color:var(--text);font-weight:650}
.tab.on::after{content:"";position:absolute;left:10px;right:10px;bottom:-1px;height:2px;border-radius:2px;background:var(--accent)}
.tab:disabled{opacity:.35;pointer-events:none}
#view{flex:1;min-height:0;position:relative}
.pane{position:absolute;inset:0;display:none;min-height:0}
.pane.on{display:block}
.scroll{overflow:auto;height:100%}

/* ── buttons ── */
.btn{display:inline-flex;align-items:center;gap:7px;height:32px;padding:0 13px;border-radius:var(--r-md);border:1px solid var(--line);background:var(--raised);color:var(--text);font-size:13px;font-weight:500;white-space:nowrap}
.btn:hover{border-color:var(--faint)}
.btn:disabled{opacity:.4;pointer-events:none}
.btn.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-ink);font-weight:650}
.btn.primary:hover{filter:brightness(1.08)}
.btn.sm{height:27px;padding:0 10px;font-size:12.5px}
.btn.ghost{background:transparent}
.btn svg{flex:none}
.linkbtn{border:0;background:none;padding:0;color:var(--accent);font-size:13px}
.linkbtn:hover{text-decoration:underline}

/* ── glyphs & kinds ── */
.glyph{display:inline-grid;place-items:center;width:18px;height:18px;border-radius:5px;font:600 10.5px/1 var(--font-mono);flex:none;color:var(--c);background:color-mix(in srgb,var(--c) 16%,transparent);border:1px solid color-mix(in srgb,var(--c) 35%,transparent)}
.glyph.lg{width:44px;height:44px;border-radius:12px;font-size:19px}
.g-module{--c:var(--k-module)} .g-class{--c:var(--k-class)} .g-exception{--c:var(--k-exception)} .g-function{--c:var(--k-function)} .g-method{--c:var(--k-method)} .g-property{--c:var(--k-property)} .g-data{--c:var(--k-data)}
.ktag{display:inline-flex;align-items:center;border-radius:6px;padding:1px 8px;font-size:12px;font-weight:600;color:var(--c);background:color-mix(in srgb,var(--c) 14%,transparent)}
.flag{display:inline-flex;align-items:center;border-radius:6px;padding:1px 7px;font-size:11.5px;color:var(--muted);border:1px solid var(--line)}

/* ── welcome ── */
.welcome{max-width:760px;margin:0 auto;padding:12vh 32px 40px}
.welcome h1{font-size:30px;letter-spacing:-.02em;margin:0 0 8px;font-weight:700}
.welcome p{color:var(--muted);margin:0 0 26px;font-size:15px}
.welcome form{display:flex;gap:8px;margin-bottom:34px}
.welcome input{flex:1;height:48px;border-radius:var(--r-lg);border:1px solid var(--line);background:var(--panel);padding:0 18px;font-family:var(--font-mono);font-size:16px;outline:0}
.welcome input:focus{border-color:var(--accent);box-shadow:0 0 0 4px var(--accent-soft)}
.welcome .btn{height:48px;padding:0 22px;border-radius:var(--r-lg)}
.welcome h3{font-size:13px;color:var(--muted);font-weight:600;margin:22px 0 10px}
.picks{display:flex;flex-wrap:wrap;gap:6px}
.pick{border:1px solid var(--line);background:var(--panel);border-radius:8px;padding:5px 11px;font-family:var(--font-mono);font-size:13px}
.pick:hover{border-color:var(--accent);color:var(--accent)}
.pick small{color:var(--faint);margin-left:6px}

/* ── overview ── */
.ov{max-width:1180px;padding:30px 36px 60px}
.ov-hero{display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:36px;align-items:start;padding-bottom:28px;border-bottom:1px solid var(--line)}
.ov-name{font-family:var(--font-mono);font-size:38px;font-weight:600;letter-spacing:-.03em;margin:0 0 4px;word-break:break-all;line-height:1.15}
.ov-tags{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 16px}
.ov-lede{font-size:16.5px;line-height:1.7;max-width:68ch;margin:0;color:var(--text)}
.ov-lede.empty{color:var(--muted)}
.facts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:7px 16px;font-size:13px;margin:0;padding:16px 18px;background:var(--panel);border:1px solid var(--line);border-radius:var(--r-lg)}
.facts dt{color:var(--muted)}
.facts dd{margin:0;min-width:0;overflow-wrap:anywhere}
.facts dd.mono{font-size:12px}
.comp{padding:26px 0;border-bottom:1px solid var(--line)}
.comp-head{display:flex;align-items:baseline;gap:14px;margin-bottom:14px}
.comp-head h2{margin:0;font-size:15px;font-weight:650}
.comp-head span{color:var(--muted);font-size:13px}
.compbar{display:flex;height:14px;border-radius:7px;overflow:hidden;gap:2px;background:var(--line-soft)}
.compbar i{display:block;background:var(--c);min-width:3px}
.legend{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin-top:16px}
.lg-item{display:flex;flex-direction:column;gap:2px;padding:10px 12px;border-radius:var(--r-md);border:1px solid var(--line);background:var(--panel);text-align:left}
.lg-item:hover{border-color:var(--c)}
.lg-item.zero{opacity:.45}
.lg-item .n{font-size:24px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--c);line-height:1.1}
.lg-item .l{font-size:12.5px;color:var(--muted)}
.ov-sec{padding:26px 0;border-bottom:1px solid var(--line)}
.ov-sec:last-child{border-bottom:0}
.ov-sec > h2{margin:0 0 14px;font-size:15px;font-weight:650;display:flex;align-items:baseline;gap:10px}
.ov-sec > h2 small{color:var(--faint);font-weight:500;font-size:12.5px}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:30px}
.mrows{display:flex;flex-direction:column}
.mrow{display:grid;grid-template-columns:18px minmax(0,1fr);gap:4px 10px;align-items:start;padding:9px 10px;margin:0 -10px;border-radius:var(--r-md);text-align:left;border:0;background:transparent}
.mrow:hover{background:var(--panel)}
.mrow .glyph{margin-top:2px}
.mrow .t{display:flex;align-items:baseline;gap:8px;min-width:0}
.mrow .t b{font-family:var(--font-mono);font-weight:600;font-size:13.5px;white-space:nowrap}
.mrow .t .sig{font-family:var(--font-mono);font-size:12px;color:var(--faint);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mrow .s{grid-column:2;color:var(--muted);font-size:13px;line-height:1.5;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.more{color:var(--faint);font-size:12.5px;padding-top:6px}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.mchip{border:1px solid var(--line);background:var(--panel);border-radius:8px;padding:4px 10px;font-family:var(--font-mono);font-size:12.5px;color:var(--text)}
button.mchip:hover{border-color:var(--accent);color:var(--accent)}
.mchip.off{color:var(--faint);border-style:dashed}
.prose{max-width:78ch;font-size:15px;line-height:1.72}
.prose p{margin:0 0 .9em}
.prose ul,.prose ol{margin:0 0 1em;padding-left:1.3em}
.prose li{margin:.25em 0}
.prose h4{margin:1.4em 0 .5em;font-size:14.5px}
.dl{display:grid;grid-template-columns:minmax(120px,max-content) minmax(0,1fr);gap:4px 16px;padding:6px 0;border-top:1px dashed var(--line-soft)}
.dl .dt{font-family:var(--font-mono);font-size:13px;color:var(--text)}
.dl .dd{color:var(--muted)}
.fl{display:grid;grid-template-columns:max-content max-content minmax(0,1fr);gap:3px 14px;font-family:var(--font-mono);font-size:12.5px;line-height:1.5}
.fl .fn{color:var(--text)} .fl .fv{color:var(--muted)} .fl .fv i{font-style:normal;opacity:.6} .fl .fd{font-family:var(--font-ui);font-size:13px;color:var(--text);opacity:.9} .fl .fd.guess{opacity:.6} .fl-ai{margin-top:8px} .fl .fs{grid-column:1/-1;padding:0 0 4px 16px;color:var(--muted);font-size:12px;opacity:.85}
.note{display:flex;gap:10px;padding:10px 14px;border-radius:var(--r-md);background:var(--accent-soft);margin:0 0 1em;font-size:14px;border-left:3px solid var(--accent)}
.note b{white-space:nowrap}
.note.warn{background:color-mix(in srgb,var(--warn) 12%,transparent);border-color:var(--warn)}
.note.err{background:color-mix(in srgb,var(--err) 12%,transparent);border-color:var(--err)}
.doc-sec{margin:1.2em 0}
.doc-sec > h4{margin:0 0 .5em;font-size:14px;color:var(--muted)}
.collapse{position:relative;max-height:420px;overflow:hidden}
.collapse::after{content:"";position:absolute;left:0;right:0;bottom:0;height:90px;background:linear-gradient(transparent,var(--bg))}
.collapse.open{max-height:none}
.collapse.open::after{display:none}

/* ── code ── */
.code{border:1px solid var(--line);border-radius:var(--r-md);background:var(--sunk);margin:0 0 1em;overflow:hidden;max-width:100%}
.code-bar{display:flex;align-items:center;justify-content:space-between;padding:5px 8px 5px 12px;border-bottom:1px solid var(--line-soft);font-size:11.5px;color:var(--faint);font-family:var(--font-mono)}
.code-bar button{border:0;background:transparent;color:var(--muted);font-size:12px;padding:2px 8px;border-radius:5px;font-family:var(--font-ui)}
.code-bar button:hover{background:var(--raised);color:var(--text)}
.code pre{margin:0;padding:12px 14px;overflow:auto;font-family:var(--font-mono);font-size:13px;line-height:1.62;tab-size:4}
.code pre code{background:none;border:0;padding:0;font-size:inherit}
.code.bare .code-bar{display:none}
#ai-wait{position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:70;display:flex;gap:12px;align-items:center;max-width:min(680px,calc(100vw - 24px));padding:9px 12px 9px 14px;border-radius:var(--r-md);background:color-mix(in srgb,var(--warn) 16%,var(--panel));border:1px solid color-mix(in srgb,var(--warn) 60%,transparent);color:var(--text);box-shadow:var(--shadow);font-size:13px;line-height:1.45}
#ai-wait[hidden]{display:none} #ai-wait b{color:var(--warn)} #ai-wait small{color:var(--muted)} #ai-wait button{flex:none;white-space:nowrap}
.tn-note{color:var(--muted);font-size:12px;line-height:1.5;padding-top:3px;padding-bottom:5px;padding-right:10px} .tn-note.none{color:var(--faint)}
.static-note{margin:0 0 14px;padding:8px 12px;border-radius:var(--r-md);background:color-mix(in srgb,var(--accent) 8%,transparent);border:1px solid color-mix(in srgb,var(--accent) 30%,transparent);font-size:12.5px;color:var(--muted);line-height:1.55}
/* 치트시트: 긴 줄은 접어서 세로 스크롤만. 줄마다 블록, 이어진 부분은 4칸 더 들여 쓰고 ↪ 표시 + 왼쪽 막대 */
.code.wrap pre{white-space:pre-wrap;overflow-x:hidden;overflow-wrap:anywhere}
.code.wrap .cl{display:block;text-indent:calc((var(--i) + 4) * -1ch);margin-left:-6px;border-left:2px solid transparent;padding-right:2px}
.code.wrap .cl{padding-left:calc((var(--i) + 4) * 1ch + 4px)}
.code.wrap .cl.wr{border-left-color:color-mix(in srgb,var(--accent) 45%,transparent);background:linear-gradient(var(--sunk),var(--sunk)) 0 0/100% 1lh no-repeat,url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='M3 3v5.5h9M9 5.5l3 3-3 3' fill='none' stroke='%238a95a8' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E") calc((var(--i) + 1.3) * 1ch + 4px) 0.22lh/1.5ch 1lh repeat-y}
.t-k{color:var(--t-k)} .t-s{color:var(--t-s)} .t-n{color:var(--t-n)} .t-c{color:var(--t-c);font-style:italic} .t-f{color:var(--t-f);font-weight:600} .t-b{color:var(--t-b)} .t-d{color:var(--t-d)} .t-pr{color:var(--t-pr);user-select:none} .t-call{color:var(--t-call)}

/* ── 실습 모드: 왼쪽 가이드 · 오른쪽 VS Code 비슷한 편집기 + 아래 패널(AI 가이드·출력) + 상태 줄 ── */
#pane-practice{overflow:hidden}
.pr{display:grid;grid-template-columns:minmax(320px,40%) minmax(0,1fr);height:100%}
.pr-left{display:flex;flex-direction:column;min-height:0;border-right:1px solid var(--line);background:var(--panel)}
.pr-head{display:flex;align-items:center;gap:8px;padding:12px 16px 4px}
.pr-head .tt{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pr-tag{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:1px 6px;flex:none}
.pr-acts{display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:6px 16px 10px;border-bottom:1px solid var(--line-soft)}
.pr-acts .st,.vs-ptabs .st{font-size:12px;color:var(--muted)}
.pr-brief{flex:1;overflow:auto;padding:12px 18px 30px}
.pr-right{display:grid;grid-template-rows:auto minmax(80px,1fr) 6px var(--pr-ph,36%) auto;min-height:0;min-width:0}   /* --pr-ph: 아래 패널 높이 (끌어서 조절) */
.vs-split{cursor:row-resize;background:var(--line);position:relative} .vs-split:hover,.vs-split.on{background:var(--accent)}
.vs-split::after{content:'';position:absolute;left:50%;top:1px;width:36px;height:4px;margin-left:-18px;border-radius:2px;background:color-mix(in srgb,var(--text) 25%,transparent)}
body.pr-dragging,body.pr-dragging *{cursor:row-resize!important;user-select:none!important}
.vs-ptabs .pbtn{background:none;border:1px solid transparent;border-radius:5px;color:var(--muted);padding:2px 7px;font-size:13px;text-transform:none;letter-spacing:0} .vs-ptabs .pbtn:hover{border-color:var(--line);color:var(--text)}
.pr-ask{display:flex;gap:6px;align-items:flex-end;padding:8px 10px;border-top:1px solid var(--line-soft)} .pr-ask textarea{flex:1;resize:none;min-height:34px;max-height:120px;font-size:13px}
.pr-q{margin:16px 0 6px;padding:8px 12px;border-radius:8px;background:color-mix(in srgb,var(--accent) 12%,transparent);border:1px solid color-mix(in srgb,var(--accent) 30%,transparent);white-space:pre-wrap}
.pr-q small{color:var(--muted);margin-left:6px} .pr-qa-a{padding:0 2px}
.vs-tabs{display:flex;align-items:center;gap:6px;padding:0 8px 0 0;background:var(--panel);border-bottom:1px solid var(--line);height:38px}
.vs-tab{display:flex;align-items:center;gap:6px;height:100%;padding:0 14px;background:var(--sunk);border-right:1px solid var(--line);border-top:2px solid var(--accent);font-size:13px}
.vs-dirty{color:var(--muted);font-size:11px}
.vs-tabs kbd{font:10.5px var(--font-mono);opacity:.75;margin-left:4px}
.vs{overflow:auto;background:var(--sunk);position:relative;min-height:0}
.vs-inner{display:flex;min-width:max-content;min-height:100%}
.vs-gut{position:sticky;left:0;z-index:2;flex:none;padding:8px 0;min-width:52px;text-align:right;background:var(--sunk);color:var(--faint);font:13.5px/20px var(--font-mono);user-select:none}
.vs-gut div{padding:0 14px 0 8px;height:20px} .vs-gut .on{color:var(--text)} .vs-gut .err{color:#fff;background:color-mix(in srgb,#e5534b 70%,transparent)}
.vs-code{position:relative;flex:1;min-width:300px}
.vs-hl,#pr-ta{margin:0;padding:8px 40px 8px 6px;font:13.5px/20px var(--font-mono);tab-size:4;white-space:pre;letter-spacing:0;border:0}
.vs-hl{pointer-events:none;color:var(--text);min-height:100%;box-sizing:border-box}
#pr-ta{position:absolute;inset:0;width:100%;height:100%;resize:none;outline:none;overflow:hidden;background:transparent;color:transparent;caret-color:var(--text);-webkit-text-fill-color:transparent;box-sizing:border-box}
#pr-ta::selection{background:rgba(90,169,255,.35)}
.vs-cur{position:absolute;left:0;right:0;height:20px;background:color-mix(in srgb,var(--text) 5%,transparent);border-top:1px solid color-mix(in srgb,var(--text) 8%,transparent);border-bottom:1px solid color-mix(in srgb,var(--text) 8%,transparent);pointer-events:none;box-sizing:border-box}
.vs-panel{display:flex;flex-direction:column;min-height:0;border-top:1px solid var(--line);background:var(--panel)}
.vs-ptabs{display:flex;align-items:center;gap:2px;padding:0 10px;border-bottom:1px solid var(--line-soft);height:32px}
.vs-ptabs button{background:none;border:0;border-bottom:1px solid transparent;color:var(--muted);font-size:11.5px;letter-spacing:.04em;padding:7px 10px;text-transform:uppercase}
.vs-ptabs button.on{color:var(--text);border-bottom-color:var(--text)}
.vs-pbody{flex:1;overflow:auto;padding:10px 16px 20px;margin:0}
.vs-out{font:12.5px/1.5 var(--font-mono);white-space:pre-wrap;color:var(--text)} .vs-out .err{color:#f48771} .vs-out .meta{color:var(--muted)}
.vs-status{display:flex;gap:14px;align-items:center;padding:0 12px;height:24px;background:color-mix(in srgb,var(--accent) 75%,#000);color:#fff;font-size:11.5px;white-space:nowrap;overflow:hidden}
.vs-status .sp{flex:1}
a.prl{color:var(--accent);cursor:pointer;font-family:var(--font-mono);text-decoration:underline dotted}

/* ── structure tree ── */
.tree-layout{display:grid;grid-template-columns:var(--tree-w,340px) minmax(0,1fr);height:100%}   /* --tree-w: 가장 긴 멤버 이름에 맞춤 (fitTree) */
.tree-col{display:flex;flex-direction:column;border-right:1px solid var(--line);min-height:0;background:var(--panel)}
.tree-tools{padding:12px 12px 8px}
.tree-tools .search{margin:0}
.tn-inh{color:var(--faint);font-size:11px;flex:none}
#tree{flex:1;overflow-y:auto;overflow-x:hidden;padding:0 6px 20px;outline:0}   /* 가로 스크롤 없이 세로로만 */
.tg-head{display:flex;align-items:center;gap:7px;width:100%;border:0;background:transparent;padding:10px 8px 6px;color:var(--muted);font-size:12.5px;font-weight:600;text-align:left}
.tg-head:hover{color:var(--text)}
.tg-head .cnt{margin-left:auto;font-weight:500;color:var(--faint);font-variant-numeric:tabular-nums}
.tg-head .car{transition:transform .15s}
.tg-group.closed .tg-body{display:none}
.tg-group.closed .tg-head .car{transform:rotate(-90deg)}
.tn-row{display:flex;align-items:center;gap:7px;height:28px;padding-right:8px;border-radius:var(--r-sm);cursor:pointer;white-space:nowrap;user-select:none}
.tn-row:hover{background:var(--raised)}
.tn-row.sel{background:var(--accent-soft);box-shadow:inset 2px 0 0 var(--accent)}
.tn-row .car{width:16px;height:16px;display:grid;place-items:center;color:var(--faint);flex:none;border-radius:4px;transition:transform .12s}
.tn-row .car:hover{background:var(--line);color:var(--text)}
.tn-row .car.none{visibility:hidden}
.tn.open > .tn-row .car{transform:rotate(90deg)}
.tn-name{font-family:var(--font-mono);font-size:13px;flex:none;max-width:calc(var(--tree-w,340px) - 80px);overflow:hidden;text-overflow:ellipsis}   /* 이름은 줄지 않음 — 상한(화면 55%)을 넘는 아주 긴 이름만 … */
.tn-name mark{background:rgba(255,200,60,.35);color:inherit;border-radius:2px;padding:0 1px}
.tn-sig{font-family:var(--font-mono);font-size:11.5px;color:var(--faint);overflow:hidden;text-overflow:ellipsis;min-width:0;flex:0 1 auto}   /* 남는 자리만 시그니처 */
.tn-ext{color:var(--faint);font-size:11px;flex:none}
.tn-kids{display:none}
.tn.open > .tn-kids{display:block}
.tn-msg{padding:4px 0 4px 40px;color:var(--faint);font-size:12.5px}
.detail-col{overflow:auto;min-width:0}
.det-nav{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:4px;padding:8px 28px 8px 26px;background:color-mix(in srgb,var(--bg) 90%,transparent);backdrop-filter:blur(8px);border-bottom:1px solid var(--line-soft)}
.det-nav .icon{width:28px;height:28px;border-radius:7px}
.dcrumbs{display:flex;align-items:center;flex-wrap:wrap;gap:1px;font-family:var(--font-mono);font-size:12.5px;min-width:0;margin-left:4px}
.dcrumbs button{display:inline-flex;align-items:center;gap:5px;border:0;background:transparent;color:var(--muted);padding:3px 6px;border-radius:6px}
.dcrumbs button:hover{background:var(--raised);color:var(--text)}
.dcrumbs .sep{color:var(--faint);padding:0 1px}
.dcrumbs .cur{display:inline-flex;align-items:center;gap:5px;color:var(--text);font-weight:600;padding:3px 6px}
.dcrumbs .glyph{width:15px;height:15px;font-size:9px;border-radius:4px}
.det-nav .up{margin-left:auto;flex:none}
.scope{display:flex;align-items:center;gap:6px;margin-bottom:10px;min-width:0}
.scope .linkbtn{font-family:var(--font-mono);font-weight:600;color:var(--text);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;text-align:left}
.scope .linkbtn:hover{color:var(--accent)}
.scope .spacer{flex:1}

/* ── detail ── */
.det{max-width:980px;padding:28px 36px 60px}
.det-head{display:flex;gap:16px;align-items:flex-start}
.det-title{min-width:0;flex:1}
.det-title h2{margin:0;font-family:var(--font-mono);font-size:25px;font-weight:600;letter-spacing:-.02em;word-break:break-all;line-height:1.2}
.det-sub{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 6px}
.qual{font-family:var(--font-mono);font-size:12.5px;color:var(--faint);word-break:break-all}
.det-actions{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0 22px}
.lede{font-size:16px;line-height:1.7;max-width:72ch;margin:0 0 6px}
.lede.empty{color:var(--muted);font-size:14.5px}
.ds{padding:20px 0 4px;border-top:1px solid var(--line-soft);margin-top:18px}
.ds > h3{margin:0 0 12px;font-size:14px;font-weight:650;display:flex;align-items:baseline;gap:8px}
.ds > h3 small{color:var(--faint);font-weight:500;font-size:12.5px}
table.pt{width:100%;border-collapse:collapse;font-size:13.5px}
.pt th{text-align:left;font-weight:600;color:var(--muted);font-size:12.5px;padding:0 12px 8px 0;border-bottom:1px solid var(--line)}
.pt td{padding:10px 12px 10px 0;border-bottom:1px solid var(--line-soft);vertical-align:top}
.pt tr:last-child td{border-bottom:0}
.pt .pn{font-family:var(--font-mono);font-weight:600;white-space:nowrap}
.pt .pn .req{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--hl);margin-left:6px;vertical-align:middle}
.pt .pty{font-family:var(--font-mono);font-size:12.5px;color:var(--k-class);overflow-wrap:anywhere}
.pt .pdf{font-family:var(--font-mono);font-size:12.5px;color:var(--muted);overflow-wrap:anywhere}
.pt .pdesc{color:var(--text);line-height:1.6}
.pt .pdesc p{margin:0 0 .5em} .pt .pdesc p:last-child{margin:0}
.pt .ptag{display:block;font-family:var(--font-ui);font-weight:500;font-size:11px;color:var(--faint);margin-top:2px}
.pt .none{color:var(--faint)}
.pt tr.click{cursor:pointer}
.pt tr.click:hover td{background:var(--panel)}
.legend-req{color:var(--faint);font-size:12px;font-weight:500;display:inline-flex;align-items:center;gap:5px}
.legend-req i{width:6px;height:6px;border-radius:50%;background:var(--hl);display:inline-block}
.mro{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.mro .arr{color:var(--faint)}
.valbox{font-family:var(--font-mono);font-size:13px;background:var(--sunk);border:1px solid var(--line);border-radius:var(--r-md);padding:12px 14px;white-space:pre-wrap;word-break:break-all}

/* ── map & inherit ── */
.canvas-pane{display:flex;flex-direction:column;height:100%}
.ctoolbar{display:flex;align-items:center;gap:6px;padding:10px 16px;border-bottom:1px solid var(--line)}
.ctoolbar .crumb{font-family:var(--font-mono);font-size:13px;color:var(--muted);margin-left:6px}
.ctoolbar .help{margin-left:auto;color:var(--faint);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.ctoolbar .icon{width:30px;height:30px}
.ctoolbar .btn:disabled{opacity:.35}
.tsep{width:1px;height:20px;background:var(--line);margin:0 4px;flex:none}
.navcrumbs{flex:0 1 auto;flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;margin:0 4px;max-width:46%}
.navcrumbs::-webkit-scrollbar{display:none}
.navcrumbs button,.navcrumbs .cur{white-space:nowrap}
.popmenu{position:fixed;z-index:45;min-width:240px;max-width:420px;max-height:55vh;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:var(--r-md);box-shadow:var(--shadow);padding:4px}
.popmenu .ph{padding:6px 9px 4px;font-size:11.5px;color:var(--faint)}
.popmenu button{display:flex;align-items:center;gap:8px;width:100%;text-align:left;border:0;background:transparent;padding:6px 9px;border-radius:6px;font-family:var(--font-mono);font-size:12.5px;color:var(--text);white-space:nowrap}
.popmenu button:hover,.popmenu button.act{background:var(--raised)}
.popmenu button small{margin-left:auto;font-family:var(--font-ui);color:var(--faint);font-size:11px}
.svgwrap{flex:1;position:relative;overflow:hidden;cursor:default;touch-action:none;background-image:radial-gradient(var(--line-soft) 1px,transparent 1px);background-size:22px 22px}
.svgwrap.drag,.svgwrap.drag *{cursor:grabbing!important}
.cfind{position:absolute;top:10px;right:14px;z-index:6;display:flex;align-items:center;gap:4px;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:5px 6px;box-shadow:0 6px 18px rgba(0,0,0,.28)}
.cfind[hidden]{display:none}
.chf-wrap{position:sticky;top:0;height:0;z-index:6}    /* 치트시트 찾기 창 — 스크롤해도 오른쪽 위에 */
::highlight(cheat-hits){background-color:var(--hl-soft)}
::highlight(cheat-cur){background-color:var(--hl);color:#1a1300}
.cfind input{width:210px;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:6px;padding:4px 8px;font:13px var(--font-mono);outline:none}
.cfind input:focus{border-color:var(--hl)}
.cfind .cf-n{min-width:58px;text-align:center;font-size:12px;color:var(--muted)}.cfind .cf-n.none{color:var(--err)}
.cfind button{background:transparent;border:1px solid var(--line);color:var(--text);border-radius:6px;min-width:26px;height:26px;cursor:pointer}
.cfind button:hover{border-color:var(--hl)}
.mn.fm rect{stroke:#ffc83c;stroke-width:2}
.mn.fmc rect{stroke:#ff8c00;stroke-width:3.2;fill:color-mix(in srgb,#ff8c00 28%,var(--panel))}
.zoomlbl{min-width:52px;text-align:center;font-family:var(--font-mono);font-size:12px;color:var(--muted);border:1px solid var(--line);border-radius:7px;background:transparent;height:27px;padding:0 6px}
.zoomlbl:hover{color:var(--text);border-color:var(--faint)}
.svgwrap svg{width:100%;height:100%;display:block;user-select:none}
.mn rect{fill:color-mix(in srgb,var(--c) 12%,var(--panel));stroke:color-mix(in srgb,var(--c) 55%,transparent);stroke-width:1}
.mn text{fill:var(--text);font-family:var(--font-mono);font-size:12.5px;dominant-baseline:central}
.mn{cursor:pointer}
.mn:hover rect{stroke:var(--c);stroke-width:1.6}
.mn.sel rect{stroke:var(--hl);stroke-width:2.2}
.mn.grp rect{fill:color-mix(in srgb,var(--c) 22%,var(--panel));stroke:var(--c)}
.mn.grp text{font-family:var(--font-ui);font-weight:650;font-size:13px}
.mn.root rect{fill:var(--accent);stroke:none}
.mn.root text{fill:var(--accent-ink);font-weight:650;font-size:15px}
.mn.more rect{fill:transparent;stroke-dasharray:4 3;stroke:var(--faint)}
.mn.more text{fill:var(--muted);font-family:var(--font-ui);font-size:12px}
.mn .sub{fill:var(--muted);font-size:11px;font-family:var(--font-mono)}
.mn.cur rect{fill:color-mix(in srgb,var(--c) 30%,var(--panel));stroke:var(--hl);stroke-width:2}
.edge{fill:none;stroke:color-mix(in srgb,var(--c) 45%,transparent);stroke-width:1.4}
.edge.trunk{stroke:var(--faint);stroke-width:1.8}
.edge.inh{stroke:var(--muted);stroke-width:1.5}
.edge.inh.far{stroke-dasharray:5 4;stroke:var(--faint)}
.k-module{--c:var(--k-module)} .k-class{--c:var(--k-class)} .k-exception{--c:var(--k-exception)} .k-function{--c:var(--k-function)} .k-method{--c:var(--k-method)} .k-property{--c:var(--k-property)} .k-data{--c:var(--k-data)}
.infocard{position:absolute;left:16px;bottom:16px;max-width:min(560px,calc(100% - 32px));background:var(--panel);border:1px solid var(--line);border-radius:var(--r-lg);box-shadow:var(--shadow);padding:14px 16px;display:none}
.infocard.on{display:block}
.infocard .ih{display:flex;align-items:center;gap:9px}
.infocard .ih b{font-family:var(--font-mono);font-size:14.5px}
.infocard .iq{font-family:var(--font-mono);font-size:12px;color:var(--faint);margin:4px 0 6px;word-break:break-all}
.infocard .is{font-family:var(--font-mono);font-size:12.5px;color:var(--muted);margin-bottom:6px;word-break:break-all}
.infocard p{margin:0 0 10px;font-size:13.5px;line-height:1.55}
.infocard .ia{display:flex;gap:6px}
.sec-label{font-family:var(--font-ui);font-size:12px;fill:var(--faint)}

/* ── cheatsheet / docs ── */
.sheet{max-width:1000px;padding:24px 36px 60px}
.sheet h3{font-size:14px;margin:26px 0 10px;font-weight:650}
.sheet h3:first-of-type{margin-top:4px}
.docs{display:flex;flex-direction:column;height:100%}
#doctext{flex:1;overflow:auto;margin:0;padding:20px 28px 60px;font-family:var(--font-mono);font-size:13px;line-height:1.6;white-space:pre;tab-size:4}
mark{background:var(--hl-soft);color:inherit;border-radius:3px}
mark.cur{background:var(--hl);color:#1a1300}
.findbox{display:flex;align-items:center;gap:6px}
.findbox input{height:30px;width:260px;padding:0 10px;border-radius:var(--r-sm);border:1px solid var(--line);background:var(--sunk);outline:0}
.findbox input:focus{border-color:var(--accent)}
.findbox .cnt{color:var(--faint);font-size:12.5px;min-width:70px}

/* ── AI ── */
.ai{display:flex;flex-direction:column;height:100%}   /* 위: 모델 버튼·생성 옵션 한 줄, 아래: 해설이 폭 전체 */
.ai-bar{display:flex;align-items:center;gap:8px 10px;padding:10px 18px;border-bottom:1px solid var(--line);background:var(--panel);flex:none}   /* 한 줄 유지: 좁으면 모델 이름·대상 이름이 먼저 줄어듦 */
.ai{container-type:inline-size}
.ai-opts{display:flex;align-items:center;gap:10px;min-width:0;flex:0 1 auto}
.ai-bar .seg{flex:none}
@container (max-width:860px){.ai-bar{flex-wrap:wrap}.ai-opts{order:3;flex-basis:100%}}   /* 좁으면 1줄: 모델·생성, 2줄: 옵션 */
.ai-bar .seg button{flex:none;padding:5px 10px;font-size:12.5px;white-space:nowrap}
.ai-bar #ai-tname{margin:0;flex:0 1 auto;min-width:0;max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ai-bar .spacer{flex:1 1 0;min-width:0}
.ai-mwrap{position:relative;flex:0 1 auto;min-width:130px}
.ai-mbtn{display:flex;align-items:center;gap:8px;height:36px;width:100%;max-width:330px;padding:0 10px;border-radius:var(--r-md);border:1px solid var(--line);background:var(--sunk);text-align:left}
.ai-mbtn:hover,.ai-mbtn.on{border-color:var(--accent)}
.ai-mbtn i{width:7px;height:7px;border-radius:50%;background:var(--faint);flex:none}
.ai-mbtn i.ok{background:var(--ok)}
.ai-mbtn b{font-size:13px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;flex:0 1 auto}
.ai-mbtn span{font-family:var(--font-mono);font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;flex:0 100 auto}
.ai-mbtn .chev{color:var(--faint);flex:none}
.ai-pop{position:absolute;left:0;top:calc(100% + 6px);z-index:35;width:380px;background:var(--panel);border:1px solid var(--line);border-radius:var(--r-lg);box-shadow:var(--shadow);padding:14px;display:none;max-height:calc(100vh - 160px);overflow:auto}
.ai-pop.on{display:block}
.ai-pop h3{font-size:12.5px;font-weight:600;color:var(--muted);margin:16px 0 8px}
.ai-pop h3:first-child{margin-top:0}
.ai-pop .combo-list{right:0}
.ai-go{display:flex;gap:6px;flex:none}
.ai-go .btn{height:34px}
.provs{display:flex;flex-direction:column;gap:4px}
.prov{display:flex;align-items:center;gap:10px;width:100%;text-align:left;padding:9px 11px;border-radius:var(--r-md);border:1px solid var(--line);background:transparent}
.prov:hover{border-color:var(--faint)}
.prov.on{border-color:var(--accent);background:var(--accent-soft)}
.prov .pn{font-weight:600;flex:1}
.prov .st{font-size:11.5px;color:var(--faint);display:flex;align-items:center;gap:5px}
.prov .st i{width:7px;height:7px;border-radius:50%;background:var(--faint);display:inline-block}
.prov .st.ok i{background:var(--ok)}
.prov .st.ok{color:var(--muted)}
.field{width:100%;height:36px;padding:0 11px;border-radius:var(--r-md);border:1px solid var(--line);background:var(--sunk);outline:0}
.field:focus{border-color:var(--accent)}
.field.mono{font-family:var(--font-mono);font-size:13px}
textarea.field{height:auto;padding:9px 11px;resize:vertical;line-height:1.5}
.row{display:flex;gap:6px;align-items:center}
.hint{color:var(--faint);font-size:12px;margin-top:6px;line-height:1.5}
.hint.err{color:var(--err)}
.seg{display:flex;padding:3px;border:1px solid var(--line);border-radius:var(--r-md);background:var(--sunk)}
.seg button{flex:1;border:0;background:transparent;padding:6px 8px;border-radius:7px;color:var(--muted);font-size:13px}
.seg button.on{background:var(--raised);color:var(--text);box-shadow:0 0 0 1px var(--line);font-weight:600}
.seg button:disabled{opacity:.4}
.combo{position:relative;flex:1;min-width:0}
.combo .field{padding-right:34px}
.combo-arrow{position:absolute;right:4px;top:4px;width:28px;height:28px;border:0;background:transparent;color:var(--faint);border-radius:6px;display:grid;place-items:center}
.combo-arrow:hover{background:var(--raised);color:var(--text)}
.combo-list{position:absolute;left:0;right:-60px;top:calc(100% + 4px);z-index:40;max-height:340px;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:var(--r-md);box-shadow:var(--shadow);padding:4px;display:none}
.combo-list.on{display:block}
.combo-item{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:6px 9px;border-radius:6px;font-family:var(--font-mono);font-size:12.5px;cursor:pointer;white-space:nowrap}
.combo-item:hover,.combo-item.act{background:var(--raised)}
.combo-item.cur{color:var(--accent);font-weight:600}
.combo-item small{font-family:var(--font-ui);color:var(--faint);font-size:11px;font-weight:400}
.combo-item mark{background:var(--hl-soft);color:inherit}
.combo-empty{padding:8px 10px;color:var(--faint);font-size:12.5px;white-space:normal}
.ai-out{display:flex;flex-direction:column;min-width:0;min-height:0;flex:1}
.ai-head{display:flex;align-items:center;gap:10px;padding:12px 24px;border-bottom:1px solid var(--line);min-height:52px}
.ai-head .tt{font-family:var(--font-mono);font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ai-head .st{color:var(--faint);font-size:12.5px;white-space:nowrap;display:flex;align-items:center;gap:6px}
.ai-head .st.run::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--hl);animation:pulse 1s ease-in-out infinite}
@keyframes pulse{50%{opacity:.25}}
.atabs{display:flex;gap:4px;padding:8px 14px 0;border-bottom:1px solid var(--line);overflow-x:auto;align-items:flex-end;flex:none;min-height:42px}
.atabs::-webkit-scrollbar{height:7px}
.atab{display:flex;align-items:center;gap:6px;max-width:230px;padding:5px 5px 6px 11px;border:1px solid var(--line);border-bottom:0;border-radius:8px 8px 0 0;background:var(--sunk);color:var(--muted);font-size:12.5px;cursor:pointer;white-space:nowrap;flex:none}
.atab:hover{color:var(--text)}
.atab .an{font-family:var(--font-mono);overflow:hidden;text-overflow:ellipsis}
.atab small{color:var(--faint);font-size:11px}
.atab.on{background:var(--bg);color:var(--text);border-color:var(--accent);box-shadow:inset 0 2px 0 var(--accent)}
.atab .ax{border:0;background:transparent;color:var(--faint);width:20px;height:20px;border-radius:5px;display:grid;place-items:center;font-size:11px;padding:0}
.atab .ax:hover{background:var(--raised);color:var(--text)}
.atab.live small::before{content:"";display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--hl);margin-right:5px;animation:pulse 1s ease-in-out infinite}
.atab-hist{margin:0 0 6px auto;flex:none;border:1px solid var(--line);background:transparent;color:var(--muted);border-radius:7px;padding:4px 11px;font-size:12px}
.atab-hist:hover{color:var(--text);border-color:var(--accent)}
.htbl{border-collapse:collapse;width:100%;font-size:13px}
.htbl th{text-align:left;font-weight:600;color:var(--muted);padding:6px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
.htbl td{padding:7px 10px;border-bottom:1px solid var(--line-soft);vertical-align:top}
.htbl td small{color:var(--faint)} .htbl .acts{white-space:nowrap;text-align:right}
.htbl tr.isopen td:first-child{box-shadow:inset 3px 0 0 var(--accent)}
#ai-body{flex:1;overflow:auto;padding:22px max(28px,calc((100% - 940px)/2)) 60px;max-width:none}   /* 넓어진 화면에서도 읽기 좋은 줄 길이로 가운데 */
#ai-body.md{font-size:15.5px}
.ai-head .icon{width:28px;height:28px}
.ai-head .icon:disabled{opacity:.35}
.ai-ask{display:flex;gap:8px;align-items:flex-end;padding:10px max(24px,calc((100% - 940px)/2)) 14px;border-top:1px solid var(--line);background:var(--panel)}
.ai-ask[hidden]{display:none}
.ai-ask textarea{flex:1;resize:none;min-height:38px;max-height:160px}
.ai-ask .btn{height:38px}
.qa{margin:1.8em 0 0;padding-top:1.2em;border-top:1px dashed var(--line)}
.qa-q{display:flex;gap:10px;align-items:flex-start;background:var(--accent-soft);border-radius:var(--r-md);padding:8px 8px 8px 12px;margin-bottom:1em}
.qa-q b{color:var(--accent);white-space:nowrap;line-height:28px}
.qa-q .t{flex:1;white-space:pre-wrap;line-height:1.6;padding-top:2px}
.qa-q .icon{width:28px;height:28px}
.md{max-width:80ch;font-size:15px;line-height:1.75}
.md h2{font-size:21px;margin:1.2em 0 .5em;letter-spacing:-.01em}
.md h3{font-size:16.5px;margin:1.6em 0 .6em;padding-left:11px;border-left:3px solid var(--accent);line-height:1.35}
.md h3:first-child,.md h2:first-child{margin-top:.2em}
.md h4{font-size:15px;margin:1.2em 0 .4em}
.md p{margin:0 0 .9em}
.md ul,.md ol{margin:0 0 1em;padding-left:1.4em}
.md li{margin:.3em 0}
.md li::marker{color:var(--faint)}
.md blockquote{margin:0 0 1em;padding:6px 14px;border-left:3px solid var(--line);color:var(--muted)}
.md hr{border:0;border-top:1px solid var(--line);margin:1.6em 0}
.md strong{font-weight:700}
.tbl-wrap{overflow:auto;margin:0 0 1.1em;border:1px solid var(--line);border-radius:var(--r-md)}
.md table{border-collapse:collapse;width:100%;font-size:13.5px;line-height:1.55}
.md th{background:var(--panel);font-weight:600;text-align:left;padding:8px 12px;border-bottom:1px solid var(--line);white-space:nowrap}
.md td{padding:8px 12px;border-bottom:1px solid var(--line-soft);vertical-align:top}
.md tr:last-child td{border-bottom:0}
.md td:first-child{white-space:nowrap}
.empty-state{max-width:520px;margin:12vh auto 0;text-align:center;color:var(--muted);padding:0 24px}
.empty-state h3{color:var(--text);font-size:17px;margin:0 0 8px}
.empty-state p{margin:0 0 16px;line-height:1.6}
.errbox{border:1px solid color-mix(in srgb,var(--err) 50%,transparent);background:color-mix(in srgb,var(--err) 10%,transparent);border-radius:var(--r-md);padding:12px 14px;white-space:pre-wrap;font-size:13.5px;margin-bottom:12px}

/* ── modal & toast ── */
.overlay{position:fixed;inset:0;background:rgba(5,8,14,.55);display:grid;place-items:center;z-index:50;padding:24px}
.modal{width:min(980px,100%);max-height:calc(100vh - 48px);display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow);overflow:hidden}
.modal-head{display:flex;align-items:center;gap:10px;padding:14px 18px;border-bottom:1px solid var(--line)}
.modal-head h2{margin:0;font-size:15px;font-weight:650;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.modal-body{overflow:auto;padding:18px}
.srcview{display:flex;font-family:var(--font-mono);font-size:12.8px;line-height:1.62;overflow:auto;background:var(--sunk);flex:1;min-height:0}
.srcview pre{margin:0;padding:14px 16px}
.srcview .gut{color:var(--faint);text-align:right;user-select:none;position:sticky;left:0;background:var(--sunk);border-right:1px solid var(--line-soft);padding-right:12px}
.pathline{font-family:var(--font-mono);font-size:12px;color:var(--faint);padding:8px 18px;border-bottom:1px solid var(--line-soft);word-break:break-all}
.provcard{display:grid;grid-template-columns:170px minmax(0,1fr);gap:8px 18px;padding:16px 0;border-bottom:1px solid var(--line-soft)}
.provcard:last-of-type{border-bottom:0}
.provcard .pl b{display:block;font-size:14px}
.provcard .pl span{display:block;color:var(--faint);font-size:12px;line-height:1.45;margin-top:3px}
.provcard .pr{display:flex;flex-direction:column;gap:8px}
.provcard label{display:grid;grid-template-columns:70px minmax(0,1fr);align-items:center;gap:10px;font-size:12.5px;color:var(--muted)}
.provcard .acts{display:flex;gap:6px;align-items:center;padding-left:80px}
.provcard .res{font-size:12.5px;color:var(--muted)}
.provcard .res.ok{color:var(--ok)} .provcard .res.err{color:var(--err)}
#toasts{position:fixed;right:18px;bottom:18px;display:flex;flex-direction:column;gap:8px;z-index:60}
.toast{background:var(--panel);border:1px solid var(--line);box-shadow:var(--shadow);border-radius:var(--r-md);padding:10px 14px;font-size:13.5px;max-width:420px;animation:tin .18s ease-out}
.toast.err{border-color:color-mix(in srgb,var(--err) 60%,transparent)}
@keyframes tin{from{opacity:0;transform:translateY(6px)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media (max-width:1000px){#ai-body{padding:16px 18px 48px}.ai-head,.ai-ask{padding-left:18px;padding-right:18px}}
@media (max-width:1250px){.ov-hero{grid-template-columns:1fr}.two{grid-template-columns:1fr}.legend{grid-template-columns:repeat(3,minmax(0,1fr))}#openform{display:none}}
</style>
</head>
<body>
<div id="app">
  <aside id="side">
    <div class="brand">
      <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><rect x="1" y="1" width="24" height="24" rx="7" fill="var(--accent)"/><circle cx="8.5" cy="13" r="2.6" fill="var(--accent-ink)"/><circle cx="17.5" cy="8" r="2.2" fill="var(--hl)"/><circle cx="17.5" cy="18" r="2.2" fill="var(--accent-ink)"/><path d="M10.6 11.9 15.6 8.9M10.6 14.1l5 3" stroke="var(--accent-ink)" stroke-width="1.6" stroke-linecap="round"/></svg>
      ModViz <button class="hostbtn" id="host-btn" hidden><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/></svg><span></span></button> <small id="pyver"></small>
    </div>
    <div class="envwrap">
      <button class="envbtn" id="envbtn" title="분석할 파이썬 환경 선택"><span class="ei"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7l9-4 9 4-9 4-9-4z"/><path d="M3 12l9 4 9-4"/><path d="M3 17l9 4 9-4"/></svg></span><span class="et"><b id="env-name">기본 파이썬</b><span id="env-sub"></span></span><svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="envmenu" id="envmenu"></div>
    </div>
    <label class="search"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><input id="q" placeholder="설치된 모듈 검색  ( / )" autocomplete="off" spellcheck="false"></label>
    <div class="cats" id="cats"></div>
    <div class="list-meta"><span id="count">목록을 읽는 중…</span><button class="linkbtn" id="rescan">다시 스캔</button></div>
    <div class="list" id="list"></div>
    <div class="side-foot" id="pyinfo"></div>
  </aside>

  <main id="main">
    <header id="top">
      <button class="icon" id="back" title="뒤로 (Alt+←)" disabled><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg></button><button class="icon" id="fwd" title="앞으로 (Alt+→)" disabled><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6"/></svg></button>
      <nav class="crumbs" id="crumbs"></nav>
      <div class="badges" id="badges"></div>
      <div class="spacer"></div>
      <form id="openform"><input id="openinput" placeholder="이름으로 열기 (Ctrl+L)" title="모듈(json), 경로(json.dumps), 내장 이름(min, sorted, str.join)으로 바로 열기" autocomplete="off" spellcheck="false"></form>
      <div class="toggles" title="표시 범위">
        <label class="tg"><input type="checkbox" id="opt-private"><span>비공개 포함</span></label>
        <label class="tg" title="이 모듈이 다른 모듈에서 가져와 다시 내보이는 이름(re-export)도 보여 줍니다. 예: 패키지 __init__.py의 from .core import Engine → 패키지에서 Engine이 보임. 끄면 이 모듈 파일 안에서 직접 정의한 것만 보입니다. 이런 항목에는 ↗ 표시가 붙습니다."><input type="checkbox" id="opt-reexport" checked><span>가져온 이름 포함</span></label>
        <label class="tg" title="클래스를 펼칠 때 부모 클래스에서 물려받은 멤버(예: Sequential의 compile·fit)도 보이고 거르기에서도 찾습니다 (기본 켜짐). 끄면 그 클래스 본문에 직접 정의한 멤버만"><input type="checkbox" id="opt-inherited" checked><span>상속 멤버</span></label>
      </div>
      <button class="icon" id="btn-settings" title="설정 (AI · 우클릭 끌기 스크롤)"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/></svg></button>
      <button class="icon" id="btn-theme" title="밝은/어두운 테마"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/></svg></button>
    </header>
    <div id="progress"></div>
    <nav class="tabs" id="tabs">
      <button class="tab on" data-tab="overview">개요</button>
      <button class="tab" data-tab="tree">구조</button>
      <button class="tab" data-tab="map">구조 맵</button>
      <button class="tab" data-tab="inherit">상속도</button>
      <button class="tab" data-tab="cheat">치트시트</button>
      <button class="tab" data-tab="docs">문서 전문</button>
      <button class="tab" data-tab="ai">AI 해설</button>
      <button class="tab" data-tab="practice" title="고른 멤버로 직접 코드를 짜 보며 배우기 — AI 실습 가이드, Ctrl+/로 내 코드 읽어 주기">실습</button>
    </nav>
    <section id="view">
      <div class="pane on scroll" id="pane-overview"></div>
      <div class="pane" id="pane-tree">
        <div class="tree-layout">
          <div class="tree-col">
            <div class="tree-tools"><div class="scope" id="tree-scope"></div><label class="search"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><input id="tfilter" placeholder="멤버 이름으로 거르기" autocomplete="off" spellcheck="false"></label></div>
            <div id="tree" tabindex="0"></div>
          </div>
          <div class="detail-col" id="detail"></div>
        </div>
      </div>
      <div class="pane" id="pane-map">
        <div class="canvas-pane">
          <div class="ctoolbar">
            <button class="icon" id="map-back" title="이전 (Alt+←)" disabled><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg></button><button class="icon" id="map-fwd" title="다음 (Alt+→)" disabled><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6"/></svg></button>
            <nav class="dcrumbs navcrumbs" id="map-crumbs"></nav>
            <button class="btn sm ghost" id="map-up" title="상위로 (Alt+↑)">▲ 상위</button>
            <button class="btn sm ghost" id="map-down" title="하위 클래스 맵으로 (Alt+↓)">▼ 하위</button>
            <span class="tsep"></span>
            <button class="btn sm ghost" id="map-fit" title="전체가 보이게 맞춤">맞춤</button>
            <button class="btn sm ghost" id="map-zout" title="축소">−</button>
            <button class="zoomlbl" id="map-zoom" title="100%로">100%</button>
            <button class="btn sm ghost" id="map-zin" title="확대">+</button>
            <span class="help">우클릭 드래그: 이동 · 휠: 확대/축소 · 더블클릭·Enter: 들어가기</span>
          </div>
          <div class="svgwrap" id="mapwrap"><div class="cfind" data-w="map" hidden><input placeholder="맵에서 찾기" spellcheck="false" autocomplete="off" title="Enter: 다음 · Shift+Enter: 이전 · Esc: 닫기"><span class="cf-n"></span><button class="cf-p" title="이전 (Shift+Enter)">↑</button><button class="cf-nx" title="다음 (Enter)">↓</button><button class="cf-x" title="닫기 (Esc)">✕</button></div><svg id="mapsvg"><g id="mapvp"></g></svg><div class="infocard" id="mapinfo"></div></div>
        </div>
      </div>
      <div class="pane" id="pane-inherit">
        <div class="canvas-pane">
          <div class="ctoolbar">
            <button class="icon" id="inh-back" title="이전 (Alt+←)" disabled><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg></button><button class="icon" id="inh-fwd" title="다음 (Alt+→)" disabled><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6"/></svg></button>
            <nav class="dcrumbs navcrumbs" id="inh-crumbs"></nav>
            <button class="btn sm ghost" id="inh-up" title="부모 클래스로 (Alt+↑)">▲ 부모</button>
            <button class="btn sm ghost" id="inh-down" title="하위 클래스로 (Alt+↓)">▼ 하위</button>
            <span class="tsep"></span>
            <button class="btn sm ghost" id="inh-fit" title="전체가 보이게 맞춤">맞춤</button>
            <button class="btn sm ghost" id="inh-zout" title="축소">−</button>
            <button class="zoomlbl" id="inh-zoom" title="100%로">100%</button>
            <button class="btn sm ghost" id="inh-zin" title="확대">+</button>
            <span class="help">우클릭 드래그: 이동 · 휠: 확대/축소 · 더블클릭·Enter: 그 클래스 기준</span>
          </div>
          <div class="svgwrap" id="inhwrap"><div class="cfind" data-w="inh" hidden><input placeholder="상속도에서 찾기" spellcheck="false" autocomplete="off" title="Enter: 다음 · Shift+Enter: 이전 · Esc: 닫기"><span class="cf-n"></span><button class="cf-p" title="이전 (Shift+Enter)">↑</button><button class="cf-nx" title="다음 (Enter)">↓</button><button class="cf-x" title="닫기 (Esc)">✕</button></div><svg id="inhsvg"><defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 10 5 0 10z" fill="var(--muted)"/></marker></defs><g id="inhvp"></g></svg><div class="infocard" id="inhinfo"></div></div>
        </div>
      </div>
      <div class="pane scroll" id="pane-cheat"></div>
      <div class="pane" id="pane-docs">
        <div class="docs">
          <div class="ctoolbar">
            <div class="findbox"><input id="find" placeholder="문서에서 찾기" autocomplete="off"><button class="btn sm ghost" id="find-prev">이전</button><button class="btn sm ghost" id="find-next">다음</button><span class="cnt" id="find-cnt"></span></div>
            <span class="help">pydoc이 만든 원문 그대로입니다</span>
          </div>
          <pre id="doctext"></pre>
        </div>
      </div>
      <div class="pane" id="pane-ai">
        <div class="ai">
          <div class="ai-bar">
            <div class="ai-mwrap">
              <button class="ai-mbtn" id="ai-mbtn" title="AI 공급자·모델 고르기"><i id="ai-mdot"></i><b id="ai-mprov"></b><span id="ai-mname"></span><svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg></button>
              <div class="ai-pop" id="ai-pop">
            <h3>공급자</h3>
            <div class="provs" id="provs"></div>
            <h3>모델</h3>
            <div class="row"><div class="combo"><input class="field mono" id="ai-model" placeholder="모델 선택 또는 직접 입력" autocomplete="off" spellcheck="false" role="combobox" aria-expanded="false"><button class="combo-arrow" id="ai-model-open" tabindex="-1" title="모델 목록 열기"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg></button><div class="combo-list" id="ai-model-list" role="listbox"></div></div><button class="btn sm" id="ai-fetch" title="모델 목록 다시 불러오기">목록</button></div>
            <div class="hint" id="ai-mhint"></div>
            <div class="note warn" id="ai-warn" style="display:none;margin:10px 0 0;font-size:12.5px;line-height:1.55;flex-direction:column;gap:4px"></div>
            <div class="hint" style="margin-top:14px"><button class="linkbtn" id="ai-open-settings">API 키와 서버 주소 설정</button></div>
              </div>
            </div>
            <div class="ai-opts">
            <div class="seg" id="ai-target" title="해설 대상"><button data-t="module" class="on">현재 모듈</button><button data-t="sel">선택한 항목</button></div>
            <div class="hint" id="ai-tname"></div>
            <div class="seg" id="ai-style" title="설명 방식"><button data-style="learn" class="on" title="역할·쓰임새·예제·연습 과제까지 교재처럼">학습 가이드</button><button data-style="brief" title="핵심만 짧게">간단 요약</button><button data-style="ref" title="매개변수·반환값 중심 표">레퍼런스</button></div>
            <div class="seg" id="ai-level" title="눈높이"><button data-level="beginner" class="on" title="함수·클래스 정도만 아는 학생 기준">입문</button><button data-level="intermediate" title="파이썬에 익숙한 개발자 기준">중급</button></div>
            </div>
            <div class="spacer"></div>
            <div class="ai-go"><button class="btn primary" id="ai-go">해설 생성</button><button class="btn" id="ai-stop" disabled>중지</button></div>
          </div>
          <div class="ai-out">
            <div class="atabs" id="ai-tabs"></div>
            <div class="ai-head"><span class="tt" id="ai-title">아직 생성한 해설이 없습니다</span><span class="st" id="ai-status"></span><div class="spacer"></div><button class="btn sm ghost" id="ai-copy" disabled>Markdown 복사</button><button class="icon" id="ai-close" title="해설 닫기" disabled>✕</button></div>
            <div id="ai-body" class="md"></div>
            <div class="ai-ask" id="ai-ask" hidden><textarea class="field" id="ai-askq" rows="1" placeholder="이 해설에 대해 더 묻기 (Enter: 보내기 · Shift+Enter: 줄바꿈)"></textarea><button class="btn primary" id="ai-asksend">질문</button></div>
          </div>
        </div>
      </div>
      <div class="pane" id="pane-practice">
        <div class="pr">
          <div class="pr-left">
            <div class="pr-head"><span class="pr-tag">실습 대상</span><span class="tt mono" id="pr-title">—</span></div>
            <div class="pr-acts"><button class="btn primary sm" id="pr-brief" title="이 멤버로 무엇을 만들 수 있는지, 현업 활용, 인자·반환 타입과 이유, 반복문·조건문, 함께 쓰는 함수, 오류·버그, 실습 과제와 시작 코드">실습 가이드 만들기</button><button class="btn sm" id="pr-stop" disabled>중지</button><button class="btn sm ghost" id="pr-starter" disabled title="가이드의 시작 코드를 편집기에 넣기 (지금 코드는 실행 취소 Ctrl+Z로 되돌릴 수 있음)">시작 코드 넣기</button><span class="st" id="pr-status"></span></div>
            <div id="pr-brief-body" class="md pr-brief"></div>
          </div>
          <div class="pr-right">
            <div class="vs-tabs"><span class="vs-tab"><span class="vs-py">🐍</span><b id="pr-fname">practice.py</b><span class="vs-dirty" id="pr-dirty" hidden>●</span></span><span class="spacer"></span><button class="btn sm" id="pr-run" title="지금 탐색 환경의 파이썬으로 실행 (Ctrl+Enter · F5)">▶ 실행</button><button class="btn sm primary" id="pr-guide" title="AI가 지금까지 쓴 코드와 실행 결과를 읽고 다음 할 일·부족한 점·오류를 짚어 줍니다 (Ctrl+/)">💡 AI 가이드 <kbd>Ctrl+/</kbd></button></div>
            <div class="vs" id="pr-ed"><div class="vs-inner"><div class="vs-gut" id="pr-gut"></div><div class="vs-code"><div class="vs-cur" id="pr-cur"></div><pre class="vs-hl" id="pr-hl"></pre><textarea id="pr-ta" spellcheck="false" autocomplete="off" autocapitalize="off" wrap="off" aria-label="실습 코드 편집기"></textarea></div></div></div>
            <div class="vs-split" id="pr-split" title="끌어서 아래 창 크기 조절 · 더블클릭: 원래 크기"></div>
            <div class="vs-panel"><div class="vs-ptabs"><button data-pp="guide" class="on">AI 가이드</button><button data-pp="out">출력</button><span class="spacer"></span><span class="st" id="pr-gstatus"></span><button class="pbtn" id="pr-pmax" title="아래 창 크게 / 원래대로">⤢</button></div>
              <div id="pr-guide-body" class="md vs-pbody"><div class="hint">코드를 쓰다가 <b>Ctrl+/</b>를 누르면 AI가 지금까지 쓴 코드를 읽고 무엇을 해야 하는지, 무엇이 부족한지 알려 줍니다.</div></div>
              <pre id="pr-out" class="vs-pbody vs-out" hidden></pre>
              <div class="pr-ask" id="pr-ask"><textarea class="field" id="pr-askq" rows="1" placeholder="이 가이드에 대해 더 묻기 — 예: L5는 왜 dict여야 해? (Enter: 보내기 · Shift+Enter: 줄바꿈)"></textarea><button class="btn primary sm" id="pr-asksend">질문</button></div></div>
            <div class="vs-status" id="pr-sb"></div>
          </div>
        </div>
      </div>
      <div class="pane scroll" id="pane-welcome"></div>
    </section>
  </main>
</div>
<div id="modal-root"></div>
<div id="toasts"></div>

<script>
"use strict";
const INITIAL = /*__INITIAL__*/null;
const INITIAL_MEMBER = /*__MEMBER__*/null;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ESC[c]);
const KIND = {
  module: {l: "서브모듈", g: "M"}, class: {l: "클래스", g: "C"}, exception: {l: "예외", g: "E"},
  function: {l: "함수", g: "F"}, method: {l: "메서드", g: "F"}, property: {l: "프로퍼티", g: "P"},
  data: {l: "상수/객체", g: "V"},
};
const CATS = ["전체", "서드파티", "표준", "빌트인", "로컬"];
const S = {
  rows: [], cat: "전체", q: "", mod: null, tab: "overview", sel: null, selNode: null,
  opts: {private: false, reexport: true, inherited: true},    // 상속 멤버는 기본으로 보임 (compile·fit 같은 부모 클래스 메서드)
  history: [], nodes: new Map(), detailCache: new Map(), pydoc: null, cheat: null,
  map: {focus: null, expanded: new Set(), data: null}, inh: {ref: null},
  envs: [], env: "local", mapNav: {hist: [], pos: -1}, inhNav: {hist: [], pos: -1}, parent: new Map(), detHist: ["@module"], detPos: 0,
  ai: {style: store("modviz-ai-style") || "learn", level: store("modviz-ai-level") || "beginner", cfg: null, pid: "openai", models: {}, job: null, text: "", target: "module", shownKey: null, qa: [], live: null, tabs: [], active: null, ent: null, gen: null, tabsLoaded: false},
};
const glyph = (k, cls = "") => `<span class="glyph g-${k} ${cls}">${KIND[k] ? KIND[k].g : "?"}</span>`;

/* ── bridge ── */
async function call(name, ...args) {
  const r = await window.pywebview.api[name](...args);
  if (!r || !r.ok) { const e = new Error(r ? r.error : "응답이 없습니다"); e.trace = r && r.trace; throw e; }
  return r.data;
}
let busyN = 0;
async function busy(p) {
  busyN++; $("#progress").classList.add("on");
  try { return await p; } finally { if (--busyN <= 0) { busyN = 0; $("#progress").classList.remove("on"); } }
}
function toast(msg, err = false) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : ""); t.textContent = msg;
  $("#toasts").appendChild(t); setTimeout(() => t.remove(), err ? 6000 : 2400);
}
async function copyText(text, what = "클립보드에 복사했습니다") {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {
    const ta = document.createElement("textarea"); ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }
  toast(what);
}
function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } }

/* ── text rendering ── */
function inl(s) {
  let t = esc(s);
  t = t.replace(/:[\w:-]+:`(~?)([^`]+?)`/g, (m, tl, x) => { x = x.replace(/\s*&lt;[^&]*&gt;$/, ""); if (tl) x = x.split(".").pop(); return `<code>${x}</code>`; });
  t = t.replace(/``([^`]+?)``/g, "<code>$1</code>");
  t = t.replace(/`([^`]+?) &lt;(https?:[^&]+)&gt;`_{1,2}/g, '<a href="$2" data-ext>$1</a>');
  t = t.replace(/`([^`\n]+?)`/g, "<code>$1</code>");
  t = t.replace(/\*\*([^*]+?)\*\*/g, "<strong>$1</strong>");
  t = t.replace(/(^|[\s(])\*([^*\s][^*]*?)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
  t = t.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" data-ext>$2</a>');
  return t;
}
const paras = s => String(s || "").split(/\n\n+/).map(p => `<p>${inl(p)}</p>`).join("");

const PY_KW = new Set("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case".split(" "));
const PY_BI = new Set("print len range str int float list dict set tuple bool type object isinstance issubclass open super enumerate zip map filter sorted reversed min max sum any all iter next repr hasattr getattr setattr callable id hash input abs round format vars dir bytes bytearray frozenset property staticmethod classmethod Exception ValueError TypeError KeyError IndexError RuntimeError OSError self cls".split(" "));
function hlPy(code) {
  const re = /("{3}[\s\S]*?(?:"{3}|$)|'{3}[\s\S]*?(?:'{3}|$)|[rRbBuUfF]{0,2}"(?:\\.|[^"\\\n])*"?|[rRbBuUfF]{0,2}'(?:\\.|[^'\\\n])*'?)|(#[^\n]*)|^([ \t]*(?:>>>|\.\.\.))(?=[ \n]|$)|(@[\w.]+)|\b(0[xXoObB][\da-fA-F_]+|\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?j?)\b|([A-Za-z_]\w*)/gm;
  let out = "", last = 0, m, prev = "";
  while ((m = re.exec(code))) {
    if (m[0] === "") { re.lastIndex++; continue; }
    out += esc(code.slice(last, m.index)); last = re.lastIndex;
    const [tok, str, com, pr, deco, num, id] = m;
    let c = "";
    if (str) c = "s"; else if (com) c = "c"; else if (pr) c = "pr"; else if (deco) c = "d"; else if (num) c = "n";
    else if (id) {
      if (PY_KW.has(id)) c = "k";
      else if (prev === "def" || prev === "class") c = "f";
      else if (PY_BI.has(id)) c = "b";
      else if (code[re.lastIndex] === "(") c = "call";
    }
    prev = id || "";
    out += c ? `<span class="t-${c}">${esc(tok)}</span>` : esc(tok);
  }
  return out + esc(code.slice(last));
}
function hl(code, lang) {
  lang = (lang || "").toLowerCase();
  if (["", "python", "py", "pycon", "python3", "ipython", "pytb"].includes(lang)) return hlPy(code);
  return esc(code);
}
// 강조한 HTML을 줄마다 나눈다 (여러 줄에 걸친 span은 줄 끝에서 닫고 다음 줄에서 다시 연다)
function hlLines(html) {
  const out = [], open = []; let cur = "";
  for (const tok of html.split(/(<span[^>]*>|<\/span>|\n)/)) {
    if (tok === "\n") { out.push(cur + "</span>".repeat(open.length)); cur = open.join(""); }
    else if (tok.startsWith("<span")) { open.push(tok); cur += tok; }
    else if (tok === "</span>") { open.pop(); cur += tok; }
    else cur += tok;
  }
  out.push(cur + "</span>".repeat(open.length));
  return out;
}
// 줄바꿈되는 코드 블록 (치트시트) — 화면이 좁으면 긴 줄을 접고, 접힌 줄은 wrapMark()가 표시
function wrapBlock(code, lang = "python") {
  const raw = code.split("\n"), hs = hlLines(hl(code, lang));
  const body = hs.map((h, k) => `<span class="cl" style="--i:${(raw[k] || "").match(/^ */)[0].length}">${h}${k < hs.length - 1 ? "\n" : ""}</span>`).join("");
  return `<div class="code wrap"><div class="code-bar"><span>${esc(lang)}</span><button data-copy>복사</button></div><pre><code>${body}</code></pre></div>`;
}
function wrapMark(root) {      // 실제로 두 줄 이상으로 접힌 줄에만 .wr (창 너비가 바뀌면 다시)
  const pre = root.querySelector(".code.wrap pre"); if (!pre) return;
  const lh = parseFloat(getComputedStyle(pre).lineHeight) || 21;
  root.querySelectorAll(".code.wrap .cl").forEach(el => el.classList.toggle("wr", el.offsetHeight > lh * 1.4));
}
function codeBlock(code, lang = "python", bare = false) {
  const label = {pycon: "python 대화형", python: "python", py: "python", text: "text"}[lang] || lang || "code";
  return `<div class="code${bare ? " bare" : ""}"><div class="code-bar"><span>${esc(label)}</span><button data-copy>복사</button></div><pre><code>${hl(code, lang)}</code></pre></div>`;
}

const NOTE = {note: "참고", warning: "경고", tip: "팁", important: "중요", caution: "주의", danger: "위험", hint: "힌트", seealso: "함께 보기", versionadded: "추가된 버전", versionchanged: "변경된 버전", deprecated: "사용 중단", todo: "할 일", attention: "주의"};
function docBlocks(blocks) {
  return (blocks || []).map(b => {
    switch (b.t) {
      case "p": return `<p>${inl(b.text)}</p>`;
      case "code": return codeBlock(b.text, b.lang);
      case "list": { const tg = b.ordered ? "ol" : "ul"; return `<${tg}>${b.items.map(x => `<li>${inl(x)}</li>`).join("")}</${tg}>`; }
      case "h": return `<h4>${inl(b.text)}</h4>`;
      case "dl": return `<div class="dl"><div class="dt">${inl(b.term)}</div><div class="dd">${inl(b.desc)}</div></div>`;
      case "fields": return `<div class="dl"><div class="dt">${inl(b.term)}</div><div class="dd"><div class="fl" data-term="${esc(b.term)}" data-rows="${esc(JSON.stringify(b.rows))}">${b.rows.map(([n, op, v, sub]) => `<span class="fn">${esc(n)}</span><span class="fv">${v ? `<i>${esc(op === "=" ? "= " : op === ":" ? "" : "→ ")}</i>${inl(v)}` : ""}</span><span class="fd" data-n="${esc(n)}"></span>${sub.length ? `<span class="fs">${sub.map(esc).join("<br>")}</span>` : ""}`).join("")}</div><button class="btn sm ghost fl-ai" data-flai title="소스·문서를 근거로 AI가 항목마다 한 줄씩 뜻을 붙입니다 (한 번 받으면 저장)">🤖 항목 뜻 풀이</button></div></div>`;
      case "note": { const w = ["warning", "caution", "danger", "deprecated", "attention"].includes(b.kind) ? " warn" : ""; return `<div class="note${w}"><b>${esc(NOTE[b.kind] || b.kind)}</b><span>${inl(b.text)}</span></div>`; }
      case "section": return `<div class="doc-sec"><h4>${esc(b.title)}</h4>${docBlocks(b.blocks)}</div>`;
      default: return "";
    }
  }).join("");
}

/* Markdown (AI 출력) */
function mdInline(s) {
  const codes = [];
  let t = String(s).replace(/`([^`]+)`/g, (m, x) => { codes.push(x); return `\u0000${codes.length - 1}\u0000`; });
  t = esc(t);
  t = t.replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" data-ext>$1</a>');
  t = t.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/__([^_]+)__/g, "<strong>$1</strong>");
  t = t.replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, "$1<em>$2</em>");
  t = t.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" data-ext>$2</a>');
  return t.replace(/\u0000(\d+)\u0000/g, (m, i) => `<code>${esc(codes[+i])}</code>`);
}
const indentOf = l => l.match(/^\s*/)[0].length;
const LIST_RE = /^\s*([-*+]|\d+[.)])\s+/;
function md(src) {
  src = String(src || "").replace(/\r\n?/g, "\n");
  if (((src.match(/^\s*```/gm) || []).length) % 2) src += "\n```";
  const lines = src.split("\n");
  let i = 0, html = "";
  const isStart = l => /^\s*```/.test(l) || /^#{1,6}\s/.test(l) || /^>\s?/.test(l) || LIST_RE.test(l) || /^\s*(\*\s*){3,}$|^\s*(-\s*){3,}$/.test(l);
  function fence(j) {
    const ind = indentOf(lines[j]); const lang = (lines[j].trim().match(/^```\s*([\w+-]*)/) || [])[1] || "";
    const buf = []; j++;
    while (j < lines.length && !/^\s*```/.test(lines[j])) buf.push(lines[j].slice(Math.min(ind, indentOf(lines[j])))), j++;
    return {html: codeBlock(buf.join("\n"), lang || "python"), j: j + 1};
  }
  function list(j) {
    const base = indentOf(lines[j]); const ordered = /^\s*\d+[.)]/.test(lines[j]);
    let h = ordered ? "<ol>" : "<ul>";
    while (j < lines.length) {
      const l = lines[j];
      if (!l.trim()) {
        if (j + 1 < lines.length && LIST_RE.test(lines[j + 1]) && indentOf(lines[j + 1]) >= base) { j++; continue; }
        break;
      }
      const m = l.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
      if (!m || indentOf(l) < base) break;
      if (indentOf(l) === base && /^\d/.test(m[1]) !== ordered) break;
      if (indentOf(l) > base) break;
      h += "<li>" + mdInline(m[2]); j++;
      while (j < lines.length && lines[j].trim() && indentOf(lines[j]) > base) {
        if (LIST_RE.test(lines[j])) { const r = list(j); h += r.html; j = r.j; }
        else if (/^\s*```/.test(lines[j])) { const r = fence(j); h += r.html; j = r.j; }
        else { h += " " + mdInline(lines[j].trim()); j++; }
      }
      h += "</li>";
    }
    return {html: h + (ordered ? "</ol>" : "</ul>"), j};
  }
  const row = s => s.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(c => c.trim());
  while (i < lines.length) {
    const l = lines[i]; let m;
    if (/^\s*```/.test(l)) { const r = fence(i); html += r.html; i = r.j; continue; }
    if (!l.trim()) { i++; continue; }
    if ((m = l.match(/^(#{1,6})\s+(.*)$/))) { const lv = Math.min(6, m[1].length + 1); html += `<h${lv}>${mdInline(m[2].replace(/\s#+\s*$/, ""))}</h${lv}>`; i++; continue; }
    if (/^\s*(\*\s*){3,}$|^\s*(-\s*){3,}$|^\s*(_\s*){3,}$/.test(l)) { html += "<hr>"; i++; continue; }
    if (/^>\s?/.test(l)) { const buf = []; while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, "")); html += `<blockquote>${md(buf.join("\n"))}</blockquote>`; continue; }
    if (l.includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1])) {
      const head = row(l); const al = row(lines[i + 1]).map(c => c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : "left");
      i += 2; const body = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) body.push(row(lines[i++]));
      html += `<div class="tbl-wrap"><table><thead><tr>${head.map((h, k) => `<th style="text-align:${al[k] || "left"}">${mdInline(h)}</th>`).join("")}</tr></thead><tbody>${body.map(r => `<tr>${head.map((_, k) => `<td style="text-align:${al[k] || "left"}">${mdInline(r[k] || "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
      continue;
    }
    if (LIST_RE.test(l)) { const r = list(i); html += r.html; i = r.j; continue; }
    const buf = [l.trim()]; i++;
    while (i < lines.length && lines[i].trim() && !isStart(lines[i])) buf.push(lines[i++].trim());
    html += `<p>${mdInline(buf.join(" "))}</p>`;
  }
  return html;
}

/* ── sidebar list ── */
function renderCats() {
  $("#cats").innerHTML = CATS.map(c => `<button class="chip${c === S.cat ? " on" : ""}" data-cat="${c}">${c}</button>`).join("");
}
function renderList() {
  const q = S.q.trim().toLowerCase();
  const cur = S.mod ? S.mod.name.split(".")[0] : null;
  const rows = S.rows.filter(r => (S.cat === "전체" || r[1] === S.cat) && (!q || r[0].toLowerCase().includes(q) || r[2].toLowerCase().includes(q)) && (q.startsWith("_") || !r[0].startsWith("_")));
  rows.sort((a, b) => {
    if (q) { const sa = a[0].toLowerCase().startsWith(q) ? 0 : 1, sb = b[0].toLowerCase().startsWith(q) ? 0 : 1; if (sa !== sb) return sa - sb; }
    return a[0].toLowerCase() < b[0].toLowerCase() ? -1 : 1;
  });
  const cap = 2500;
  // 내장 함수·클래스(min, sorted, str …)도 찾기 — 누르면 builtins 모듈에서 그 항목을 연다
  const bis = q && (S.cat === "전체" || S.cat === "빌트인") ? (S.builtins || []).filter(b => b[0].toLowerCase().includes(q))
    .sort((a, b) => (a[0].toLowerCase().startsWith(q) ? 0 : 1) - (b[0].toLowerCase().startsWith(q) ? 0 : 1) || (a[0].toLowerCase() < b[0].toLowerCase() ? -1 : 1)).slice(0, 40) : [];
  const biHtml = bis.length ? `<div class="li-sec">내장 함수·클래스 (builtins)</div>` + bis.map(b => `<button class="mi" data-bi="${esc(b[0])}" title="builtins.${esc(b[0])} — 내장 ${esc((KIND[b[1]] || {}).l || "")}"><span class="dot c-빌트인"></span><span class="nm">${esc(b[0])}</span><span class="vr">내장 ${esc((KIND[b[1]] || {}).l || "")}</span></button>`).join("") : "";
  const modHtml = rows.slice(0, cap).map(r => `<button class="mi${r[0] === cur ? " on" : ""}" data-name="${esc(r[0])}" title="${esc(r[2] ? r[0] + " · " + r[2] : r[0])}"><span class="dot c-${r[1]}"></span><span class="nm">${esc(r[0])}</span><span class="vr">${esc(r[3])}</span></button>`).join("");
  const exactBi = bis.some(b => b[0].toLowerCase() === q) && !rows.some(r => r[0].toLowerCase() === q);   // 'min'처럼 딱 맞는 내장 이름이면 위로
  $("#list").innerHTML = (exactBi ? biHtml + (modHtml ? `<div class="li-sec">모듈</div>` + modHtml : "") : modHtml + biHtml)
    || `<div class="hint" style="padding:14px">일치하는 모듈이 없습니다. 위쪽 입력칸에 전체 이름을 입력하면 목록에 없는 모듈도 열 수 있습니다.</div>`;
  $("#count").textContent = `${rows.length.toLocaleString()}개` + (rows.length > cap ? ` (앞의 ${cap}개 표시)` : "") + (bis.length ? ` · 내장 ${bis.length}개` : "");
}

/* ── module load ── */
function setTab(t) {
  if (!S.mod && t !== "welcome") t = "welcome";
  S.tab = t;
  $$(".tab").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
  $$(".pane").forEach(p => p.classList.toggle("on", p.id === "pane-" + t));
  if (t === "tree") fitTree();                             // 안 보일 때 그려 둔 목록은 보일 때 너비를 잼
  if (!S.mod) return;
  if (t === "map" && !S.map.data) loadMap(null);
  if (t === "map" && S.map.data && !S.map.fitted) { S.map.pz.fit(); S.map.fitted = true; }
  if (t === "inherit") ensureInherit();
  if (t === "cheat" && !S.cheat) loadCheat();
  if (t === "docs" && S.pydoc === null) loadPydoc();
  if (t === "ai") renderAiTarget();
  if (t === "practice") prOpen();
  if (t === "tree" && !$("#tree").children.length) renderTree();
}
async function openModule(name, push = true, keepTab = true) {
  name = (name || "").trim();
  if (!name) return;
  // antigravity(브라우저 열기)·this(출력) 등은 가져올 때 막거나 모아 두므로(quiet) 묻지 않는다
  if (["turtledemo", "turtledemo.__main__", "idlelib.idle"].includes(name) && !confirm(`'${name}'은(는) 가져오는 순간 데모·편집기 창을 띄웁니다. 그래도 열까요?`)) return;
  try {
    const data = await busy(call("load", name, S.opts));
    if (push && S.mod && S.mod.name !== data.name) S.history.push(S.mod.name);
    if (S.mod && S.mod.name !== data.name) $("#tfilter").value = "";   // 다른 모듈이면 거르기 글자는 비움 (이전 모듈의 경로로 찾지 않게)
    S.mod = data; S.sel = null; S.selNode = null; S.nodes.clear(); S.detailCache.clear();
    S.parent = new Map(); S.detHist = ["@module"]; S.detPos = 0;
    S.pydoc = null; S.cheat = null; S.map = {focus: null, expanded: new Set(), data: null, pz: S.map.pz}; S.inh.ref = null; S.mapNav = {hist: [], pos: -1}; S.inhNav = {hist: [], pos: -1};
    data.groups.forEach(g => g.items.forEach(n => S.nodes.set(n.id, n)));
    navRecord("@module");
    $$(".tab").forEach(b => b.disabled = false);
    renderHeader(); renderOverview(); renderList();
    $("#tree").innerHTML = ""; showModuleCard(false);
    $("#pane-cheat").innerHTML = "";
    $("#doctext").textContent = "";
    $("#mapinfo").classList.remove("on"); $("#inhinfo").classList.remove("on");
    $("#mapvp").innerHTML = ""; $("#inhvp").innerHTML = "";
    S.ai.target = "module"; renderAiTarget(); if (!S.ai.tabsLoaded) loadTabs(); else if (!S.ai.active) showAiEmpty();
    setTab(keepTab && S.tab !== "welcome" ? S.tab : "overview");
    if (S.tab === "tree") renderTree();
    $("#pane-overview").scrollTop = 0;
  } catch (e) { toast(`'${name}'을(를) 열 수 없습니다 — ${e.message}`, true); }
}
function reloadCurrent() { if (S.mod) openModule(S.mod.name, false); }
function renderHeader() {
  const m = S.mod; const parts = m.name.split(".");
  $("#crumbs").innerHTML = parts.map((p, i) => {
    const full = parts.slice(0, i + 1).join(".");
    return (i ? '<span class="sep">.</span>' : "") + (i === parts.length - 1 ? `<span class="cur">${esc(p)}</span>` : `<button data-open="${esc(full)}" title="${esc(full)} 열기">${esc(p)}</button>`);
  }).join("");
  $("#badges").innerHTML = (m.version ? `<span class="pill v">v${esc(m.version)}</span>` : "") + `<span class="pill">${esc(m.category)}</span><span class="pill">${esc(m.kind)}</span>` + (curEnv() && !curEnv().builtin ? `<span class="pill env" title="${esc(curEnv().python)}">${esc(curEnv().name)} · ${esc(curEnv().version)}</span>` : "");
  navBtns();
  document.title = `ModViz — ${m.name}`;
}

/* ── overview ── */
function renderOverview() {
  const m = S.mod; const d = m.doc;
  const order = ["module", "class", "exception", "function", "data"];
  const total = order.reduce((a, k) => a + (m.counts[k] || 0), 0);
  const metaMap = Object.fromEntries(m.meta);
  const lede = d.summary || metaMap["요약"] || "";
  const facts = [["종류", esc(m.kind)], ["분류", esc(m.category)]];
  if (m.version) facts.push(["버전", `<span class="mono">${esc(m.version)}</span>`]);
  if (m.dists.length) facts.push(["pip 패키지", `<span class="mono">${esc(m.dists.join(", "))}</span>`]);
  for (const [k, v] of m.meta) {
    if (k === "요약") continue;
    facts.push([k, k === "홈페이지" ? `<a href="${esc(v)}" data-ext>${esc(v.replace(/^https?:\/\//, ""))}</a>` : esc(v)]);
  }
  facts.push(["위치", `<span class="mono" style="font-size:12px">${esc(m.path || "인터프리터 내장")}</span>`]);
  if (curEnv()) facts.push(["환경", `${esc(curEnv().name)} <span class="mono" style="font-size:12px;color:var(--muted)">Python ${esc(curEnv().version)}</span>`]);
  let h = `<div class="ov">
  <section class="ov-hero">
    <div><h1 class="ov-name">${esc(m.name)}</h1>
      <p class="ov-lede${lede ? "" : " empty"}">${lede ? inl(lede) : "이 모듈에는 설명(docstring)이 없습니다. 구조 탭에서 구성요소를 직접 살펴보거나 AI 해설을 생성해 보세요."}</p>
    </div>
    <dl class="facts">${facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>
  </section>
  <section class="comp">
    <div class="comp-head"><h2>구성</h2><span>공개 항목 ${total.toLocaleString()}개 · 직접 정의 ${(total - (m.counts.module || 0) - m.n_external).toLocaleString()} · 다른 모듈에서 가져옴 ${m.n_external.toLocaleString()}${m.has_all ? " · __all__ 있음" : ""}</span></div>
    <div class="compbar">${order.filter(k => m.counts[k]).map(k => `<i class="k-${k}" style="flex:${m.counts[k]}" title="${KIND[k].l} ${m.counts[k]}"></i>`).join("") || '<i style="flex:1;background:var(--line)"></i>'}</div>
    <div class="legend">${order.map(k => `<button class="lg-item k-${k}${m.counts[k] ? "" : " zero"}" data-jump="${k}"><span class="n">${m.counts[k] || 0}</span><span class="l">${KIND[k].l}</span></button>`).join("")}</div>
  </section>`;
  const pick = kind => m.groups.find(g => g.kind === kind)?.items || [];
  const rows = (items, cap) => `<div class="mrows">${items.slice(0, cap).map(n => `<button class="mrow" data-reveal="${n.id}">${glyph(n.kind)}<span class="t"><b>${esc(n.name)}</b><span class="sig">${esc(n.kind === "data" ? n.sig : n.sig)}</span>${n.external ? '<span class="tn-ext" title="다른 모듈에서 가져와 다시 내보이는 항목 (re-export)">가져옴</span>' : ""}</span>${n.summary ? `<span class="s">${inl(n.summary)}</span>` : ""}</button>`).join("")}</div>${items.length > cap ? `<div class="more">외 ${items.length - cap}개는 구조 탭에서 볼 수 있습니다</div>` : ""}`;
  const cls = pick("class"), fn = pick("function"), ex = pick("exception"), dt = pick("data");
  if (cls.length || fn.length) {
    h += `<section class="ov-sec two">`;
    if (cls.length) h += `<div><h2 style="margin:0 0 10px;font-size:15px">주요 클래스 <small style="color:var(--faint);font-weight:500">${cls.length}</small></h2>${rows(cls, 10)}</div>`;
    if (fn.length) h += `<div><h2 style="margin:0 0 10px;font-size:15px">주요 함수 <small style="color:var(--faint);font-weight:500">${fn.length}</small></h2>${rows(fn, 10)}</div>`;
    h += `</section>`;
  }
  if (ex.length || dt.length) {
    h += `<section class="ov-sec two">`;
    if (ex.length) h += `<div><h2 style="margin:0 0 10px;font-size:15px">예외 <small style="color:var(--faint);font-weight:500">${ex.length}</small></h2>${rows(ex, 6)}</div>`;
    if (dt.length) h += `<div><h2 style="margin:0 0 10px;font-size:15px">상수/객체 <small style="color:var(--faint);font-weight:500">${dt.length}</small></h2>${rows(dt, 6)}</div>`;
    h += `</section>`;
  }
  if (d.blocks && d.blocks.length) {
    const long = JSON.stringify(d.blocks).length > 2200;
    h += `<section class="ov-sec"><h2>모듈 설명</h2><div class="prose${long ? " collapse" : ""}" id="ovdoc">${docBlocks(d.blocks)}</div>${long ? '<button class="btn sm ghost" id="ovdoc-more" style="margin-top:10px">전체 설명 펼치기</button>' : ""}</section>`;
  }
  const subs = pick("module");
  if (subs.length) h += `<section class="ov-sec"><h2>서브모듈 <small>${subs.length}</small></h2><div class="chips">${subs.map(s => `<button class="mchip" data-open="${esc(s.qualname)}" title="${esc(s.qualname)} 열기">${esc(s.name)}${s.ispkg ? "/" : ""}</button>`).join("")}</div></section>`;
  const depChips = arr => arr.length ? `<div class="chips">${arr.map(r => r.module ? `<button class="mchip" data-open="${esc(r.module)}">${esc(r.text)}</button>` : `<span class="mchip off" title="설치되어 있지 않음">${esc(r.text)}</span>`).join("")}</div>` : `<div class="hint">없음</div>`;
  if (m.dists.length) {
    h += `<section class="ov-sec two"><div><h2 style="margin:0 0 10px;font-size:15px">이 패키지가 필요로 하는 패키지 <small style="color:var(--faint);font-weight:500">${m.requires.length}</small></h2>${depChips(m.requires)}</div>
    <div><h2 style="margin:0 0 10px;font-size:15px">이 패키지를 사용하는 설치 패키지 <small style="color:var(--faint);font-weight:500">${m.rdeps.length}</small></h2>${depChips(m.rdeps)}</div></section>`;
  }
  if (m.imports.length) h += `<section class="ov-sec"><h2>내부에서 참조하는 모듈 <small>${m.imports.length}</small></h2><div class="chips">${m.imports.map(n => `<button class="mchip" data-open="${esc(n)}">${esc(n)}</button>`).join("")}</div></section>`;
  if (m.stats.length) h += `<section class="ov-sec"><h2>파일 통계</h2><dl class="facts" style="max-width:420px">${m.stats.map(([k, v]) => `<dt>${esc(k)}</dt><dd class="mono">${esc(v)}</dd>`).join("")}</dl></section>`;
  if (m.captured) h += `<section class="ov-sec"><h2>가져올 때 출력된 내용</h2>${codeBlock(m.captured, "text")}</section>`;
  h += `</div>`;
  $("#pane-overview").innerHTML = h;
}

/* ── tree ── */
const CARET = '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>';
const shortSig = n => n.kind === "data" ? n.sig.replace(/^\w+ = /, "= ") : n.kind === "module" ? (n.ispkg ? "패키지" : "") : n.sig;
function hlName(name) {             // 거르기 글자를 이름 안에서 표시 ('keras.la'처럼 점으로 따라가면 마지막 조각)
  const f = ($("#tfilter").value || "").trim().toLowerCase().split(".").pop(); const i = f ? name.toLowerCase().indexOf(f) : -1;
  return i < 0 ? esc(name) : esc(name.slice(0, i)) + "<mark>" + esc(name.slice(i, i + f.length)) + "</mark>" + esc(name.slice(i + f.length));
}
function treeRow(n, depth) {
  const w = document.createElement("div"); w.className = "tn"; w.dataset.id = n.id;
  const tags = n.static || "";
  w.innerHTML = `<div class="tn-row${S.sel === n.id ? " sel" : ""}" data-id="${n.id}" style="padding-left:${6 + depth * 16}px"><span class="car${n.expandable ? "" : " none"}">${CARET}</span>${glyph(n.kind)}<span class="tn-name" title="${esc(n.name)}">${hlName(n.name)}</span>${n.external ? '<span class="tn-ext" title="다른 모듈에서 가져와 다시 내보이는 항목 (re-export)">↗</span>' : ""}${tags ? `<span class="tn-ext">${esc(tags)}</span>` : ""}${n.inherited ? `<span class="tn-inh" title="${esc((n.inherited_mod ? n.inherited_mod + "." : "") + n.inherited)}에 정의된 멤버">(${esc(n.inherited)}에서 상속)</span>` : ""}<span class="tn-sig">${esc(shortSig(n))}</span></div><div class="tn-kids"></div>`;
  return w;
}
let treeSeq = 0, treeTimer = 0;
/* 구조 탭 왼쪽 목록 너비 = 지금 보이는 멤버 이름(밝은 글자) 중 가장 긴 것 + 약 2cm. 흐린 글자(시그니처·패키지·classmethod 같은 표시)와
   묶음 제목은 재지 않는다 — 넘치는 시그니처는 …로 줄어듦. 거르기·접기로 짧아지면 좁아짐(최소 폭까지). 최소 340px(이름이 짧아도 이만큼은), 최대 화면의 55% */
const TREE_FIT = {w: 0, raf: 0, SPARE: 76, MIN: 340};     // 76px ≈ 2cm, MIN: 이름이 짧아도 확보하는 폭
function fitTree() {
  cancelAnimationFrame(TREE_FIT.raf);
  TREE_FIT.raf = requestAnimationFrame(() => {
    const tree = $("#tree"), lay = $("#pane-tree .tree-layout");
    if (!tree || !lay || !tree.offsetParent) return;        // 구조 탭이 안 보이면 탭을 열 때 다시
    const L = tree.getBoundingClientRect().left;
    let need = 0;
    for (const nm of tree.querySelectorAll(".tn-row .tn-name")) {
      if (!nm.offsetParent) continue;                        // 접힌 항목 안쪽
      need = Math.max(need, nm.getBoundingClientRect().left - L + nm.scrollWidth);   // 이름 끝 (…로 줄기 전 원래 너비)
    }
    if (!need) return;
    const w = Math.round(Math.min(Math.max(TREE_FIT.MIN, lay.clientWidth * 0.55), Math.max(TREE_FIT.MIN, need + TREE_FIT.SPARE)));
    if (w !== TREE_FIT.w) { TREE_FIT.w = w; lay.style.setProperty("--tree-w", w + "px"); }
  });
}
new MutationObserver(fitTree).observe(document.getElementById("tree"), {childList: true, subtree: true, attributes: true, attributeFilter: ["class"]});
addEventListener("resize", fitTree);
if (document.fonts) document.fonts.ready.then(fitTree);   // 코드 글꼴이 늦게 오면 이름 너비가 바뀜
function renderTree() {
  if (!S.mod) return;
  const f = $("#tfilter").value.trim().toLowerCase();
  if (f.includes(".")) { clearTimeout(treeTimer); drawPath(f); return; }   // 'keras.' → keras를 열어 하위 멤버, 'keras.la' → 그중 la가 든 것
  drawTree(f, null);
  clearTimeout(treeTimer);
  if (!f) return;
  const seq = ++treeSeq;
  $("#tree").insertAdjacentHTML("beforeend", `<div class="hint tsearching" style="padding:8px 12px">하위 모듈·클래스 안쪽까지 찾는 중…</div>`);
  treeTimer = setTimeout(async () => {
    for (let round = 0; round < 6; round++) {     // 큰 패키지: 한 번에 5초씩 — 읽은 목록은 엔진이 기억하므로 다시 부르면 더 깊이
      let hits = {};
      try { hits = await call("search", f, S.opts) || {}; } catch (e) { hits = {}; }
      if (seq !== treeSeq || $("#tfilter").value.trim().toLowerCase() !== f) return;
      const more = !!hits.__partial; delete hits.__partial;
      drawTree(f, hits);
      if (!more) return;
      $("#tree").insertAdjacentHTML(round < 5 ? "afterbegin" : "beforeend", `<div class="hint tsearching" style="padding:6px 12px">${round < 5 ? "더 깊이 찾는 중… (패키지가 커서 나눠서 찾습니다)" : "패키지가 너무 커서 일부만 찾았습니다 — 점 경로(예: 모듈.클래스.)로 범위를 좁혀 보세요"}</div>`);
    }
  }, 180);
}
/* 점으로 따라가며 거르기: 'keras.' → keras 펼쳐 하위 전부, 'keras.layers.De' → keras › layers 안에서 'de'가 든 멤버.
   앞의 조각은 이름이 정확히 같은 멤버(대소문자 무시), 마지막 조각은 거르기 글자. 지금 모듈 이름으로 시작하면 그 부분은 건너뜀 */
/* Tab 자동완성: 지금 거르기 결과의 후보(마지막 단계 이름들)를 기억해 두었다가
   후보가 하나면 그 이름으로, 여럿이면 입력한 글자로 시작하는 후보들의 공통 앞부분까지 채움. 이미 다 채운 이름이 펼칠 수 있으면 Tab 한 번 더 → '.' */
let TREE_CANDS = {q: "", list: []};
function setCands(list) { TREE_CANDS = {q: $("#tfilter").value.trim().toLowerCase(), list: list.map(c => ({name: c.name, exp: !!c.expandable}))}; }
function treeTab(e) {
  if (e.key !== "Tab" || e.shiftKey || e.ctrlKey || e.altKey || e.isComposing) return;
  const inp = e.target, raw = inp.value.trim(); if (!raw) return;
  e.preventDefault();                                      // 거르기 중에는 Tab으로 칸을 벗어나지 않음
  if (TREE_CANDS.q !== raw.toLowerCase()) { toast("후보를 찾는 중입니다 — 잠시 뒤 다시 Tab"); return; }
  const cut = raw.lastIndexOf(".") + 1, base = raw.slice(0, cut), seg = raw.slice(cut), low = seg.toLowerCase();
  const L = TREE_CANDS.list;
  const exact = L.find(c => c.name.toLowerCase() === low);
  let to = null;
  if (exact && (L.length === 1 || !L.some(c => c !== exact && c.name.toLowerCase().startsWith(low)))) {
    if (exact.exp) to = base + exact.name + ".";          // 다 채운 이름 → 그 안으로
    else if (exact.name !== seg) to = base + exact.name;
  } else if (L.length === 1) to = base + L[0].name;        // 하나 남음 (가운데 글자로 걸러졌어도)
  else {
    const pre = L.filter(c => c.name.toLowerCase().startsWith(low)).map(c => c.name);
    if (pre.length === 1) to = base + pre[0];
    else if (pre.length > 1) {                             // 공통 앞부분까지
      let k = seg.length;
      while (k < pre[0].length && pre.every(n => n[k] && n[k].toLowerCase() === pre[0][k].toLowerCase())) k++;
      if (k > seg.length) to = base + pre[0].slice(0, k);
    }
    if (to == null) toast(L.length ? `후보 ${L.length}개 — 더 입력해서 좁혀 주세요` : "후보가 없습니다");
  }
  if (to != null && to !== raw) { inp.value = to; inp.dispatchEvent(new Event("input", {bubbles: true})); }
}
async function drawPath(f) {
  const seq = ++treeSeq;
  const mod = S.mod.name.toLowerCase();
  if (f.startsWith(mod + ".")) f = f.slice(mod.length + 1);
  treeScope();
  const parts = f.split("."), last = parts.pop();
  const root = $("#tree"), msg = (box, t, depth) => box.insertAdjacentHTML("beforeend", `<div class="tn-msg" style="padding-left:${22 + depth * 16}px">${t}</div>`);
  if (!parts.length) { drawTree(last, null); return; }
  let hit = null;
  for (const g of S.mod.groups) { const n = g.items.find(x => x.name.toLowerCase() === parts[0]); if (n) { hit = [g, n]; break; } }
  root.innerHTML = "";
  if (!hit) { setCands([]); root.innerHTML = `<div class="hint" style="padding:12px">'${esc(parts[0])}' 멤버가 없습니다.</div>`; return; }
  const ge = document.createElement("div"); ge.className = "tg-group";
  ge.innerHTML = `<button class="tg-head"><span class="car">${CARET.replace('width="10"', 'width="9"')}</span>${glyph(hit[0].kind)}${esc(hit[0].label)}</button><div class="tg-body"></div>`;
  root.appendChild(ge);
  let cur = treeRow(hit[1], 0), depth = 1;
  ge.querySelector(".tg-body").appendChild(cur);
  const kidsOf = async tn => {                              // 펼쳐서 자식 노드 받기 (구조 탭 ▸와 같은 호출)
    const n = S.nodes.get(tn.dataset.id) || hit[1];
    if (!n.expandable) return null;
    const items = await busy(call("children", tn.dataset.id, S.opts));
    if (seq !== treeSeq) return undefined;
    items.forEach(c => { if (!c.note) { S.nodes.set(c.id, c); S.parent.set(c.id, tn.dataset.id); } });
    return items.filter(c => !c.note);
  };
  const openWith = (tn, rows) => {                          // 일부만 펼친 상태 (▸를 다시 누르면 전체로)
    tn.classList.add("open"); tn.dataset.partial = "1"; delete tn.dataset.loaded;
    const kids = tn.querySelector(".tn-kids"); kids.innerHTML = ""; rows.forEach(r => kids.appendChild(r)); return kids;
  };
  try {
    for (const seg of parts.slice(1)) {
      const items = await kidsOf(cur); if (items === undefined) return;
      const next = items && items.find(c => c.name.toLowerCase() === seg);
      if (!next) { setCands([]); msg(openWith(cur, []), `'${esc(seg)}' 멤버가 없습니다`, depth); return; }
      const row = treeRow(next, depth); openWith(cur, [row]); cur = row; depth++;
    }
    const items = await kidsOf(cur); if (items === undefined) return;
    if (items === null) { setCands([]); msg(openWith(cur, []), "하위 멤버가 없는 항목입니다", depth); return; }
    const shown = items.filter(c => c.name.toLowerCase().includes(last))
      .sort((a, b) => (b.name.toLowerCase().startsWith(last) - a.name.toLowerCase().startsWith(last)));   // 그 글자로 시작하는 것 먼저
    const kids = openWith(cur, shown.map(c => treeRow(c, depth)));
    setCands(shown);
    if (!shown.length) msg(kids, last ? `'${esc(last)}'가 든 하위 멤버가 없습니다` : "공개 멤버가 없습니다", depth);
  } catch (e) {
    if (seq === treeSeq) msg(openWith(cur, []), `불러오지 못했습니다: ${esc(e.message)}`, depth);
  }
}
function addHits(tn, hits, depth) {     // 일치한 자식만 펼쳐서 보여줌 (다시 펼치면 전체 목록)
  const id = tn.dataset.id, kids = tn.querySelector(".tn-kids");
  tn.classList.add("open"); tn.dataset.partial = "1"; delete tn.dataset.loaded;
  kids.innerHTML = "";
  hits.forEach(c => {
    S.nodes.set(c.id, c); S.parent.set(c.id, id);
    const row = treeRow(c, depth); kids.appendChild(row);
    if (c.hits) addHits(row, c.hits, depth + 1);
  });
}
function treeScope() {                   // 목록 위 모듈 이름·버튼 줄
  $("#tree-scope").innerHTML = `${glyph("module")}<button class="linkbtn" data-modcard title="모듈 전체 정보 보기">${esc(S.mod.name)}</button><span class="spacer"></span>${S.mod.parent ? `<button class="btn sm ghost" data-open="${esc(S.mod.parent)}" title="${esc(S.mod.parent)} 패키지 열기">▲ 상위 패키지</button>` : ""}<button class="btn sm ghost" data-collapse title="펼친 항목 모두 접기">모두 접기</button>`;
}
function drawTree(f, hits) {
  const root = $("#tree"); root.innerHTML = "";
  treeScope();
  setCands(f ? S.mod.groups.flatMap(g => g.items.filter(n => n.name.toLowerCase().includes(f))) : []);
  for (const g of S.mod.groups) {
    const items = f ? g.items.filter(n => n.name.toLowerCase().includes(f) || (hits && hits[n.id])) : g.items;
    if (!items.length) continue;
    const ge = document.createElement("div"); ge.className = "tg-group";
    ge.innerHTML = `<button class="tg-head"><span class="car">${CARET.replace('width="10"', 'width="9"')}</span>${glyph(g.kind)}${esc(g.label)}<span class="cnt">${items.length}</span></button><div class="tg-body"></div>`;
    const body = ge.querySelector(".tg-body");
    items.forEach(n => { const row = treeRow(n, 0); body.appendChild(row); if (hits && hits[n.id]) addHits(row, hits[n.id], 1); });
    root.appendChild(ge);
  }
  if (!root.children.length && (!f || hits)) root.innerHTML = `<div class="hint" style="padding:12px">'${esc(f)}'와 일치하는 멤버가 없습니다.</div>`;
}
async function toggleNode(tn, open) {
  const id = tn.dataset.id; const n = S.nodes.get(id);
  if (!n || !n.expandable) return;
  let want = open ?? !tn.classList.contains("open");
  if (tn.dataset.partial && open == null && want === false) {   // 거르기로 일부만 펼친 항목을 누르면 → 전체 멤버로 다시 펼침
    delete tn.dataset.partial; want = true;
  } else if (tn.dataset.partial && want) return;
  tn.classList.toggle("open", want);
  if (!want || tn.dataset.loaded) return;
  tn.dataset.loaded = "1";
  const kids = tn.querySelector(".tn-kids");
  const depth = (parseInt(tn.querySelector(".tn-row").style.paddingLeft) - 6) / 16 + 1;
  kids.innerHTML = `<div class="tn-msg" style="padding-left:${22 + depth * 16}px">불러오는 중…</div>`;
  try {
    const items = await busy(call("children", id, S.opts));
    kids.innerHTML = "";
    items.forEach(c => {
      if (c.note) { kids.insertAdjacentHTML("beforeend", `<div class="tn-msg tn-note${c.kind === "none" ? " none" : ""}" style="padding-left:${22 + depth * 16}px">${c.kind === "src" ? "📄 " : "ⓘ "}${esc(c.note)}</div>`); return; }   // 직접 import할 수 없는 모듈 안내
      S.nodes.set(c.id, c); S.parent.set(c.id, id); kids.appendChild(treeRow(c, depth));
    });
    if (!items.length) kids.innerHTML = `<div class="tn-msg" style="padding-left:${22 + depth * 16}px">공개 멤버가 없습니다</div>`;
  } catch (e) {
    delete tn.dataset.loaded;
    kids.innerHTML = `<div class="tn-msg" style="padding-left:${22 + depth * 16}px;color:var(--err)">불러오지 못했습니다: ${esc(e.message)}</div>`;
  }
}
async function selectNode(id, {scroll = false, switchTab = false, hist = true} = {}) {
  if (hist) pushDetHist(id);
  S.sel = id; S.selNode = S.nodes.get(id) || S.selNode;
  if (switchTab) setTab("tree");
  renderAiTarget();
  highlightTree(id, scroll);
  try {
    let d = S.detailCache.get(id);
    if (!d) { d = await busy(call("detail", id, S.opts)); S.detailCache.set(id, d); }
    if (S.sel !== id) return;
    S.selNode = d;
    if (d.methods) d.methods.forEach(n => { S.nodes.set(n.id, n); if (!S.parent.has(n.id)) S.parent.set(n.id, id); });
    $("#detail").innerHTML = detNav(id) + renderDetail(d); $("#detail").scrollTop = 0;
    fieldsFill(d);
  } catch (e) { $("#detail").innerHTML = detNav(id) + `<div class="det"><div class="errbox">${esc(e.message)}</div></div>`; }
}
/* 뒤로·앞으로: 본 멤버(모듈 카드 포함)를 모듈이 바뀌어도 이어지는 한 줄 기록으로. 항목 = {모듈, id, 모듈 안 경로(keras.Sequential.compile)}.
   다른 모듈의 항목으로 가면 그 모듈을 다시 열고 경로로 찾아 선택 (모듈을 다시 열면 id가 바뀌므로) */
const NAV = {hist: [], pos: -1, busy: false};
function pathOf(id) { return chainOf(id).map(i => (S.nodes.get(i) || {}).name).filter(Boolean).join("."); }
function navRecord(id) {
  if (NAV.busy || !S.mod) return;
  const e = {mod: S.mod.name, id, path: id === "@module" ? "" : pathOf(id)};
  const cur = NAV.hist[NAV.pos];
  if (cur && cur.mod === e.mod && (cur.id === id || (e.path && cur.path === e.path))) { NAV.hist[NAV.pos] = e; return; }
  NAV.hist = NAV.hist.slice(0, NAV.pos + 1); NAV.hist.push(e);
  if (NAV.hist.length > 300) NAV.hist.shift();
  NAV.pos = NAV.hist.length - 1; navBtns();
}
function navBtns() {
  const b = $("#back"), f = $("#fwd"); if (!b || !f) return;
  const lab = e => e ? `${e.mod}${e.path ? " › " + e.path : ""}` : "";
  b.disabled = NAV.pos <= 0; f.disabled = NAV.pos >= NAV.hist.length - 1;
  b.title = `뒤로 (Alt+←)${NAV.pos > 0 ? "\n" + lab(NAV.hist[NAV.pos - 1]) : ""}`;
  f.title = `앞으로 (Alt+→)${NAV.pos < NAV.hist.length - 1 ? "\n" + lab(NAV.hist[NAV.pos + 1]) : ""}`;
  $$("#detail [data-detnav]").forEach(x => x.disabled = x.dataset.detnav === "-1" ? NAV.pos <= 0 : NAV.pos >= NAV.hist.length - 1);
}
function pushDetHist(id) { navRecord(id); }
function goDet(delta) {
  const p = NAV.pos + delta;
  if (NAV.busy || p < 0 || p >= NAV.hist.length) return false;
  NAV.pos = p; NAV.busy = true; navBtns();
  const e = NAV.hist[p];
  (async () => {
    try {
      if (!S.mod || S.mod.name !== e.mod) await openModule(e.mod, false);
      if (!S.mod || S.mod.name !== e.mod) return;
      if (e.id === "@module") { if (S.tab !== "tree" && S.tab !== "overview") setTab("tree"); showModuleCard(false); return; }
      if (S.nodes.has(e.id) && pathOf(e.id) === e.path) await selectNode(e.id, {hist: false, scroll: true, switchTab: true});
      else if (!(await resolveMember(e.path))) toast(`'${e.mod} › ${e.path}'을(를) 다시 찾지 못했습니다`, true);
    } finally { NAV.busy = false; navBtns(); }
  })();
  return true;
}
function chainOf(id) {
  const c = []; let cur = id, guard = 0;
  while (cur && guard++ < 30) { c.unshift(cur); cur = S.parent.get(cur); }
  return c;
}
const NAV_L = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>';
const NAV_R = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6"/></svg>';
function detNav(id) {
  const parts = S.mod.name.split(".");
  let h = `<div class="det-nav"><button class="icon" data-detnav="-1" title="이전 항목 (Alt+←)"${NAV.pos > 0 ? "" : " disabled"}>${NAV_L}</button><button class="icon" data-detnav="1" title="다음 항목 (Alt+→)"${NAV.pos < NAV.hist.length - 1 ? "" : " disabled"}>${NAV_R}</button><nav class="dcrumbs">`;
  parts.forEach((p, i) => {
    const full = parts.slice(0, i + 1).join(".");
    const last = i === parts.length - 1;
    h += (i ? '<span class="sep">.</span>' : "");
    if (last && !id) h += `<span class="cur">${glyph("module")}${esc(p)}</span>`;
    else if (last) h += `<button data-modcard title="모듈 전체 보기">${glyph("module")}${esc(p)}</button>`;
    else h += `<button data-open="${esc(full)}" title="${esc(full)} 패키지로 올라가기">${esc(p)}</button>`;
  });
  const ch = id ? chainOf(id) : [];
  ch.forEach((cid, i) => {
    const n = S.nodes.get(cid); if (!n) return;
    const last = i === ch.length - 1;
    h += '<span class="sep">›</span>' + (last ? `<span class="cur">${glyph(n.kind)}${esc(n.name)}</span>` : `<button data-detail="${cid}" title="${esc(n.qualname)}">${glyph(n.kind)}${esc(n.name)}</button>`);
  });
  h += "</nav>";
  if (ch.length > 1) { const up = S.nodes.get(ch[ch.length - 2]); h += `<button class="btn sm ghost up" data-detail="${ch[ch.length - 2]}" title="${esc(up.qualname)}로 올라가기">▲ ${esc(up.name)}</button>`; }
  else if (id) h += `<button class="btn sm ghost up" data-modcard title="${esc(S.mod.name)} 모듈로 올라가기">▲ ${esc(parts[parts.length - 1])}</button>`;
  else if (S.mod.parent) h += `<button class="btn sm ghost up" data-open="${esc(S.mod.parent)}" title="${esc(S.mod.parent)} 패키지 열기">▲ ${esc(S.mod.parent.split(".").pop())} 패키지</button>`;
  return h + "</div>";
}
async function highlightTree(id, scroll) {
  $$("#tree .tn-row.sel").forEach(r => r.classList.remove("sel"));
  let row = $(`#tree .tn-row[data-id="${id}"]`);
  if (!row) row = await revealChain(id);
  if (!row || S.sel !== id) return;
  $$("#tree .tn-row.sel").forEach(r => r.classList.remove("sel"));
  row.classList.add("sel");
  const box = $("#tree").getBoundingClientRect(), r = row.getBoundingClientRect();
  if (scroll || r.top < box.top || r.bottom > box.bottom) row.scrollIntoView({block: scroll ? "center" : "nearest"});
}
async function revealChain(id) {
  const ch = chainOf(id);
  let row = $(`#tree .tn-row[data-id="${ch[0]}"]`);
  if (!row) return null;
  for (let i = 1; i < ch.length; i++) {
    const tn = row.parentElement; const n = S.nodes.get(ch[i]);
    if (!n) return null;
    await toggleNode(tn, true);
    row = $$(":scope > .tn-kids > .tn > .tn-row", tn).find(r => r.dataset.id === ch[i] || (S.nodes.get(r.dataset.id) || {}).name === n.name);
    if (!row) return null;
  }
  return row;
}
function showModuleCard(push = true) {
  if (!S.mod) return;
  if (push) pushDetHist("@module");
  S.sel = null; S.selNode = null; renderAiTarget();
  $$("#tree .tn-row.sel").forEach(r => r.classList.remove("sel"));
  const m = S.mod; const order = ["module", "class", "exception", "function", "data"];
  $("#detail").innerHTML = detNav(null) + `<article class="det"><header class="det-head">${glyph("module", "lg")}<div class="det-title"><h2>${esc(m.name)}</h2>
    <div class="det-sub"><span class="ktag k-module">모듈</span><span class="flag">${esc(m.kind)}</span>${m.version ? `<span class="flag">v${esc(m.version)}</span>` : ""}</div><div class="qual">${esc(m.path || "")}</div></div></header>
    <div class="det-actions"><button class="btn sm" data-tabgo="overview">개요 보기</button><button class="btn sm" data-tabgo="map">구조 맵</button><button class="btn sm" data-aimod>AI 해설</button>${m.parent ? `<button class="btn sm ghost" data-open="${esc(m.parent)}">▲ ${esc(m.parent)} 패키지로</button>` : ""}</div>
    ${m.doc.summary ? `<p class="lede">${inl(m.doc.summary)}</p>` : `<p class="lede empty">이 모듈에는 설명(docstring)이 없습니다.</p>`}
    <section class="ds"><h3>구성</h3><div class="chips">${order.filter(k => m.counts[k]).map(k => `<button class="mchip" data-jump="${k}">${glyph(k)} ${KIND[k].l} ${m.counts[k]}</button>`).join("") || '<span class="hint">공개 멤버가 없습니다</span>'}</div></section>
    <section class="ds"><h3>둘러보기</h3><p class="hint" style="margin:0;font-size:13.5px;line-height:1.7">왼쪽 트리에서 항목을 고르면 여기에 상세가 나옵니다. 클래스는 ▸로 펼치고, 위쪽 경로를 누르면 언제든 상위 단계로 돌아옵니다. ↑↓ 이동 · → 펼치기 · ← 접기/상위로 · Alt+← 이전 항목</p></section></article>`;
}
function reveal(id) {
  setTab("tree");
  if (!$("#tree").children.length || $("#tfilter").value) { $("#tfilter").value = ""; renderTree(); }
  selectNode(id, {scroll: true});
}

/* ── detail ── */
function detailEmpty() {
  return `<div class="empty-state"><h3>왼쪽에서 항목을 고르세요</h3><p>클래스, 함수, 상수, 서브모듈을 선택하면 시그니처와 매개변수 표, 설명, 바로 쓸 수 있는 예시 코드가 여기에 정리됩니다.</p><p class="hint">↑↓로 이동, →로 펼치기, ←로 접기, Enter로 서브모듈 열기</p></div>`;
}
const shortPath = p => { if (!p) return ""; const s = p.replace(/\\/g, "/"); const i = s.lastIndexOf("site-packages/"); if (i >= 0) return s.slice(i + 14); const j = s.search(/\/lib\/python[\d.]+\//i); return j >= 0 ? s.slice(s.indexOf("/", j + 5) + 1).replace(/^python[\d.]+\//, "") : s; };
function fmtSig(sig) {
  if (!sig || sig.length <= 76) return sig;
  const open = sig.indexOf("("); if (open < 0) return sig;
  let depth = 0, close = -1;
  for (let i = open; i < sig.length; i++) { const c = sig[i]; if ("([{".includes(c)) depth++; else if (")]}".includes(c)) { depth--; if (!depth) { close = i; break; } } }
  if (close < 0) return sig;
  const parts = []; let d = 0, cur = "", q = null;
  for (const c of sig.slice(open + 1, close)) {
    if (q) { cur += c; if (c === q) q = null; continue; }
    if (c === "'" || c === '"') { q = c; cur += c; continue; }
    if ("([{<".includes(c)) d++; else if (")]}>".includes(c)) d--;
    if (c === "," && d <= 0) { parts.push(cur.trim()); cur = ""; } else cur += c;
  }
  if (cur.trim()) parts.push(cur.trim());
  return sig.slice(0, open + 1) + "\n" + parts.map(x => "    " + x).join(",\n") + "\n" + sig.slice(close);
}
function sec(title, body, extra = "") { return `<section class="ds"><h3>${title}${extra}</h3>${body}</section>`; }
function paramTable(ps) {
  const hasType = ps.some(p => p.type), hasDesc = ps.some(p => p.desc);
  const cols = [["이름", hasDesc ? "22%" : "34%"]];
  if (hasType) cols.push(["타입", hasDesc ? "18%" : "33%"]);
  cols.push(["기본값", hasDesc ? "16%" : ""]);
  if (hasDesc) cols.push(["설명", ""]);
  const body = ps.map(p => {
    let r = `<td class="pn">${esc(p.name)}${p.required ? '<span class="req" title="필수"></span>' : ""}${p.tag ? `<span class="ptag">${esc(p.tag)}</span>` : ""}</td>`;
    if (hasType) r += `<td class="pty">${p.type ? esc(p.type) : '<span class="none">—</span>'}</td>`;
    r += `<td class="pdf">${p.default !== null && p.default !== undefined ? esc(p.default) : (p.required ? '<span class="none">필수</span>' : '<span class="none">—</span>')}</td>`;
    if (hasDesc) r += `<td class="pdesc">${p.desc ? paras(p.desc) : '<span class="none">—</span>'}</td>`;
    return `<tr>${r}</tr>`;
  }).join("");
  const note = hasDesc ? "" : `<div class="hint" style="margin-top:10px">문서에 매개변수 설명이 없습니다. [AI 해설]로 각 인자의 의미를 물어볼 수 있습니다.</div>`;
  return `<table class="pt"><colgroup>${cols.map(c => `<col${c[1] ? ` style="width:${c[1]}"` : ""}>`).join("")}</colgroup><thead><tr>${cols.map(c => `<th>${c[0]}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>${note}`;
}
function itemTable(items, h1, k1) {
  return `<table class="pt"><colgroup><col style="width:30%"><col></colgroup><thead><tr><th>${h1}</th><th>설명</th></tr></thead><tbody>${items.map(r => `<tr><td class="pty">${esc(r[k1] || r.type || r.name || "—")}</td><td class="pdesc">${r.desc ? paras(r.desc) : '<span class="none">—</span>'}</td></tr>`).join("")}</tbody></table>`;
}
/* 설명의 항목 목록(Output: q -> float[] …) 뜻 풀이: 캐시가 있으면 바로, [🤖 항목 뜻 풀이]로 AI에게 받기 */
const flKey = (d, fl) => `${d.qualname}|${fl.dataset.term}|${JSON.parse(fl.dataset.rows).map(r => r[0]).join(",")}`;
function flShow(fl, got) {
  fl.querySelectorAll(".fd").forEach(el => { const t = got[el.dataset.n]; if (t) { el.textContent = t; el.classList.toggle("guess", /\(추정\)\s*$/.test(t)); } });
  const b = fl.parentElement.querySelector("[data-flai]"); if (b && !b.disabled && fl.querySelector(".fd:not(:empty)")) b.textContent = "🤖 다시 풀이";
}
function flParse(text, names) {
  const want = new Set(names), out = {};
  for (const ln of text.split("\n")) { const m = ln.match(/^[\s\-*•`]*([A-Za-z_][\w.\[\]]*)`?\s*(?:\*\*)?\s*[:：]\s*(.+?)\s*$/); if (m && want.has(m[1]) && !(m[1] in out)) out[m[1]] = m[2].replace(/^\*+|\*+$/g, "").trim(); }
  return out;
}
async function fieldsFill(d) {
  const fls = [...$$("#detail .fl")]; if (!fls.length) return;
  let got = {}; try { got = await call("ai_fields_cached", fls.map(fl => flKey(d, fl))); } catch (e) { return; }
  if (S.selNode !== d) return;
  fls.forEach(fl => { const g = got[flKey(d, fl)]; if (g) flShow(fl, g); });
}
async function fieldsAi(btn) {
  const d = S.selNode, fl = btn.parentElement.querySelector(".fl"); if (!d || !fl || btn.disabled) return;
  if (!S.ai.cfg) { toast("AI 설정을 불러오는 중입니다 — 잠시 뒤 다시 눌러 주세요", true); return; }
  const p = S.ai.cfg.providers[S.ai.pid], model = aiModel(p); if (!model) return;
  const rows = JSON.parse(fl.dataset.rows), names = rows.map(r => r[0]), old = btn.textContent;
  btn.disabled = true; btn.textContent = "풀이 받는 중…";
  try {
    const r = await call("ai_fields", S.ai.pid, model, d.id, flKey(d, fl), d.qualname, fl.dataset.term, rows, S.ai.level);
    let off = 0, text = "";
    for (;;) {
      const st = await call("ai_poll", r.job, off);
      if (st.chunk) { off = st.offset; text += st.chunk; if (fl.isConnected) flShow(fl, flParse(text, names)); }
      if (st.done) { if (st.error) toast("뜻 풀이를 받지 못했습니다 — " + st.error, true); else if (!Object.keys(flParse(text, names)).length) toast("AI 답에서 항목 설명을 찾지 못했습니다 — 다른 모델로 다시 해 보세요", true); break; }
      btn.textContent = st.wait ? `서버 붐빔 — 재시도 대기 · ${st.elapsed}초` : `풀이 받는 중… ${st.elapsed}초`;
      await new Promise(res => setTimeout(res, 160));
    }
  } catch (e) { toast(e.message, true); }
  btn.disabled = false; btn.textContent = fl.querySelector(".fd:not(:empty)") ? "🤖 다시 풀이" : old;
}
function renderDetail(d) {
  const flags = [];
  if (d.static) flags.push(d.static);
  if (d.external) flags.push("다른 모듈에서 가져옴");
  if (d.in_all) flags.push("__all__ 공개 API");
  if (d.inherited) flags.push(d.inherited + "에서 상속");
  if (d.writable === false) flags.push("읽기 전용");
  const isCls = d.kind === "class" || d.kind === "exception";
  let h = `<article class="det"><header class="det-head">${glyph(d.kind, "lg")}<div class="det-title"><h2>${esc(d.name)}</h2>
    <div class="det-sub"><span class="ktag k-${d.kind}">${d.label}</span>${flags.map(f => `<span class="flag">${esc(f)}</span>`).join("")}</div>
    <div class="qual">${esc(d.qualname)}${d.location ? ` · ${esc(shortPath(d.location.file))}:${d.location.line}` : ""}</div></div></header>
  <div class="det-actions">
    ${d.kind === "module" && !d.no_open ? `<button class="btn primary sm" data-open="${esc(d.qualname)}">이 모듈 열기</button>` : ""}
    ${d.inherited && d.inherited_mod ? `<button class="btn sm" data-open="${esc(d.inherited_mod)}" data-mem="${esc(d.inherited)}" title="${esc(d.inherited_mod)}.${esc(d.inherited)} — 이 멤버가 실제로 정의된 부모 클래스로 이동 (공개 API에 없는 내부 클래스여도)">▲ ${esc(d.inherited)} 클래스로</button>` : ""}
    ${d.has_source ? `<button class="btn sm" data-source="${d.id}">소스 보기</button>` : ""}
    ${isCls ? `<button class="btn sm" data-classmap="${d.id}">클래스 맵</button><button class="btn sm" data-inherit="${d.id}">상속도</button>` : ""}
    ${d.owner ? `<button class="btn sm" data-inherit="${d.owner.id}">${esc(d.owner.name)} 상속도</button>` : ""}
    <button class="btn sm" data-ai="${d.id}">AI 해설</button>
    <button class="btn sm" data-practice="${d.id}" title="이 멤버로 직접 코드를 짜 보며 배우기">✍ 실습</button>
    <button class="btn sm ghost" data-copytext="${esc(d.qualname)}">경로 복사</button>
  </div>`;
  const doc = d.doc || {summary: "", blocks: [], attrs: []};
  if (d.static_note) h += `<div class="static-note">📄 ${esc(d.static_note)}</div>`;
  if (d.kind === "module" && !d.loaded) {
    h += `<p class="lede empty">아직 불러오지 않은 서브모듈입니다. 트리에서 펼치거나 [이 모듈 열기]를 누르면 내용을 분석합니다.</p>`;
  } else {
    h += doc.summary ? `<p class="lede">${inl(doc.summary)}</p>` : `<p class="lede empty">설명(docstring)이 없습니다.</p>`;
  }
  if (d.signature) h += sec("시그니처", codeBlock(fmtSig(d.signature), "python", true));
  if (d.params && d.params.length) h += sec("매개변수", paramTable(d.params), ` <small>${d.params.length}개</small> <span class="legend-req"><i></i>필수</span>`);
  if (d.returns && d.returns.length) h += sec("반환값", itemTable(d.returns, "타입", "type"));
  if (d.raises && d.raises.length) h += sec("발생할 수 있는 예외", itemTable(d.raises, "예외", "name"));
  if (d.value) h += sec("값", `<div class="hint" style="margin:0 0 8px">타입 <code>${esc(d.value.type)}</code>${d.type_doc ? " — " + inl(d.type_doc) : ""}</div><div class="valbox">${esc(d.value.repr)}</div>`);
  if (doc.blocks && doc.blocks.length) h += sec("설명", `<div class="prose">${docBlocks(doc.blocks)}</div>`);
  if (doc.attrs && doc.attrs.length) h += sec("속성", itemTable(doc.attrs.map(a => ({name: a.name + (a.type ? ": " + a.type : ""), desc: a.desc})), "이름", "name"));
  if (d.methods && d.methods.length) {
    d.methods.forEach(n => S.nodes.set(n.id, n));
    h += sec("메서드와 프로퍼티", `<table class="pt"><colgroup><col style="width:26%"><col style="width:34%"><col></colgroup><thead><tr><th>이름</th><th>시그니처</th><th>설명</th></tr></thead><tbody>${d.methods.map(n => `<tr class="click" data-detail="${n.id}"><td class="pn">${glyph(n.kind)} ${esc(n.name)}${n.static ? `<span class="ptag">${esc(n.static)}</span>` : ""}</td><td class="pdf">${esc(n.sig || "")}</td><td class="pdesc">${n.summary ? inl(n.summary) : '<span class="none">—</span>'}</td></tr>`).join("")}</tbody></table>`, ` <small>${d.methods.length}개 · 행을 누르면 상세</small>`);
  }
  if (d.mro && d.mro.length > 1) h += sec("상속 순서 (MRO)", `<div class="mro">${d.mro.map((c, i) => `${i ? '<span class="arr">→</span>' : ""}<button class="mchip" data-inherit="${c.id}" title="${esc(c.module)}.${esc(c.name)}">${esc(c.name)}</button>`).join("")}</div>${d.n_subclasses ? `<div class="hint">현재 메모리에 로드된 직접 하위 클래스 ${d.n_subclasses}개</div>` : ""}`);
  h += sec("사용 예시", codeBlock(d.example, "python"), ` <small>시그니처로 자동 생성</small>`);
  return h + `</article>`;
}

/* ── source modal ── */
async function showSource(id) {
  try {
    const s = await busy(call("source", id));
    const lines = s.code.replace(/\n$/, "").split("\n");
    const gut = lines.map((_, i) => s.start + i).join("\n");
    openModal(`<div class="modal-head"><h2 class="mono">${esc(s.title)}</h2><button class="btn sm" id="src-copy">복사</button><button class="icon" data-close title="닫기">✕</button></div>
      <div class="pathline">${esc(s.path)}${s.start > 1 ? ` · ${s.start}번째 줄부터` : ""}</div>
      <div class="srcview"><pre class="gut">${gut}</pre><pre><code>${hlPy(s.code)}</code></pre></div>`, {wide: true});
    $("#src-copy").onclick = () => copyText(s.code, "소스를 복사했습니다");
  } catch (e) { toast("소스를 가져올 수 없습니다 (C 확장이나 빌트인일 수 있습니다) — " + e.message, true); }
}
function openModal(html, {wide = false} = {}) {
  const root = $("#modal-root");
  root.innerHTML = `<div class="overlay"><div class="modal" style="${wide ? "height:calc(100vh - 48px)" : ""}">${html}</div></div>`;
  const ov = root.firstElementChild;
  ov.addEventListener("mousedown", e => { if (e.target === ov) closeModal(); });
  ov.querySelectorAll("[data-close]").forEach(b => b.onclick = closeModal);
}
function closeModal() { $("#modal-root").innerHTML = ""; }

/* ── pan & zoom ── */
class PanZoom {
  constructor(wrap, svg, vp, label) {
    Object.assign(this, {wrap, svg, vp, label, x: 40, y: 40, k: 1});
    let drag = null;
    // 우클릭(또는 왼쪽 빈 곳) 드래그 = 화면 잡고 이동
    wrap.addEventListener("pointerdown", e => {
      if (e.target.closest(".infocard")) return;
      if (e.button === 2) {
        e.preventDefault();
        drag = {x: e.clientX, y: e.clientY, ox: this.x, oy: this.y, moved: false, btn: 2};
        wrap.classList.add("drag");
        try { wrap.setPointerCapture(e.pointerId); } catch (_) {}
      } else if (e.button === 0 && !e.target.closest(".mn")) {
        drag = {x: e.clientX, y: e.clientY, ox: this.x, oy: this.y, moved: false, btn: 0};
        try { wrap.setPointerCapture(e.pointerId); } catch (_) {}
      }
    });
    wrap.addEventListener("pointermove", e => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < 3) return;
      drag.moved = true; wrap.classList.add("drag");
      this.x = drag.ox + dx; this.y = drag.oy + dy; this.apply();
    });
    const end = e => {
      if (!drag) return;
      if (drag.moved) this.justDragged = Date.now();
      try { wrap.releasePointerCapture(e.pointerId); } catch (_) {}
      drag = null; wrap.classList.remove("drag");
    };
    wrap.addEventListener("pointerup", end);
    wrap.addEventListener("pointercancel", end);
    wrap.addEventListener("contextmenu", e => e.preventDefault());
    // 휠 = 커서 위치 기준 확대/축소
    wrap.addEventListener("wheel", e => {
      if (e.target.closest(".infocard")) return;
      e.preventDefault();
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
      const r = svg.getBoundingClientRect();
      this.zoomAt(Math.exp(-Math.max(-300, Math.min(300, dy)) * 0.0018), e.clientX - r.left, e.clientY - r.top);
    }, {passive: false});
  }
  wasDrag() { return this.justDragged && Date.now() - this.justDragged < 200; }
  apply() {
    this.vp.setAttribute("transform", `translate(${this.x},${this.y}) scale(${this.k})`);
    if (this.label) this.label.textContent = Math.round(this.k * 100) + "%";
  }
  zoomAt(f, cx, cy) {
    const k = Math.min(4, Math.max(0.1, this.k * f)); f = k / this.k;
    this.x = cx - (cx - this.x) * f; this.y = cy - (cy - this.y) * f; this.k = k; this.apply();
  }
  zoom(f) { const r = this.svg.getBoundingClientRect(); this.zoomAt(f, r.width / 2, r.height / 2); }
  fit(maxK = 1.15) {
    const b = this.vp.getBBox(); const r = this.svg.getBoundingClientRect();
    if (!b.width || !r.width) return;
    const k = Math.min(maxK, (r.width - 60) / b.width, (r.height - 60) / b.height);
    this.k = Math.max(0.15, k);
    this.x = (r.width - b.width * this.k) / 2 - b.x * this.k;
    this.y = Math.max(20, (r.height - b.height * this.k) / 2) - b.y * this.k;
    if (b.height * this.k > r.height - 40) this.y = 20 - b.y * this.k;
    this.apply();
  }
  top() { const b = this.vp.getBBox(); this.k = 1; this.x = 30 - b.x; this.y = 24 - b.y; this.apply(); }
}
const measureCtx = document.createElement("canvas").getContext("2d");
function tw(text, font) { measureCtx.font = font; return measureCtx.measureText(text).width; }
const MONO = () => getComputedStyle(document.documentElement).getPropertyValue("--font-mono");
const UI = () => getComputedStyle(document.documentElement).getPropertyValue("--font-ui");

/* ── 맵·상속도 찾기 (Ctrl+F) ── */
const CF = {map: {list: [], i: -1}, inh: {list: [], i: -1}};
const cfBar = w => $(`.cfind[data-w="${w}"]`);
const cfOpenFor = w => !cfBar(w).hidden;
function cfExpandHidden(q) {          // 40개 넘게 접혀 있는 그룹 안에 일치 항목이 있으면 펼침
  const d = S.map.data; if (!d || !q) return false; let ch = false;
  d.groups.forEach(g => { if (!S.map.expanded.has(g.kind) && g.items.slice(40).some(n => n.name.toLowerCase().includes(q))) { S.map.expanded.add(g.kind); ch = true; } });
  return ch;
}
function cfNodes(w) {
  return $$(w === "map" ? "#mapvp .mn[data-id]" : "#inhvp .mn[data-cid]").map(g => ({g, name: (g.querySelector("text") || {}).textContent || ""}));
}
function cfRun(w, keep) {
  const bar = cfBar(w), q = bar.querySelector("input").value.trim().toLowerCase(), st = CF[w];
  if (w === "map" && cfExpandHidden(q)) { drawMap(); return; }   // drawMap → cfPaint → 다시 여기로
  const prevId = keep && st.list[st.i] ? st.list[st.i].id : null;
  st.list = q ? cfNodes(w).filter(x => x.name.toLowerCase().includes(q)).map(x => ({id: x.g.dataset.id || x.g.dataset.cid})) : [];
  if (!st.list.length) st.i = -1;
  else { const k = prevId ? st.list.findIndex(x => x.id === prevId) : -1; st.i = k >= 0 ? k : 0; }
  cfMark(w);
  const n = bar.querySelector(".cf-n");
  n.textContent = !q ? "" : st.list.length ? `${st.i + 1}/${st.list.length}` : "결과 없음"; n.classList.toggle("none", !!q && !st.list.length);
}
function cfMark(w) {
  const vp = w === "map" ? "#mapvp" : "#inhvp", st = CF[w];
  $$(`${vp} .mn.fm, ${vp} .mn.fmc`).forEach(g => g.classList.remove("fm", "fmc"));
  if (!cfOpenFor(w)) return;
  const attr = w === "map" ? "data-id" : "data-cid";
  st.list.forEach((x, k) => { const g = $(`${vp} .mn[${attr}="${x.id}"]`); if (g) g.classList.add(k === st.i ? "fmc" : "fm"); });
}
function cfCenter(w) {
  const st = CF[w], cur = st.list[st.i]; if (!cur) return;
  const vp = w === "map" ? "#mapvp" : "#inhvp", attr = w === "map" ? "data-id" : "data-cid";
  const g = $(`${vp} .mn[${attr}="${cur.id}"]`); if (!g) return;
  const pz = w === "map" ? S.map.pz : S.inh.pz, m = /translate\(([-\d.]+),\s*([-\d.]+)\)/.exec(g.getAttribute("transform") || "");
  const b = g.getBBox(), r = pz.svg.getBoundingClientRect();
  const cx = (m ? +m[1] : 0) + b.x + b.width / 2, cy = (m ? +m[2] : 0) + b.y + b.height / 2;
  if (pz.k < 0.8) pz.k = 1;
  pz.x = r.width / 2 - cx * pz.k; pz.y = r.height / 2 - cy * pz.k; pz.apply();
}
function cfStep(w, d) {
  const st = CF[w]; if (!st.list.length) { cfRun(w); if (!st.list.length) return; }
  else st.i = (st.i + d + st.list.length) % st.list.length;
  cfMark(w); cfCenter(w);
  const n = cfBar(w).querySelector(".cf-n"); n.textContent = `${st.i + 1}/${st.list.length}`;
}
function cfOpen(w) {
  const bar = cfBar(w), inp = bar.querySelector("input");
  bar.hidden = false; inp.focus(); inp.select(); cfRun(w); cfCenter(w);
}
function cfClose(w) { cfBar(w).hidden = true; cfMark(w); }
function cfPaint(w) { if (cfOpenFor(w)) cfRun(w, true); }
function cfWire() {
  ["map", "inh"].forEach(w => {
    const bar = cfBar(w), inp = bar.querySelector("input");
    inp.addEventListener("input", () => { cfRun(w); cfCenter(w); });
    inp.addEventListener("keydown", e => {
      if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); cfStep(w, e.shiftKey ? -1 : 1); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cfClose(w); }
    });
    bar.querySelector(".cf-nx").onclick = () => cfStep(w, 1);
    bar.querySelector(".cf-p").onclick = () => cfStep(w, -1);
    bar.querySelector(".cf-x").onclick = () => cfClose(w);
    ["pointerdown", "wheel", "dblclick", "click"].forEach(ev => bar.addEventListener(ev, e => e.stopPropagation()));
  });
}

/* ── map ── */
async function loadMap(focus, hist = true) {
  try {
    const data = await busy(call("map_data", focus, S.opts));
    if (hist) navPush(S.mapNav, focus || null);
    data.groups.forEach(g => g.items.forEach(n => { S.nodes.set(n.id, n); if (data.focus && !S.parent.has(n.id)) S.parent.set(n.id, data.focus); }));
    S.map.data = data; S.map.focus = focus; S.map.expanded = new Set();
    drawMap(); $("#mapinfo").classList.remove("on");
    if (S.tab === "map") { S.map.pz.fit(); S.map.fitted = true; } else S.map.fitted = false;
  } catch (e) { toast(e.message, true); }
}
function drawMap() {
  const data = S.map.data; if (!data) return;
  const fMono = `500 12.5px ${MONO()}`, fGrp = `650 13px ${UI()}`, fRoot = `650 15px ${MONO()}`;
  const H = 26, ROW = 34, PAD = 12, CAP = 40;
  const rootW = tw(data.title, fRoot) + PAD * 2 + 6;
  const glabels = data.groups.map(g => `${g.label}  ${g.items.length}`);
  const grpW = Math.max(0, ...glabels.map(l => tw(l, fGrp))) + PAD * 2;
  const xr = 0, xg = rootW + 80, xm = xg + grpW + 80;
  let y = 0, nodes = "", edges = "", centers = [];
  data.groups.forEach((g, gi) => {
    const lim = S.map.expanded.has(g.kind) ? g.items.length : CAP;
    const y0 = y, boxes = [];
    g.items.slice(0, lim).forEach(n => {
      const label = n.name + (n.kind === "function" || n.kind === "method" ? "()" : "") + (n.ispkg ? "/" : "");
      const w = tw(label, fMono) + PAD * 2;
      nodes += `<g class="mn k-${n.kind}${S.map.sel === n.id ? " sel" : ""}" data-id="${n.id}" transform="translate(${xm},${y})"><rect width="${w}" height="${H}" rx="7"/><text x="${PAD}" y="${H / 2}">${esc(label)}</text></g>`;
      boxes.push(y + H / 2); y += ROW;
    });
    if (g.items.length > lim) {
      const label = `${g.items.length - lim}개 더 보기`;
      const w = tw(label, `400 12px ${UI()}`) + PAD * 2;
      nodes += `<g class="mn more" data-more="${g.kind}" transform="translate(${xm},${y})"><rect width="${w}" height="${H}" rx="7"/><text x="${PAD}" y="${H / 2}">${label}</text></g>`;
      boxes.push(y + H / 2); y += ROW;
    }
    const gy = (y0 + y - ROW) / 2 + H / 2;
    nodes += `<g class="mn grp k-${g.kind}" data-grp="${g.kind}" transform="translate(${xg},${gy - H / 2 - 2})"><rect width="${grpW}" height="${H + 4}" rx="8"/><text x="${PAD}" y="${(H + 4) / 2}">${esc(glabels[gi])}</text></g>`;
    boxes.forEach(by => { const mx = (xg + grpW + xm) / 2; edges += `<path class="edge k-${g.kind}" d="M${xg + grpW} ${gy} C${mx} ${gy},${mx} ${by},${xm} ${by}"/>`; });
    centers.push(gy); y += ROW * 0.9;
  });
  const ry = centers.length ? (centers[0] + centers[centers.length - 1]) / 2 : 0;
  nodes += `<g class="mn root" data-root="1" transform="translate(${xr},${ry - 19})"><rect width="${rootW}" height="38" rx="10"/><text x="${PAD + 3}" y="19">${esc(data.title)}</text></g>`;
  centers.forEach(gy => { const mx = (rootW + xg) / 2; edges += `<path class="edge trunk" d="M${rootW} ${ry} C${mx} ${ry},${mx} ${gy},${xg} ${gy}"/>`; });
  if (!data.groups.length) nodes += `<text class="sec-label" x="${rootW + 30}" y="${ry + 4}">표시할 공개 멤버가 없습니다. 위쪽 '비공개 포함'을 켜 보세요.</text>`;
  $("#mapvp").innerHTML = edges + nodes;
  renderMapNav(); cfPaint("map");
}
function infoCard(el, n, actions) {
  el.innerHTML = `<div class="ih">${glyph(n.kind)}<b>${esc(n.name)}</b><span class="ktag k-${n.kind}">${esc(n.label || KIND[n.kind].l)}</span></div>
    <div class="iq">${esc(n.qualname || "")}</div>${n.sig && n.kind !== "module" ? `<div class="is">${esc(n.sig)}</div>` : ""}${n.summary ? `<p>${inl(n.summary)}</p>` : ""}<div class="ia">${actions}</div>`;
  el.classList.add("on");
}
function mapClick(e, dbl) {
  if (S.map.pz.wasDrag()) return;
  const g = e.target.closest(".mn");
  if (!g) { if (!dbl) $("#mapinfo").classList.remove("on"); return; }
  if (g.dataset.more) { S.map.expanded.add(g.dataset.more); drawMap(); return; }
  if (g.dataset.root) { if (dbl) mapUp(); return; }
  if (g.dataset.grp) return;
  const n = S.nodes.get(g.dataset.id); if (!n) return;
  if (dbl) { mapEnter(n); return; }
  S.map.sel = n.id;
  $$("#mapvp .mn.sel").forEach(x => x.classList.remove("sel")); g.classList.add("sel");
  const isCls = (n.kind === "class" || n.kind === "exception") && n.expandable;
  infoCard($("#mapinfo"), n, `<button class="btn sm" data-reveal="${n.id}">상세 보기</button>` +
    (n.kind === "module" ? `<button class="btn sm" data-open="${esc(n.qualname)}">이 모듈 열기</button>` : "") +
    (isCls ? `<button class="btn sm" data-classmap="${n.id}">클래스 맵</button><button class="btn sm" data-inherit="${n.id}">상속도</button>` : "") +
    `<button class="btn sm ghost" data-ai="${n.id}">AI 해설</button>`);
}

/* ── map / inheritance navigation ── */
function navPush(nav, v) {
  if (nav.pos >= 0 && nav.hist[nav.pos] === v) return;
  nav.hist = nav.hist.slice(0, nav.pos + 1); nav.hist.push(v);
  if (nav.hist.length > 200) nav.hist.shift();
  nav.pos = nav.hist.length - 1;
}
function navGo(which, d) {
  const nav = which === "map" ? S.mapNav : S.inhNav;
  const p = nav.pos + d;
  if (p < 0 || p >= nav.hist.length) return false;
  nav.pos = p;
  if (which === "map") loadMap(nav.hist[p], false); else loadInherit(nav.hist[p], false);
  return true;
}
const isCls = n => n && (n.kind === "class" || n.kind === "exception") && n.expandable !== false;
function mapChain(f) { return f ? chainOf(f).filter(id => isCls(S.nodes.get(id))) : []; }
function renderMapNav() {
  const n = S.mapNav, f = S.map.focus, parts = S.mod.name.split(".");
  $("#map-back").disabled = n.pos <= 0; $("#map-fwd").disabled = n.pos >= n.hist.length - 1;
  let h = parts.map((p, i) => {
    const full = parts.slice(0, i + 1).join(".");
    if (i < parts.length - 1) return `<button data-open="${esc(full)}" title="${esc(full)} 패키지 맵으로">${esc(p)}</button>`;
    return f ? `<button data-mapfocus="" title="모듈 전체 맵으로">${glyph("module")}${esc(p)}</button>` : `<span class="cur">${glyph("module")}${esc(p)}</span>`;
  }).join('<span class="sep">.</span>');
  const ch = mapChain(f);
  ch.forEach((cid, i) => {
    const nd = S.nodes.get(cid);
    h += '<span class="sep">›</span>' + (i === ch.length - 1 ? `<span class="cur">${glyph(nd.kind)}${esc(nd.name)}</span>` : `<button data-mapfocus="${cid}" title="${esc(nd.qualname)} 클래스 맵">${glyph(nd.kind)}${esc(nd.name)}</button>`);
  });
  const cr = $("#map-crumbs"); cr.innerHTML = h; cr.scrollLeft = cr.scrollWidth;
  const up = $("#map-up");
  delete up.dataset.pkg; delete up.dataset.focus;
  if (f) { const pid = ch.length > 1 ? ch[ch.length - 2] : ""; up.disabled = false; up.dataset.focus = pid; up.textContent = "▲ " + (pid ? S.nodes.get(pid).name : parts[parts.length - 1]); up.title = pid ? `${S.nodes.get(pid).qualname} 클래스 맵으로` : `${S.mod.name} 모듈 맵으로`; }
  else if (S.mod.parent) { up.disabled = false; up.dataset.pkg = S.mod.parent; up.textContent = "▲ " + S.mod.parent.split(".").pop() + " 패키지"; up.title = `${S.mod.parent} 패키지 맵으로`; }
  else { up.disabled = true; up.textContent = "▲ 상위"; up.title = "최상위입니다"; }
  $("#map-down").disabled = !mapDownItems().length;
}
function mapDownItems() {
  const d = S.map.data; if (!d) return [];
  const out = [];
  d.groups.forEach(g => g.items.forEach(n => { if (isCls(n) || n.kind === "module") out.push(n); }));
  return out;
}
function mapUp() {
  const up = $("#map-up"); if (up.disabled) return;
  if (up.dataset.pkg) openModule(up.dataset.pkg); else loadMap(up.dataset.focus || null);
}
function mapEnter(n) {
  if (!n) return;
  if (n.kind === "module") openModule(n.qualname);
  else if (isCls(n)) loadMap(n.id);
  else reveal(n.id);
}
function renderInhNav() {
  const d = S.inh.data, n = S.inhNav; if (!d) return;
  $("#inh-back").disabled = n.pos <= 0; $("#inh-fwd").disabled = n.pos >= n.hist.length - 1;
  const path = d.mro.slice().reverse();
  const cr = $("#inh-crumbs");
  cr.innerHTML = path.map((c, i) => i === path.length - 1 ? `<span class="cur">${glyph(c.kind)}${esc(c.name)}</span>` : `<button data-inhref="${c.id}" title="${esc(c.module)}.${esc(c.name)}">${esc(c.name)}</button>`).join('<span class="sep">›</span>');
  cr.scrollLeft = cr.scrollWidth;
  const up = $("#inh-up"), base = d.mro[1];
  up.disabled = !base; up.textContent = base ? `▲ ${base.name}` : "▲ 부모"; up.title = base ? `${base.module}.${base.name} 기준으로 보기 (Alt+↑)` : "부모 클래스가 없습니다";
  const dn = $("#inh-down"); dn.disabled = !d.subs.length; dn.textContent = d.subs.length ? `▼ 하위 ${d.n_subs}` : "▼ 하위";
}
function popMenu(anchor, title, items, onPick) {
  closePopMenu();
  const m = document.createElement("div"); m.className = "popmenu"; m.id = "popmenu";
  m.innerHTML = `<div class="ph">${esc(title)}</div>` + items.map((it, i) => `<button data-pi="${i}">${glyph(it.kind)}<span>${esc(it.name)}</span>${it.note ? `<small>${esc(it.note)}</small>` : ""}</button>`).join("");
  document.body.appendChild(m);
  const r = anchor.getBoundingClientRect();
  m.style.left = Math.min(r.left, innerWidth - m.offsetWidth - 10) + "px"; m.style.top = (r.bottom + 6) + "px";
  m.addEventListener("click", e => { const b = e.target.closest("[data-pi]"); if (b) { closePopMenu(); onPick(items[+b.dataset.pi]); } });
  m.addEventListener("keydown", e => {
    const bs = $$("button", m); const i = bs.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); bs[(i + (e.key === "ArrowDown" ? 1 : -1) + bs.length) % bs.length].focus(); }
    else if (e.key === "Escape") { closePopMenu(); anchor.focus(); }
  });
  setTimeout(() => { const f = m.querySelector("button"); f && f.focus(); }, 0);
}
function closePopMenu() { const m = $("#popmenu"); if (m) m.remove(); }
function mapDown() {
  const items = mapDownItems(); if (!items.length) return;
  popMenu($("#map-down"), "들어갈 클래스 · 서브모듈", items.map(n => ({kind: n.kind, name: n.name, note: n.kind === "module" ? "모듈 열기" : "클래스 맵", n})), it => mapEnter(it.n));
}
function inhDown() {
  const d = S.inh.data; if (!d || !d.subs.length) return;
  popMenu($("#inh-down"), `${d.mro[0].name}의 하위 클래스`, d.subs.map(c => ({kind: c.kind, name: c.name, note: c.module, id: c.id})), it => loadInherit(it.id));
}

/* ── inheritance ── */
function ensureInherit() {
  if (S.inh.ref) return;
  const n = S.selNode;
  if (n && (n.kind === "class" || n.kind === "exception")) loadInherit(n.id);
  else if (n && n.owner) loadInherit(n.owner.id);
  else {
    const first = S.mod.groups.find(g => g.kind === "class" || g.kind === "exception");
    if (first) loadInherit(first.items[0].id);
    else $("#inhvp").innerHTML = `<text class="sec-label" x="0" y="0">이 모듈에는 클래스가 없습니다.</text>`, S.inh.pz.top();
  }
}
async function loadInherit(ref, hist = true) {
  try {
    const d = await busy(call("inherit", ref));
    if (hist) navPush(S.inhNav, d.current);
    S.inh.sel = null; S.inh.ref = ref; S.inh.data = d; drawInherit(d); setTab("inherit"); S.inh.pz.fit(1); $("#inhinfo").classList.remove("on");
  } catch (e) { toast(e.message, true); }
}
function drawInherit(d) {
  const fN = `600 13px ${MONO()}`, fM = `400 11px ${MONO()}`;
  const box = c => ({w: Math.max(tw(c.name, fN), tw(c.module, fM)) + 30, h: 46});
  const mro = d.mro.slice().reverse();
  const pos = new Map(); let y = 0;
  const colW = Math.max(...mro.map(c => box(c).w));
  mro.forEach(c => { const b = box(c); pos.set(c.id, {x: -b.w / 2, y, w: b.w, h: b.h}); y += b.h + 46; });
  let out = "", edges = "";
  const node = (c, p, cur) => `<g class="mn k-${c.kind}${cur ? " cur" : ""}" data-cid="${c.id}" transform="translate(${p.x},${p.y})"><rect width="${p.w}" height="${p.h}" rx="9"/><text x="${p.w / 2}" y="17" text-anchor="middle" style="font-weight:600">${esc(c.name)}</text><text class="sub" x="${p.w / 2}" y="33" text-anchor="middle">${esc(c.module)}</text></g>`;
  const idx = new Map(mro.map((c, i) => [c.id, i]));
  mro.forEach(c => c.bases.forEach(b => {
    if (!pos.has(b)) return;
    const pc = pos.get(c.id), pb = pos.get(b);
    if (idx.get(c.id) - idx.get(b) === 1) edges += `<path class="edge inh" d="M0 ${pc.y} L0 ${pb.y + pb.h}" marker-end="url(#arr)"/>`;
    else { const off = colW / 2 + 40 + 16 * (idx.get(c.id) - idx.get(b)); edges += `<path class="edge inh far" d="M${pc.x + pc.w} ${pc.y + pc.h / 2} C${off} ${pc.y + pc.h / 2},${off} ${pb.y + pb.h / 2},${pb.x + pb.w} ${pb.y + pb.h / 2}" marker-end="url(#arr)"/>`; }
  }));
  mro.forEach(c => out += node(c, pos.get(c.id), c.id === d.current));
  out += `<text class="sec-label" x="${-colW / 2 - 4}" y="-14">부모 클래스 (메서드 탐색 순서의 역순)</text>`;
  if (d.subs.length) {
    const cur = pos.get(d.current); let sy = y + 30; const per = 4;
    out += `<text class="sec-label" x="${-colW / 2 - 4}" y="${sy - 14}">직접 하위 클래스 ${d.n_subs}개${d.n_subs > d.subs.length ? ` (앞의 ${d.subs.length}개)` : ""}</text>`;
    const sw = Math.max(...d.subs.map(c => box(c).w)) + 24;
    for (let i = 0; i < d.subs.length; i += per) {
      const rowItems = d.subs.slice(i, i + per);
      rowItems.forEach((c, k) => {
        const b = box(c); const cx = (k - (rowItems.length - 1) / 2) * sw;
        const p = {x: cx - b.w / 2, y: sy, w: b.w, h: b.h};
        out += node(c, p, false);
        edges += `<path class="edge inh" d="M${cx} ${sy} C${cx} ${sy - 30},0 ${cur.y + cur.h + 30},0 ${cur.y + cur.h}" marker-end="url(#arr)"/>`;
      });
      sy += 46 + 34;
    }
  }
  $("#inhvp").innerHTML = edges + out; setTimeout(() => cfPaint("inh"), 0);
  const c = d.mro[0];
  renderInhNav();
  S.inh.classes = new Map([...d.mro, ...d.subs].map(x => [x.id, x]));
}
function inhClick(e, dbl) {
  if (S.inh.pz.wasDrag()) return;
  const g = e.target.closest(".mn"); if (!g) { $("#inhinfo").classList.remove("on"); return; }
  const c = S.inh.classes.get(g.dataset.cid); if (!c) return;
  if (dbl) { loadInherit(c.id); return; }
  S.inh.sel = c.id; $$("#inhvp .mn.sel").forEach(x => x.classList.remove("sel")); g.classList.add("sel");
  infoCard($("#inhinfo"), {kind: c.kind, name: c.name, qualname: `${c.module}.${c.name}`, summary: c.summary, label: KIND[c.kind].l}, `<button class="btn sm" data-inherit="${c.id}">이 클래스 기준으로 보기</button>${c.module !== S.mod.name ? `<button class="btn sm" data-open="${esc(c.module)}" data-mem="${esc(c.name)}" title="${esc(c.module)}.${esc(c.name)} (내부 클래스여도 열 수 있음)">이 클래스 열기</button>` : ""}`);
}

/* ── cheatsheet / docs ── */
async function loadCheat() {
  try {
    const secs = await busy(call("cheatsheet")); S.cheat = secs;
    const all = secs.map(s => `# ── ${s.title} ──\n${s.code}`).join("\n\n");
    $("#pane-cheat").innerHTML = `<div class="chf-wrap"><div class="cfind" id="cheat-find" hidden><input placeholder="치트시트에서 찾기" spellcheck="false" autocomplete="off" title="Enter: 다음 · Shift+Enter: 이전 · Esc: 닫기"><span class="cf-n"></span><button class="cf-p" title="이전 (Shift+Enter)">↑</button><button class="cf-nx" title="다음 (Enter)">↓</button><button class="cf-x" title="닫기 (Esc)">✕</button></div></div><div class="sheet"><div class="row" style="justify-content:space-between;margin-bottom:6px"><p class="hint" style="margin:0">실제 시그니처로 만든 호출 예시입니다. 인자 이름이 곧 매개변수 이름이니, 값만 바꿔 쓰면 됩니다.</p><button class="btn sm" id="cheat-all">전체 복사</button></div>${secs.map(s => `<h3>${esc(s.title)}</h3>${wrapBlock(s.code, "python")}`).join("")}</div>`;
    $("#cheat-all").onclick = () => copyText(all, "치트시트 전체를 복사했습니다");
    const pane = $("#pane-cheat"); wrapMark(pane);
    if (!pane._ro) { pane._ro = new ResizeObserver(() => wrapMark(pane)); pane._ro.observe(pane); }
  } catch (e) { $("#pane-cheat").innerHTML = `<div class="sheet"><div class="errbox">${esc(e.message)}</div></div>`; }
}
// 치트시트 찾기 — 제목·코드 안의 글자를 찾아 강조 (색칠된 코드를 건드리지 않게 CSS Highlight로 그림)
const CHF = {ranges: [], i: -1};
const chfBar = () => $("#cheat-find");
const chfOpenNow = () => { const b = chfBar(); return !!b && !b.hidden; };
function chfPaint() {
  if (!window.CSS || !CSS.highlights) return;
  CSS.highlights.delete("cheat-hits"); CSS.highlights.delete("cheat-cur");
  if (!chfOpenNow() || !CHF.ranges.length) return;
  CSS.highlights.set("cheat-hits", new Highlight(...CHF.ranges.filter((_, k) => k !== CHF.i)));
  if (CHF.ranges[CHF.i]) CSS.highlights.set("cheat-cur", new Highlight(CHF.ranges[CHF.i]));
}
function chfRun() {
  const q = chfBar().querySelector("input").value.toLowerCase(), n = chfBar().querySelector(".cf-n");
  CHF.ranges = []; CHF.i = -1;
  if (q) $$("#pane-cheat .sheet h3, #pane-cheat .sheet pre").forEach(block => {   // 블록마다 글자를 이어 붙여 찾고, 글자 위치를 Range로
    const nodes = [], w = document.createTreeWalker(block, NodeFilter.SHOW_TEXT); let t = "", nd;
    while ((nd = w.nextNode())) { nodes.push([nd, t.length]); t += nd.data; }
    const at = off => { let lo = 0, hi = nodes.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (nodes[m][1] <= off) lo = m; else hi = m - 1; } return [nodes[lo][0], off - nodes[lo][1]]; };
    const lt = t.toLowerCase();
    for (let p = lt.indexOf(q); p >= 0 && CHF.ranges.length < 3000; p = lt.indexOf(q, p + q.length)) {
      const r = document.createRange(), [a, ao] = at(p), [b, bo] = at(p + q.length - 1);
      r.setStart(a, ao); r.setEnd(b, bo + 1); CHF.ranges.push(r);
    }
  });
  if (CHF.ranges.length) CHF.i = 0;
  n.textContent = !q ? "" : CHF.ranges.length ? `1/${CHF.ranges.length}` : "결과 없음"; n.classList.toggle("none", !!q && !CHF.ranges.length);
  chfPaint(); chfCenter();
}
function chfCenter() {
  const r = CHF.ranges[CHF.i]; if (!r) return;
  const pane = $("#pane-cheat"), pre = r.startContainer.parentElement.closest("pre");
  if (pre) { const a = r.getBoundingClientRect(), pr = pre.getBoundingClientRect(); if (a.left < pr.left || a.right > pr.right) pre.scrollLeft += a.left - pr.left - pr.width / 2; }
  const a = r.getBoundingClientRect(), pr = pane.getBoundingClientRect();
  if (a.top < pr.top + 60 || a.bottom > pr.bottom - 20) pane.scrollTop += a.top - pr.top - pr.height / 2;
}
function chfStep(d) {
  if (!CHF.ranges.length) { chfRun(); return; }
  CHF.i = (CHF.i + d + CHF.ranges.length) % CHF.ranges.length;
  chfBar().querySelector(".cf-n").textContent = `${CHF.i + 1}/${CHF.ranges.length}`; chfPaint(); chfCenter();
}
function chfOpen() {
  const b = chfBar(); if (!b) return;
  const inp = b.querySelector("input"); b.hidden = false; inp.focus(); inp.select(); chfRun();
}
function chfClose() { const b = chfBar(); if (b) b.hidden = true; CHF.ranges = []; CHF.i = -1; chfPaint(); }
function chfWire() {      // 치트시트를 다시 그려도 동작하도록 탭 칸에 한 번만 걸어 둔다
  const pane = $("#pane-cheat");
  pane.addEventListener("input", e => { if (e.target.closest("#cheat-find")) chfRun(); });
  pane.addEventListener("keydown", e => {
    if (!e.target.closest("#cheat-find")) return;
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); chfStep(e.shiftKey ? -1 : 1); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); chfClose(); }
  });
  pane.addEventListener("click", e => {
    if (e.target.closest("#cheat-find .cf-nx")) chfStep(1);
    else if (e.target.closest("#cheat-find .cf-p")) chfStep(-1);
    else if (e.target.closest("#cheat-find .cf-x")) chfClose();
  });
}
async function loadPydoc() {
  S.pydoc = "";
  $("#doctext").textContent = "문서를 만드는 중…";
  try { S.pydoc = await busy(call("pydoc_text")); $("#doctext").textContent = S.pydoc; S.find = {q: "", hits: [], i: -1}; }
  catch (e) { $("#doctext").textContent = "문서를 만들 수 없습니다: " + e.message; }
}
function runFind(dir = 1) {
  const q = $("#find").value; const t = S.pydoc || "";
  if (!S.find || S.find.q !== q) {
    S.find = {q, hits: [], i: -1};
    if (q) { const lt = t.toLowerCase(), lq = q.toLowerCase(); let p = lt.indexOf(lq); while (p >= 0 && S.find.hits.length < 5000) { S.find.hits.push(p); p = lt.indexOf(lq, p + lq.length); } }
  }
  const f = S.find;
  if (!q || !f.hits.length) { $("#doctext").textContent = t; $("#find-cnt").textContent = q ? "결과 없음" : ""; return; }
  f.i = (f.i + dir + f.hits.length) % f.hits.length;
  let h = "", last = 0;
  f.hits.forEach((p, k) => { h += esc(t.slice(last, p)) + `<mark${k === f.i ? ' class="cur" id="curhit"' : ""}>${esc(t.slice(p, p + q.length))}</mark>`; last = p + q.length; });
  $("#doctext").innerHTML = h + esc(t.slice(last));
  $("#curhit").scrollIntoView({block: "center"});
  $("#find-cnt").textContent = `${f.i + 1} / ${f.hits.length}${f.hits.length >= 5000 ? "+" : ""}`;
}

/* ── AI ── */
async function loadAiConfig() {
  try { S.ai.cfg = await call("ai_config"); S.ai.pid = S.ai.cfg.active in S.ai.cfg.providers ? S.ai.cfg.active : "openai"; renderProviders(); }
  catch (e) { toast("AI 설정을 읽지 못했습니다 — " + e.message, true); }
}
// 창으로 돌아오면 AI 설정을 다시 읽는다 — 키·주소·모델은 Code Tutor와 같이 쓰므로 거기서 바꿨을 수 있다
async function refreshAiConfig() {
  if (!S.ai.cfg || S.ai.job || $("#modal-root").childElementCount) return;
  try {
    const c = await call("ai_config"), old = S.ai.cfg.providers;
    if (JSON.stringify(c.providers) === JSON.stringify(old)) return;
    for (const id in c.providers) { const a = c.providers[id], b = old[id] || {}; if (a.base !== b.base || a.has_key !== b.has_key) delete S.ai.models[id]; }
    S.ai.cfg = c; renderProviders();
  } catch (e) { /* 무시 */ }
}
window.addEventListener("focus", refreshAiConfig);

/* 검색 입력칸 오른쪽의 흐린 ✕ — 글자가 있을 때만 보이고, 누르면 지운 뒤 그 칸의 검색·거르기를 초기화 (input 이벤트를 다시 보냄)
   칸 모양을 건드리지 않으려고 ✕는 배경 그림으로 그리고, 오른쪽 끝을 누른 것을 알아챈다 */
const CLR_SEL = "#q, #openinput, #tfilter, .cfind input, #find, #hfind, #winput";
const clrSync = el => el.classList.toggle("has-val", !!el.value);
const clrZone = (el, e) => { const r = el.getBoundingClientRect(); return e.clientX >= r.right - 28 && e.clientX <= r.right; };
const clrIs = el => el instanceof HTMLInputElement && el.matches(CLR_SEL);
["input", "focusin", "change"].forEach(t => addEventListener(t, e => { if (clrIs(e.target)) { e.target.classList.add("clr"); clrSync(e.target); } }, true));
addEventListener("mousemove", e => {
  const el = e.target; if (!clrIs(el)) return;
  el.classList.add("clr"); clrSync(el);
  const hot = !!el.value && clrZone(el, e); el.classList.toggle("clr-hot", hot); el.style.cursor = hot ? "pointer" : "";
}, true);
addEventListener("mouseout", e => { if (clrIs(e.target)) { e.target.classList.remove("clr-hot"); e.target.style.cursor = ""; } }, true);
addEventListener("mousedown", e => {
  const el = e.target; if (e.button !== 0 || !clrIs(el) || !el.value || !clrZone(el, e)) return;
  e.preventDefault(); e.stopPropagation();
  el.value = ""; el.dispatchEvent(new Event("input", {bubbles: true})); clrSync(el);
  el.classList.remove("clr-hot"); el.style.cursor = ""; el.focus();
}, true);
/* ── 오른쪽 버튼 끌기 스크롤 (Code Tutor·Five Ways와 같은 방식) ──
   오른쪽 버튼을 누른 채 위아래(가로로 넘치는 곳은 좌우)로 움직이면 커서 아래의 스크롤 영역이 움직인다. 끌지 않고 누르면 원래 우클릭.
   구조 맵·상속도 그림 위에서는 원래대로 오른쪽 끌기 = 그림 이동.
   방향 drag_scroll: grab(마우스를 내리면 페이지 위로 — 종이 잡아끌기) | follow(마우스를 내리면 페이지 아래로) | off, drag_scroll_speed: 배수 */
let PREF = {drag_scroll: "grab", drag_scroll_speed: 1.5, ai_scroll: "follow"};
const aiTop = () => PREF.ai_scroll === "top";      // AI 답변이 나오는 동안 첫 부분에 멈춰 둘지 (Code Tutor 설정과 공유)
// Code Tutor에서 연 창이면 왼쪽 위에 'Code Tutor' 전환 버튼 (단독 실행이면 숨김)
async function loadHost() {
  try {
    const h = await call("host_info"); if (!h) return;
    const b = $("#host-btn"); b.querySelector("span").textContent = h.name; b.title = `${h.name} 창으로 전환 (ModViz 창은 그대로 둠)`; b.hidden = false;
    $("#pyver").textContent = $("#pyver").textContent.replace(/^Python /, "");   // 자리가 좁아 번호만 (전체는 아래 환경 버튼에)
    b.onclick = () => call("host_focus").catch(e => toast(e.message, true));
  } catch (e) { /* 숨긴 채로 */ }
}
async function loadPrefs() { try { PREF = await call("ui_prefs"); } catch (e) { /* 기본값 */ } }
window.addEventListener("focus", loadPrefs);     // Code Tutor 설정에서 바꿨을 수 있음
// 가로로 넘치는 곳(AI 해설 탭 줄 등)은 좌우로 움직이면 가로로 스크롤
const DS = {on: false, el: null, ex: null, x: 0, y: 0, lastX: 0, lastY: 0, acc: 0, accX: 0, moved: false, eatMenu: false};
function scrollableAt(node, ax = "y") {
  for (let el = node instanceof Element ? node : node?.parentElement; el && el !== document.body; el = el.parentElement) {
    const cs = getComputedStyle(el), o = ax === "x" ? cs.overflowX : cs.overflowY;
    if ((o === "auto" || o === "scroll") && (ax === "x" ? el.scrollWidth > el.clientWidth + 1 : el.scrollHeight > el.clientHeight + 1)) return el;
  }
  return null;
}
function scrollChain(start, d, ax = "y") { const k = ax === "x" ? "scrollLeft" : "scrollTop"; for (let el = start; el; el = scrollableAt(el.parentElement, ax)) { const b = el[k]; el[k] = b + d; if (Math.abs(el[k] - b) >= 0.5) return; } }   // 휠처럼 안쪽이 끝나면 바깥으로
const dsCover = () => { let c = $("#dsCover"); if (!c) { c = document.createElement("div"); c.id = "dsCover"; c.hidden = true; document.body.appendChild(c); } return c; };   // 끄는 동안 커서 (요소 전체 스타일을 바꾸지 않음)
const dsEnd = () => { DS.on = false; const c = $("#dsCover"); if (c) c.hidden = true; };
addEventListener("mousedown", e => {
  if (e.button !== 2 || PREF.drag_scroll === "off" || e.target.closest(".svgwrap")) return;
  if ($("#modal-root").childElementCount && !e.target.closest(".modal")) return;
  const el = scrollableAt(e.target, "y"), ex = scrollableAt(e.target, "x");
  if (el || ex) Object.assign(DS, {on: true, el, ex, x: e.clientX, y: e.clientY, lastX: e.clientX, lastY: e.clientY, acc: 0, accX: 0, moved: false});
}, true);
addEventListener("mousemove", e => {
  if (!DS.on) return;
  if (!(e.buttons & 2)) { dsEnd(); return; }
  if (!DS.moved && Math.max(Math.abs(e.clientY - DS.y), Math.abs(e.clientX - DS.x)) < 4) return;   // 살짝 떨린 건 그냥 우클릭으로 본다
  if (!DS.moved) { DS.moved = true; DS.lastX = DS.x; DS.lastY = DS.y; const c = dsCover(); c.classList.toggle("xy", !!DS.ex); c.hidden = false; }
  const dir = (PREF.drag_scroll === "follow" ? 1 : -1) * (+PREF.drag_scroll_speed || 1.5);
  DS.acc += dir * (e.clientY - DS.lastY); DS.accX += dir * (e.clientX - DS.lastX); DS.lastY = e.clientY; DS.lastX = e.clientX;
  const step = Math.trunc(DS.acc); if (step) { DS.acc -= step; if (DS.el) scrollChain(DS.el, step); }
  const sx = Math.trunc(DS.accX); if (sx) { DS.accX -= sx; if (DS.ex) scrollChain(DS.ex, sx, "x"); }
}, true);
addEventListener("mouseup", e => { if (e.button !== 2 || !DS.on) return; DS.eatMenu = DS.moved; dsEnd(); }, true);
addEventListener("contextmenu", e => { if (DS.eatMenu) { e.preventDefault(); e.stopImmediatePropagation(); DS.eatMenu = false; } }, true);   // 끌었으면 이어서 뜨는 우클릭 메뉴는 막는다
function provReady(p) { return p.has_key || !p.needs_key; }
function renderProviders() {
  const ps = S.ai.cfg.providers;
  $("#provs").innerHTML = Object.entries(ps).map(([id, p]) => `<button class="prov${id === S.ai.pid ? " on" : ""}" data-pid="${id}"><span class="pn">${esc(p.label)}</span><span class="st${provReady(p) ? " ok" : ""}"><i></i>${p.has_key ? (p.key_source.startsWith("환경") ? "환경변수 키" : "키 저장됨") : p.needs_key ? "키 필요" : id === "ollama" ? "로컬" : "키 선택"}</span></button>`).join("");
  const p = ps[S.ai.pid];
  const ms = S.ai.models[S.ai.pid];
  $("#ai-model").value = p.model || (ms && ms[0]) || "";
  modelHint(); renderAiOpts();
  if (!S.ai.job && !S.ai.text && S.mod) $("#ai-body").innerHTML = aiEmpty();
  $("#ai-mhint").className = "hint";
  $("#ai-mhint").textContent = !provReady(p) ? "이 공급자는 API 키가 필요합니다. 아래 설정에서 입력하세요." : ms ? `모델 ${ms.length}개를 불러왔습니다. 입력칸을 누르면 전체 목록이 열립니다.` : "[목록]을 누르면 사용 가능한 모델을 불러옵니다.";
  if (provReady(p) && !ms) fetchModels(true);
  aiMbtn();
}
function aiMbtn() {   // 위쪽 모델 버튼: 공급자 · 모델 이름
  const p = S.ai.cfg && S.ai.cfg.providers[S.ai.pid]; if (!p) return;
  const m = $("#ai-model").value.trim();
  $("#ai-mdot").className = provReady(p) ? "ok" : "";
  $("#ai-mprov").textContent = p.label;
  $("#ai-mname").textContent = !provReady(p) ? "키 필요" : m || "모델 선택";
  $("#ai-mbtn").title = `AI 공급자·모델 고르기 — ${p.label}${m ? " · " + m : ""}`;
}
function aiPop(on) {
  const el = $("#ai-pop"); on = el.classList.toggle("on", on); $("#ai-mbtn").classList.toggle("on", on);
  if (!on) { comboClose(); aiMbtn(); }
}
async function fetchModels(silent = false) {
  const pid = S.ai.pid;
  try {
    const ms = await busy(call("ai_models", pid));
    S.ai.models[pid] = ms;
    if (pid !== S.ai.pid) return;
    if (combo.open) comboRender();
    const curM = $("#ai-model").value;
    const special = /computer-use|embedding|imagen|veo|tts|native-audio|-image/i.test(curM);
    if ((!curM || (special && !ms.includes(curM))) && ms.length) {
      $("#ai-model").value = ms[0];
      if (special) { S.ai.cfg.providers[pid].model = ms[0]; toast(`'${curM}'은(는) 해설용 모델이 아니라서 ${ms[0]}(으)로 바꿨습니다`); }
    }
    modelHint(); aiMbtn();
    $("#ai-mhint").className = "hint";
    $("#ai-mhint").textContent = ms.length ? `모델 ${ms.length}개를 불러왔습니다. 입력칸을 누르면 전체 목록이 열립니다.` : "사용 가능한 모델이 없습니다.";
  } catch (e) {
    if (pid !== S.ai.pid) return;
    $("#ai-mhint").className = "hint err";
    $("#ai-mhint").textContent = (silent ? "모델 목록을 불러오지 못했습니다: " : "") + e.message;
  }
}
const combo = {open: false, filter: "", act: -1, items: []};
function comboRender() {
  const all = S.ai.models[S.ai.pid] || [];
  const f = combo.filter.trim().toLowerCase();
  combo.items = f ? all.filter(m => m.toLowerCase().includes(f)) : all.slice();
  const cur = $("#ai-model").value;
  const list = $("#ai-model-list");
  if (!all.length) { list.innerHTML = `<div class="combo-empty">아직 불러온 목록이 없습니다. [목록]을 누르거나 모델 이름을 직접 입력하세요.</div>`; return; }
  if (!combo.items.length) { list.innerHTML = `<div class="combo-empty">'${esc(combo.filter)}'와 일치하는 모델이 없습니다. 이 이름 그대로 쓰려면 Enter를 누르세요.</div>`; return; }
  const mark = m => { if (!f) return esc(m); const i = m.toLowerCase().indexOf(f); return esc(m.slice(0, i)) + "<mark>" + esc(m.slice(i, i + f.length)) + "</mark>" + esc(m.slice(i + f.length)); };
  list.innerHTML = combo.items.map((m, i) => {
    const sz = modelSizeB(m); const tags = [];
    if (/preview|exp/i.test(m)) tags.push("미리보기");
    if (sz !== null && sz < 7) tags.push(`${sz}B · 해설 품질 낮음`);
    return `<div class="combo-item${m === cur ? " cur" : ""}${i === combo.act ? " act" : ""}" data-model="${esc(m)}" role="option"><span>${mark(m)}</span>${tags.length ? `<small>${tags.join(" · ")}</small>` : ""}</div>`;
  }).join("");
  const a = list.querySelector(".act") || list.querySelector(".cur");
  if (a) a.scrollIntoView({block: "nearest"});
}
function comboOpen(showAll = true) {
  if (showAll) combo.filter = "";
  combo.open = true; combo.act = -1;
  $("#ai-model-list").classList.add("on"); $("#ai-model").setAttribute("aria-expanded", "true");
  comboRender();
}
function comboClose() { combo.open = false; $("#ai-model-list").classList.remove("on"); $("#ai-model").setAttribute("aria-expanded", "false"); }
function comboPick(m) { $("#ai-model").value = m; comboClose(); modelHint(); aiMbtn(); }
function modelSizeB(name) { const m = String(name || "").match(/(?:^|[:\-_ ])(\d+(?:\.\d+)?)b\b/i); return m ? parseFloat(m[1]) : null; }
function modelHint() {
  const el = $("#ai-warn"); const b = modelSizeB($("#ai-model").value);
  if (b !== null && b < 7) { el.style.display = "block"; el.innerHTML = `<b>${b}B 모델은 설명 품질이 낮습니다.</b> 한국어가 어색해지고 지시를 잘 따르지 못해 정보만 나열하기 쉽습니다. 학습용 해설에는 7B 이상을 권장합니다. 예: <code>qwen3:8b</code>, <code>exaone3.5:7.8b</code>, <code>gemma3:12b</code>`; }
  else el.style.display = "none";
}
function renderAiOpts() {
  $$("#ai-style button").forEach(b => b.classList.toggle("on", b.dataset.style === S.ai.style));
  $$("#ai-level button").forEach(b => b.classList.toggle("on", b.dataset.level === S.ai.level));
  $("#ai-level").style.opacity = S.ai.style === "learn" ? "1" : ".75";
}
function aiTargetId() { return S.ai.target === "sel" && S.sel ? S.sel : null; }
function renderAiTarget() {
  const selN = S.selNode;
  const segSel = $('#ai-target [data-t="sel"]');
  segSel.disabled = !S.sel;
  if (!S.sel && S.ai.target === "sel") S.ai.target = "module";
  $$("#ai-target button").forEach(b => b.classList.toggle("on", b.dataset.t === S.ai.target));
  $("#ai-tname").innerHTML = S.ai.target === "sel" && selN ? `<span class="mono">${esc(selN.qualname)}</span>` : S.mod ? `<span class="mono">${esc(S.mod.name)}</span> 전체` : "";
}
// ── AI 해설 탭: 만든 해설마다 탭 하나 (~/.modviz/ai_history.json에 저장 — 창을 닫아도 남음) ──
const shortKey = k => { const p = String(k || "").split("."); return p.length > 2 ? "…" + p.slice(-2).join(".") : String(k || ""); };
async function loadTabs(pick, opt = {}) {
  try { S.ai.tabs = await call("ai_tabs"); } catch (e) { S.ai.tabs = []; }
  S.ai.tabsLoaded = true;
  const ids = S.ai.tabs.map(t => t.id);
  if (pick && ids.includes(pick)) return openTab(pick, opt);
  if (S.ai.active === "live" && S.ai.gen) { renderTabs(); return; }
  if (S.ai.active && ids.includes(S.ai.active)) { renderTabs(); return; }
  if (ids.length) return openTab(ids[ids.length - 1]);
  S.ai.active = null; S.ai.ent = null; S.ai.text = ""; S.ai.qa = []; renderTabs(); showAiEmpty();
}
function showAiEmpty() {
  $("#ai-body").innerHTML = aiEmpty(); $("#ai-title").textContent = "아직 열린 해설이 없습니다";
  $("#ai-status").className = "st"; $("#ai-status").textContent = ""; syncAi();
}
function renderTabs() {
  const t = S.ai.tabs || [];
  let h = t.map(x => `<div class="atab${x.id === S.ai.active ? " on" : ""}" data-atab="${x.id}" title="${esc(x.key)}${x.module && x.module !== x.key ? " (" + esc(x.module) + ")" : ""}&#10;${esc(x.label || "")} · ${esc(x.model || "")} · ${esc(x.style || "")} · ${esc(x.at || "")}${x.nqa ? " · 질문 " + x.nqa : ""}"><span class="an">${esc(shortKey(x.key))}</span><small>${esc(tabWhen(x))}${x.nqa ? " · Q" + x.nqa : ""}</small><button class="ax" data-atabx="${x.id}" title="탭 닫기 (이력에는 남음)">✕</button></div>`).join("");
  if (S.ai.gen) h += `<div class="atab live${S.ai.active === "live" ? " on" : ""}" data-atab="live" title="${esc(S.ai.gen.title)} 해설 생성 중"><span class="an">${esc(shortKey(S.ai.gen.title))}</span><small>생성 중</small></div>`;
  h += `<button class="atab-hist" data-ahist title="지난 해설 모두 보기 · 닫은 탭 다시 열기 · 지우기">이력</button>`;
  $("#ai-tabs").innerHTML = h;
  const on = $("#ai-tabs .atab.on"); on && on.scrollIntoView({block: "nearest", inline: "nearest"});
}
// 탭 아래 작은 글씨: 오늘 만든 것은 시각만, 그 밖은 날짜도 + 설명 방식 (같은 대상의 탭끼리 구분되게)
const STYLE_SHORT = {"학습 가이드": "학습", "간단 요약": "요약", "API 레퍼런스": "레퍼런스"};
function tabWhen(x) {
  const at = x.at || "", d = new Date(), today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  return (at.startsWith(today) ? at.slice(11) : at.slice(5)) + (STYLE_SHORT[x.style] ? " · " + STYLE_SHORT[x.style] : "");
}
function tabStatus(e) { return `${e.label} · ${e.model} · ${e.style || ""} · ${e.at}` + (e.error ? " · 중간에 오류" : e.stopped ? " · 중지됨" : ""); }
async function openTab(hid, {keep = false} = {}) {
  if (hid === "live") {
    if (!S.ai.gen) return;
    S.ai.active = "live"; S.ai.ent = null; S.ai.qa = []; S.ai.text = S.ai.gen.text;
    renderTabs(); $("#ai-title").textContent = S.ai.gen.title;
    $("#ai-status").className = "st run"; $("#ai-status").textContent = S.ai.gen.label + " · 생성 중";
    syncAi(); renderAi(!keep); return;
  }
  let e; try { e = await call("ai_entry", hid); } catch (err) { toast(err.message, true); return loadTabs(); }
  S.ai.active = hid; S.ai.ent = e; S.ai.text = e.text; S.ai.qa = e.qa || [];
  renderTabs(); $("#ai-title").textContent = e.key;
  if (!(S.ai.live && S.ai.live.hid === hid)) { $("#ai-status").className = "st"; $("#ai-status").textContent = tabStatus(e); }
  syncAi(); renderAi(!keep);
}
async function closeTab(hid) {
  if (!hid || hid === "live") return;
  if (S.ai.live && S.ai.live.hid === hid) { toast("이 탭의 답변이 끝난 뒤에 닫을 수 있습니다", true); return; }
  try { await call("ai_tab_close", hid); } catch (e) { toast(e.message, true); return; }
  const i = S.ai.tabs.findIndex(t => t.id === hid); if (i >= 0) S.ai.tabs.splice(i, 1);
  if (S.ai.active !== hid) { renderTabs(); return; }
  const n = S.ai.tabs[Math.min(Math.max(i, 0), S.ai.tabs.length - 1)];
  if (n) return openTab(n.id);
  if (S.ai.gen) return openTab("live");
  S.ai.active = null; S.ai.ent = null; S.ai.text = ""; S.ai.qa = []; renderTabs(); showAiEmpty();
}
// 이력: 모든 해설을 보고 닫은 탭을 다시 열거나 지운다
async function openAiHistory() {
  let r; try { r = await call("ai_history_list"); } catch (e) { toast(e.message, true); return; }
  const row = x => `<tr data-hrow="${x.id}" class="${x.open ? "isopen" : ""}"><td><span class="mono">${esc(x.key)}</span>${x.module && x.module !== x.key ? `<br><small>${esc(x.module)}</small>` : ""}</td><td>${esc(x.label || "")} · <span class="mono">${esc(x.model || "")}</span><br><small>${esc(x.style || "")}${x.nqa ? " · 질문 " + x.nqa : ""}${x.error ? " · 오류" : x.stopped ? " · 중지됨" : ""}</small></td><td class="mono">${esc(x.at || "")}</td><td class="acts"><button class="btn sm" data-hopen="${x.id}">${x.open ? "보기" : "탭으로 열기"}</button> <button class="btn sm ghost" data-hdel="${x.id}" title="이력에서 영구 삭제">삭제</button></td></tr>`;
  openModal(`<div class="modal-head"><h2>AI 해설 이력</h2><input class="field" id="hfind" placeholder="이름·모듈·모델로 거르기" autocomplete="off" spellcheck="false" style="max-width:260px;margin-left:auto"><button class="icon" data-close title="닫기">✕</button></div>
  <div class="modal-body">${r.items.length ? `<div class="tbl-wrap"><table class="htbl"><thead><tr><th>해설 대상</th><th>모델</th><th>만든 때</th><th></th></tr></thead><tbody>${r.items.map(row).join("")}</tbody></table></div>` : `<p class="hint">아직 저장된 해설이 없습니다.</p>`}
  <p class="hint">왼쪽에 파란 줄이 있는 것은 지금 탭으로 열려 있는 해설입니다. 해설은 <span class="mono">${esc(r.path)}</span>에 저장되어 창을 닫아도 남고, ${r.max}개를 넘으면 오래된 닫힌 해설부터 지워집니다.</p></div>`);
  const ov = $("#modal-root .overlay");
  $("#hfind", ov).addEventListener("input", e => { const f = e.target.value.trim().toLowerCase(); $$("tr[data-hrow]", ov).forEach(tr => tr.hidden = !!f && !tr.textContent.toLowerCase().includes(f)); });
  setTimeout(() => $("#hfind", ov).focus(), 30);
  ov.addEventListener("click", async e => {
    const o = e.target.closest("[data-hopen]"), d = e.target.closest("[data-hdel]");
    if (o) { await call("ai_tab_open", o.dataset.hopen); closeModal(); setTab("ai"); await loadTabs(o.dataset.hopen); }
    else if (d) {
      if (S.ai.live && S.ai.live.hid === d.dataset.hdel) { toast("답변이 끝난 뒤에 지울 수 있습니다", true); return; }
      if (!confirm("이 해설과 이어서 한 질문·답변을 이력에서 지울까요? 되돌릴 수 없습니다.")) return;
      await call("ai_history_delete", d.dataset.hdel); d.closest("tr").remove(); await loadTabs();
    }
  });
}
function aiEmpty() {
  const p = S.ai.cfg && S.ai.cfg.providers[S.ai.pid];
  return `<div class="empty-state"><h3>${S.ai.target === "sel" ? "선택한 항목" : "이 모듈"}의 해설을 만들어 보세요</h3><p>소스 코드와 구성요소 사이의 사용 관계까지 AI에 보내, 라이브러리 안에서 어떤 역할을 하는지, 언제 어떤 용도로 쓰면 좋은지, 따라 해볼 예제와 연습 과제까지 교재처럼 정리합니다. 만든 해설은 탭으로 남고, 닫은 해설은 위쪽 <b>이력</b>에서 다시 열 수 있습니다.</p>${p && !provReady(p) ? `<button class="btn primary" data-settings>API 키 입력하기</button>` : ""}</div>`;
}
// 해설 본문 + 이어서 한 질문·답변 (답변 중인 것은 그 탭을 볼 때만)
function aiHtml() {
  if (S.ai.active === "live") return md(S.ai.gen ? S.ai.gen.text : "");
  const live = S.ai.live && S.ai.live.hid === S.ai.active ? S.ai.live : null;
  const qa = (x, i) => `<div class="qa"><div class="qa-q"><b>질문</b><span class="t">${esc(x.q)}</span>${i >= 0 ? `<button class="icon" data-qadel="${i}" title="이 질문과 답변 지우기">✕</button>` : ""}</div>${x.err ? `<div class="errbox">${esc(x.err)}</div>` : ""}${md(x.a || "")}${x.stopped ? `<p class="hint">중지됨</p>` : ""}</div>`;
  let h = md(S.ai.text) + (S.ai.qa || []).map(qa).join("") + (live ? qa(live, -1) : "");
  return h;
}
function aiMarkdown() { return S.ai.text + (S.ai.qa || []).map(x => `\n\n## 질문: ${x.q}\n\n${x.a}`).join(""); }
function syncAi() {
  const saved = !!S.ai.active && S.ai.active !== "live";
  $("#ai-copy").disabled = !S.ai.text;
  $("#ai-close").disabled = !saved;
  $("#ai-ask").hidden = !saved;
  $("#ai-asksend").disabled = !!S.ai.job;
  $("#ai-askq").placeholder = S.ai.job ? "다른 답변을 만드는 중입니다 — 끝나면 물을 수 있습니다" : "이 해설에 대해 더 묻기 (Enter: 보내기 · Shift+Enter: 줄바꿈)";
}
let aiRenderPending = false, aiRenderTop = false;
// 마지막 질문 말풍선이 맨 위(8px 아래)에 오는 스크롤 위치 — 질문이 없으면 끝
function aiQaCap(b) { const qs = $$("#ai-body .qa"), el = qs[qs.length - 1]; return el ? b.scrollTop + el.getBoundingClientRect().top - b.getBoundingClientRect().top - 8 : b.scrollHeight; }
function renderAi(top = false) {
  aiRenderTop = aiRenderTop || top;
  if (aiRenderPending) return; aiRenderPending = true;
  requestAnimationFrame(() => {
    aiRenderPending = false;
    if (!S.ai.active) return;
    const body = $("#ai-body"); const atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 60;
    const st = body.scrollTop, asking = aiTop() && S.ai.live && S.ai.live.hid === S.ai.active;
    const onCap = asking && Math.abs(st - aiQaCap(body)) < 4;     // 질문을 맨 위에 붙여 둔 자리
    body.innerHTML = aiHtml();
    if (aiRenderTop) body.scrollTop = 0;
    else if (asking && (atBottom || onCap)) body.scrollTop = Math.min(body.scrollHeight, aiQaCap(body));   // top + 추가 질문: 끝을 따라가다 질문이 맨 위에 닿으면 멈춤
    else if (S.ai.job && atBottom && !aiTop()) body.scrollTop = body.scrollHeight;
    else body.scrollTop = st;            // top: 글이 늘어나도 제자리
    aiRenderTop = false;
  });
}
function aiModel(p) {
  if (!provReady(p)) { openSettings(S.ai.pid); return ""; }
  const model = $("#ai-model").value.trim();
  if (!model) { $("#ai-mhint").className = "hint err"; $("#ai-mhint").textContent = "모델을 고르거나 이름을 입력하세요."; aiPop(true); $("#ai-model").focus(); }
  return model;
}
// 작업이 끝날 때까지 받아 onChunk로 넘긴다. mine(): 지금 보고 있는 탭이 이 작업의 탭인지 (상태 줄 갱신용)
async function pollAi(job, label, onChunk, mine) {
  let off = 0;
  while (S.ai.job === job) {
    const st = await call("ai_poll", job, off);
    if (S.ai.job !== job) return null;
    if (st.chunk) { off = st.offset; onChunk(st.chunk); }
    aiWaitShow(st.done ? null : st.wait, job);
    if (st.done) { S.ai.job = null; if (mine()) { $("#ai-status").className = "st"; $("#ai-status").textContent = st.error ? `실패 · ${st.elapsed}초` : `${label} · ${st.elapsed}초`; } return st; }
    if (mine()) { $("#ai-status").className = "st run"; $("#ai-status").textContent = st.wait ? `서버 붐빔 — 재시도 대기 · ${st.elapsed}초` : `${label} · ${st.elapsed}초`; }
    await new Promise(res => setTimeout(res, 140));
  }
  aiWaitShow(null);
  return null;
}
// AI 서버가 붐벼(503 등) 연결이 끊기면: 다시 연결될 때까지 재시도한다는 안내 + [취소] (= 이 작업 중지)
function aiWaitShow(w, job) {
  let box = $("#ai-wait");
  if (!w) { if (box && !box.hidden) { box.hidden = true; if (box._was && box.dataset.cancel !== "1") toast("AI 서버에 다시 연결됐습니다 — 답변을 이어서 받습니다"); box._was = false; } return; }
  if (!box) {
    box = document.createElement("div"); box.id = "ai-wait"; box.hidden = true; document.body.appendChild(box);
    box.addEventListener("click", e => { const b = e.target.closest("[data-awx]"); if (b) { box.dataset.cancel = "1"; b.disabled = true; b.textContent = "취소하는 중…"; call("ai_stop", b.dataset.awx); } });
  }
  if (box.hidden) box.dataset.cancel = "";
  box._was = true;
  box.innerHTML = `<span>⚠ <b>AI 서버가 붐벼 연결이 잠깐 끊겼습니다</b> (HTTP ${w.code})<br>다시 연결될 때까지 기다리며 재시도합니다 — <b>${w.attempt}번째</b> 재시도 ${w.left ? w.left + "초 후" : "중…"}<br><small>토큰·요금 한도 문제가 아니라 서버 쪽이 잠시 몰린 경우입니다.</small></span><button class="btn sm" data-awx="${job}" ${box.dataset.cancel === "1" ? "disabled" : ""} title="재시도를 그만두고 끊긴 상태로 둡니다">${box.dataset.cancel === "1" ? "취소하는 중…" : "취소 (끊긴 채로 두기)"}</button>`;
  box.hidden = false;
}
function aiBusy(on) { $("#ai-go").disabled = on; $("#ai-stop").disabled = !on; syncAi(); }
async function startAi(id) {
  if (!S.mod) return;
  if (S.ai.job) { setTab("ai"); toast("이미 답변을 만드는 중입니다 — 끝나거나 [중지]한 뒤에 다시 시도하세요", true); return; }
  if (id !== undefined) { S.ai.target = id ? "sel" : "module"; if (id) await selectNode(id); }
  setTab("ai"); renderAiTarget();
  const p = S.ai.cfg.providers[S.ai.pid];
  const model = aiModel(p); if (!model) return;
  let gen = null;
  try {
    const r = await call("ai_start", S.ai.pid, model, aiTargetId(), "", S.ai.style, S.ai.level);
    p.model = model;
    S.ai.job = r.job;
    gen = S.ai.gen = {job: r.job, hid: r.hid, title: r.title, text: "", label: `${p.label} · ${model} · ${$(`#ai-style [data-style="${S.ai.style}"]`).textContent}`};
    await openTab("live"); aiBusy(true);
    const st = await pollAi(r.job, `${p.label} · ${model}`, c => { gen.text += c; if (S.ai.active === "live") { S.ai.text = gen.text; syncAi(); renderAi(); } }, () => S.ai.active === "live");
    const wasLive = S.ai.active === "live";
    S.ai.gen = null;
    if (st && st.error && !gen.text.trim()) {          // 아무것도 못 받음 → 저장된 탭 없음
      if (wasLive) { S.ai.active = null; renderTabs(); $("#ai-body").innerHTML = `<div class="errbox">${esc(st.error)}</div><p><button class="btn sm" data-settings>AI 설정 열기</button></p>`; syncAi(); }
      else { renderTabs(); toast("해설을 만들지 못했습니다 — " + st.error, true); }
    } else {
      await loadTabs(wasLive ? gen.hid : undefined, {keep: true});
      if (st && st.error && S.ai.active === gen.hid) $("#ai-body").insertAdjacentHTML("afterbegin", `<div class="errbox">${esc(st.error)}</div>`);
      else if (!wasLive) toast(`'${shortKey(gen.title)}' 해설이 끝났습니다 — 탭에서 볼 수 있습니다`);
    }
  } catch (e) {
    S.ai.gen = null; S.ai.job = null; S.ai.active = null; renderTabs();
    $("#ai-body").innerHTML = `<div class="errbox">${esc(e.message)}</div><p><button class="btn sm" data-settings>AI 설정 열기</button></p>`;
    $("#ai-status").className = "st"; $("#ai-status").textContent = "";
  } finally {
    if (!S.ai.job) aiBusy(false);
  }
}
// 보고 있는 해설 탭에 이어서 질문
async function askAi() {
  const q = $("#ai-askq").value.trim(), hid = S.ai.active;
  if (!q || S.ai.job || !hid || hid === "live") return;
  const p = S.ai.cfg.providers[S.ai.pid];
  const model = aiModel(p); if (!model) return;
  let live = null;
  try {
    const r = await call("ai_ask", S.ai.pid, model, hid, q, S.ai.level);
    $("#ai-askq").value = ""; $("#ai-askq").style.height = "";
    S.ai.job = r.job; live = S.ai.live = {q, a: "", hid};
    $("#ai-status").className = "st run"; $("#ai-status").textContent = `${p.label} · ${model} · 답변 중`;
    aiBusy(true);
    renderAi(); requestAnimationFrame(() => requestAnimationFrame(() => {
      const b = $("#ai-body"); b.scrollTop = aiTop() ? Math.min(b.scrollHeight, aiQaCap(b)) : b.scrollHeight;     // 새 질문이 보이게 끝으로 (top: 질문이 맨 위를 넘지 않게)
    }));
    const st = await pollAi(r.job, `${p.label} · ${model}`, c => { live.a += c; if (S.ai.active === hid) renderAi(); }, () => S.ai.active === hid);
    S.ai.live = null;
    if (st && st.error && !live.a.trim()) { toast("답변을 받지 못했습니다 — " + st.error, true); if (!$("#ai-askq").value) $("#ai-askq").value = q; }
    try { S.ai.tabs = await call("ai_tabs"); } catch (e) { /* 무시 */ }
    if (S.ai.active === hid) await openTab(hid, {keep: true}); else renderTabs();
    if (st && st.error && live.a.trim() && S.ai.active === hid) toast("답변 도중 오류: " + st.error, true);
  } catch (e) {
    S.ai.live = null; S.ai.job = null; toast(e.message, true);
    if (!$("#ai-askq").value) $("#ai-askq").value = q;
    if (S.ai.active === hid) renderAi();
  } finally {
    if (!S.ai.job) aiBusy(false);
  }
}

/* ── settings modal ── */
function openSettings(focusPid) {
  const ps = S.ai.cfg.providers;
  openModal(`<div class="modal-head"><h2>설정</h2><button class="icon" data-close title="닫기">✕</button></div>
  <div class="modal-body">
    <p class="hint" style="margin:0 0 6px">${S.ai.cfg.keyring ? "키는 Windows 자격 증명 관리자에 암호화 저장되며 설정 파일에는 쓰지 않습니다." : "⚠ keyring 패키지가 없어 키를 저장할 수 없습니다 (pip install keyring)."} 환경변수(${Object.values(ps).flatMap(p => p.env).map(esc).join(", ")})가 설정돼 있으면 따로 입력하지 않아도 됩니다.</p>
    ${Object.entries(ps).map(([id, p]) => `<div class="provcard" data-pcard="${id}">
      <div class="pl"><b>${esc(p.label)}</b><span>${esc(p.hint)}</span></div>
      <div class="pr">
        ${id !== "ollama" ? `<label>API 키<input class="field mono" type="password" data-k="key" placeholder="${p.has_key ? esc(p.key_source + " · " + p.masked) : (p.needs_key ? "키를 붙여넣으세요" : "필요한 경우에만")}" autocomplete="off"></label>` : ""}
        <label>서버 주소<input class="field mono" data-k="base" value="${esc(p.base)}" spellcheck="false"></label>
        <div class="acts"><button class="btn sm primary" data-save="${id}">저장</button><button class="btn sm" data-test="${id}">연결 확인</button>${p.key_source === "저장된 키" ? `<button class="btn sm ghost" data-clear="${id}">저장된 키 삭제</button>` : ""}<span class="res" data-res></span></div>
      </div></div>`).join("")}
    <div class="provcard"><div class="pl"><b>우클릭 끌기 스크롤</b><span>오른쪽 버튼을 누른 채 위아래(가로로 넘치는 곳은 좌우)로 움직이면 화면이 스크롤됩니다. 끌지 않고 누르면 원래 우클릭. Code Tutor와 같은 설정을 씁니다.</span></div>
      <div class="pr"><div class="row"><select class="field" id="ds-dir" style="flex:1">${[["follow", "마우스를 내리면 페이지 아래로"], ["grab", "마우스를 내리면 페이지 위로 (종이 잡아끌기)"], ["off", "사용 안 함"]].map(([v, t]) => `<option value="${v}"${PREF.drag_scroll === v ? " selected" : ""}>${t}</option>`).join("")}</select>
        <select class="field" id="ds-speed" style="width:96px">${[1, 1.5, 2, 3, 4, 6, 8, 10].map(v => `<option value="${v}"${+PREF.drag_scroll_speed === v ? " selected" : ""}>${v}배</option>`).join("")}</select></div><span class="res" id="ds-res"></span></div></div>
    <div class="provcard"><div class="pl"><b>AI 답변이 나오는 동안</b><span>AI 해설·추가 질문의 답변이 나오는 동안 화면을 어떻게 둘지. Code Tutor와 같은 설정을 씁니다.</span></div>
      <div class="pr"><select class="field" id="as-mode">${[["follow", "나오는 끝부분을 따라 내려가기"], ["top", "답변 첫 부분에 멈춰 두기"]].map(([v, t]) => `<option value="${v}"${PREF.ai_scroll === v ? " selected" : ""}>${t}</option>`).join("")}</select><span class="res" id="as-res"></span></div></div>
  </div>`);
  $$("#ds-dir,#ds-speed", $("#modal-root")).forEach(el => el.onchange = async () => {
    const res = $("#ds-res");
    try { PREF = await call("ui_save", {drag_scroll: $("#ds-dir").value, drag_scroll_speed: +$("#ds-speed").value}); res.className = "res ok"; res.textContent = "저장했습니다 — Code Tutor에도 같이 적용됩니다"; }
    catch (e) { res.className = "res err"; res.textContent = e.message; }
  });
  $("#as-mode", $("#modal-root")).onchange = async () => {
    const res = $("#as-res");
    try { PREF = await call("ui_save", {ai_scroll: $("#as-mode").value}); res.className = "res ok"; res.textContent = "저장했습니다 — Code Tutor에도 같이 적용됩니다"; }
    catch (e) { res.className = "res err"; res.textContent = e.message; }
  };
  if (focusPid) { const c = $(`[data-pcard="${focusPid}"] input`); c && setTimeout(() => c.focus(), 30); }
  $$("[data-save],[data-test],[data-clear]", $("#modal-root")).forEach(b => b.onclick = async () => {
    const id = b.dataset.save || b.dataset.test || b.dataset.clear; const card = $(`[data-pcard="${id}"]`); const res = $("[data-res]", card);
    const keyEl = $('[data-k="key"]', card), baseEl = $('[data-k="base"]', card);
    res.className = "res"; res.textContent = "처리 중…";
    try {
      if (b.dataset.clear) await call("ai_save", id, {clear_key: true});
      else await call("ai_save", id, {key: keyEl ? keyEl.value : "", base: baseEl.value});
      if (keyEl) keyEl.value = "";
      S.ai.cfg = await call("ai_config"); delete S.ai.models[id];
      if (b.dataset.test) { const ms = await call("ai_models", id); S.ai.models[id] = ms; res.className = "res ok"; res.textContent = `연결됨 · 모델 ${ms.length}개`; }
      else { res.className = "res ok"; res.textContent = b.dataset.clear ? "삭제했습니다" : "저장했습니다"; }
      const p = S.ai.cfg.providers[id];
      if (keyEl) keyEl.placeholder = p.has_key ? `${p.key_source} · ${p.masked}` : (p.needs_key ? "키를 붙여넣으세요" : "필요한 경우에만");
      renderProviders();
    } catch (e) { res.className = "res err"; res.textContent = e.message; }
  });
}

/* ── environments ── */
const curEnv = () => S.envs.find(e => e.id === S.env) || S.envs[0];
const MISS_TAG = `<span class="misstag" title="이 경로의 파이썬을 찾을 수 없습니다 — 폴더를 지웠거나 옮겼을 수 있습니다">찾을 수 없음</span>`;
const envPath = e => e.builtin ? e.python : (e.root || e.python);
async function loadEnvs() {
  try { const r = await call("env_list"); S.envs = r.envs; S.env = r.active; renderEnv(); } catch (e) { toast(e.message, true); }
}
function renderEnv() {
  const e = curEnv(); if (!e) return;
  $("#env-name").innerHTML = esc(e.name) + (e.uv ? '<span class="uvtag">uv</span>' : "") + (e.missing ? MISS_TAG : "");
  $("#env-sub").textContent = `Python ${e.version} · ${envPath(e)}`;
  $("#envbtn").title = e.missing ? `찾을 수 없는 경로입니다 — ${e.python}` : e.python;
  $("#envmenu").innerHTML = S.envs.map(x => `<div class="envitem${x.missing ? " missing" : ""}" data-env="${x.id}" title="${esc(x.missing ? "찾을 수 없는 경로입니다 (폴더를 지웠거나 옮겼을 수 있음) — ✕로 목록에서 지우거나, 옮긴 위치를 다시 추가하세요\n" + x.python : x.python)}"><span class="ck">${x.id === S.env ? "✓" : ""}</span><span class="en">${esc(x.name)}${x.uv ? '<span class="uvtag">uv</span>' : ""}${x.missing ? MISS_TAG : ""}</span><span class="ev">${esc(x.version)}</span>${x.builtin ? "" : `<button class="rm" data-envrm="${x.id}" title="목록에서 제거 (폴더는 지우지 않음)">✕</button>`}<span class="ep">${esc(x.builtin ? "ModViz를 실행한 파이썬 · " + x.python : envPath(x))}</span></div>`).join("") +
    `<hr><button class="envadd" id="env-add-btn"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>가상환경 추가</button>`;
}
function toggleEnvMenu(force) { const on = $("#envmenu").classList.toggle("on", force); if (on) loadEnvs(); }   // 열 때마다 경로가 아직 있는지 다시 확인
function resetModule() {
  S.mod = null; S.sel = null; S.selNode = null; S.history = []; S.nodes.clear(); S.detailCache.clear();
  S.parent = new Map(); S.detHist = ["@module"]; S.detPos = 0; $("#detail").innerHTML = "";
  S.pydoc = null; S.cheat = null; S.map = {focus: null, expanded: new Set(), data: null, pz: S.map.pz}; S.inh.ref = null; S.mapNav = {hist: [], pos: -1}; S.inhNav = {hist: [], pos: -1}; S.inh.data = null;
  $("#crumbs").innerHTML = ""; $("#badges").innerHTML = ""; NAV.hist = []; NAV.pos = -1; navBtns();
  $("#tree").innerHTML = ""; $("#mapvp").innerHTML = ""; $("#inhvp").innerHTML = ""; $("#doctext").textContent = ""; $("#pane-cheat").innerHTML = "";
  $$(".tab").forEach(b => b.disabled = true); setTab("welcome"); document.title = "ModViz";
}
async function switchEnv(id) {
  toggleEnvMenu(false);
  if (id === S.env) return;
  const prev = S.mod && S.mod.name; const target = S.envs.find(e => e.id === id);
  if (target && target.missing) { toast(`'${target.name}' 경로를 찾을 수 없습니다 — 폴더를 지웠거나 옮겼을 수 있습니다. 목록에서 ✕로 지우거나 옮긴 위치를 다시 추가하세요.\n${target.python}`, true); return; }
  $("#count").textContent = "환경을 준비하는 중…";
  $("#pane-welcome").innerHTML = `<div class="welcome"><h1>${esc(target ? target.name : "")} 환경을 준비하는 중…</h1><p>이 환경의 파이썬으로 설치된 모듈 목록을 읽고 있습니다.</p></div>`;
  resetModule();
  try {
    await busy(call("env_select", id));
    S.env = id; renderEnv();
    await scan();
    toast(`${target.name} 환경으로 전환했습니다 (Python ${target.version})`);
    if (prev && S.rows.some(r => r[0] === prev.split(".")[0])) openModule(prev, false, false);
  } catch (e) {
    toast(e.message, true);
    await loadEnvs(); await scan();
  }
}
async function removeEnv(id) {
  const e = S.envs.find(x => x.id === id);
  if (!confirm(`'${e.name}' 환경을 목록에서 제거할까요? 폴더와 패키지는 그대로 남습니다.`)) return;
  const wasActive = id === S.env;
  try {
    await call("env_remove", id); await loadEnvs();
    if (wasActive) { resetModule(); await scan(); }
  } catch (err) { toast(err.message, true); }
}
function openAddEnv() {
  toggleEnvMenu(false);
  const sep = navigator.userAgent.includes("Windows") ? "\\" : "/";
  const ex = sep === "/" ? ["~/projects/myapp", "~/projects/myapp/.venv", "~/projects/myapp/.venv/bin/python"] : ["D:\\projects\\myapp", "D:\\projects\\myapp\\.venv", "D:\\projects\\myapp\\.venv\\Scripts\\python.exe"];
  openModal(`<div class="modal-head"><h2>가상환경 추가</h2><button class="icon" data-close title="닫기">✕</button></div>
  <div class="modal-body" style="max-width:720px">
    <label class="form-row"><span>폴더 또는 python 경로</span>
      <div class="row"><input class="field mono" id="env-path" placeholder="uv 프로젝트 폴더를 고르거나 붙여넣으세요" autocomplete="off" spellcheck="false"><button class="btn" id="env-pick">폴더 선택</button></div>
    </label>
    <ul class="examples">
      <li>프로젝트 폴더</li><li><code>${esc(ex[0])}</code> — 안의 <code>.venv</code>를 찾습니다</li>
      <li>가상환경 폴더</li><li><code>${esc(ex[1])}</code></li>
      <li>파이썬 실행 파일</li><li><code>${esc(ex[2])}</code></li>
    </ul>
    <label class="form-row" style="margin-top:18px"><span>표시 이름 <span style="font-weight:400;color:var(--faint)">선택 · 비우면 폴더 이름</span></span><input class="field" id="env-name-in" autocomplete="off"></label>
    <p class="hint" style="margin:0 0 16px">선택한 환경의 파이썬으로 별도 분석 프로세스를 띄웁니다. 그래서 그 환경의 파이썬 버전과 컴파일된 패키지, 프로젝트 폴더의 모듈까지 정확하게 읽힙니다. 아직 <code>.venv</code>가 없다면 프로젝트 폴더에서 <code>uv sync</code>를 먼저 실행하세요.</p>
    <div class="errbox" id="env-err" style="display:none"></div>
    <div class="row" style="justify-content:flex-end"><button class="btn ghost" data-close>취소</button><button class="btn primary" id="env-add-go">추가하고 전환</button></div>
  </div>`);
  const go = async () => {
    const path = $("#env-path").value.trim(); const err = $("#env-err");
    if (!path) { $("#env-path").focus(); return; }
    err.style.display = "none"; $("#env-add-go").disabled = true; $("#env-add-go").textContent = "확인하는 중…";
    try {
      const r = await busy(call("env_add", path, $("#env-name-in").value));
      await loadEnvs(); closeModal();
      if (r.existing) toast("이미 등록된 환경이라 그 환경으로 전환합니다");
      await switchEnv(r.id);
    } catch (e) {
      err.textContent = e.message; err.style.display = "block";
      $("#env-add-go").disabled = false; $("#env-add-go").textContent = "추가하고 전환";
    }
  };
  $("#env-add-go").onclick = go;
  $("#env-path").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
  $("#env-pick").onclick = async () => {
    try { const p = await call("env_pick_folder"); if (p) $("#env-path").value = p; else if (p === null) toast("폴더 선택 창을 열 수 없습니다. 경로를 직접 입력하세요"); }
    catch (e) { toast(e.message, true); }
  };
  setTimeout(() => $("#env-path").focus(), 30);
}

/* ── welcome ── */
function renderWelcome() {
  const third = S.rows.filter(r => r[1] === "서드파티" && !r[0].startsWith("_")).slice(0, 18);
  const std = ["json", "pathlib", "asyncio", "collections", "itertools", "functools", "typing", "dataclasses", "re", "datetime", "logging", "subprocess"].filter(n => S.rows.some(r => r[0] === n));
  $("#pane-welcome").innerHTML = `<div class="welcome"><h1>어떤 라이브러리를 살펴볼까요?</h1><p>${curEnv() && !curEnv().builtin ? `<b>${esc(curEnv().name)}</b> 가상환경에` : "이 파이썬에"} 설치된 모듈의 구조와 구성요소, 사용법을 한눈에 정리합니다.${S.py ? ` <span class="mono" style="font-size:13px">Python ${esc(S.py)}</span>` : ""}${curEnv() && curEnv().builtin ? ` 다른 프로젝트의 uv 가상환경을 보려면 <button class="linkbtn" data-addenv>가상환경 추가</button>.` : ""}</p>
    <form id="wform"><input id="winput" placeholder="모듈 이름 (예: requests, os.path)" autocomplete="off" spellcheck="false"><button class="btn primary">열기</button></form>
    ${third.length ? `<h3>설치된 서드파티 패키지</h3><div class="picks">${third.map(r => `<button class="pick" data-open="${esc(r[0])}">${esc(r[0])}${r[3] ? `<small>${esc(r[3])}</small>` : ""}</button>`).join("")}</div>` : ""}
    <h3>표준 라이브러리</h3><div class="picks">${std.map(n => `<button class="pick" data-open="${n}">${n}</button>`).join("")}</div></div>`;
  $("#wform").onsubmit = e => { e.preventDefault(); openModule($("#winput").value); };
  setTimeout(() => $("#winput") && $("#winput").focus(), 50);
}

/* ── events ── */
function wire() {
  $("#q").addEventListener("input", e => { S.q = e.target.value; renderList(); });
  $("#q").addEventListener("keydown", e => { if (e.key === "Enter") { const f = $("#list .mi"); f && f.click(); } });
  $("#cats").addEventListener("click", e => { const b = e.target.closest("[data-cat]"); if (b) { S.cat = b.dataset.cat; renderCats(); renderList(); } });
  $("#list").addEventListener("click", e => { const b = e.target.closest(".mi"); if (b) b.dataset.bi ? openModuleMember("builtins", b.dataset.bi) : openModule(b.dataset.name); });
  $("#rescan").onclick = async () => { $("#count").textContent = "다시 스캔하는 중…"; await scan(true); };
  $("#tabs").addEventListener("click", e => { const b = e.target.closest(".tab"); if (b && !b.disabled) setTab(b.dataset.tab); });
  $("#back").onclick = () => goDet(-1);           // 위쪽 ‹ › = 상세의 ‹ › = Alt+←/→ : 모듈을 넘나드는 같은 기록
  $("#fwd").onclick = () => goDet(1);
  $("#openform").onsubmit = e => { e.preventDefault(); openByName($("#openinput").value); $("#openinput").value = ""; };
  ["private", "reexport", "inherited"].forEach(k => $("#opt-" + k).addEventListener("change", e => { S.opts[k] = e.target.checked; reloadCurrent(); }));
  $("#btn-theme").onclick = () => { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = t; store("modviz-theme", t); if (S.map.data) drawMap(); if (S.inh.data) drawInherit(S.inh.data); };
  $("#btn-settings").onclick = () => openSettings();
  $("#envbtn").onclick = e => { e.stopPropagation(); toggleEnvMenu(!$("#envmenu").classList.contains("on")); };
  $("#envmenu").addEventListener("click", e => {
    e.stopPropagation();
    const rm = e.target.closest("[data-envrm]"); if (rm) { removeEnv(rm.dataset.envrm); return; }
    if (e.target.closest("#env-add-btn")) { openAddEnv(); return; }
    const it = e.target.closest("[data-env]"); if (it) switchEnv(it.dataset.env);
  });
  document.addEventListener("click", () => toggleEnvMenu(false));
  $("#ai-open-settings").onclick = () => { aiPop(false); openSettings(S.ai.pid); };
  $("#ai-mbtn").onclick = () => aiPop(!$("#ai-pop").classList.contains("on"));
  document.addEventListener("mousedown", e => { if ($("#ai-pop").classList.contains("on") && !e.target.closest(".ai-mwrap")) aiPop(false); });   // 바깥을 누르면 닫힘
  $("#ai-pop").addEventListener("keydown", e => { if (e.key === "Escape" && !combo.open) { e.stopPropagation(); aiPop(false); $("#ai-mbtn").focus(); } });
  $("#tfilter").addEventListener("input", renderTree);
  $("#tfilter").addEventListener("keydown", treeTab);
  $("#pane-tree").addEventListener("mouseup", e => { if (e.button === 3) { e.preventDefault(); goDet(-1); } else if (e.button === 4) { e.preventDefault(); goDet(1); } });

  $("#tree").addEventListener("click", e => {
    const row = e.target.closest(".tn-row");
    if (row) { if (e.target.closest(".car")) toggleNode(row.parentElement); else selectNode(row.dataset.id); return; }
    const gh = e.target.closest(".tg-head"); if (gh) gh.parentElement.classList.toggle("closed");
  });
  $("#tree").addEventListener("dblclick", e => {
    const row = e.target.closest(".tn-row"); if (!row) return;
    const n = S.nodes.get(row.dataset.id);
    if (n && n.kind === "module") openModule(n.qualname); else toggleNode(row.parentElement);
  });
  $("#tree").addEventListener("keydown", e => {
    const rows = $$("#tree .tn-row").filter(r => r.offsetParent);
    let i = rows.findIndex(r => r.classList.contains("sel"));
    const cur = rows[i];
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const nx = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)))]; if (nx) { selectNode(nx.dataset.id); nx.scrollIntoView({block: "nearest"}); } }
    else if (e.key === "ArrowRight" && cur) { e.preventDefault(); toggleNode(cur.parentElement, true); }
    else if (e.key === "ArrowLeft" && cur) { e.preventDefault(); if (cur.parentElement.classList.contains("open")) toggleNode(cur.parentElement, false); else { const p = cur.parentElement.parentElement.closest(".tn"); if (p) { selectNode(p.dataset.id); p.querySelector(".tn-row").scrollIntoView({block: "nearest"}); } else showModuleCard(true); } }
    else if (e.key === "Enter" && cur) { const n = S.nodes.get(cur.dataset.id); if (n && n.kind === "module") openModule(n.qualname); else toggleNode(cur.parentElement); }
  });

  // global delegated actions
  document.addEventListener("click", e => {
    const a = e.target.closest("a[data-ext]"); if (a) { e.preventDefault(); call("open_url", a.getAttribute("href")); return; }
    if (e.target.closest("[data-addenv]")) { openAddEnv(); return; }
    const nav = e.target.closest("[data-detnav],[data-modcard],[data-tabgo],[data-aimod],[data-collapse],[data-mapfocus],[data-inhref]");
    if (nav) {
      const d = nav.dataset;
      if (d.mapfocus !== undefined) { loadMap(d.mapfocus || null); return; }
      if (d.inhref) { loadInherit(d.inhref); return; }
      if (d.detnav) goDet(+d.detnav);
      else if (d.modcard !== undefined) { if (S.tab !== "tree") setTab("tree"); showModuleCard(true); $("#tree").scrollTop = 0; }
      else if (d.tabgo) setTab(d.tabgo);
      else if (d.aimod !== undefined) startAi(null);
      else if (d.collapse !== undefined) { $$("#tree .tn.open").forEach(t => t.classList.remove("open")); $("#tree").scrollTop = 0; }
      return;
    }
    const fb = e.target.closest("[data-flai]"); if (fb) { fieldsAi(fb); return; }
    const t = e.target.closest("[data-open],[data-reveal],[data-source],[data-inherit],[data-classmap],[data-ai],[data-copy],[data-copytext],[data-detail],[data-jump],[data-practice],[data-settings],[data-atabx],[data-atab],[data-ahist],[data-qadel],[data-pid],[data-t]");
    if (!t) return;
    const ds = t.dataset;
    if (ds.open !== undefined) { closeModal(); ds.mem ? openModuleMember(ds.open, ds.mem) : openModule(ds.open); }   // data-mem: 그 모듈의 멤버(클래스)까지
    else if (ds.reveal) reveal(ds.reveal);
    else if (ds.source) showSource(ds.source);
    else if (ds.inherit) loadInherit(ds.inherit);
    else if (ds.classmap) { setTab("map"); loadMap(ds.classmap); }
    else if (ds.ai) startAi(ds.ai);
    else if (ds.practice) { selectNode(ds.practice).then(() => setTab("practice")); }
    else if (ds.copy !== undefined) copyText(t.closest(".code").querySelector("code").textContent, "코드를 복사했습니다");
    else if (ds.copytext) copyText(ds.copytext, "경로를 복사했습니다");
    else if (ds.detail) selectNode(ds.detail);
    else if (ds.jump) { const g = S.mod.groups.find(x => x.kind === ds.jump); if (g) { setTab("tree"); const tg = $$("#tree .tg-group").find(x => x.querySelector(`.g-${ds.jump}`)); tg && tg.scrollIntoView({block: "start"}); } }
    else if (ds.settings !== undefined) openSettings(S.ai.pid);
    else if (ds.atabx) closeTab(ds.atabx);
    else if (ds.atab) { if (ds.atab !== S.ai.active) openTab(ds.atab); }
    else if (ds.ahist !== undefined) openAiHistory();
    else if (ds.qadel) {
      const i = +ds.qadel, hid = S.ai.active; if (!hid || hid === "live" || S.ai.job) return;
      S.ai.qa.splice(i, 1); renderAi(); call("ai_qa_remove", hid, i);
      const tb = S.ai.tabs.find(x => x.id === hid); if (tb) { tb.nqa = S.ai.qa.length; renderTabs(); }
    }
    else if (ds.pid) { S.ai.pid = ds.pid; renderProviders(); call("ai_save", ds.pid, {activate: true}); }
    else if (ds.t) { if (t.disabled) return; S.ai.target = ds.t; renderAiTarget(); if (!S.ai.active) $("#ai-body").innerHTML = aiEmpty(); }
  });
  $("#pane-overview").addEventListener("click", e => { if (e.target.id === "ovdoc-more") { $("#ovdoc").classList.add("open"); e.target.remove(); } });
  $("#ai-go").onclick = () => startAi();
  $("#ai-stop").onclick = () => { if (S.ai.job) call("ai_stop", S.ai.job); };
  $("#ai-close").onclick = () => closeTab(S.ai.active);
  $("#ai-asksend").onclick = askAi;
  $("#ai-askq").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); askAi(); } });
  $("#ai-askq").addEventListener("input", e => { const t = e.target; t.style.height = ""; t.style.height = Math.min(t.scrollHeight + 2, 160) + "px"; });
  $("#ai-fetch").onclick = () => fetchModels(false);
  $("#ai-model").addEventListener("focus", e => { e.target.select(); comboOpen(true); });
  $("#ai-model").addEventListener("click", () => { if (!combo.open) comboOpen(true); });
  $("#ai-model").addEventListener("input", e => { combo.filter = e.target.value; combo.act = -1; if (!combo.open) comboOpen(false); else comboRender(); modelHint(); });
  $("#ai-model").addEventListener("blur", () => setTimeout(comboClose, 150));
  $("#ai-model").addEventListener("keydown", e => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); if (!combo.open) comboOpen(true);
      const n = combo.items.length; if (!n) return;
      combo.act = (combo.act + (e.key === "ArrowDown" ? 1 : -1) + n) % n; comboRender();
    } else if (e.key === "Enter") { e.preventDefault(); if (combo.open && combo.act >= 0) comboPick(combo.items[combo.act]); else { comboClose(); modelHint(); } }
    else if (e.key === "Escape" && combo.open) { e.stopPropagation(); comboClose(); }
  });
  $("#ai-model-list").addEventListener("mousedown", e => { e.preventDefault(); const it = e.target.closest("[data-model]"); if (it) comboPick(it.dataset.model); });
  $("#ai-model-open").addEventListener("mousedown", e => { e.preventDefault(); if (combo.open) comboClose(); else { $("#ai-model").focus(); comboOpen(true); } });
  $("#ai-model").addEventListener("change", modelHint);
  $("#ai-style").addEventListener("click", e => { const b = e.target.closest("[data-style]"); if (!b) return; S.ai.style = b.dataset.style; store("modviz-ai-style", S.ai.style); renderAiOpts(); });
  $("#ai-level").addEventListener("click", e => { const b = e.target.closest("[data-level]"); if (!b) return; S.ai.level = b.dataset.level; store("modviz-ai-level", S.ai.level); renderAiOpts(); });
  $("#ai-copy").onclick = () => copyText(aiMarkdown(), "Markdown을 복사했습니다");

  S.map.pz = new PanZoom($("#mapwrap"), $("#mapsvg"), $("#mapvp"), $("#map-zoom"));
  cfWire(); chfWire();
  S.inh.pz = new PanZoom($("#inhwrap"), $("#inhsvg"), $("#inhvp"), $("#inh-zoom"));
  const zoomTo1 = pz => { const r = pz.svg.getBoundingClientRect(); pz.zoomAt(1 / pz.k, r.width / 2, r.height / 2); };
  $("#map-zoom").onclick = () => zoomTo1(S.map.pz);
  $("#inh-zoom").onclick = () => zoomTo1(S.inh.pz);
  $("#inh-zin").onclick = () => S.inh.pz.zoom(1.25);
  $("#inh-zout").onclick = () => S.inh.pz.zoom(0.8);
  $("#mapsvg").addEventListener("click", e => mapClick(e, false));
  $("#mapsvg").addEventListener("dblclick", e => mapClick(e, true));
  $("#inhsvg").addEventListener("click", e => inhClick(e, false));
  $("#inhsvg").addEventListener("dblclick", e => inhClick(e, true));
  $("#map-back").onclick = () => navGo("map", -1);
  $("#map-fwd").onclick = () => navGo("map", 1);
  $("#map-up").onclick = mapUp;
  $("#map-down").onclick = mapDown;
  $("#inh-back").onclick = () => navGo("inh", -1);
  $("#inh-fwd").onclick = () => navGo("inh", 1);
  $("#inh-up").onclick = () => { const b = S.inh.data && S.inh.data.mro[1]; if (b) loadInherit(b.id); };
  $("#inh-down").onclick = inhDown;
  document.addEventListener("mousedown", e => { if (!e.target.closest("#popmenu,#map-down,#inh-down")) closePopMenu(); });
  ["#pane-map", "#pane-inherit"].forEach(sel => $(sel).addEventListener("mouseup", e => {
    const w = sel === "#pane-map" ? "map" : "inh";
    if (e.button === 3) { e.preventDefault(); navGo(w, -1); } else if (e.button === 4) { e.preventDefault(); navGo(w, 1); }
  }));
  $("#map-fit").onclick = () => S.map.pz.fit();
  $("#map-zin").onclick = () => S.map.pz.zoom(1.25);
  $("#map-zout").onclick = () => S.map.pz.zoom(0.8);
  $("#inh-fit").onclick = () => S.inh.pz.fit(1);
  $("#find").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); runFind(e.shiftKey ? -1 : 1); } });
  $("#find-next").onclick = () => runFind(1);
  $("#find-prev").onclick = () => runFind(-1);

  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && $("#modal-root").innerHTML) { closeModal(); return; }
    if (e.key === "Escape") { toggleEnvMenu(false); if ($("#ai-pop").classList.contains("on")) aiPop(false); }
    const typing = /INPUT|TEXTAREA/.test(document.activeElement.tagName);
    if (e.key === "/" && !typing) { e.preventDefault(); $("#q").focus(); $("#q").select(); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "l") { e.preventDefault(); $("#openinput").focus(); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f" && S.tab === "docs") { e.preventDefault(); $("#find").focus(); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f" && S.tab === "cheat") { e.preventDefault(); chfOpen(); }
    else if (e.key === "F3" && S.tab === "cheat") { e.preventDefault(); if (!chfOpenNow()) chfOpen(); else chfStep(e.shiftKey ? -1 : 1); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f" && (S.tab === "map" || S.tab === "inherit")) { e.preventDefault(); cfOpen(S.tab === "map" ? "map" : "inh"); }
    else if (e.key === "F3" && (S.tab === "map" || S.tab === "inherit")) { e.preventDefault(); const w = S.tab === "map" ? "map" : "inh"; if (!cfOpenFor(w)) cfOpen(w); else cfStep(w, e.shiftKey ? -1 : 1); }
    else if (e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      e.preventDefault(); const d = e.key === "ArrowLeft" ? -1 : 1;
      const done = S.tab === "map" ? navGo("map", d) : S.tab === "inherit" ? navGo("inh", d) : false;
      if (!done) goDet(d);
    }
    else if (e.altKey && e.key === "ArrowUp") {
      e.preventDefault();
      if (S.tab === "map") mapUp();
      else if (S.tab === "inherit") $("#inh-up").click();
      else if (S.tab === "tree") { const up = $(".det-nav .up"); up && up.click(); }
    }
    else if (e.altKey && e.key === "ArrowDown") {
      e.preventDefault();
      if (S.tab === "map") mapDown(); else if (S.tab === "inherit") inhDown();
    }
    else if (e.key === "Enter" && !typing && !$("#popmenu")) {
      if (S.tab === "map" && S.map.sel) { e.preventDefault(); mapEnter(S.nodes.get(S.map.sel)); }
      else if (S.tab === "inherit" && S.inh.sel) { e.preventDefault(); loadInherit(S.inh.sel); }
    }
  });
}

async function scan(refresh = false) {
  try {
    const r = await busy(call("scan", refresh));
    S.rows = r.rows; S.py = r.python; S.builtins = r.builtins || [];
    if (r.warning) { toast(r.warning, true); await loadEnvs(); }
    $("#pyver").textContent = ($("#host-btn").hidden ? "Python " : "") + r.python; $("#pyver").title = "Python " + r.python;   // 전환 버튼이 있으면 자리가 좁아 번호만
    $("#pyinfo").textContent = r.executable; $("#pyinfo").title = r.executable;
    if (curEnv() && curEnv().version !== r.python) { curEnv().version = r.python; renderEnv(); }
    renderList();
    if (!S.mod) renderWelcome();
  } catch (e) { $("#count").textContent = "목록을 읽지 못했습니다"; toast(e.message, true); }
}

let booted = false;
let bootDoneResolve;
const bootDone = new Promise(r => { bootDoneResolve = r; });
async function openModuleMember(name, member) {
  await openModule(name);
  if (!member || !S.mod || S.mod.name !== name) return;
  await resolveMember(member);
}
async function resolveMember(member) {         // 열린 모듈 안에서 'Sequential.compile' 같은 경로를 따라가 선택 → 찾았으면 true
  const parts = member.split(".");
  let n = [...S.nodes.values()].find(x => x.name === parts[0] && !S.parent.get(x.id));
  for (const p of parts.slice(1)) {          // 'str.join'처럼 클래스 안쪽 멤버까지 찾아 들어간다
    if (!n) break;
    let kids = [];
    try { kids = (await call("children", n.id, S.opts)).filter(c => !c.note); } catch (e) { break; }
    kids.forEach(c => { S.nodes.set(c.id, c); S.parent.set(c.id, n.id); });
    const k = kids.find(c => c.name === p); if (!k) { n = null; break; } n = k;
  }
  if (n) await selectNode(n.id, {switchTab: true, scroll: true});
  return !!n;
}
// '이름으로 열기': 모듈 이름이면 그 모듈, 아니면 경로로 찾아 그 항목까지 (min → builtins.min, json.dumps, str.join)
async function openByName(v) {
  v = (v || "").trim(); if (!v) return;
  if (S.rows.some(r => r[0] === v)) return openModule(v);
  let d = null;
  try { d = await call("lookup", v); } catch (e) { return openModule(v); }
  if (d.member) return openModuleMember(d.module, d.member);
  return openModule(d.module || v);
}
/* 다른 앱(Code Tutor)이 이미 열린 ModViz 창에서 새 항목을 탐색할 때 호출 */
window.mvNavigate = async function (name, member, envChanged) {
  await bootDone;
  if (envChanged) { await loadEnvs(); await scan(); }
  if (name) await openModuleMember(name, member || null);
};
// 창으로 돌아왔을 때 그 사이 패키지를 깔았으면(uv add·pip install) 목록을 다시 읽음
window.addEventListener("focus", async () => { try { if (booted && S.rows && await call("stale")) { await scan(); toast("설치된 패키지가 바뀌어 목록을 다시 읽었습니다"); } } catch (e) {} });
async function boot() {
  if (booted) return; booted = true;
  const t = store("modviz-theme"); if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  renderCats(); wire();
  $$(".tab").forEach(b => b.disabled = true);
  setTab("welcome");
  $("#pane-welcome").innerHTML = `<div class="welcome"><h1>설치된 모듈을 읽는 중…</h1></div>`;
  loadAiConfig(); loadTabs(); loadPrefs(); loadHost();
  await loadEnvs();
  await scan();
  if (INITIAL) await openModuleMember(INITIAL, INITIAL_MEMBER);
  bootDoneResolve();
}
if (window.pywebview && window.pywebview.api && Object.keys(window.pywebview.api).length) boot();
else window.addEventListener("pywebviewready", boot);
/* ════ 실습 모드 ════
   고른 멤버(없으면 모듈)로 직접 코드를 짜 본다. 왼쪽: AI 실습 가이드(무엇을 만들 수 있나·현업·인자/반환 타입과 이유·반복문·조건문·
   연계 함수·오류와 버그·과제·시작 코드). 오른쪽: VS Code 비슷한 편집기 — Ctrl+/ AI가 코드를 읽고 가이드(정답은 안 씀), Ctrl+Enter 실행.
   코드·가이드는 ~/.modviz/practice.json에 멤버마다 저장 */
const PR = {key: null, mid: null, brief: "", job: null, gjob: null, run: null, runCode: null, saveT: 0, starter: ""};
const PR_LH = 20, PR_PAD = 8;
const prTA = () => $("#pr-ta");
function prTarget() { return S.selNode && S.sel ? {key: S.selNode.qualname, mid: S.sel} : S.mod ? {key: S.mod.name, mid: null} : null; }
async function prOpen() {
  const t = prTarget(); if (!t) return;
  if (PR.key === t.key) { prPaint(); return; }
  prFlush();
  PR.key = t.key; PR.mid = t.mid; PR.run = null; PR.runCode = null;
  $("#pr-title").textContent = t.key; $("#pr-title").title = t.key;
  $("#pr-fname").textContent = (t.key.split(".").pop() || "practice") + "_실습.py";
  let e = {};
  try { e = await call("practice_load", t.key) || {}; } catch (err) { e = {}; }
  if (PR.key !== t.key) return;
  PR.brief = e.brief || ""; PR.starter = prStarter(PR.brief);
  $("#pr-brief-body").innerHTML = PR.brief ? md(PR.brief) : `<div class="hint" style="line-height:1.7"><b class="mono">${esc(t.key)}</b>로 직접 코드를 짜 보며 배워 봅시다.<br>[실습 가이드 만들기]를 누르면 AI가 이걸로 무엇을 만들 수 있는지, 현업에서 어떻게 쓰는지, 인자·반환값은 어떤 타입이어야 하는지와 그 이유, 반복문·조건문 구성, 함께 쓰는 함수, 자주 나는 오류와 버그, 실습 과제와 시작 코드를 정리해 줍니다.<br><br>오른쪽 편집기에 코드를 쓰다가 <b>Ctrl+/</b>를 누르면 AI가 지금까지 쓴 코드를 읽고 다음 할 일을 짚어 줍니다. <b>Ctrl+Enter</b>는 실행입니다.</div>`;
  $("#pr-starter").disabled = !PR.starter;
  $("#pr-brief").textContent = PR.brief ? "실습 가이드 다시 만들기" : "실습 가이드 만들기";
  const ta = prTA(); ta.value = e.code != null ? e.code : (PR.starter || ""); prPaint(); $("#pr-dirty").hidden = true;
  const g = (e.guides || []).slice(-1)[0];
  PR.guide = g ? {at: g.at, text: g.text || "", qa: g.qa || [], old: true} : null;
  prGuideRender();
  $("#pr-out").textContent = ""; prPanel("guide");
}
function prGuideRender(live) {          // 가이드 본문 + 이어서 묻고 답한 것 (live: 지금 받는 중인 답 {q, a})
  const body = $("#pr-guide-body"), G = PR.guide;
  if (!G && !live) { body.innerHTML = `<div class="hint">코드를 쓰다가 <b>Ctrl+/</b>를 누르면 AI가 지금까지 쓴 코드를 읽고 무엇을 해야 하는지, 무엇이 부족한지 알려 줍니다. 아래 칸에서 더 물어볼 수도 있습니다.</div>`; return; }
  const stick = body.scrollHeight - body.scrollTop - body.clientHeight < 60;
  let h = G && G.old ? `<div class="hint" style="margin-bottom:8px">지난 가이드 · ${esc(G.at || "")}</div>` : "";
  if (G && G.text) h += prLinks(md(G.text));
  [...(G ? G.qa : []), ...(live ? [live] : [])].forEach(x => {
    h += `<div class="pr-q">${esc(x.q)}${x.at ? `<small>${esc(x.at)}</small>` : ""}</div><div class="pr-qa-a">${x.a ? prLinks(md(x.a)) : '<div class="hint">답을 쓰는 중…</div>'}</div>`;
  });
  body.innerHTML = h;
  if (live && stick) body.scrollTop = body.scrollHeight;
}
async function prAsk() {
  const ta = $("#pr-askq"), q = ta.value.trim(); if (!q || !PR.key) return;
  if (PR.gjob) { toast("AI가 답하는 중입니다 — 끝난 뒤 다시 물어보세요", true); return; }
  const m = prModel(); if (!m) return;
  prFlush();
  const key = PR.key, live = {q, a: ""};
  ta.value = ""; prPanel("guide"); prGuideRender(live); $("#pr-asksend").disabled = $("#pr-guide").disabled = true; $("#pr-stop").disabled = false;
  try {
    const r = await call("practice_ask", S.ai.pid, m.model, key, q, prTA().value, S.ai.level);
    PR.gjob = r.job;
    const res = await prPoll(r.job, t => { if (PR.key === key) { live.a = t; prGuideRender(live); } }, "#pr-gstatus", `${m.p.label} · ${m.model}`);
    if (PR.key !== key) return;
    if (!PR.guide) PR.guide = {text: "", qa: []};
    if (res.text) PR.guide.qa.push({q, a: res.text, at: new Date().toTimeString().slice(0, 5)});
    prGuideRender();
    if (res.error) $("#pr-guide-body").insertAdjacentHTML("beforeend", `<div class="errbox">${esc(res.error)}</div>`);
  } catch (e) { $("#pr-guide-body").insertAdjacentHTML("beforeend", `<div class="errbox">${esc(e.message)}</div>`); ta.value = q; }
  finally { PR.gjob = null; $("#pr-asksend").disabled = $("#pr-guide").disabled = false; $("#pr-stop").disabled = !PR.job; aiWaitShow(null); }
}
// 아래 창(AI 가이드·출력) 높이: 끌기 막대 · ⤢ · 더블클릭 원래대로 — 높이는 기억
function prPanelH(px, save = true) {
  const right = $(".pr-right"); if (!right) return;
  if (px == null) right.style.removeProperty("--pr-ph");
  else right.style.setProperty("--pr-ph", Math.round(px) + "px");
  if (save) store("modviz-pr-ph", px == null ? "" : String(Math.round(px)));
}
function prPanelFit() {                      // 창이 작아져도 편집기·패널이 다 사라지지 않게
  const right = $(".pr-right"), v = parseInt(store("modviz-pr-ph") || "", 10); if (!right) return;
  if (v > 0) prPanelH(Math.max(90, Math.min(v, right.clientHeight - 150)), false); else prPanelH(null, false);
}
function prStarter(t) {           // 가이드의 '## 시작 코드' 아래 첫 python 블록
  const sec = (t || "").split(/^##\s*시작 코드\s*$/m)[1] || "";
  const m = sec.match(/```(?:python|py)?\s*\n([\s\S]*?)```/) || (t || "").match(/```(?:python|py)\s*\n([\s\S]*?)```(?![\s\S]*```python)/);
  return m ? m[1].replace(/\s+$/, "") + "\n" : "";
}
function prFlush() { clearTimeout(PR.saveT); if (PR.key && !$("#pr-dirty").hidden) { call("practice_save", PR.key, prTA().value).catch(() => {}); $("#pr-dirty").hidden = true; } }
function prSaveSoon() { $("#pr-dirty").hidden = false; clearTimeout(PR.saveT); PR.saveT = setTimeout(prFlush, 800); }
// ── 편집기 그리기: 색칠한 글자(pre) 위에 글자가 투명한 입력칸(textarea)을 겹침 ──
function prPaint() {
  const ta = prTA(), code = ta.value, n = code.split("\n").length;
  $("#pr-hl").innerHTML = hlPy(code) + "\n ";
  const errL = PR.run && PR.run.error_line && PR.runCode === code ? PR.run.error_line : 0;
  const cur = prLineCol().ln;
  let g = ""; for (let i = 1; i <= n; i++) g += `<div class="${i === cur ? "on" : ""}${i === errL ? " err" : ""}"${i === errL ? ' title="실행할 때 오류가 난 줄"' : ""}>${i}</div>`;
  $("#pr-gut").innerHTML = g;
  prCursor();
}
function prLineCol() { const ta = prTA(), b = ta.value.slice(0, ta.selectionStart), ln = b.split("\n").length; return {ln, col: b.length - b.lastIndexOf("\n")}; }
function prCursor() {
  const {ln, col} = prLineCol();
  $("#pr-cur").style.top = (PR_PAD + (ln - 1) * PR_LH) + "px";
  $$("#pr-gut .on").forEach(x => x.classList.remove("on")); const g = $("#pr-gut").children[ln - 1]; if (g) g.classList.add("on");
  const env = curEnv && curEnv(), sel = prTA().selectionEnd - prTA().selectionStart;
  $("#pr-sb").innerHTML = `<span>줄 ${ln}, 열 ${col}${sel ? ` (${sel}자 선택)` : ""}</span><span>공백: 4</span><span>UTF-8</span><span>Python${S.py ? " " + esc(S.py) : ""}${env && !env.builtin ? " · " + esc(env.name) : ""}</span><span class="sp"></span><span>Ctrl+/ AI 가이드</span><span>Ctrl+Enter 실행</span>`;
}
function prIns(text, selStart, selEnd) {     // 실행 취소(Ctrl+Z)가 되도록 입력처럼 넣기
  const ta = prTA(); if (selStart != null) ta.setSelectionRange(selStart, selEnd);
  if (!document.execCommand("insertText", false, text)) ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, "end");
}
const PR_PAIR = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"};
function prKey(e) {
  const ta = e.target, v = ta.value, a = ta.selectionStart, b = ta.selectionEnd;
  const ctrl = e.ctrlKey || e.metaKey;
  if (e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight" || e.key === "ArrowUp" || e.key === "ArrowDown")) { e.stopPropagation(); if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); prMoveLine(e.key === "ArrowUp" ? -1 : 1); } return; }
  if (ctrl && (e.key === "/" || e.code === "Slash")) { e.preventDefault(); e.stopPropagation(); prGuide(); return; }
  if ((ctrl && e.key === "Enter") || e.key === "F5") { e.preventDefault(); e.stopPropagation(); prRun(); return; }
  if (ctrl && e.key.toLowerCase() === "s") { e.preventDefault(); prFlush(); toast("저장했습니다"); return; }
  if (e.isComposing) return;
  const ls = v.lastIndexOf("\n", a - 1) + 1, line = v.slice(ls, v.indexOf("\n", a) < 0 ? v.length : v.indexOf("\n", a));
  if (e.key === "Tab") {
    e.preventDefault();
    if (a === b && !e.shiftKey) { prIns("    "); return; }
    const s0 = v.lastIndexOf("\n", a - 1) + 1, e0 = b > a && v[b - 1] === "\n" ? b - 1 : (v.indexOf("\n", b) < 0 ? v.length : v.indexOf("\n", b));
    const block = v.slice(s0, e0).split("\n").map(l => e.shiftKey ? l.replace(/^ {1,4}|^\t/, "") : "    " + l).join("\n");
    prIns(block, s0, e0); ta.setSelectionRange(s0, s0 + block.length); return;
  }
  if (e.key === "Enter" && !ctrl && !e.shiftKey && !e.altKey) {
    e.preventDefault();
    const before = v.slice(ls, a), ind = (before.match(/^[ \t]*/) || [""])[0];
    const extra = /:\s*(#.*)?$/.test(before) ? "    " : "";
    const close = PR_PAIR[v[a - 1]] && v[a] === PR_PAIR[v[a - 1]] && "([{".includes(v[a - 1]);
    if (close) { prIns("\n" + ind + "    " + "\n" + ind); const p = a + 1 + ind.length + 4; ta.setSelectionRange(p, p); }
    else prIns("\n" + ind + extra);
    return;
  }
  if (e.key === "Backspace" && a === b && a > ls) {
    const before = v.slice(ls, a);
    if (/^ +$/.test(before) && before.length % 4 === 0) { e.preventDefault(); prIns("", a - 4, a); return; }
    if (PR_PAIR[v[a - 1]] && v[a] === PR_PAIR[v[a - 1]]) { e.preventDefault(); prIns("", a - 1, a + 1); return; }
  }
  if (!ctrl && !e.altKey && e.key.length === 1) {
    const k = e.key;
    if ((k === ")" || k === "]" || k === "}" || k === '"' || k === "'") && a === b && v[a] === k) { e.preventDefault(); ta.setSelectionRange(a + 1, a + 1); return; }
    if (PR_PAIR[k]) {
      if ((k === '"' || k === "'") && a === b && /\w/.test(v[a - 1] || "")) return;   // it's 같은 글자 안의 따옴표
      e.preventDefault();
      if (a !== b) { const sel = v.slice(a, b); prIns(k + sel + PR_PAIR[k]); ta.setSelectionRange(a + 1, a + 1 + sel.length); }
      else { prIns(k + PR_PAIR[k]); ta.setSelectionRange(a + 1, a + 1); }
    }
  }
}
function prMoveLine(d) {                   // Alt+↑/↓: 지금 줄을 위아래로
  const ta = prTA(), v = ta.value, lines = v.split("\n"), {ln, col} = prLineCol(), i = ln - 1, j = i + d;
  if (j < 0 || j >= lines.length) return;
  [lines[i], lines[j]] = [lines[j], lines[i]];
  prIns(lines.join("\n"), 0, v.length);
  const pos = lines.slice(0, j).join("\n").length + (j ? 1 : 0) + col - 1; ta.setSelectionRange(pos, pos); prPaint(); prSaveSoon();
}
function prJump(n) {
  const ta = prTA(), lines = ta.value.split("\n"); n = Math.max(1, Math.min(n, lines.length));
  const pos = lines.slice(0, n - 1).join("\n").length + (n > 1 ? 1 : 0);
  ta.focus(); ta.setSelectionRange(pos, pos + lines[n - 1].length); prPaint();
  const ed = $("#pr-ed"), y = PR_PAD + (n - 1) * PR_LH; if (y < ed.scrollTop || y > ed.scrollTop + ed.clientHeight - 40) ed.scrollTop = Math.max(0, y - ed.clientHeight / 3);
}
function prLinks(html) { return html.replace(/(>[^<]*)/g, seg => seg.replace(/\bL(\d+)(?:\s*[-~]\s*L?(\d+))?\b/g, (m, a) => `<a class="prl" data-prl="${a}" title="편집기의 ${a}번째 줄로">${m}</a>`)); }
function prPanel(w) { $$(".vs-ptabs [data-pp]").forEach(b => b.classList.toggle("on", b.dataset.pp === w)); $("#pr-guide-body").hidden = $("#pr-ask").hidden = w !== "guide"; $("#pr-out").hidden = w !== "out"; }
function prModel() {
  const p = S.ai.cfg && S.ai.cfg.providers && S.ai.cfg.providers[S.ai.pid];
  if (!p) { toast("AI 설정을 먼저 불러오는 중입니다", true); return null; }
  if (!provReady(p)) { openSettings(S.ai.pid); return null; }
  const model = $("#ai-model").value.trim() || p.model || "";
  if (!model) { setTab("ai"); toast("AI 해설 탭에서 모델을 고르세요", true); return null; }
  return {p, model};
}
async function prPoll(job, onText, statusEl, label) {   // AI 해설 탭과 같은 받아오기 (서버 붐빔 재시도 안내 포함)
  let off = 0, text = "";
  while (true) {
    const st = await call("ai_poll", job, off);
    if (st.chunk) { off = st.offset; text += st.chunk; onText(text); }
    aiWaitShow(st.done ? null : st.wait, job);
    $(statusEl).textContent = st.done ? (st.error ? `실패 · ${st.elapsed}초` : `${label} · ${st.elapsed}초`) : (st.wait ? `서버 붐빔 — 재시도 대기 · ${st.elapsed}초` : `${label} · 작성 중 ${st.elapsed}초`);
    if (st.done) return {text, error: st.error};
    await new Promise(r => setTimeout(r, 140));
  }
}
async function prBrief() {
  if (PR.job || !PR.key) return;
  const m = prModel(); if (!m) return;
  const key = PR.key, body = $("#pr-brief-body");
  $("#pr-brief").disabled = true; $("#pr-stop").disabled = false; body.innerHTML = '<div class="hint">실습 가이드를 만드는 중…</div>';
  try {
    const r = await call("practice_brief", S.ai.pid, m.model, PR.mid, S.ai.level);
    PR.job = r.job;
    const res = await prPoll(r.job, t => { if (PR.key === key) body.innerHTML = md(t); }, "#pr-status", `${m.p.label} · ${m.model}`);
    if (PR.key !== key) return;
    if (res.error && !res.text) { body.innerHTML = `<div class="errbox">${esc(res.error)}</div>`; return; }
    if (res.error) body.insertAdjacentHTML("afterbegin", `<div class="errbox">${esc(res.error)}</div>`);
    PR.brief = res.text; PR.starter = prStarter(res.text); $("#pr-starter").disabled = !PR.starter;
    if (PR.starter && !prTA().value.trim()) { prTA().value = PR.starter; prPaint(); prSaveSoon(); toast("시작 코드를 편집기에 넣었습니다 — TODO를 채워 보세요"); }
    else if (PR.starter) toast("가이드가 끝났습니다 — [시작 코드 넣기]로 시작 코드를 쓸 수 있습니다");
    $("#pr-brief").textContent = "실습 가이드 다시 만들기";
  } catch (e) { body.innerHTML = `<div class="errbox">${esc(e.message)}</div><p><button class="btn sm" data-settings>AI 설정 열기</button></p>`; }
  finally { PR.job = null; $("#pr-brief").disabled = false; $("#pr-stop").disabled = !PR.gjob; aiWaitShow(null); }
}
async function prGuide() {
  if (!PR.key) return;
  if (PR.gjob) { toast("AI가 코드를 읽는 중입니다 — 끝난 뒤 다시 Ctrl+/", true); return; }
  const m = prModel(); if (!m) return;
  prFlush();
  const code = prTA().value, key = PR.key, body = $("#pr-guide-body");
  const run = PR.run ? {...PR.run, stale: PR.runCode !== code} : null;
  prPanel("guide"); body.innerHTML = '<div class="hint">AI가 코드를 읽는 중…</div>'; $("#pr-guide").disabled = true; $("#pr-stop").disabled = false;
  try {
    const r = await call("practice_guide", S.ai.pid, m.model, key, code, prLineCol().ln, run, S.ai.level);
    PR.gjob = r.job;
    PR.guide = {text: "", qa: []};
    const res = await prPoll(r.job, t => { if (PR.key === key) { PR.guide.text = t; prGuideRender(); } }, "#pr-gstatus", `${m.p.label} · ${m.model}`);
    if (res.error && PR.key === key) body.insertAdjacentHTML("afterbegin", `<div class="errbox">${esc(res.error)}</div>`);
  } catch (e) { body.innerHTML = `<div class="errbox">${esc(e.message)}</div>`; }
  finally { PR.gjob = null; $("#pr-guide").disabled = false; $("#pr-stop").disabled = !PR.job; aiWaitShow(null); }
}
async function prRun() {
  const code = prTA().value; if (!code.trim()) return;
  try {
    const risks = await call("practice_risks", code);
    if (risks.length && !confirm(`실행하면 이 코드가 실제로 동작합니다. 아래 줄은 파일·프로그램·네트워크·장비에 영향을 줄 수 있습니다:\n\n${risks.join("\n")}\n\n그래도 실행할까요?`)) return;
  } catch (e) { /* 검사 실패는 그냥 실행 */ }
  prFlush(); prPanel("out"); $("#pr-run").disabled = true;
  const out = $("#pr-out"); out.innerHTML = '<span class="meta">실행 중…</span>';
  try {
    const r = await call("practice_run", code, 30);
    PR.run = r; PR.runCode = code;
    out.innerHTML = `<span class="meta">$ python ${esc(r.python.split(/[\\/]/).slice(-3).join("/"))} practice.py — ${r.timeout ? "30초 안에 끝나지 않아 멈춤" : `종료 코드 ${r.code}`} · ${r.secs}초</span>\n` +
      esc(r.stdout || "") + (r.stderr ? `<span class="err">${esc(r.stderr)}</span>` : "") +
      (r.error_line ? `\n<span class="meta">오류가 난 줄: <a class="prl" data-prl="${r.error_line}">L${r.error_line}</a> — Ctrl+/로 AI에게 원인과 고치는 법을 물어보세요</span>` : "") +
      (/EOFError/.test(r.stderr || "") ? `\n<span class="meta">실습 실행에서는 input()으로 입력받을 수 없습니다 — 값을 변수에 직접 넣어 시험하세요</span>` : "");
    prPaint();
  } catch (e) { out.innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  finally { $("#pr-run").disabled = false; }
}
(function prWire() {
  const ta = prTA(); if (!ta) return;
  ta.addEventListener("keydown", prKey);
  ta.addEventListener("input", () => { prPaint(); prSaveSoon(); });
  ["click", "keyup", "select", "focus"].forEach(ev => ta.addEventListener(ev, prCursor));
  document.addEventListener("selectionchange", () => { if (document.activeElement === ta) prCursor(); });
  $("#pr-brief").addEventListener("click", prBrief);
  $("#pr-guide").addEventListener("click", prGuide);
  $("#pr-run").addEventListener("click", prRun);
  $("#pr-stop").addEventListener("click", () => { [PR.job, PR.gjob].forEach(j => j && call("ai_stop", j)); });
  $("#pr-starter").addEventListener("click", () => { if (!PR.starter) return; const t = prTA(); t.focus(); prIns(PR.starter, 0, t.value.length); prPaint(); prSaveSoon(); });
  $$(".vs-ptabs [data-pp]").forEach(b => b.addEventListener("click", () => prPanel(b.dataset.pp)));
  $("#pr-asksend").addEventListener("click", prAsk);
  $("#pr-askq").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); prAsk(); } });
  $("#pr-askq").addEventListener("input", e => { const t = e.target; t.style.height = "auto"; t.style.height = Math.min(120, t.scrollHeight) + "px"; });
  const sp = $("#pr-split");
  sp.addEventListener("mousedown", e => {
    if (e.button !== 0) return; e.preventDefault();
    const right = $(".pr-right"), sb = $("#pr-sb").offsetHeight;
    sp.classList.add("on"); document.body.classList.add("pr-dragging");
    const mv = ev => { const r = right.getBoundingClientRect(); prPanelH(Math.max(90, Math.min(r.bottom - sb - ev.clientY - 3, r.height - 150)), false); };
    const up = () => { removeEventListener("mousemove", mv); removeEventListener("mouseup", up); sp.classList.remove("on"); document.body.classList.remove("pr-dragging");
      prPanelH(parseInt(getComputedStyle(right).getPropertyValue("--pr-ph"), 10) || null); };
    addEventListener("mousemove", mv); addEventListener("mouseup", up);
  });
  sp.addEventListener("dblclick", () => prPanelH(null));
  $("#pr-pmax").addEventListener("click", () => {
    const right = $(".pr-right"), cur = $(".vs-panel").offsetHeight, big = Math.round(right.clientHeight * 0.7);
    prPanelH(cur >= big - 10 ? null : big);
  });
  addEventListener("resize", prPanelFit); prPanelFit();
  $("#pane-practice").addEventListener("click", e => { const l = e.target.closest("[data-prl]"); if (l) { e.preventDefault(); prJump(+l.dataset.prl); } });
  $("#pr-ed").addEventListener("mousedown", e => { if (e.target === $("#pr-ed") || e.target.closest(".vs-gut")) { setTimeout(() => ta.focus(), 0); } });
  addEventListener("beforeunload", prFlush);
})();
</script>
</body>
</html>
'''


def page_html(module=None, member=None):
    """다른 앱(Code Tutor)에서 ModViz 창을 띄울 때 쓰는 HTML. module을 열고 member를 선택한 상태로 시작."""
    return HTML.replace("/*__INITIAL__*/null", json.dumps(module)).replace("/*__MEMBER__*/null", json.dumps(member))


def main():
    ap = argparse.ArgumentParser(description="ModViz — 파이썬 모듈 구조 탐색·시각화")
    ap.add_argument("module", nargs="?", help="바로 열 모듈 이름 (예: requests, os.path)")
    ap.add_argument("--env", metavar="경로", help="이 가상환경으로 시작 (uv 프로젝트 폴더, .venv 폴더, python 실행 파일)")
    ap.add_argument("--debug", action="store_true", help="개발자 도구 활성화")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--root", default="", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        worker_main(args.root)
        return
    try:
        import webview
    except ImportError:
        print("pywebview가 필요합니다. 아래 명령으로 설치하세요:\n  pip install pywebview")
        sys.exit(1)
    require_webview2("ModViz")
    api = App()
    if args.env:
        r = api.env_add(args.env)
        if not r["ok"]:
            print(r["error"])
            sys.exit(1)
        api._pending_env = r["data"]["id"]
    html = HTML.replace("/*__INITIAL__*/null", json.dumps(args.module))
    window = webview.create_window("ModViz", html=html, js_api=api, width=1480, height=940,
                                   min_size=(1100, 700), background_color="#0f1218", text_select=True)
    api._window = window
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    webview.start(debug=args.debug, private_mode=False, storage_path=str(CONFIG_DIR / "webview"))


if __name__ == "__main__":
    main()
