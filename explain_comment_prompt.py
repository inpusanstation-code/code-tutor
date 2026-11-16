"""전체 주석 달기 프롬프트 (버전 따로) — 해설 없이 바로, 난이도에 맞춰 줄마다 짧게 '왜'를 쓰는 주석.
결과는 'L줄번호: 주석' 줄들. 앱(app.Api._run_cmtall)이 넣을 수 있는 줄만 골라(parse·comment_lines) 작업본 주석 층으로 보낸다."""
import io
import re
import tokenize

VERSION = "2"
WINDOW = 120          # 한 번에 주석을 받을 줄 수 (긴 코드는 나눠서 차례로)
CONTEXT = 20          # 창 앞에 참고로 보여 줄 줄 수

DEPTH = {
    "beginner": ("초급 — 프로그래밍을 처음 배우는 학생. 실행되는 거의 모든 줄에 주석을 답니다. "
                 "쉬운 말로 쓰고, 처음 나오는 용어는 괄호 안에 풀어 주고(예: 리스트(여러 값을 순서대로 담는 상자)), 필요하면 짧은 비유를 씁니다. "
                 "주석은 보통 한 문장 35자 안팎으로 짧고 쉽게 씁니다(코드 줄 오른쪽에 붙음). "
                 "새 개념을 처음 설명해야 하는 줄만 두 문장까지 길게 써도 됩니다(그러면 코드 줄 위에 들어감)."),
    "intermediate": ("중급 — 기본 문법은 아는 학생. 의미 있는 줄마다 한 문장(50자 안팎). "
                     "문법 설명은 빼고 의도·데이터 흐름·주의점을 씁니다. 짧은 주석은 코드 줄 오른쪽에 붙습니다."),
    "advanced": ("고급 — 파이썬에 익숙한 학생. 뻔한 줄은 건너뛰고, 설계 의도·숨은 가정·함정·대안처럼 이유가 필요한 줄에만 짧게(40자 안팎) 씁니다."),
}

SYSTEM = """당신은 학생이 코드를 이해하도록 코드 줄마다 짧은 한국어 주석을 다는 튜터입니다.
학생 수준: {depth}

## 무엇을 쓰나 — '무엇'보다 '왜'
- 그 줄이 무슨 일을 하는지는 짧게만, 중심은 **왜** 입니다: 왜 이 줄이 필요한지, 왜 이 방법·이 값을 썼는지, 빼거나 다르게 쓰면 어떻게 되는지.
  나쁜 예) `# time 모듈을 가져온다`  좋은 예) `# 로봇이 움직이는 동안 잠깐 기다리려고(sleep) 시간 기능을 가져옴`
  나쁜 예) `# reason_code가 0이 아니면`  좋은 예) `# 0이 아니면 접속 실패 — 실패한 채 구독하면 명령을 못 받으니 여기서 멈춤`
- 코드에 없는 사실(장비 사양·서버 주소의 뜻 등)은 지어내지 말고, 코드에서 짐작한 것은 '~로 보임'처럼 씁니다.
- 같은 일을 하는 연속된 짧은 줄(설정 상수 여러 개, print 여러 줄)은 첫 줄에 하나로 묶어 설명해도 됩니다.
- 이미 주석이 있는 줄, 빈 줄, 닫는 괄호만 있는 줄에는 달지 않습니다. 이미 있는 주석과 같은 말을 되풀이하지 않습니다.
- 짧은 주석(40자 안팎까지)은 그 코드 줄 오른쪽에, 긴 주석은 줄 위에 들어갑니다 — 줄 위 주석은 어느 줄 설명인지 헷갈리기 쉬우니 되도록 짧게 씁니다.

## 출력 형식 (반드시)
- 한 줄에 주석 하나: `L줄번호: 주석 내용`  (예: `L12: 연결이 끊겨도 다시 붙도록 ...`)
- 줄 번호는 코드 왼쪽 번호 그대로, **'주석 달 범위'의 줄만**. 주석 기호(#)는 쓰지 않습니다. 주석 내용은 한 줄로.
- 이 형식의 줄 말고 다른 글(머리말·설명·코드 블록)은 쓰지 마세요."""


def system(level):
    return SYSTEM.format(depth=DEPTH.get(level, DEPTH["beginner"]))


def windows(n_lines, size=WINDOW):
    """[(시작, 끝)] — 코드를 size줄씩 (마지막 조각이 너무 짧으면 앞에 붙임)"""
    out, a = [], 1
    while a <= n_lines:
        b = min(n_lines, a + size - 1)
        if n_lines - b < size // 4:
            b = n_lines
        out.append((a, b))
        a = b + 1
    return out or [(1, 1)]


def user(title, code, lo, hi, outline=""):
    lines = code.split("\n")
    num = lambda a, b: "\n".join(f"{i:>4}| {lines[i - 1]}" for i in range(a, b + 1))
    ctx = max(1, lo - CONTEXT)
    parts = [f"파일: {title}"]
    if outline:
        parts.append("## 파일 전체 구성 (참고)\n" + outline)
    if ctx < lo:
        parts.append(f"## 앞부분 (참고만 — 주석 달지 말 것)\n{num(ctx, lo - 1)}")
    parts.append(f"## 주석 달 범위 ({lo}~{hi}줄)\n{num(lo, hi)}")
    return "\n\n".join(parts)


def outline(code):
    """맨 위 함수·클래스와 줄 번호 한 줄씩 (긴 코드를 나눠 보낼 때 전체 맥락)"""
    import ast
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return ""
    out = []
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(f"L{n.lineno} def {n.name}()")
        elif isinstance(n, ast.ClassDef):
            out.append(f"L{n.lineno} class {n.name}: " + ", ".join(m.name for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)))[:200])
    return "\n".join(out[:60])


LINE_RE = re.compile(r"^[\s\-*•>`]*L?(\d+)[`*]*\s*[:：\.)\]]\s*(.+?)\s*$")


def parse(text, lo, hi):
    """AI 답 → [(줄, 주석)] (범위 안, 줄당 처음 것만, 주석 기호·따옴표 정리)"""
    seen, out = set(), []
    for ln in (text or "").splitlines():
        m = LINE_RE.match(ln)
        if not m:
            continue
        n, t = int(m.group(1)), m.group(2).strip()
        t = re.sub(r"^#+\s*", "", t).strip().strip("`").strip()
        if lo <= n <= hi and t and n not in seen:
            seen.add(n)
            out.append((n, t[:220]))
    return out


def comment_lines(code):
    """주석 줄을 넣어도 되는 줄 번호 — 내용이 있고, 주석만 있는 줄이 아니고, 여러 줄 문자열 안쪽이 아닌 줄"""
    lines = code.split("\n")
    inside = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.STRING and tok.end[0] > tok.start[0]:
                inside.update(range(tok.start[0] + 1, tok.end[0] + 1))     # 여러 줄 문자열의 둘째 줄부터
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    ok = set()
    for i, s in enumerate(lines, 1):
        t = s.strip()
        if t and not t.startswith("#") and i not in inside and not (i >= 2 and lines[i - 2].rstrip().endswith("\\")):
            ok.add(i)
    return ok
