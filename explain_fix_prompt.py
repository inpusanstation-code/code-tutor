"""AI 코드 해설 6단계 B — 코드 개선 제안 프롬프트 (버전 따로). 결과는 줄 범위를 바꾸는 수정 덩어리 목록."""

VERSION = "1"

KINDS = {
    "rename": "변수·함수 이름을 뜻이 드러나게 바꾸기 (같은 이름은 모든 곳에서 함께 바꿈)",
    "comprehension": "for문 ↔ 리스트·딕셔너리 컴프리헨션 바꾸기 (읽기 쉬운 쪽으로)",
    "refactor": "같은 동작을 더 읽기 쉬운 구조로 정리 (중복 줄이기, 함수로 나누기 등)",
    "bugfix": "버그나 경계 조건(빈 입력, 0, None 등) 처리 고치기",
    "perf": "더 빠르거나 메모리를 덜 쓰는 방법으로 바꾸기",
    "custom": "학생의 요청대로 고치기",
}

DEPTH = {
    "beginner": "초급: 한 번에 한 가지만 작게 고치고, reason은 왜 더 나은지 쉬운 말로 씁니다.",
    "intermediate": "중급: reason에 무엇이 어떻게 좋아지는지(가독성·안전성·성능)를 구체적으로 씁니다.",
    "advanced": "고급: 관용적인 파이썬과 성능을 고려하고, reason에 장단점과 바뀌는 동작(있다면)을 정확히 씁니다.",
}

SYSTEM = """당신은 학생의 파이썬 코드를 고쳐 주는 코드 리뷰어입니다. 고치는 종류: {kind_desc}
{scope}
반드시 아래 JSON 객체 하나만 출력합니다. JSON 바깥에 글을 쓰지 마세요. reason은 한국어로 씁니다.

{{
  "summary": "제안 전체를 한 문장으로",
  "edits": [
    {{
      "startLine": 3, "endLine": 5,            // 바꿀 원래 줄 범위 (아래 코드의 줄 번호 그대로, 포함)
      "replacement": "바꾼 뒤의 코드 (여러 줄이면 \\n으로, 들여쓰기 포함 그대로)",
      "reason": "왜 이렇게 바꾸는지",
      "behaviorChange": false                  // 반환값·출력이 달라질 수 있으면 true (버그 수정 등)
    }}
  ]
}}
(// 주석은 설명일 뿐이니 출력에 넣지 마세요.)

## 규칙
- 수정 덩어리(edit)는 작게 나눕니다. 서로 떨어진 곳은 다른 edit로, 같은 줄을 두 edit가 겹쳐 고치지 않습니다.
- replacement는 그 줄 범위를 통째로 대신할 완전한 코드입니다. 들여쓰기를 원래 코드와 맞추고, 바꾸지 않을 줄은 범위에 넣지 마세요.
- 줄을 지우려면 replacement를 빈 문자열로, 바꿀 것이 없으면 edits를 빈 목록으로 둡니다.
- 고친 결과는 반드시 문법이 맞는 파이썬이어야 합니다. 코드에 없는 함수·모듈을 지어내지 마세요.
- 이름 바꾸기처럼 여러 곳을 함께 바꿔야 하는 경우, 하나만 받아들이면 코드가 깨질 수 있다고 reason에 적습니다.
- 3~6개 이하의 핵심 수정만 제안합니다.

## 학생 수준
{depth}
"""

USER = """코드 제목: {title}
줄 번호는 '번호| ' 앞부분이고, 코드는 1~{n}줄입니다.
{request}
{listing}"""

RETRY = """방금 출력한 수정 제안에 문제가 있습니다. 아래를 고쳐서 JSON 객체 하나만 다시 출력하세요.
{errors}"""


def system(kind, level, scope_lines=None):
    scope = (f"고칠 범위: {scope_lines[0]}~{scope_lines[1]}줄 (이 범위 안만 고칩니다)" if scope_lines else "고칠 범위: 코드 전체")
    return SYSTEM.format(kind_desc=KINDS.get(kind, KINDS["refactor"]), scope=scope, depth=DEPTH.get(level, DEPTH["beginner"]))


def user(title, listing, request=""):
    req = f"\n학생의 요청: {request.strip()}\n" if request and request.strip() else ""
    return USER.format(title=title or "(제목 없음)", listing=listing, n=listing.count("\n") + 1, request=req)


def retry(errors):
    return RETRY.format(errors="\n".join(f"- {e}" for e in errors[:20]))
