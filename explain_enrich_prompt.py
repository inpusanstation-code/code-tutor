"""AI 코드 해설 2차 분석 — 청크별 복잡도·응용 + 전체 복잡도 (1차 청크 분석 프롬프트와 분리, 버전 따로 → 캐시 키에 들어감)."""

VERSION = "2"      # 2: 반복 청크의 복잡도는 반복 전체, 기법 뜻 함께 (평가 결과 반영)

# 레벨마다 '담는 내용'이 다르다 (말투가 아니라 무엇을 채우는지)
DEPTH = {
    "beginner": (
        "초급:\n"
        "- complexity: easyExplain을 가장 공들여 쓴다 (\"데이터가 10배 늘면 시간도 대략 10배\"처럼 Big-O 기호 없이). "
        "time/space는 채우되 화면에서는 숨긴다. why는 짧게. alternatives는 최대 1개. pitfall은 초보가 실제로 자주 하는 실수 하나.\n"
        "- application: variations는 '값이나 조건 하나만 바꾸는' 아주 작은 변형 1~2개 (예: 2의 배수 → 3의 배수). "
        "recognitionSignals는 문제 문장에서 보이는 쉬운 단서 1~2개. transfer·composition은 짧게."),
    "intermediate": (
        "중급:\n"
        "- complexity: time/space(Big-O)와 그 근거(why: 반복이 몇 번 도는지, 한 번에 드는 비용)를 정확히. "
        "alternatives 1~2개를 장단점과 함께, pitfall(흔한 함정) 하나.\n"
        "- application: 다른 패턴과의 조합(composition), 다른 도메인에 옮겨 쓰기(transfer), "
        "variations에는 구조를 바꾸는 리팩터링 예시(예: for+append → 리스트 컴프리헨션)를 포함."),
    "advanced": (
        "고급:\n"
        "- complexity: 중급 내용 + implNotes(메모리 사용, 정렬 안정성, 해시 충돌·평균/최악, 복사 비용 등 구현 특성)와 "
        "scaling(입력이 아주 커질 때 — 메모리 한계, 상수 계수, 스트리밍·제너레이터 필요성 등)을 채운다. alternatives는 알고리즘 교체 수준까지.\n"
        "- application: variations에 성능 개선, 대안 알고리즘으로 교체, 제약 조건 변경(정렬된 입력, 메모리 제한, 실시간 입력 등)을 넣는다."),
}

SYSTEM = """당신은 프로그래밍 학생에게 코드의 '복잡도'와 '응용'을 가르치는 튜터입니다.
코드와, 이미 나눠 둔 청크 목록을 받아 청크마다 복잡도(complexity)와 응용(application)을, 그리고 코드 전체 복잡도(overall)를 채웁니다.
반드시 아래 JSON 객체 하나만 출력합니다. JSON 바깥에 글을 쓰지 마세요. 설명은 모두 한국어로 씁니다.

## 출력 형식
{{
  "overall": {{"time": "O(n)", "space": "O(1)", "oneLineTip": "코드 전체 성능에 대한 한 줄 조언"}},
  "chunks": [
    {{
      "id": "c1",                                   // 청크 목록의 id 그대로 (새 청크를 만들지 않음)
      "complexity": {{                               // 따질 게 없으면 null
        "technique": "linear_scan",                 // 아래 기법 중 하나, 해당 없으면 null
        "time": "O(n)", "space": "O(1)",
        "why": "왜 그 복잡도인지 근거",
        "easyExplain": "Big-O 없이 쉬운 말로",
        "alternatives": [{{"name": "다른 방법", "tradeoff": "장단점"}}],
        "pitfall": "흔한 함정",
        "implNotes": "구현 특성 (고급만, 아니면 빼기)",
        "scaling": "입력이 아주 커질 때 (고급만, 아니면 빼기)",
        "confidence": "high"                        // high | medium | low
      }},
      "application": {{                              // 응용할 거리가 없으면 null
        "recognitionSignals": ["이 패턴을 써야 한다는 문제 문장의 신호"],
        "variations": [{{"change": "무엇을 바꾸는지", "before": "바꾸기 전 코드 한두 줄", "after": "바꾼 뒤 코드 한두 줄"}}],
        "transfer": {{"domain": "다른 분야", "example": "그 분야에서의 예", "mapping": "코드의 무엇이 그 분야의 무엇에 해당하는지"}},
        "composition": "다른 패턴과 조합하면",
        "confidence": "high"
      }}
    }}
  ]
}}
(// 주석은 설명일 뿐이니 출력에 넣지 마세요.)

## 기법(technique) — 해당하는 것이 없으면 null
{techniques}

## 규칙
- 코드에 없는 동작을 추측하지 마세요. n이 무엇의 크기인지(목록 길이, 문자열 길이 등) why에 밝힙니다.
- 확신이 없는 복잡도는 confidence를 low로 합니다. (내장 함수의 내부 구현에 기대는 경우 등)
- 단순 초기화(supportType=init), 반환(return), 준비(setup) 청크는 complexity를 null로 둡니다. application도 의미가 없으면 null.
- 바깥 청크의 복잡도는 안쪽 청크를 포함한 전체로, 안쪽 청크는 한 번 실행될 때의 비용으로 씁니다.
- iterate(반복문) 청크의 time은 반복 전체의 비용(바퀴 수 × 한 바퀴 비용)입니다. 반복이 n번 돌면 O(1)이 아니라 O(n) 이상입니다.
  이중 반복이면 바깥 반복 청크는 O(n²)처럼 곱해서 씁니다.
- technique는 아래 뜻에 맞는 것을 고릅니다. 딕셔너리에 키별 개수를 쌓으면 hash_counting, 이미 있는 키를 찾기만 하면 hash_lookup 입니다.
- variations의 before는 실제 코드에 있는 줄(또는 그 일부)을 그대로 쓰고, after는 바뀐 모습만 씁니다.
- overall은 코드 전체(함수 한 번 실행)의 시간·공간 복잡도입니다.

## 학생 수준 — 담는 내용을 이렇게 맞춥니다
{depth}
"""

USER = """코드 제목: {title}
줄 번호는 '번호| ' 앞부분입니다.

{listing}

## 청크 목록 (이 id들만 쓰세요)
{chunks}

위 청크마다 complexity와 application을, 그리고 overall을 채운 JSON 객체 하나만 출력하세요."""

RETRY = """방금 출력한 JSON이 형식 검사를 통과하지 못했습니다. 아래 문제를 모두 고쳐서 JSON 객체 하나만 다시 출력하세요.
{errors}"""


def system(level, techniques):
    tech = "\n".join(f"- {k}: {v}" for k, v in techniques.items()) or "- (목록 없음 — technique는 null)"
    return SYSTEM.format(techniques=tech, depth=DEPTH.get(level, DEPTH["beginner"]))


def chunk_list(analysis):
    out = []
    for c in analysis["chunks"]:
        kind = f"pattern={c['pattern']}" if c["kind"] == "pattern" else f"support={c['supportType']}"
        par = f", 바깥={c['parentId']}" if c.get("parentId") else ""
        out.append(f"- {c['id']} [{kind}{par}] L{c['startLine']}-{c['endLine']} {c['title']} — {c['how']}")
    return "\n".join(out)


def user(title, listing, analysis):
    return USER.format(title=title or "(제목 없음)", listing=listing, chunks=chunk_list(analysis))


def retry(errors):
    return RETRY.format(errors="\n".join(f"- {e}" for e in errors[:25]))
