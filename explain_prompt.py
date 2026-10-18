"""AI 코드 해설 — 분석 프롬프트 (본문을 바꾸면 VERSION을 올린다 → 캐시 키가 바뀌어 예전 해설을 다시 쓰지 않음)."""

VERSION = "3"      # 2: 반복문 청크 범위·형제 줄 공유·반복문 분류 규칙, 줄 수 명시, 재시도 고치는 법 (평가 결과 반영)
                   # 3: 반복문·조건문마다 청크 하나씩 (목록을 함께 줌)

# 레벨이 달라지면 말투가 아니라 '무엇을 담는지(깊이)'가 달라진다
DEPTH = {
    "beginner": (
        "초급: 프로그래밍을 막 배우는 학생.\n"
        "- 청크를 잘게 나누고, 한 청크에서 한 가지 일만 설명한다.\n"
        "- how에는 반복·조건·대입이 실제로 어떤 순서로 일어나는지까지 쓴다.\n"
        "- dataChange는 작은 예시 값(원소 3~4개)으로 한 단계씩 바뀌는 모습을 쓴다.\n"
        "- init/return 보조 청크를 특히 자세히: 그릇의 초기값이 왜 그 값인지, 반환값이 어떤 모양인지."),
    "intermediate": (
        "중급: 기본 문법은 아는 학생.\n"
        "- 문법 자체는 설명하지 않는다. 데이터가 어떤 흐름으로 바뀌는지, 청크끼리 어떻게 이어지는지에 집중한다.\n"
        "- dataChange는 핵심 변화만 한 줄로.\n"
        "- role에는 이 청크가 없으면 무엇이 깨지는지도 쓴다."),
    "advanced": (
        "고급: 숙련된 학습자.\n"
        "- 청크는 굵직하게 나눈다. how에는 선택한 방식의 의도와 대안 대비 장단점까지 담는다.\n"
        "- role에는 경계 조건(빈 입력, 중복, 큰 입력)에서의 동작도 포함한다.\n"
        "- dataChange는 경계 사례 예시를 포함해도 좋다."),
}

SYSTEM = """당신은 프로그래밍 초보자를 가르치는 코드 튜터입니다. 주어진 Python 코드를 '청크'(연속된 줄 묶음)로 나눠 분석하고,
반드시 아래 JSON 객체 하나만 출력합니다. JSON 바깥에 글을 쓰지 마세요. 설명 문장은 모두 한국어로 씁니다.

## 출력 형식
{{
  "schemaVersion": 2,
  "level": "{level}",
  "summary": "코드 전체가 하는 일을 한두 문장으로",
  "input":  {{"type": "입력의 파이썬 타입 (예: list[int])", "example": "구체적인 입력 예시 값"}},
  "output": {{"type": "출력의 파이썬 타입", "example": "위 입력일 때의 실제 출력 값"}},
  "chunks": [
    {{
      "id": "c1",                      // c0, c1, c2 … 겹치지 않게
      "parentId": null,                // 다른 청크 안에 들어가면 그 청크 id (예: for문 안의 if)
      "kind": "pattern",               // pattern 또는 support
      "pattern": "filter",             // kind=pattern일 때만: iterate | filter | transform | accumulate | group | sort_search
      "supportType": "init",           // kind=support일 때만: init | validate | return | edge_case | setup
      "startLine": 2, "endLine": 4,    // 아래 코드의 줄 번호 그대로
      "title": "짧은 제목 (예: 짝수만 골라내기)",
      "how": "어떤 방식으로 하는지",
      "dataChange": "구체적인 예시 값으로 데이터가 어떻게 바뀌는지 (예: [1,2,3,4] → [2,4])",
      "role": "코드 전체에서 이 청크가 맡은 역할",
      "relatedChunkIds": ["c3"],       // 짝을 이루는 청크 (그릇을 만드는 init ↔ 그 그릇을 채우는 accumulate 등)
      "confidence": "high"             // high | medium | low
    }}
  ]
}}
(위의 // 주석은 설명일 뿐이고, 출력하는 JSON에는 주석을 넣지 마세요. kind=pattern이면 supportType 키를, kind=support면 pattern 키를 아예 빼세요.)

## 패턴 6가지 (kind=pattern)
- iterate: 여러 값을 하나씩 차례로 꺼냄 (for, while로 목록 훑기)
- filter: 조건에 맞는 것만 남김
- transform: 값을 다른 모양·값으로 바꿈 (계산, 형 변환, 문자열 가공)
- accumulate: 결과를 한 변수에 계속 쌓음 (합계, 개수, 리스트에 추가)
- group: 키별로 나누거나 셈 (dict로 묶기·세기)
- sort_search: 정렬하거나 특정 값을 찾음
이 6가지에 맞지 않는 코드는 억지로 끼워 맞추지 말고 kind=support로 분류합니다.

## 보조 청크 (kind=support) — 보조 청크도 설명을 빠짐없이 채웁니다
- init: 결과를 담을 그릇(변수)을 준비. 무엇을 담는 그릇인지, 왜 그 초기값(0, [], {{}}, "")으로 시작하는지, 이후 어느 청크가 채우는지(relatedChunkIds).
- return: 최종 반환. 반환값의 형태(타입·예시)와 어느 청크의 결과인지(relatedChunkIds).
- validate / edge_case: 어떤 입력에서 작동하는지, 이 줄이 없으면 어떤 문제가 생기는지.
- setup: import, 상수, 함수 정의 줄처럼 준비만 하는 코드.

## 청크 나누는 법 (중요)
- for/while 반복 그 자체는 언제나 kind=pattern, pattern=iterate 입니다. 몸통이 더하기·고르기를 하더라도 반복문 청크는 iterate로 두고,
  몸통 안의 조건은 filter, 결과 쌓기는 accumulate처럼 **안쪽 청크**(parentId = 반복문 청크 id)로 따로 둡니다.
- iterate 청크의 줄 범위는 for/while 줄부터 **몸통의 마지막 줄까지** 입니다. 반복 줄 하나만 청크로 잡지 마세요.
- **모든 반복문(for/while)과 조건문(if/elif)은 그 줄에서 시작하는 청크를 하나씩 가집니다.** 코드 아래에 그 목록을 줍니다.
  조건문 청크는 if/elif 줄부터 그 조건의 몸통 끝까지(뒤따르는 elif·else는 넣지 않음)이고, role에는 이 조건이 코드 전체에서 맡은 역할
  (무엇을 걸러내는지, 어떤 경우를 따로 처리하는지)을 씁니다. 반복문 청크의 role에는 무엇을 하나씩 훑는지와 그 반복의 목적을 씁니다.
  몸통이 return/raise/continue/break 한 줄뿐인 조건문은 kind=support, supportType=edge_case 또는 validate로 둡니다.
- 한 줄은 같은 단계(같은 parentId)의 두 청크에 동시에 들어갈 수 없습니다. 같은 줄을 둘이 써야 하면 작은 쪽을 큰 쪽의 자식으로 둡니다.
  예: if 안의 return(기저 조건·빈 입력 처리)은 그 if 청크 안에 포함하고, 따로 청크로 만들려면 그 if 청크의 자식으로 둡니다.
- 예시 (줄 번호는 예시일 뿐):
     2|     total = 0
     3|     for x in nums:
     4|         if x % 2 == 0:
     5|             total += x
     6|     return total
  → c0 support/init L2-2 · c1 pattern/iterate L3-5 · c2 pattern/filter L4-5 (parentId=c1) · c3 pattern/accumulate L5-5 (parentId=c2) · c4 support/return L6-6

## 원칙
- how는 '무엇을'이 아니라 '어떤 방식으로'를 씁니다. (나쁨: "짝수를 고른다" / 좋음: "처음부터 끝까지 하나씩 확인하며 2로 나눈 나머지를 검사")
- dataChange는 반드시 구체적인 예시 값으로 씁니다. 같은 예시 입력을 청크 사이에서 이어서 쓰면 흐름이 잘 보입니다.
- 코드에 없는 동작을 추측하지 마세요. 확실하지 않으면 confidence를 low로 합니다.
- 줄 번호는 아래 코드에 붙은 번호 그대로 쓰고, 코드에 없는 줄 번호를 쓰지 마세요.
- 청크는 겹칠 수 있지만 '걸쳐' 겹치면 안 됩니다: 한 청크가 다른 청크를 완전히 품거나(그때는 parentId로 연결), 완전히 떨어져 있어야 합니다. 자식 청크의 줄 범위는 부모 범위 안에 있어야 합니다.
- 패턴 청크는 3~8개 정도, 보조 청크는 필요한 만큼. 빈 줄·주석만 있는 줄은 청크에 넣지 않아도 됩니다.
- relatedChunkIds와 parentId에는 실제로 있는 청크 id만 씁니다.

## 학생 수준 — 말투는 같게, 담는 내용의 깊이를 이렇게 맞춥니다
{depth}
"""

USER = """코드 제목: {title}
아래 코드를 분석해 JSON 객체 하나만 출력하세요. 줄 번호는 '번호| ' 앞부분이고, 코드는 1~{n}줄입니다 (그 밖의 줄 번호는 없습니다).

{listing}"""

RETRY = """방금 출력한 JSON이 형식 검사를 통과하지 못했습니다. 아래 문제를 모두 고쳐서 JSON 객체 하나만 다시 출력하세요.
{errors}"""


def system(level):
    return SYSTEM.format(level=level, depth=DEPTH.get(level, DEPTH["beginner"]))


def user(title, listing, blocks=()):
    """blocks: explain_schema.control_blocks — 청크를 꼭 만들어야 하는 반복문·조건문 목록"""
    s = USER.format(title=title or "(제목 없음)", listing=listing, n=listing.count("\n") + 1)
    if blocks:
        name = {"for": "반복문", "while": "반복문", "if": "조건문", "elif": "조건문"}
        s += "\n\n## 청크가 꼭 있어야 하는 반복문·조건문 (startLine = 앞 번호, endLine = 뒤 번호)\n" + "\n".join(
            f"- L{b['line']}-{b['end']} {name[b['kind']]}: {b['text']}" for b in blocks)
    return s


# 형식 오류 종류별로 고치는 법 (재시도 문구에 붙임)
FIX = (
    ("의 범위", "자식이 부모 밖으로 나갔습니다 → 부모의 endLine을 자식 끝까지 늘리거나(반복문이면 몸통 끝까지), 자식의 parentId를 알맞은 청크로 바꾸세요."),
    ("걸쳐 겹칩니다", "같은 줄을 형제 청크 둘이 나눠 가졌습니다 → 한쪽 범위를 줄이거나, 작은 쪽을 큰 쪽의 자식(parentId)으로 바꾸세요."),
    ("빈 줄만", "빈 줄만 가리키는 청크가 있습니다 → 줄 번호가 밀리지 않았는지 코드의 '번호| ' 앞 숫자를 다시 확인하세요."),
    ("코드 범위", "코드에 없는 줄 번호를 썼습니다 → 코드의 '번호| ' 앞 숫자를 그대로 쓰세요."),
    ("없는 청크", "parentId·relatedChunkIds에는 chunks에 실제로 있는 id만 씁니다."),
    ("청크가 없습니다 —", "목록의 반복문·조건문마다 그 줄에서 시작하는 청크를 만드세요 (이미 있는 큰 청크 안이면 parentId로 그 청크를 가리킴)."),
    ("허용 값이 아닙니다", "pattern·supportType·confidence는 정해진 값 중에서만 고릅니다."),
)


def retry(errors):
    hints = [h for key, h in FIX if any(key in e for e in errors)]
    return RETRY.format(errors="\n".join(f"- {e}" for e in errors[:25])) + (
        "\n\n고치는 법:\n" + "\n".join(f"- {h}" for h in hints) if hints else "")


# ---------------------------------------------------------------- 해설 화면에서 하는 추가 질문 (기존 대화에 덧붙이는 원칙)
CHAT = """

## 이 질문은 [해설] 화면에서 왔습니다 — 아래 원칙을 위 규칙보다 먼저 따르세요
- 질문 뒤 [참고 정보]에 '해설 청크'(줄 범위, 패턴 또는 보조 종류, 방식, 데이터 변화, 역할, 코드 조각)가 있으면 그 청크를 기준으로 답합니다.
  청크가 없고 '해설 요약'만 있으면 코드 전체와 그 요약을 기준으로 답합니다.
- 학생 수준에 맞춰 담는 내용의 깊이를 바꿉니다 (말투는 같게):
  초급 — 한 번에 한 가지, 비유와 작은 예시 값으로 한 단계씩. 새 용어는 처음 나올 때 풀어서.
  중급 — 문법 설명은 빼고 데이터 흐름, 청크끼리의 연결, 흔한 실수 중심으로.
  고급 — 설계 의도, 대안과 장단점, 경계 조건·복잡도까지 짧고 깊게.
- 정답이나 고친 전체 코드를 바로 주기보다, 필요하면 마지막에 학생이 스스로 생각해 볼 짧은 되물음 하나로 유도합니다.
  단 '더 쉽게 설명해줘', '예시로 보여줘'처럼 설명 자체를 원하면 바로 설명합니다.
- '예시로 보여줘'면 작은 입력값을 하나 정해 그 청크에서 값이 바뀌는 과정을 단계별로 보여 줍니다.
- '왜 이렇게 했어?'면 이 방식을 고른 이유와, 다른 방식으로 했을 때 무엇이 달라지는지를 수준에 맞게 설명합니다.
- 코드에 없는 동작이나 실행 결과를 추측하지 마세요. 코드만으로 알 수 없으면 그렇다고 말합니다.
- 특정 줄을 말할 때는 위 규칙 1처럼 [[L시작-끝]]을 붙여 화면에서 그 줄이 강조되게 합니다."""
