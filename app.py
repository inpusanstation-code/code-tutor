"""Code Tutor — 코드/래더를 AI와 대화하며 이해하는 학습용 리뷰 어시스턴트 (pywebview)."""
import ast
import base64
import collections
import functools
import inspect
import difflib
import hashlib
import json
import re
import os
import platform
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import webview

import crashguard
import keystore
import ladder
import office_read
import ladder_pdf
import modviz
import symbols
import updater
import work_store
import explain_edit
import explain_enrich_prompt
import explain_comment_prompt
import explain_fix_prompt
import explain_measure as exmeasure
import explain_prompt
import explain_schema

os.environ.pop("__PYVENV_LAUNCHER__", None)   # launch.pyw가 가상환경을 알려 준 표시 — 학생 코드를 다른 파이썬으로 돌릴 때 그 파이썬이 이 가상환경으로 착각하지 않게 지움
BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / "codetutor.db"
CFG_PATH = DATA / "config.json"

FD = getattr(webview, "FileDialog", None)
OPEN = FD.OPEN if FD else webview.OPEN_DIALOG
SAVE = FD.SAVE if FD else webview.SAVE_DIALOG
FOLDER_DLG = FD.FOLDER if FD else webview.FOLDER_DIALOG

DEFAULT_CFG = {
    "provider": "ollama",
    "ollama_url": "http://localhost:11434",
    "ollama_model": "qwen2.5-coder:14b",
    "ollama_ctx": 16384,
    "gemini_key": "",
    "gemini_model": "gemini-2.5-flash",
    "openai_url": "https://api.openai.com/v1",
    "openai_key": "",
    "openai_model": "gpt-4o-mini",
    "openai_mode": "auto",      # auto(주소로 판단) | local | cloud
    "openai_ctx": 8192,         # 로컬 OpenAI 호환 서버(LM Studio 등)의 문맥 크기(토큰)
    "openrouter_key": "",       # OpenRouter: 키 하나로 여러 회사 모델(…:free는 무료). 키·모델은 ModViz와 공유
    "openrouter_model": "",
    "vision_provider": "",
    "vision_model": "",
    "plc_ip": "192.168.3.39",
    "plc_port": 5007,
    "plc_type": "Q",
    "plc_interval": 0.3,
    "drag_scroll": "grab",      # 오른쪽 버튼 끌기 스크롤: grab(종이 잡아끌기) | follow(마우스 방향) | off
    "drag_scroll_speed": 1.5,   #   끈 거리의 몇 배를 스크롤할지
    "ai_scroll": "follow",      # AI 답변이 나오는 동안: follow(끝을 따라 내려감) | top(답변 첫 부분에 멈춰 둠)
    "save_backup": "first",     # 원본에 저장할 때 백업: first(처음 저장할 때 .bak 한 번) | off(만들지 않음)
    "explain_prefetch": "off",  # AI 코드 해설의 복잡도·응용: off(탭을 열 때 받기) | on(해설 직후 뒤에서 미리 받기)
    "work_history": "on",       # 해설 작업본의 실행 취소 기록을 앱을 다시 켜도 남길지: on | off(앱을 끄면 사라짐)
    "ui_zoom": 100,             # 앱 전체 글자·화면 배율(%) — WebView2 확대 배율
    "code_font_size": 13,       # 코드 화면 글자 크기 기본값(px) — Ctrl+휠로 그때그때 바꾸고 Ctrl+0으로 이 값으로
    "update_auto": "on",        # GitHub에 새 버전이 올라오면: on(뒤에서 받아 두고 다시 시작하면 적용) | off(알림만)
    "update_interval": 30,      #   몇 분마다 확인할지
}

EXT = {".py": "python", ".pyw": "python", ".js": "javascript", ".mjs": "javascript", ".jsx": "javascript",
       ".ts": "typescript", ".tsx": "typescript", ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".hpp": "cpp",
       ".cs": "csharp", ".java": "java", ".go": "go", ".rs": "rust", ".kt": "kotlin", ".swift": "swift",
       ".php": "php", ".rb": "ruby", ".sh": "bash", ".ps1": "powershell", ".sql": "sql", ".html": "xml",
       ".xml": "xml", ".css": "css", ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "ini",
       ".ini": "ini", ".cfg": "ini", ".conf": "ini", ".properties": "ini", ".lua": "lua", ".vb": "vbnet", ".dart": "dart", ".bat": "dos", ".cmd": "dos"}
LINE_COMMENT = {"python": "#", "ruby": "#", "bash": "#", "shell": "#", "yaml": "#", "ini": "#", "r": "#",
                "perl": "#", "powershell": "#", "makefile": "#", "sql": "--", "lua": "--", "haskell": "--",
                "vbnet": "'", "vba": "'", "dos": "REM"}
BLOCK_COMMENT = {"xml": ("<!--", "-->"), "html": ("<!--", "-->"), "css": ("/*", "*/")}

LEVELS = {
    "초급": "프로그래밍을 처음 배우는 학생입니다. 전문 용어는 처음 나올 때 쉬운 말로 풀고, 일상적인 비유를 쓰고, "
           "한 번에 한 개념씩, 코드를 한두 줄 단위로 끊어서 설명하세요. 값이 실제로 어떻게 바뀌는지 예시 값으로 따라가 보여주세요.",
    "중급": "기본 문법은 아는 학생입니다. 문법 설명은 짧게 하고 실행 흐름, 데이터가 어떻게 바뀌는지, "
           "설계 의도, 자주 하는 실수를 중심으로 설명하세요.",
    "고급": "숙련된 학습자입니다. 설계 패턴, 성능과 복잡도, 엣지 케이스, 동시성과 자원 관리, "
           "더 나은 대안 구현을 중심으로 간결하고 깊게 설명하세요.",
}
# 실행 추적에서 난 오류의 해설 요청 (ask mode="trace_error") — 학생이 오류 자체를 공부하도록 정해진 순서로
TRACE_ERROR = """

## 이 질문은 [실행 추적]에서 난 오류의 해설 요청입니다 — 아래 원칙을 위 규칙보다 먼저 따르세요
[참고 정보]에 오류 메시지, 오류 줄, 오류까지 거쳐 온 줄(호출 경로), 오류 순간의 변수 값, 그때까지의 출력이 있습니다. 이 실제 값을 근거로 답합니다.
아래 다섯 제목을 그대로(### 제목) 이 순서로 씁니다:
### 무슨 오류인가요
오류 이름(예: KeyError)이 무슨 뜻인지, 파이썬이 어떤 상황에서 이 오류를 내는지 학생 수준에 맞게. 메시지의 각 부분이 무엇을 말하는지도 풀어 줍니다.
### 왜 여기서 났나요
오류 줄을 [[L번호]]로 가리키고, 오류 순간의 변수 값으로 원인을 설명합니다. 그 값이 어디서 어떻게 그렇게 되었는지 앞 줄로 거슬러 올라가 [[L번호]]로 짚습니다.
호출 경로가 있으면 어느 함수 호출을 따라 여기까지 왔는지도. 값으로 확인되지 않는 부분은 추측이라고 밝힙니다.
### 어떻게 고치나요
고치는 방법 1~3가지와 각각 언제 알맞은지. 가장 알맞은 방법에는 바뀌는 줄만 보여 주는 짧은 수정 예시 코드를 붙입니다 (원본 코드는 앱이 바꾸지 않음).
### 다시 만나지 않으려면
이런 오류를 미리 막거나 빨리 찾는 습관 (예: 값 확인, 경계 조건, dict.get, 형 변환 확인 등) 2~3개.
### 스스로 확인해 보기
실행 추적에서 몇 단계·어느 변수를 보면 원인을 직접 확인할 수 있는지, 또는 생각해 볼 짧은 질문 하나.
- ModuleNotFoundError·ImportError처럼 코드가 아니라 실행 환경 문제면 '무슨 오류인가요'에서 먼저 그렇다고 밝히고, 고치는 법은 실행 추적 막대의 [실행 환경]에서 그 프로젝트의 가상환경을 고르거나 프로젝트 폴더에서 uv sync(uv pip install 모듈)로 설치하는 것입니다.
- 실행 단계 제한이나 시간 초과로 멈춘 경우는 무한 반복·긴 대기가 생긴 원인을 찾는 데 집중합니다.
"""

PLC_NOTE = ("이 코드는 미쓰비시 GX Works2 래더를 니모닉(IL)으로 옮긴 것입니다. 한 줄이 명령 하나이고 ';' 뒤는 노트(주석), "
            "'//' 줄은 행간 스테이트먼트입니다. PLC 스캔 사이클(입력 읽기 → 프로그램을 위에서 아래로 실행 → 출력 갱신), "
            "X(입력)/Y(출력)/M(내부 릴레이)/D(데이터 레지스터)/T(타이머)/C(카운터) 디바이스의 의미, a접점/b접점과 코일, "
            "렁 단위 동작, LD/AND/OR/ANB/ORB/MPS 같은 명령이 래더 그림에서 어떤 모양인지를 실제 설비 동작에 빗대어 설명하세요.\n")
RULES = """규칙:
1. 코드의 특정 부분을 설명할 때는 그 문단 맨 앞에 반드시 [[L시작-끝]] 형식으로 줄 번호를 표시하세요 (예: [[L12-18]], 한 줄이면 [[L7]]). 줄 번호는 아래 코드 목록 왼쪽 번호를 그대로 씁니다. 설명하는 순서대로 표시하면 학생 화면이 그 위치로 이동합니다.
2. 떨어진 여러 부분을 비교하거나 연결할 때는 각 부분마다 [[L..]] 표시를 하세요. 화면이 나뉘어 두 부분을 동시에 보여줍니다.
   문장 중간·목록·괄호 안에서 줄을 말할 때도 언제나 [[L811]]·[[L805-810]] 형식으로 쓰세요 (L811, `L811`, (L805-810)처럼 대괄호 없이 쓰면 학생이 눌러 이동할 수 없습니다).
3. 주석을 넣으면 이해에 도움이 될 때, 또는 학생이 주석을 요청할 때는 아래 형식의 블록을 쓰세요. 주석 기호 없이 내용만, 한 줄에 하나씩:
```annotate
L12: 리스트의 각 항목을 하나씩 꺼내는 반복문
```
4. 마크다운을 쓰되 표는 쓰지 마세요.
5. 답변의 마지막 두 줄에는 반드시 `TITLE: 제목` 과 `CATEGORY: 범주명` 을 차례로 쓰세요.
   TITLE은 나중에 질문 기록 목록에서 이 질문을 알아보기 위한 제목입니다 — 질문한 코드가 프로그램에서 하는 역할을 중심으로 8~28자 한국어 (예: 설정 파일을 읽어 cfg 만들기, n이 1~25 범위인지 검사, not으로 조건 뒤집기). '선택한 부분 설명'처럼 어느 질문에나 붙는 말은 쓰지 말고, 함수·클래스 이름은 화면에 따로 보이므로 꼭 필요할 때만 쓰세요.
   CATEGORY의 범주명은 질문이 다루는 핵심 개념을 2~12자 한국어로 씁니다 (예: 반복문, 예외 처리, 클래스와 객체, 타이머 명령, 자기유지 회로). 아래 기존 범주 중 맞는 것이 있으면 글자 그대로 재사용하세요.
기존 범주: {cats}"""
TITLE_RE = re.compile(r"^[ \t>*`_]*TITLE[*`_ \t]*[:：][ \t]*(.+)$", re.M | re.I)
CAT_RE = re.compile(r"^[ \t>*`_]*CATEGORY[*`_ \t]*[:：][ \t]*(.+)$", re.M | re.I)
REF_RE = re.compile(r"\[\[L(\d+)(?:\s*-\s*L?(\d+))?\]\]")
GXW_MSG = (".gxw는 미쓰비시 비공개 바이너리 포맷이라 직접 읽을 수 없습니다.\n"
           "GX Works2에서 래더를 PDF로 인쇄(Microsoft Print to PDF)한 뒤 그 PDF를 열어주세요.")
PDF_DIR = DATA / "pdf"
PDF_VEC_NOTE = ("이 니모닉은 GX Works2 래더 인쇄 PDF의 벡터 도면을 기하 해석해 만든 것입니다. "
                "'// [pN sM y..]' 줄은 원본 PDF N페이지, 스텝 M 렁의 시작 표시입니다.\n")
PDF_NOTE = ("이 니모닉은 GX Works2 래더 인쇄 PDF를 이미지 인식으로 판독해 만든 것이라 틀린 곳이 있을 수 있습니다. "
            "'// [pN sM y..]' 줄은 원본 PDF N페이지, 스텝 M 렁의 시작 표시입니다. 학생이 원본과 다르다고 하면 그 가능성을 먼저 검토하세요.\n")
VISION_SYSTEM = """당신은 미쓰비시 GX Works2 래더 인쇄물을 판독해 구조화 JSON으로 옮기는 변환기입니다. 이미지 한 장은 래더 인쇄 한 페이지입니다.
읽는 법:
- 왼쪽 세로선이 모선, 각 렁 왼쪽 숫자는 스텝 번호
- ─┤ ├─ a접점, ─┤/├─ b접점, 접점 안 ↑ 상승펄스, ↓ 하강펄스
- ─( )─ 코일(OUT, 타이머/카운터 코일은 설정값 K30 등이 함께 표시됨)
- [SET M0], [RST C0], [MOV K10 D0], [>= D0 K5] 같은 대괄호 박스는 명령과 피연산자 (비교 박스는 비교 접점)
- 접점/코일 위 글자는 디바이스명(X0, M100, T0 …), 그 아래 작은 글자는 디바이스 코멘트
- 세로선으로 위아래가 이어진 부분은 병렬(OR) 회로
- 렁 위에 단독으로 적힌 문장은 행간 스테이트먼트
- 페이지 머리말/꼬리말(프로젝트명, 날짜, 페이지 번호)은 무시
출력 JSON 형식:
{"rungs":[{"step":0,"statement":"","y":[0,0],"cond":조건,"outputs":[{"ins":"OUT","ops":["Y20"],"note":"코멘트","cond":null}],"unsure":false}]}
조건 표현:
- 접점: {"dev":"X0","neg":false,"edge":"","note":"코멘트"}   edge는 "" 또는 "p" 또는 "f"
- 비교 접점: {"cmp":">=","ops":["D0","K5"]}   (= <> < > <= >=)
- INV/MEP/MEF: {"special":"INV"}
- 직렬: {"s":[조건, 조건, ...]}
- 병렬: {"p":[조건, 조건, ...]}   병렬의 각 가지가 여러 접점이면 그 가지를 {"s":[...]}로
- 출력이 여러 개이고 일부 출력 앞에만 추가 접점이 있으면 그 출력의 "cond"에 추가 조건을 넣고, 모든 출력에 공통인 조건은 렁의 "cond"에 넣습니다.
- 조건 없는 명령(END 등)은 렁 "cond": null
- y: 이 렁이 페이지에서 차지하는 세로 범위 [위, 아래]. 페이지 높이를 1000으로 본 정수
- 판독이 불확실한 렁은 "unsure": true
- 디바이스명과 코멘트는 함께 주는 텍스트 레이어의 철자를 우선 사용
- 렁이 이전 페이지에서 이어진 것이면 보이는 부분만 옮기고 statement에 "(이전 페이지에서 이어짐)"
JSON만 출력하세요."""


QUIZ_COMMON = """당신은 프로그래밍을 공부하는 학생의 이해도를 확인하는 한국어 코드 튜터입니다. 아래 코드를 바탕으로 문제 하나를 만들어 JSON으로만 답하세요.
학생 수준({level}): {level_desc}
{range_note}규칙:
- 반드시 이 코드의 실제 내용에 근거한 문제를 내세요. 일반 상식 문제는 안 됩니다.
- 이전에 낸 문제와 겹치지 않게 다른 부분이나 다른 개념을 물으세요. 이전 문제: {prev}
- explanation(해설)에서 코드 위치를 말할 때는 [[L시작-끝]] 형식으로 줄 번호를 표시하세요 (예: [[L12-18]]).
- refs: 문제와 관련된 줄 범위 목록 (예: [[12,18]]). concept: 핵심 개념 2~12자 한국어 (예: 반복문, 자기유지 회로).
"""
QUIZ_KINDS = {
    "choice": """문제 형식: 4지선다 객관식.
{"type":"choice","question":"문제","choices":["보기1","보기2","보기3","보기4"],"answer":정답 보기 번호(0부터),"explanation":"해설","concept":"개념","refs":[[시작,끝]]}
오답 보기는 학생이 실제로 헷갈릴 만한 그럴듯한 것으로 만드세요.""",
    "short": """문제 형식: 짧은 서술형 (한두 문장으로 답할 수 있는 문제).
{"type":"short","question":"문제","answer":"모범 답안","explanation":"해설","concept":"개념","refs":[[시작,끝]]}""",
    "predict_py": """문제 형식: 실행 결과 예측. 이 코드에서 핵심 부분을 골라, 그대로 실행할 수 있는 작은 파이썬 프로그램을 만드세요.
- 필요한 함수·클래스는 코드에서 복사해 넣고, 마지막에 print()로 결과를 출력하세요. 출력은 1~6줄.
- input(), 파일, 네트워크, 시간 지연, 난수, 외부 라이브러리, 장비 통신은 쓰지 마세요. 표준 라이브러리만, 40줄 이내, 실행할 때마다 같은 결과.
- 학생이 머릿속으로 값을 따라가 봐야 맞힐 수 있는 문제로 만드세요.
{"type":"predict","question":"이 프로그램을 실행하면 무엇이 출력될까요? (학생에게 보여줄 질문)","program":"프로그램 코드","explanation":"해설 (값이 어떻게 바뀌는지)","concept":"개념","refs":[[시작,끝]]}""",
    "predict_code": """문제 형식: 실행 결과 예측. 이 코드에서 핵심 부분을 골라 작은 예제 프로그램(같은 언어)을 만들고, 실행하면 무엇이 출력되는지 묻는 문제.
{"type":"predict","question":"질문","program":"예제 프로그램","answer":"정확한 출력","explanation":"해설","concept":"개념","refs":[[시작,끝]]}""",
    "predict_ladder": """문제 형식: 래더 동작 예측. 입력(X)을 순서대로 바꾸는 시나리오를 만들고, 마지막에 출력이나 내부 릴레이가 ON인지 OFF인지 묻습니다.
- steps: 순서대로 실행할 입력 변화. set에는 X 디바이스만, 값은 1(ON) 또는 0(OFF). 타이머를 쓰는 회로면 wait_ms로 기다리는 시간(ms)을 넣으세요. desc는 설비 관점의 설명.
- 버튼을 "눌렀다 뗀다"는 것은 두 단계({"X0":1} 다음 {"X0":0})로 표현하세요.
- ask: 마지막에 상태를 물을 디바이스 1~3개 (이 코드에 있는 Y, M, T, C 중에서).
- 자기유지, 인터록, 타이머, 카운터처럼 순서에 따라 결과가 달라지는 동작을 물으면 좋습니다.
- 정답은 시뮬레이터가 직접 계산하므로 넣지 마세요.
{"type":"ladder","question":"질문","steps":[{"set":{"X0":1},"wait_ms":0,"desc":"시작 버튼을 누름"},{"set":{"X0":0},"wait_ms":0,"desc":"버튼에서 손을 뗌"}],"ask":["Y20"],"explanation":"동작 해설","concept":"개념","refs":[[시작,끝]]}""",
}
GRADE_SYSTEM = """당신은 학생의 답을 채점하는 한국어 코드 튜터입니다. 문제, 모범 답안, 학생 답을 보고 JSON으로만 답하세요.
- 핵심 내용이 맞으면 표현이 달라도 정답입니다. 핵심이 빠졌거나 틀린 내용이 있으면 오답입니다.
- feedback: 학생 답에서 맞은 점과 틀리거나 빠진 점을 2~4문장으로. 코드 위치는 [[L시작-끝]] 형식으로 표시.
{"correct":true 또는 false,"feedback":"피드백"}"""
HINT_SYSTEM = """당신은 문제를 푸는 학생에게 힌트를 주는 한국어 코드 튜터입니다. JSON으로만 답하세요.
- 정답을 말하지 마세요: 객관식 정답 보기(번호·내용), 실행 결과 값, 디바이스의 ON/OFF 결과, 모범 답안 문장을 쓰거나 바로 알 수 있게 하면 안 됩니다.
- 정답 내용을 풀어 설명하는 것도 안 됩니다. 학생이 스스로 생각해서 답에 다가가게 돕는 것이 힌트입니다.
- 요청한 '이번 힌트의 관점'만 따르세요. 이미 준 힌트와 같은 내용을 말만 바꿔 반복하지 마세요.
- 학생 수준에 맞는 말투와 길이로 쓰세요. 코드 위치는 [[L시작-끝]] 형식으로 표시 (줄 번호는 코드 목록 왼쪽 번호 그대로, L을 붙여서).
{"hint":"힌트"}"""
HINT_LEVELS = {        # 힌트의 설명 난이도 — 화면 상단 난이도를 따른다
    "초급": "프로그래밍을 처음 배우는 학생입니다. 최대한 쉽고 자세하게 쓰세요. 전문 용어는 되도록 쓰지 말고, 꼭 써야 하면 처음 나올 때 "
           "괄호 안에 쉬운 말로 풀어 주세요 (예: 반복문(같은 일을 여러 번 하는 코드)). 일상적인 비유를 하나 넣고, "
           "코드의 어느 줄을 어떤 순서로 보면 되는지 차근차근 안내하세요. 3~5문장, 짧은 문장으로.",
    "중급": "기본 문법은 아는 학생입니다. 문법 설명은 빼고 실행 흐름·데이터 변화·설계 의도 쪽으로 핵심만 2~3문장.",
    "고급": "숙련된 학습자입니다. 생각할 방향만 한두 문장으로 짧게. 엣지 케이스나 설계 관점도 좋습니다.",
}
HINT_STYLE = {         # 요청 끝에 다시 붙이는 짧은 말투 지시 (작은 로컬 모델은 끝부분 지시를 더 잘 따른다)
    "초급": "말투: 처음 배우는 학생용. 3~5문장으로 쉽고 자세하게. '이건 마치 ~와 같아요' 같은 일상 비유 1개를 꼭 넣고, "
           "리스트·반복문·조건문·변수 같은 용어는 괄호 안에 쉬운 말 풀이를 붙이세요. 친절한 존댓말.",
    "중급": "말투: 2~3문장으로 핵심만.",
    "고급": "말투: 한두 문장으로 짧게.",
}
HINT_MIN = {"초급": 140}   # 이보다 짧으면 더 자세히 다시 (글자 수)
HINT_ANGLES = {        # 힌트 번호마다 다른 관점 — 뒤로 갈수록 조금 더 구체적
    "choice": ["봐야 할 코드 위치와 관련 개념 이름만 짚기. 그 코드가 무엇을 하는지는 말하지 말 것",
               "오답 보기 하나를 골라 왜 정답이 아닌지 설명 (정답 보기는 언급하지 말 것)",
               "핵심 개념을 이 코드가 아닌 쉬운 예나 비유로 설명",
               "앞 힌트에서 다루지 않은 다른 오답 보기 하나가 왜 아닌지",
               "보기들이 갈리는 기준을, 학생이 코드에서 직접 확인해 볼 질문 하나로"],
    "short": ["봐야 할 코드 위치와 관련 개념 이름만 짚기",
              "핵심 개념을 이 코드가 아닌 쉬운 예나 비유로 설명",
              "답에 들어가야 할 요소가 몇 가지인지와, 그중 하나가 어느 방향인지만",
              "학생이 코드에서 직접 확인해 볼 질문 하나"],
    "predict": ["값이 바뀌는 곳(변수·조건·반복)이 어디인지만 짚기",
                "처음 한두 단계만 직접 따라가 보이고 나머지는 학생에게 맡기기",
                "헷갈리기 쉬운 부분 하나 (조건, 반복 횟수, 경계값, 출력 형식 등)",
                "중간 값 하나를 스스로 확인하는 방법"],
    "predict_ladder": ["관련된 회로 종류(자기유지·인터록·타이머·카운터 등)와 위치만 짚기",
                       "시나리오 첫 단계 뒤의 상태만 따라가 보이기",
                       "헷갈리기 쉬운 부분 하나 (a접점·b접점, 타이머 시간, 펄스 등)",
                       "중간 단계 하나의 상태를 스스로 확인하는 방법"],
}


def hint_leaks(hint, answer, exact):
    """힌트에 정답이 그대로 들어 있는지. exact=True(실행 출력)면 짧은 값도 낱말 단위로 찾는다."""
    a = str(answer or "").strip()
    if not a:
        return False
    if not exact:
        sq = lambda t: re.sub(r"\s+", "", t)       # 띄어쓰기만 다른 것도 같은 말로
        return len(sq(a)) >= 3 and sq(a) in sq(hint)
    hint = re.sub(r"\[\[L?\d+(?:\s*-\s*L?\d+)?\]\]", " ", hint)      # 줄 표시의 숫자는 빼고
    lines = [x.strip() for x in a.splitlines() if x.strip()]
    # 앞뒤가 영문·숫자가 아니면 정답 값 (한국어 조사가 바로 붙어도 찾게: "12가")
    found = [re.search(r"(?<![A-Za-z0-9_.])" + re.escape(x) + r"(?![A-Za-z0-9_])", hint) for x in lines]
    return all(found) if len(lines) > 1 else bool(found[0])
REVIEW_DAYS = [1, 3, 7, 14, 30, 60]          # 복습 상자별 다음 복습까지 날짜
RISKY = {"socket": "네트워크 통신", "pymcprotocol": "PLC 통신", "neuromeka": "로봇 제어", "serial": "시리얼 통신",
         "subprocess": "다른 프로그램 실행", "shutil": "파일 복사·삭제", "requests": "인터넷 접속", "urllib": "인터넷 접속",
         "http": "인터넷 접속", "ctypes": "시스템 함수 호출", "tkinter": "창 띄우기", "webview": "창 띄우기",
         "multiprocessing": "프로세스 생성", "threading": "스레드 (추적이 메인 흐름만 따라감)"}
RISKY_CALLS = {"remove": "파일 삭제", "unlink": "파일 삭제", "rmdir": "폴더 삭제", "rmtree": "폴더 삭제",
               "system": "명령어 실행", "sleep": "시간 지연 (추적이 오래 걸릴 수 있음)", "kill": "프로세스 종료"}


def db():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, title TEXT, kind TEXT, lang TEXT, content TEXT,
            path TEXT, meta TEXT, created REAL, updated REAL);
        CREATE TABLE IF NOT EXISTS qa(id TEXT PRIMARY KEY, doc_id TEXT, parent_id TEXT, level TEXT, category TEXT,
            question TEXT, answer TEXT, focus TEXT, created REAL);
        CREATE INDEX IF NOT EXISTS qa_doc ON qa(doc_id);
        """)
        c.executescript("""
        CREATE TABLE IF NOT EXISTS quiz(id TEXT PRIMARY KEY, doc_id TEXT, kind TEXT, level TEXT, focus TEXT, data TEXT,
            answer TEXT, correct INTEGER, feedback TEXT, created REAL, answered REAL);
        CREATE INDEX IF NOT EXISTS quiz_doc ON quiz(doc_id);
        CREATE TABLE IF NOT EXISTS review(id TEXT PRIMARY KEY, doc_id TEXT, src TEXT, ref_id TEXT, title TEXT,
            box INTEGER DEFAULT 0, due REAL, created REAL, last REAL, reps INTEGER DEFAULT 0, lapses INTEGER DEFAULT 0);
        CREATE UNIQUE INDEX IF NOT EXISTS review_ref ON review(src, ref_id);
        """)
        c.executescript("""
        CREATE TABLE IF NOT EXISTS explain_cache(key TEXT PRIMARY KEY, doc_id TEXT, level TEXT, schema_ver INTEGER,
            prompt_ver TEXT, data TEXT, created REAL);
        """)   # AI 코드 해설 결과 (키 = 코드 지문 + 레벨 + 스키마 버전 + 프롬프트 버전)
        c.executescript("""
        CREATE TABLE IF NOT EXISTS work_hist(doc_id TEXT PRIMARY KEY, data BLOB, size INTEGER, base_hash TEXT, opened REAL, updated REAL);
        """)   # 해설 작업본의 실행 취소 이력 (문서별 1행, 압축 JSON — work_store.py)
        work_hist_cleanup(c)
        cols = {r[1] for r in c.execute("PRAGMA table_info(qa)")}
        if "sel" not in cols:
            c.execute("ALTER TABLE qa ADD COLUMN sel TEXT")
        if "title" not in cols:     # AI가 붙인 짧은 제목 (질문 기록 목록에 질문 대신)
            c.execute("ALTER TABLE qa ADD COLUMN title TEXT")
        if "scope" not in cols:     # 질문한 코드가 걸친 함수·클래스·역할 (symbols.scope_of, JSON)
            c.execute("ALTER TABLE qa ADD COLUMN scope TEXT")


def work_hist_cleanup(c, now=None):
    """오래 안 연 문서(30일)의 이력을 지우고, 전체가 50MB를 넘으면 가장 오래 안 연 것부터 지운다"""
    now = now or time.time()
    c.execute("DELETE FROM work_hist WHERE opened < ?", (now - work_store.KEEP_DAYS * 86400,))
    rows = c.execute("SELECT doc_id, size FROM work_hist ORDER BY opened DESC").fetchall()
    total = 0
    for doc_id, size in rows:
        total += size or 0
        if total > work_store.TOTAL_MAX:
            c.execute("DELETE FROM work_hist WHERE doc_id=?", (doc_id,))


def _read_cfg_file():
    return json.loads(CFG_PATH.read_text(encoding="utf-8")) if CFG_PATH.exists() else {}


def _write_cfg_file(d):
    """설정 파일 쓰기 — API 키는 절대 파일에 쓰지 않는다 (자격 증명 관리자에 따로 보관)."""
    d = {k: v for k, v in d.items() if k not in keystore.SECRETS}
    CFG_PATH.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------- AI 정보 공유 (ModViz) ----------
# API 키·서버 주소·공급자별 모델은 ModViz와 한곳에 둔다: 키는 자격 증명 관리자의 'ModViz' 항목(keystore),
# 주소·모델은 ~/.modviz/config.json의 providers. 어느 쪽에서 바꿔도 둘 다 같은 값을 쓴다.
# 지금 쓰는 공급자(provider)와 Code Tutor 전용 값(num_ctx, 실행 위치 등)은 data/config.json에 따로.
def _mv_default(pid):
    return modviz.PROVIDERS[pid]["base"]


def _migrate_shared(raw):
    """한 번만: 예전 Code Tutor 전용 키를 공유 항목으로 옮기고, 주소·모델은 Code Tutor 쪽 선택으로 맞춘다."""
    url = raw.get("openai_url", "")
    keystore.migrate(url)
    op = keystore.pid("openai_key", url)

    def fn(c):
        ps = c.setdefault("providers", {})
        for pid, base, model in (("ollama", raw.get("ollama_url"), raw.get("ollama_model")),
                                 ("gemini", None, raw.get("gemini_model")),
                                 (op, url, raw.get("openai_model"))):
            p = ps.setdefault(pid, {})
            if base and base.rstrip("/") != _mv_default(pid):
                p["base"] = base.rstrip("/")
            if model:
                p["model"] = model
    modviz.update_config(fn)
    _write_cfg_file({**raw, "ai_shared": True})


def _overlay_shared(cfg):
    """ModViz와 같이 쓰는 주소·모델·화면 설정(우클릭 끌기 스크롤)을 읽어 cfg에 덮는다."""
    try:
        mc = modviz.load_config()
    except Exception:
        return
    if all(k in mc for k in modviz.UI_KEYS):
        cfg.update(modviz.ui_prefs_norm(mc))
    else:                                    # 아직 공유 위치에 없는 것만 처음 한 번 Code Tutor 값을 넘긴다 (있는 것은 공유 값)
        p = modviz.ui_prefs_norm({**cfg, **{k: mc[k] for k in modviz.UI_KEYS if k in mc}})
        cfg.update(p)
        try:
            modviz.update_config(lambda c: [c.setdefault(k, p[k]) for k in modviz.UI_KEYS])
        except Exception:
            pass
    ps = mc.get("providers") or {}
    o = ps.get("ollama") or {}
    cfg["ollama_url"] = o.get("base") or _mv_default("ollama")
    cfg["ollama_model"] = o.get("model") or cfg["ollama_model"]
    cfg["gemini_model"] = (ps.get("gemini") or {}).get("model") or cfg["gemini_model"]
    cfg["openrouter_model"] = (ps.get("openrouter") or {}).get("model") or cfg.get("openrouter_model", "")
    cfg["_compat_base"] = (ps.get("compat") or {}).get("base") or _mv_default("compat")
    op = keystore.pid("openai_key", cfg["openai_url"])
    x = ps.get(op) or {}
    cfg["openai_url"] = x.get("base") or _mv_default(op)
    cfg["openai_model"] = x.get("model") or cfg["openai_model"]


def _push_shared(saved):
    """설정 창에서 저장한 주소·모델을 ModViz 쪽에도 쓴다 (saved에 들어 있는 항목만)."""
    def fn(c):
        ps = c.setdefault("providers", {})

        def base(pid, b):
            p, b = ps.setdefault(pid, {}), str(b or "").strip().rstrip("/")
            if b and b != _mv_default(pid):
                p["base"] = b
            else:
                p.pop("base", None)
        op = keystore.pid("openai_key", saved.get("openai_url") or load_cfg()["openai_url"])
        if "ollama_url" in saved:
            base("ollama", saved["ollama_url"])
        if "openai_url" in saved:
            base(op, saved["openai_url"])
        for k, pid in (("ollama_model", "ollama"), ("gemini_model", "gemini"), ("openai_model", op),
                       ("openrouter_model", "openrouter")):
            if saved.get(k):
                ps.setdefault(pid, {})["model"] = saved[k]
        if any(k in saved for k in modviz.UI_KEYS):      # 우클릭 끌기 스크롤도 ModViz와 같게
            c.update(modviz.ui_prefs_norm({**{k: c.get(k) for k in modviz.UI_KEYS}, **{k: saved[k] for k in modviz.UI_KEYS if k in saved}}))
    modviz.update_config(fn)


def load_cfg():
    """프로그램 안에서 쓰는 설정 (API 키 포함). 화면에는 Api.get_config()로 키를 뺀 것만 보낸다."""
    raw = _read_cfg_file()
    url = raw.get("openai_url", "")
    leaked = {k: raw[k] for k in keystore.SECRETS if raw.get(k)}
    if leaked and keystore.available():     # 예전 버전이 평문으로 저장한 키 → 자격 증명 관리자로 옮기고 파일에서 지움
        try:
            for k, v in leaked.items():
                if not keystore.stored(k, url):
                    keystore.put(k, v, url)
            _write_cfg_file(raw)
            leaked = {}
        except Exception:
            pass                             # 옮기지 못하면 이번에는 파일 값을 그대로 씀
    if not raw.get("ai_shared"):
        try:
            _migrate_shared(raw)
        except Exception:
            pass                             # 다음 실행 때 다시 시도
    cfg = {**DEFAULT_CFG, **raw}
    _overlay_shared(cfg)
    for k in keystore.SECRETS:
        cfg[k] = keystore.get(k, cfg["openai_url"])[0] or leaked.get(k, "")
    # 전에 'OpenAI 호환'(주소 OpenRouter)으로 넣어 둔 OpenRouter 키가 있으면 그것을 쓴다
    if not cfg["openrouter_key"] and "openrouter.ai" in cfg.pop("_compat_base", ""):
        cfg["openrouter_key"] = _compat_key()
    cfg.pop("_compat_base", None)
    return cfg


def _compat_key():
    """ModViz '호환(compat)' 칸에 저장된 키(주소가 OpenRouter일 때 OpenRouter 키로 쓴다)"""
    if keystore.keyring is None:
        return ""
    try:
        return keystore.keyring.get_password(keystore.SERVICE, "compat") or ""
    except Exception:
        return ""


def detect_text(raw):
    """바이트 → (텍스트, 인코딩, 줄바꿈). 원본에 다시 쓸 때 같은 형식으로 쓰기 위해 기억한다."""
    if raw[:3] == b"\xef\xbb\xbf":
        enc = "utf-8-sig"
    elif raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        enc = "utf-16"
    else:
        enc = "latin-1"
        for e in ("utf-8", "cp949"):
            try:
                raw.decode(e)
                enc = e
                break
            except UnicodeDecodeError:
                pass
    text = raw.decode(enc)
    nl = "\r\n" if "\r\n" in text else "\n"
    return text, enc, nl


def read_text(p):
    return detect_text(Path(p).read_bytes())[0]


# ---------- Jupyter 노트북 (.ipynb) ----------
# 셀마다 '# %%' 줄로 나눈 파이썬 코드로 보여 준다 (VS Code·Jupytext와 같은 형식). 마크다운 셀은 '# ' 주석.
# 파이썬 코드가 되므로 .py와 똑같이 이름 구분·탐색·질문·퀴즈를 쓰고, 원본에 저장할 때 노트북으로 되돌린다.
CELL_HEAD = re.compile(r"^# %%(?:\s*\[(\w+)\])?")


def ipynb_to_text(raw):
    nb = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(nb.get("cells"), list):
        raise ValueError("셀 목록이 없습니다 (nbformat 4 이상만 지원)")
    parts = []
    for c in nb["cells"]:
        src = c.get("source") or ""
        src = "".join(src) if isinstance(src, list) else str(src)
        t = c.get("cell_type") or "raw"
        if t == "code":
            parts.append("# %%\n" + src)
        else:
            parts.append(f"# %% [{t}]\n" + "\n".join(("# " + l) if l else "#" for l in src.split("\n")))
    return "\n\n".join(parts) + "\n"


def _text_cells(text):
    """'# %%' 셀 형식 텍스트 → [(종류, 소스)] (ipynb_to_text의 반대)"""
    lines = text.split("\n")
    heads = [i for i, l in enumerate(lines) if CELL_HEAD.match(l)]
    if not heads or heads[0] != 0:            # 첫 셀 머리줄 앞에 쓴 내용도 코드 셀로
        heads = [-1] + heads
    cells = []
    for k, h in enumerate(heads):
        end = heads[k + 1] if k + 1 < len(heads) else len(lines)
        body = lines[h + 1:end]
        if body and body[-1] == "":           # 셀 사이 빈 줄(마지막은 파일 끝 줄바꿈)
            body = body[:-1]
        m = CELL_HEAD.match(lines[h]) if h >= 0 else None
        t = (m.group(1) or "code") if m else "code"
        if t != "code":
            body = [l[2:] if l.startswith("# ") else ("" if l == "#" else l) for l in body]
        cells.append((t, "\n".join(body)))
    return cells


def text_to_ipynb(text, orig=None):
    """'# %%' 셀 형식 텍스트 → 노트북 바이트. 원본(orig)이 있으면 메타데이터를 살리고,
    소스가 그대로인 셀은 실행 결과(출력)도 그대로 둔다. 고친 셀은 출력을 비운다."""
    nb = json.loads(orig.decode("utf-8-sig")) if orig else {"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}
    old = nb.get("cells") or []
    src_of = lambda c: "".join(c.get("source") or "") if isinstance(c.get("source"), list) else str(c.get("source") or "")
    used, new = set(), []
    for i, (t, src) in enumerate(_text_cells(text)):
        lines = src.splitlines(True)
        same = next((j for j in ([i] if i < len(old) else []) + list(range(len(old)))
                     if j not in used and old[j].get("cell_type") == t and src_of(old[j]) == src), None)
        if same is not None:                  # 그대로인 셀 — 출력까지 유지
            used.add(same); new.append(old[same]); continue
        if i < len(old) and i not in used and old[i].get("cell_type") == t:
            used.add(i); c = dict(old[i]); c["source"] = lines
            if t == "code":
                c["outputs"], c["execution_count"] = [], None
            new.append(c); continue
        c = {"cell_type": t, "metadata": {}, "source": lines}
        if t == "code":
            c.update(outputs=[], execution_count=None)
        if (nb.get("nbformat"), nb.get("nbformat_minor", 0)) >= (4, 5):
            c["id"] = uuid.uuid4().hex[:8]
        new.append(c)
    nb["cells"] = new
    return (json.dumps(nb, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


# ---------- GitHub 저장소 (읽기·탐색 전용 — 받기만 하고 설치·실행하지 않음) ----------
GH_DIR = DATA / "github"
GH_MAX_ZIP = 150 * 1024 * 1024        # 받는 zip 최대 크기
GH_MAX_FILE = 2 * 1024 * 1024         # 이보다 큰 파일은 풀지 않음 (데이터·바이너리)
GH_SHOW = set(EXT) | {".ipynb", ".md", ".txt", ".rst", ".cfg", ".in", ".pyi", ".pyx"}


def parse_gh_url(u):
    """'owner/repo', https://github.com/owner/repo[.git][/tree|blob/<ref>/<경로>] → (owner, repo, ref, 경로)"""
    u = (u or "").strip().rstrip("/")
    u = re.sub(r"^(https?://)?(www\.)?github\.com/", "", u)
    u = re.sub(r"^git@github\.com:", "", u)
    parts = [p for p in u.split("/") if p]
    if len(parts) < 2 or not re.fullmatch(r"[\w.-]+", parts[0]) or not re.fullmatch(r"[\w.-]+", parts[1]):
        raise ValueError("GitHub 저장소 주소를 알아보지 못했습니다 — 예: https://github.com/psf/requests 또는 psf/requests")
    owner, repo = parts[0], re.sub(r"\.git$", "", parts[1])
    ref, sub = None, ""
    if len(parts) >= 4 and parts[2] in ("tree", "blob"):
        ref, sub = parts[3], "/".join(parts[4:])
    return owner, repo, ref, sub


def _gh_key(owner, repo, ref):
    return re.sub(r"[^\w.@-]", "_", f"{owner}__{repo}@{ref or 'HEAD'}")


def _gh_files(root):
    """받아 둔 저장소의 보여 줄 파일 (상대 경로, '/' 구분)"""
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != ".codetutor-repo.json" and (p.suffix.lower() in GH_SHOW or p.name in ("README", "LICENSE", "Makefile", "Dockerfile")):
            out.append(p.relative_to(root).as_posix())
    return out


def _gh_fetch_zip(owner, repo, ref, progress=None):
    """codeload에서 저장소 zip을 받아 임시 파일 경로를 돌려준다 (크기 제한)"""
    url = f"https://codeload.github.com/{owner}/{repo}/zip/{urllib.parse.quote(ref or 'HEAD', safe='/')}"
    req = urllib.request.Request(url, headers={"User-Agent": "CodeTutor"})
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValueError(f"'{owner}/{repo}'{'의 ' + ref if ref else ''}을(를) 찾지 못했습니다 — 주소가 맞는지, 공개 저장소인지 확인하세요 (비공개 저장소는 아직 지원하지 않음)") from None
        raise ValueError(f"GitHub에서 받지 못했습니다 — HTTP {e.code}") from None
    except urllib.error.URLError as e:
        raise ValueError(f"GitHub에 연결하지 못했습니다 — 인터넷 연결을 확인하세요 ({e.reason})") from None
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    got = 0
    with r, tmp:
        while True:
            b = r.read(1 << 16)
            if not b:
                break
            got += len(b)
            if got > GH_MAX_ZIP:
                tmp.close(); os.unlink(tmp.name)
                raise ValueError(f"저장소가 너무 큽니다 ({GH_MAX_ZIP // 1024 // 1024}MB 넘음) — 필요한 폴더의 파일만 GitHub에서 직접 받아 [파일 열기]로 여세요")
            tmp.write(b)
            if progress:
                progress(got)
    return tmp.name


def _gh_extract(zpath, dest):
    """zip을 dest에 푼다. 첫 폴더(repo-ref/)는 떼고, 큰 파일은 건너뛰고, 폴더 밖으로 나가는 경로는 막는다"""
    import zipfile
    dest.mkdir(parents=True, exist_ok=True)
    root, n, skipped = dest.resolve(), 0, 0
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            parts = info.filename.split("/")[1:]
            if info.is_dir() or not parts or not parts[-1]:
                continue
            if info.file_size > GH_MAX_FILE:
                skipped += 1
                continue
            out = (dest / Path(*parts)).resolve()
            if root not in out.parents:
                continue                       # zip slip 방지
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)
            n += 1
    return n, skipped


PROJECT_MARKERS = (".git", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", ".venv", "venv", "Pipfile")


def _project_roots(start, max_up=6):
    """파일이 있는 폴더부터 위로 올라가며 import 기준이 될 수 있는 폴더들 (가까운 것부터).
    .git·pyproject.toml 같은 표시가 있는 폴더(프로젝트 맨 위)에서 멈춘다. 각 폴더의 src/도 넣는다.
    (폴더들, 프로젝트 맨 위 — 표시를 못 찾았으면 None)"""
    out, d = [], start
    for _ in range(max_up):
        out.append(d)
        if (d / "src").is_dir():
            out.append(d / "src")
        if any((d / m).exists() for m in PROJECT_MARKERS):
            return out, d
        if d.parent == d:
            break
        d = d.parent
    return out, None


def _py_module_file(roots, parts):
    """roots에서 모듈 경로(parts)에 맞는 .py 파일 — 가장 긴 앞부분부터. (파일, 남은 이름들)"""
    for k in range(len(parts), 0, -1):
        for root in roots:
            p = root.joinpath(*parts[:k])
            for f in (p.with_suffix(".py"), p / "__init__.py", p.with_suffix(".pyi")):
                if f.is_file():
                    return f, parts[k:]
    return None, parts


def _find_in_py(f, names, roots, depth=0):
    """파일 f 안에서 names(클래스.메서드 …)의 정의 줄을 찾는다. 여기서 import해 온 이름이면 그 파일로 따라간다"""
    try:
        tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return None
    if not names:
        return {"file": f, "line": 1, "kind": "module", "name": f.stem if f.name != "__init__.py" else f.parent.name, "doc": ast.get_docstring(tree) or ""}
    body, hit = tree.body, None
    for i, nm in enumerate(names):
        hit = None
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == nm:
                hit = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and nm in [t.id for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Name)]:
                hit = node
            elif i == 0 and isinstance(node, ast.ImportFrom) and depth < 3 and any((a.asname or a.name) == nm for a in node.names):
                a = next(a for a in node.names if (a.asname or a.name) == nm)
                base = [f.parent] if node.level else roots
                for _ in range(max(node.level - 1, 0)):
                    base = [base[0].parent]
                g, rest = _py_module_file(base, (node.module.split(".") if node.module else []) + [a.name])
                if g:
                    r = _find_in_py(g, rest + names[1:], roots, depth + 1)
                    if r:
                        return r
        if hit is None:
            return None
        body = getattr(hit, "body", [])
    kind = {"ClassDef": "class", "FunctionDef": "function", "AsyncFunctionDef": "function"}.get(type(hit).__name__, "data")
    sig = ""
    if kind == "function":
        try:
            sig = "(" + ast.unparse(hit.args) + ")" + (f" -> {ast.unparse(hit.returns)}" if hit.returns else "")
        except Exception:
            pass
    elif kind == "class" and hit.bases:
        sig = "(" + ", ".join(ast.unparse(b) for b in hit.bases) + ")"
    doc = ast.get_docstring(hit) if kind != "data" else ""
    return {"file": f, "line": hit.lineno, "kind": kind, "name": names[-1], "sig": sig, "doc": doc or ""}


# ---------- 코드가 읽고 쓰는 설정·데이터 파일 (config.ini, data.json …) ----------
DATA_EXTS = ("ini", "cfg", "conf", "json", "jsonl", "yaml", "yml", "toml", "xml", "csv", "tsv", "txt", "env", "properties", "sql", "log")
OFFICE_EXTS = ("xlsx", "xlsm", "docx", "docm")   # 엑셀·워드 — 읽기 전용 (office_read)
FILE_REF_RE = re.compile(r"""(["'])([^"'\n{}<>|*?]{0,200}\.(?:%s))\1""" % "|".join(DATA_EXTS + OFFICE_EXTS), re.I)
SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache", "site-packages", ".idea", ".vscode"}
SECRET_RE = re.compile(r"""(?im)^(\s*["']?[\w.-]*(?:key|secret|token|passw(?:or)?d|pwd|credential)[\w.-]*["']?\s*[:=]\s*)(?!\s*$)(.+?)(,?\s*)$""")


def qa_scope(d, focus, sel, parent_scope=None):
    """질문한 범위(줄 범위 → 드래그한 글의 위치 → 이어서 한 질문이면 앞 질문의 범위)가 걸친 함수·클래스·역할 (질문 기록 목록용)"""
    try:
        lines = focus or symbols.sel_lines(d["content"] or "", sel)
        if not lines:
            return parent_scope or None
        return symbols.scope_of(d["content"] or "", d.get("lang") or "", lines)
    except Exception:
        return parent_scope or None


def file_refs(code):
    """코드 속 문자열 중 설정·데이터 파일 이름처럼 생긴 것 → 심볼 목록 형식 [줄, 시작, 끝, 'file', 이름] (따옴표 안쪽만)"""
    out = []
    for i, line in enumerate(code.split("\n"), 1):
        for m in FILE_REF_RE.finditer(line):
            name = m.group(2).strip()
            base = name.replace("\\", "/").rsplit("/", 1)[-1]
            # ".json"만 있는 것(endswith(".json"))·주소는 빼고, ".env"는 이름 자체가 파일
            if not name.startswith(("http://", "https://")) and (base.lower() == ".env" or base.rfind(".") > 0):
                out.append([i, m.start(2), m.end(2), "file", name])
    return out


def utf16_cols(code, syms):
    """심볼 위치(파이썬 글자 수) → 화면(JS) 글자 위치(UTF-16) — 🐍 같은 이모지는 JS에서 2칸이라 그 뒤 이름 강조가 밀림"""
    lines, out = code.split("\n"), []
    for x in syms:
        t = lines[x[0] - 1] if 0 < x[0] <= len(lines) else ""
        if t.isascii() or all(ord(c) < 0x10000 for c in t[:x[2]]):
            out.append(x)
            continue
        u = lambda i: len(t[:i].encode("utf-16-le")) // 2
        out.append([x[0], u(x[1]), u(x[2])] + list(x[3:]))
    return out


def _walk_files(top, want, limit=6000, depth=5):
    """top 아래에서 이름이 want(소문자)인 파일들 — 가상환경·.git 같은 폴더는 건너뜀"""
    hits, seen = [], 0
    for cur, dirs, files in os.walk(top):
        rel_depth = len(Path(cur).relative_to(top).parts)
        dirs[:] = [] if rel_depth >= depth else sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for f in files:
            seen += 1
            if f.lower() == want:
                hits.append(Path(cur) / f)
        if seen > limit or len(hits) >= 20:
            break
    return hits


def find_data_file(name, here, top):
    """파일 이름(코드 속 문자열)을 실제 파일로: 그대로(절대 경로) → 코드 파일 폴더 기준 → 프로젝트 맨 위 기준 → 프로젝트 안 같은 이름 (가까운 것부터)"""
    s = name.replace("\\\\", "\\").replace("\\", "/")
    out = []

    def add(p):
        try:
            p = p.resolve()
        except OSError:
            return
        if p.is_file() and p not in out:
            out.append(p)
    p = Path(s)
    if p.is_absolute():
        add(p)
    else:
        for base in (here, top, *here.parents[:3]):
            if base:
                add(base / s)
        base = top or here.parent
        for f in _walk_files(base, p.name.lower()):
            add(f)

    def dist(f):
        try:
            return len(Path(os.path.relpath(f, here)).parts)
        except ValueError:                       # 다른 드라이브
            return 99
    exact = out[:1] if p.is_absolute() or (out and out[0] == (here / s).resolve()) else []
    return exact + sorted((f for f in out if f not in exact), key=dist)[:8]


def mask_secrets(text):
    """AI에게 보낼 때: key·password·token 같은 이름의 값은 ****"""
    return SECRET_RE.sub(lambda m: m.group(1) + "****" + m.group(3), text)


def data_preview(p, max_lines=80):
    """설정·데이터 파일 미리보기: 앞부분, 전체 줄 수, 구조 요약(섹션·키·열 이름), 키 이름들"""
    if office_read.kind(p):                               # 엑셀·워드는 zip 안의 XML을 풀어 표·문단으로
        return office_read.office_preview(p, max_lines)
    size = p.stat().st_size
    with open(p, "rb") as f:
        raw = f.read(2_000_000)
    text = detect_text(raw)[0] if raw else ""
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    ext = (p.suffix or p.name).lower().lstrip(".")
    summary, keys = "", []
    try:
        if ext == "json" and size <= 2_000_000:
            v = json.loads(text)
            tn = lambda x: {dict: "객체", list: "목록", str: "문자열", bool: "참/거짓", int: "숫자", float: "숫자"}.get(type(x), "null")
            if isinstance(v, dict):
                keys = list(v)[:200]
                summary = "빈 객체 {}" if not v else "객체 — 키 " + str(len(v)) + "개: " + ", ".join(f"{k}({tn(x)})" for k, x in list(v.items())[:30])
                for k, x in list(v.items())[:30]:      # 한 단계 아래 키도 (코드에서 cfg["db"]["host"]처럼 씀)
                    if isinstance(x, dict):
                        keys += [k2 for k2 in list(x)[:50] if k2 not in keys]
            elif isinstance(v, list):
                summary = f"목록 — {len(v)}개 항목" + (f", 항목 키: {', '.join(list(v[0])[:20])}" if v and isinstance(v[0], dict) else "")
                if v and isinstance(v[0], dict):
                    keys = list(v[0])[:50]
        elif ext in ("ini", "cfg", "conf", "properties", "env"):
            import configparser
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read_string(text)
                secs = cp.sections()
            except configparser.MissingSectionHeaderError:
                secs = []
            if secs:
                summary = "섹션 " + str(len(secs)) + "개: " + "; ".join(f"[{s}] " + ", ".join(list(cp[s])[:12]) for s in secs[:12])
                keys = secs + [k for s in secs for k in cp[s]]
            else:
                keys = [m.group(1) for m in re.finditer(r"(?m)^\s*(?:export\s+)?([\w.-]+)\s*[=:]", text)][:200]
                summary = "키 " + str(len(keys)) + "개: " + ", ".join(keys[:30])
        elif ext == "toml":
            import tomllib
            v = tomllib.loads(text)
            keys = list(v)[:200]
            summary = "키·표 " + str(len(v)) + "개: " + ", ".join(f"[{k}]" if isinstance(x, dict) else k for k, x in list(v.items())[:30])
            keys += [k2 for x in v.values() if isinstance(x, dict) for k2 in list(x)[:50]]
        elif ext in ("yaml", "yml"):
            keys = re.findall(r"(?m)^([A-Za-z_][\w.-]*)\s*:", text)[:200]
            summary = "맨 위 키 " + str(len(keys)) + "개: " + ", ".join(keys[:30])
        elif ext in ("csv", "tsv"):
            import csv
            head = next(csv.reader([lines[0]], delimiter="\t" if ext == "tsv" else ","), []) if lines else []
            n = len([l for l in lines if l.strip()])
            keys = [h.strip() for h in head if h.strip()][:100]
            summary = f"{max(n - 1, 0)}행 (첫 줄 제외) · 열 {len(head)}개: " + ", ".join(keys[:30])
    except Exception as e:
        summary = f"구조를 읽지 못했습니다 — {type(e).__name__}: {str(e)[:120]}"
    keys = [k for k in dict.fromkeys(str(k) for k in keys) if len(k) >= 2]
    return {"size": size, "ext": ext, "total": len(lines) if size <= 2_000_000 else None, "preview": "\n".join(lines[:max_lines]),
            "truncated": len(lines) > max_lines or size > 2_000_000, "summary": summary[:1500], "keys": keys[:300]}


def text_hash(t):
    """문서 내용(읽거나 저장했을 때)의 지문 — 앱에서 고친 게 원본에 안 들어갔는지 알아보는 용도"""
    return hashlib.sha1(t.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def file_meta(p):
    raw = Path(p).read_bytes()
    _, enc, nl = detect_text(raw)
    return {"enc": enc, "nl": nl, "orig_hash": hashlib.sha1(raw).hexdigest()}


def numbered(content, lo=1, hi=None):
    lines = content.split("\n")
    return "\n".join(f"{i:>4}| {lines[i - 1]}" for i in range(lo, min(hi or len(lines), len(lines)) + 1))


def code_window(content, budget, focus=None):
    """줄 번호 붙인 코드가 budget(글자)을 넘으면 보낼 범위 (lo, hi)를, 다 들어가면 None.
    focus가 있으면 그 둘레, 없으면 아무 곳이나 (문제마다 다른 부분이 나오게)."""
    lines = content.split("\n")
    sizes = [len(l) + 7 for l in lines]
    if sum(sizes) <= budget:
        return None
    n = len(lines)
    if focus:
        lo, hi = max(1, focus[0]), min(n, focus[1])
    else:
        lo = hi = random.randint(1, n)
    used = sum(sizes[lo - 1:hi])
    while used > budget and hi > lo:          # 고른 범위만으로도 넘치면 뒤를 줄인다
        used -= sizes[hi - 1]; hi -= 1
    while True:                               # 위아래로 번갈아 넓힌다
        grew = False
        if lo > 1 and used + sizes[lo - 2] <= budget:
            lo -= 1; used += sizes[lo - 1]; grew = True
        if hi < n and used + sizes[hi] <= budget:
            hi += 1; used += sizes[hi - 1]; grew = True
        if not grew:
            return lo, hi


def is_local(cfg, p=None):
    """이 PC·사내망에서 도는 모델인지. 로컬이면 문맥이 작고 느리므로 보내는 양을 줄인다."""
    p = p or cfg["provider"]
    if p == "ollama":
        return True
    if p != "openai":
        return False
    mode = cfg.get("openai_mode") or "auto"
    if mode != "auto":
        return mode == "local"
    host = (urllib.parse.urlparse(cfg.get("openai_url") or "").hostname or "").lower()
    return (host in ("localhost", "::1") or host.endswith(".local") or host.startswith(("127.", "10.", "192.168."))
            or bool(re.match(r"172\.(1[6-9]|2\d|3[01])\.", host)))


def fit_code(cfg, d, other, focus=None, out_tokens=2048):
    """AI에게 보낼 코드 목록과 보낸 범위(None=전체). 로컬 모델이면 문맥 크기에 들어갈 만큼만.
    other: 코드 말고 함께 보내는 글자 수(지시문·이전 대화). 한국어 섞인 코드 ≈ 2.7글자/토큰 → 2.4로 여유 있게."""
    win = None
    if is_local(cfg):
        ctx = int(cfg["ollama_ctx"] if cfg["provider"] == "ollama" else cfg.get("openai_ctx") or 8192)
        win = code_window(d["content"], max(int((ctx - out_tokens) * 2.4) - other, 4000), focus)
    if win:
        return f"코드 목록 (길어서 L{win[0]}-L{win[1]}만 보냄):\n{numbered(d['content'], *win)}", win
    return f"코드 목록:\n{numbered(d['content'])}", None


def anchor_line(content, text):
    """질문에 나온 이름이 정의된(없으면 처음 나온) 줄. 대화에서 범위를 안 정했을 때 그 둘레를 보내려고."""
    lines = content.split("\n")
    names = sorted(set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text or "")), key=len, reverse=True)
    for pat in (r"^\s*(?:async\s+)?(?:def|class|function)\s+{}\b", r"\b{}\b"):
        for nm in names:
            rx = re.compile(pat.format(re.escape(nm)))
            for i, l in enumerate(lines, 1):
                if rx.search(l):
                    return i
    return None


def scope_note(win):
    return f"보낸 코드: L{win[0]}–{win[1]} (일부)" if win else "보낸 코드: 전체"


def comment_lines(line, text, lang):
    pre, post = BLOCK_COMMENT.get(lang, (LINE_COMMENT.get(lang, "//"), ""))
    c = f"{pre} {text}" + (f" {post}" if post else "")
    indent = line[: len(line) - len(line.lstrip())]
    if not line.strip():
        return [indent + c]
    if line.rstrip().endswith("\\"):      # 줄 이어쓰기 뒤에는 주석을 붙일 수 없어 위에 넣음 (이때만 줄 수가 늘어남)
        return [indent + c, line]
    return [f"{line.rstrip()}  {c}"]


def vision_target(cfg):
    vp = cfg.get("vision_provider") or cfg["provider"]
    vm = cfg.get("vision_model") if cfg.get("vision_provider") else ""
    return vp, (vm or cfg[f"{vp}_model"])


def parse_json(text):
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("JSON 없음")
    return json.loads(text[a:b + 1])


def page_png(doc_id, n):
    return PDF_DIR / doc_id / f"p{n}.png"


def discover_pythons():
    """이 PC에 설치된 전역 파이썬 목록 [(실행 파일, 표시 이름)] — PATH의 python을 맨 앞에.
    가상환경, MS Store 바로가기(WindowsApps), Code Tutor 자신의 .venv는 제외."""
    out, seen = [], set()
    is_win = platform.system() == "Windows"
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if is_win else {}

    def add(p, how):
        try:
            p = Path(p).resolve()
        except Exception:
            return
        key = os.path.normcase(str(p))
        if key in seen or not p.is_file() or "windowsapps" in key:
            return
        if (p.parent / "pyvenv.cfg").exists() or (p.parent.parent / "pyvenv.cfg").exists():
            return
        try:
            r = subprocess.run([str(p), "-c", "import sys;print('%d.%d.%d'%sys.version_info[:3])"],
                               capture_output=True, text=True, timeout=15, **flags)
            ver = r.stdout.strip()
        except Exception:
            return
        if r.returncode != 0 or not ver:
            return
        seen.add(key)
        out.append((str(p), f"전역 Python {ver}" + (f" ({how})" if how else "")))

    for name in ("python", "python3"):
        w = shutil.which(name)
        if w:
            add(w, "")
    if is_win:
        try:
            r = subprocess.run(["py", "-0p"], capture_output=True, text=True, timeout=15, **flags)
            for line in r.stdout.splitlines():
                m = re.search(r"([A-Za-z]:\\.*?python[w]?\.exe)\s*$", line.strip(), re.I)
                if m:
                    add(m.group(1), "py 런처")
        except Exception:
            pass
    base = Path(sys.base_prefix) / ("python.exe" if is_win else "bin/python3")
    add(base, "이 앱의 기반")
    return out


def code_risks(code):
    """실행 전에 경고할 위험 요소 (장비 통신, 파일 삭제 등)."""
    import ast
    found = []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return found
    for n in ast.walk(tree):
        mods = []
        if isinstance(n, ast.Import):
            mods = [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods = [n.module]
        for m in mods:
            top = m.split(".")[0]
            if top in RISKY:
                found.append(f"L{n.lineno}: {m} — {RISKY[top]}")
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if name in RISKY_CALLS:
                found.append(f"L{n.lineno}: {name}() — {RISKY_CALLS[name]}")
            if name == "open" and len(n.args) > 1 and isinstance(n.args[1], ast.Constant) \
                    and any(ch in str(n.args[1].value) for ch in "wax"):
                found.append(f"L{n.lineno}: open(..., '{n.args[1].value}') — 파일 쓰기")
    return list(dict.fromkeys(found))[:12]


def norm_out(t):
    return "\n".join(l.rstrip() for l in str(t).replace("\r\n", "\n").strip().split("\n"))


EXPLAIN_PROMPT_VERSION = explain_prompt.VERSION      # AI 코드 해설 프롬프트 버전 (캐시 키에 들어감)
EXPLAIN_ENRICH_VERSION = explain_enrich_prompt.VERSION   # 복잡도·응용(2차) 프롬프트 버전


# ---------- AI providers (스트리밍) ----------
def _post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        return urllib.request.urlopen(req, timeout=600)
    except urllib.error.HTTPError as e:
        msg = f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:500]}"
        if e.code in BUSY_CODES:
            raise Busy(e.code, msg) from None
        raise RuntimeError(msg) from None


# ---------- 서버 붐빔(503 등) → 기다렸다가 다시 연결 ----------
# 토큰·요금 한도(429, 401 …)가 아니라 서버가 잠깐 몰려서 받지 못하는 경우만. 화면에 안내 + [취소]
BUSY_CODES = (502, 503, 504, 529)
BUSY_DELAYS = (3, 5, 8, 12, 20, 30)      # 재시도 간격(초) — 이후로는 30초마다
WAITS = {}                               # key → {"cancel": bool}
WAIT_NOTIFY = [None]                     # Api가 화면 알림 함수(onAiWait)를 넣는다


class Busy(RuntimeError):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def _wait_busy(key, err, attempt):
    """재시도 전까지 기다린다. 취소하면 RuntimeError"""
    delay = BUSY_DELAYS[min(attempt, len(BUSY_DELAYS)) - 1]
    w = WAITS.setdefault(key, {"cancel": False})
    note = WAIT_NOTIFY[0] or (lambda *a: None)
    note({"key": key, "attempt": attempt, "delay": delay, "code": err.code, "msg": str(err)[:300]})
    end = time.time() + delay
    while time.time() < end:
        if w["cancel"]:
            WAITS.pop(key, None)
            note({"key": key, "done": True, "cancelled": True})
            raise RuntimeError(f"AI 서버 연결이 불안정해(HTTP {err.code}) 다시 연결을 기다리다가 취소했습니다.")
        time.sleep(0.25)


def stream_ai(*args, **kw):
    return retry_stream(_stream_once, *args, **kw)


def retry_stream(fn, *args, **kw):
    """스트리밍 함수 fn을 부르되, 첫 조각을 받기 전에 서버 붐빔(503 등)이면 기다렸다가 다시 연결한다 (취소할 때까지)"""
    key, attempt = None, 0
    while True:
        gen = fn(*args, **kw)
        try:
            first = next(gen)
        except StopIteration:
            first = None
        except Busy as e:
            key = key or uuid.uuid4().hex[:10]
            attempt += 1
            _wait_busy(key, e, attempt)
            continue
        if key:
            WAITS.pop(key, None)
            (WAIT_NOTIFY[0] or (lambda *a: None))({"key": key, "done": True})
        if first is None:
            return
        yield first
        yield from gen
        return


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:300]}") from None


NON_CHAT = ("embedding", "embed", "whisper", "tts", "dall-e", "moderation", "transcribe", "realtime",
            "audio", "image", "search", "davinci", "babbage")


def _sse(resp):
    for raw in resp:
        line = raw.decode("utf-8", "ignore").strip()
        if line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return
            if data:
                yield json.loads(data)


def _stream_once(cfg, system, msgs, provider=None, model=None, json_mode=False, temperature=None):
    """msgs: [{"role","content","images":[base64 png ...]}]. temperature: None이면 모델 기본값"""
    p = provider or cfg["provider"]
    model = model or cfg[f"{p}_model"]
    if p == "ollama":
        body = {"model": model, "stream": True, "options": {"num_ctx": int(cfg["ollama_ctx"]),
                                                             **({"temperature": temperature} if temperature is not None else {})},
                "messages": [{"role": "system", "content": system}]
                + [{"role": m["role"], "content": m["content"], **({"images": m["images"]} if m.get("images") else {})}
                   for m in msgs]}
        if json_mode:
            body["format"] = "json"
            body["think"] = False   # qwen3 등: JSON 작업에서 생각 단계는 느리고 출력이 꼬이기 쉽다
        url = cfg["ollama_url"].rstrip("/") + "/api/chat"
        try:
            resp = _post(url, body)
        except RuntimeError as e:   # 생각 모드 옵션을 모르는 모델·버전이면 빼고 다시
            if "think" not in str(e) or "think" not in body:
                raise
            body.pop("think")
            resp = _post(url, body)
        with resp as r:
            for line in r:
                if not line.strip():
                    continue
                d = json.loads(line)
                if "error" in d:
                    raise RuntimeError(d["error"])
                yield d.get("message", {}).get("content", "")
                if d.get("done"):
                    return
    elif p == "gemini":
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}"
               ":streamGenerateContent?alt=sse")
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                              "parts": [{"text": m["content"]}]
                              + [{"inline_data": {"mime_type": "image/png", "data": b}} for b in m.get("images") or []]}
                             for m in msgs]}
        gc = {**({"responseMimeType": "application/json"} if json_mode else {}),
              **({"temperature": temperature} if temperature is not None else {})}
        if gc:
            body["generationConfig"] = gc
        with _post(url, body, {"x-goog-api-key": cfg["gemini_key"]}) as r:
            for d in _sse(r):
                for c in d.get("candidates", []):
                    yield "".join(pt.get("text", "") for pt in c.get("content", {}).get("parts", []))
    else:
        def oa(m):
            if not m.get("images"):
                return {"role": m["role"], "content": m["content"]}
            return {"role": m["role"], "content": [{"type": "text", "text": m["content"]}]
                    + [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b}"}} for b in m["images"]]}
        body = {"model": model, "stream": True,
                "messages": [{"role": "system", "content": system}] + [oa(m) for m in msgs]}
        if temperature is not None:
            body["temperature"] = temperature
        url, headers = cfg["openai_url"].rstrip("/"), {"Authorization": f"Bearer {cfg['openai_key']}"}
        if p == "openrouter":   # 주소 고정, 앱 이름을 알리고, 생각 글은 답에 섞이지 않게
            if not cfg.get("openrouter_key"):
                raise RuntimeError("설정에서 OpenRouter API 키를 넣으세요 (openrouter.ai/keys)")
            if not model:
                raise RuntimeError("설정에서 OpenRouter 모델을 고르세요")
            url = modviz.PROVIDERS["openrouter"]["base"]
            headers = {"Authorization": f"Bearer {cfg['openrouter_key']}", "X-Title": "Code Tutor",
                       "HTTP-Referer": "https://github.com/inpusanstation-code"}
            body["reasoning"] = {"exclude": True}
            if json_mode:
                body["response_format"] = {"type": "json_object"}
        try:
            resp = _post(url + "/chat/completions", body, headers)
        except RuntimeError as e:
            code = str(e)[5:8] if p == "openrouter" else ""
            msg = {"401": "OpenRouter API 키가 올바르지 않습니다",
                   "402": "OpenRouter 크레딧이 모자랍니다 — 충전하거나 무료 모델(:free)을 고르세요",
                   "404": f"OpenRouter에 '{model}' 모델이 없거나 지금 쓸 수 없습니다 — 설정에서 다시 고르세요",
                   "429": "OpenRouter 요청 한도를 넘었습니다(무료 모델은 분당·하루 한도) — 잠시 뒤 다시 하거나 다른 모델을 고르세요"}.get(code)
            if msg and not isinstance(e, Busy):
                raise RuntimeError(msg) from None
            raise
        with resp as r:
            for d in _sse(r):
                for ch in d.get("choices", []):
                    yield (ch.get("delta") or {}).get("content") or ""


# ---------- PLC 모니터 (pymcprotocol, 읽기 전용) ----------
class Monitor(threading.Thread):
    def __init__(self, api, cfg, devs):
        super().__init__(daemon=True)
        self.api, self.cfg, self.devs = api, cfg, devs
        self.stop_ev = threading.Event()

    def run(self):
        try:
            import pymcprotocol
        except ImportError:
            self.api._js("onPlcStatus", "pymcprotocol 미설치 — uv pip install pymcprotocol", False)
            return
        plc = pymcprotocol.Type3E(plctype=self.cfg["plc_type"])
        try:
            plc.connect(self.cfg["plc_ip"], int(self.cfg["plc_port"]))
        except Exception as e:
            self.api._js("onPlcStatus", f"접속 실패 {self.cfg['plc_ip']}:{self.cfg['plc_port']} — {e}", False)
            return
        self.api._js("onPlcStatus", f"모니터링 중 {self.cfg['plc_ip']} ({len(self.devs)}개 디바이스)", True)
        try:
            while not self.stop_ev.is_set():
                vals = {}
                for d in self.devs:
                    m = ladder.DEV.match(d)
                    head, num = (m.group(1) or m.group(3)).upper(), m.group(2) or m.group(4)
                    if head in ("T", "C"):
                        vals[d] = plc.batchread_bitunits(headdevice=f"{head}S{num}", readsize=1)[0]
                        vals[d + ".v"] = plc.batchread_wordunits(headdevice=f"{head}N{num}", readsize=1)[0]
                    elif head in ladder.WORD:
                        vals[d] = plc.batchread_wordunits(headdevice=d, readsize=1)[0]
                    else:
                        vals[d] = plc.batchread_bitunits(headdevice=d, readsize=1)[0]
                self.api._js("onPlc", vals)
                self.stop_ev.wait(float(self.cfg["plc_interval"]))
        except Exception as e:
            self.api._js("onPlcStatus", f"통신 오류 — {e}", False)
        finally:
            try:
                plc.close()
            except Exception:
                pass
        self.api._js("onPlcStatus", "모니터 정지", False)


# ---------- JS API ----------
class Api:
    def __init__(self):
        self._window = None
        self._stops = {}
        self._mon = None
        self._mv = modviz.App()  # ModViz 엔진 (가상환경 목록은 ~/.modviz/config.json 을 ModViz와 공유)
        self._probes = {}        # 대체 탐색용 환경별 작업 프로세스
        self._extra_apps = []    # ModViz 창에서 쓰는 엔진
        self._mv_win = None      # 열려 있는 ModViz 창 (하나만 유지)
        self._mv_app = None
        self._mv_req, self._mv_busy, self._mv_req_lock = None, False, threading.Lock()   # ModViz 이동 요청 (마지막 것만)
        self._jsq, self._jsq_cv, self._jsq_thread = collections.deque(), threading.Condition(), None   # 화면 호출 줄 (_js)
        WAIT_NOTIFY[0] = lambda info: self._js("onAiWait", info)     # 서버 붐빔 재시도 안내
        threading.Thread(target=self._init_envs, daemon=True).start()

    def _js(self, fn, *args):
        """화면 함수 호출을 줄 세워 전용 스레드가 순서대로 보낸다 — 부른 쪽(AI 스트리밍 등)은 화면을 기다리지 않음.
        evaluate_js는 화면(UI 스레드)이 처리할 때까지 기다리므로, 화면이 바쁠 때 직접 부르면 AI 스레드와 창 전환이 같이 묶여 멈출 수 있다.
        같은 답변의 onChunk가 밀려 있으면 하나로 합친다."""
        if self._window is None:
            return
        with self._jsq_cv:
            q = self._jsq
            if fn == "onChunk" and q and q[-1][0] == "onChunk" and q[-1][1][0] == args[0]:
                q[-1] = ("onChunk", (args[0], q[-1][1][1] + args[1]))
            else:
                q.append((fn, args))
            if not self._jsq_thread:
                self._jsq_thread = threading.Thread(target=self._js_pump, daemon=True)
                self._jsq_thread.start()
            self._jsq_cv.notify()

    def _js_pump(self):
        while True:
            with self._jsq_cv:
                while not self._jsq:
                    self._jsq_cv.wait()
                fn, args = self._jsq.popleft()
            w = self._window
            if w is None:
                continue
            a = ",".join(json.dumps(x, ensure_ascii=False) for x in args)
            try:
                w.evaluate_js(f"window.{fn}&&window.{fn}({a})")
            except Exception as e:  # noqa: BLE001
                crashguard.log(f"화면 호출 실패 {fn}: {type(e).__name__}: {e}")

    def _doc(self, doc_id):
        with db() as c:
            r = c.execute("SELECT * FROM docs WHERE id=?", (doc_id,)).fetchone()
        return dict(r) if r else None

    def _create(self, title, content, lang, kind, path, meta):
        did, now = uuid.uuid4().hex, time.time()
        if path:
            meta = {**meta, "text_hash": text_hash(content)}
        with db() as c:
            c.execute("INSERT INTO docs VALUES(?,?,?,?,?,?,?,?,?)",
                      (did, title, kind, lang, content.replace("\r\n", "\n"), path, json.dumps(meta, ensure_ascii=False), now, now))
        return {"id": did}

    # 문서
    def list_docs(self):
        with db() as c:
            return [dict(r) for r in c.execute("SELECT id,title,kind,lang,updated FROM docs ORDER BY updated DESC")]

    def doc_place(self, doc_id):
        """파일 이름 우클릭 메뉴용: 원본 파일 경로와 지금 있는지 (붙여넣기·샘플은 path 없음)"""
        d = self._doc(doc_id)
        if not d:
            return {"error": "문서가 없습니다."}
        meta = json.loads(d["meta"] or "{}")
        p = Path(d["path"]) if d["path"] else None
        return {"path": str(p) if p else "", "exists": bool(p and p.exists()), "dirExists": bool(p and p.parent.is_dir()),
                "github": bool(meta.get("github")), "pdf": bool(meta.get("pdf"))}

    def reveal_doc(self, doc_id):
        """원본 파일이 있는 폴더를 탐색기로 열고 그 파일을 선택해 둔다 (파일이 없어졌으면 폴더만)"""
        r = self.doc_place(doc_id)
        if r.get("error") or not r["path"]:
            return r if r.get("error") else {"error": "붙여넣은 코드라 원본 파일이 없습니다."}
        p = Path(r["path"])
        try:
            if r["exists"]:
                subprocess.Popen(f'explorer /select,"{p}"')     # 공백 있는 경로도 (목록 인자로 넘기면 따옴표 위치가 달라 폴더만 열림)
            elif r["dirExists"]:
                os.startfile(str(p.parent))
            else:
                return {"error": f"원본 파일과 폴더가 없습니다 (옮기거나 지웠을 수 있음)\n{p}"}
        except OSError as e:
            return {"error": f"폴더를 열지 못했습니다 — {e}"}
        return {"ok": True, "selected": r["exists"]}

    def new_doc(self, title, content, lang):
        return self._create(title or "붙여넣은 코드", content, lang or "", "code", "", {})

    def sample_ladder(self):
        return self._create("샘플 래더 — 컨베이어", ladder.SAMPLE, "ladder-il", "ladder", "", {})

    def get_doc(self, doc_id):
        d = self._doc(doc_id)
        if not d:
            return None
        meta = json.loads(d.pop("meta") or "{}")
        d["pdf_pages"] = meta.get("pdf", {}).get("pages", 0)
        d["pdf_source"] = meta.get("pdf", {}).get("source", "")
        d["github"] = meta.get("github")      # GitHub에서 받은 파일이면 {key, owner, repo, ref, path}
        d["office"] = meta.get("office")      # 엑셀·워드에서 읽은 문서면 "xlsx" | "docx" (읽기 전용)
        d["annots"] = list(meta.get("annots", {}))
        with db() as c:
            qa = [dict(r) for r in c.execute("SELECT * FROM qa WHERE doc_id=? ORDER BY created", (doc_id,))]
            revs = [r[0] for r in c.execute("SELECT ref_id FROM review WHERE src='qa' AND doc_id=?", (doc_id,))]
        fill = []
        for q in qa:
            q["focus"] = json.loads(q["focus"]) if q["focus"] else None
            try:
                q["scope"] = json.loads(q["scope"]) if q.get("scope") else None
            except ValueError:
                q["scope"] = None
            if q["scope"] is None:              # 예전 질문: 지금 코드로 계산해 한 번 채워 둠
                q["scope"] = qa_scope(d, q["focus"], q.get("sel"), next((x.get("scope") for x in qa if x["id"] == q["parent_id"]), None))
                fill.append((json.dumps(q["scope"] or {}, ensure_ascii=False), q["id"]))
        if fill:
            with db() as c:
                c.executemany("UPDATE qa SET scope=? WHERE id=?", fill)
        for q in qa:
            q["scope"] = q["scope"] or None
        return {"doc": d, "qa": qa, "reviews": revs}

    def save_doc(self, doc_id, content=None, lang=None, title=None):
        sets, vals = ["updated=?"], [time.time()]
        for k, v in (("content", content), ("lang", lang), ("title", title)):
            if v is not None:
                sets.append(f"{k}=?")
                vals.append(v.replace("\r\n", "\n") if k == "content" else v)
        with db() as c:
            c.execute(f"UPDATE docs SET {','.join(sets)} WHERE id=?", (*vals, doc_id))
        return True

    def delete_doc(self, doc_id):
        with db() as c:
            c.execute("DELETE FROM qa WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM quiz WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM review WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM docs WHERE id=?", (doc_id,))
            c.execute("DELETE FROM work_hist WHERE doc_id=?", (doc_id,))
        shutil.rmtree(PDF_DIR / doc_id, ignore_errors=True)
        return True

    def open_file(self):
        res = self._window.create_file_dialog(OPEN, allow_multiple=False, file_types=("모든 파일 (*.*)",))
        if not res:
            return None
        return self._open_path(Path(res[0] if isinstance(res, (list, tuple)) else res))

    def _open_path(self, p, title=None, extra=None):
        """파일 하나를 문서로 연다. extra: 메타에 더할 것 (GitHub 정보 등)"""
        ext = p.suffix.lower()
        if ext in (".gxw", ".gx2", ".gx3"):
            return {"error": GXW_MSG}
        if ext == ".pdf":
            return self._import_pdf(p)
        if office_read.kind(p) or ext in office_read.OLD:      # 엑셀·워드: 표·문단을 텍스트로 (읽기 전용)
            if ext in office_read.OLD:
                return {"error": office_read.old_format_msg(p)}
            try:
                text = office_read.office_text(p)
            except office_read.OfficeError as e:
                return {"error": str(e)}
            except Exception as e:  # noqa: BLE001
                return {"error": f"엑셀·워드 파일을 읽지 못했습니다 — {type(e).__name__}: {e}"}
            return self._create(title or p.name, text, "plaintext", "code", str(p),
                                {"office": office_read.kind(p), "orig_hash": hashlib.sha1(p.read_bytes()).hexdigest(),
                                 "text_hash": text_hash(text), **(extra or {})})
        if ext == ".ipynb":
            raw = p.read_bytes()
            try:
                text = ipynb_to_text(raw)
            except Exception as e:
                return {"error": f"Jupyter 노트북을 읽지 못했습니다 — {e}"}
            r = self._create(title or p.name, text, "python", "code", str(p),
                             {"enc": "utf-8", "nl": "\n", "orig_hash": hashlib.sha1(raw).hexdigest(), "ipynb": True, **(extra or {})})
            if not extra:
                threading.Thread(target=self._auto_env, args=(p,), daemon=True).start()
            return r
        if ext == ".csv":
            try:
                text, meta = ladder.read_gx_csv(p)
                return self._create(p.stem, text, "ladder-il", "ladder", str(p),
                                    {"csv": meta, "orig_hash": hashlib.sha1(p.read_bytes()).hexdigest()})
            except ladder.NotLadder:
                pass
        r = self._create(title or p.name, read_text(p), EXT.get(ext, ""), "code", str(p), {**file_meta(p), **(extra or {})})
        if ext in (".py", ".pyw") and not extra:
            threading.Thread(target=self._auto_env, args=(p,), daemon=True).start()
        return r

    # ---------- GitHub 저장소: 받아서 읽기·탐색 (설치·실행 없음) ----------
    def gh_fetch(self, url, refresh=False):
        """저장소 zip을 받아 data/github/에 풀어 둔다 (이미 받았으면 그대로). 진행은 onGhProgress(받은 MB)"""
        try:
            owner, repo, ref, sub = parse_gh_url(url)
            key = _gh_key(owner, repo, ref)
            dest = GH_DIR / key
            info = dest / ".codetutor-repo.json"
            if refresh or not info.exists():
                zp = _gh_fetch_zip(owner, repo, ref, lambda n: self._js("onGhProgress", round(n / 1048576, 1)))
                try:
                    if dest.exists():
                        shutil.rmtree(dest)
                    n, skipped = _gh_extract(zp, dest)
                finally:
                    os.unlink(zp)
                info.write_text(json.dumps({"owner": owner, "repo": repo, "ref": ref or "", "url": f"https://github.com/{owner}/{repo}",
                                            "fetched": time.time(), "files": n, "skipped": skipped}, ensure_ascii=False), encoding="utf-8")
            meta = json.loads(info.read_text(encoding="utf-8"))
            return {"key": key, "sub": sub, **meta, "list": _gh_files(dest)}
        except ValueError as e:
            return {"error": str(e)}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def gh_list(self):
        """받아 둔 저장소 목록 (최근 것부터)"""
        out = []
        for d in GH_DIR.glob("*/.codetutor-repo.json") if GH_DIR.exists() else []:
            try:
                out.append({"key": d.parent.name, **json.loads(d.read_text(encoding="utf-8"))})
            except Exception:
                pass
        return sorted(out, key=lambda x: -x.get("fetched", 0))

    def gh_files(self, key):
        dest = GH_DIR / key
        if not (dest / ".codetutor-repo.json").exists():
            return {"error": "받아 둔 저장소가 없습니다. 다시 가져오세요."}
        return {"key": key, **json.loads((dest / ".codetutor-repo.json").read_text(encoding="utf-8")), "list": _gh_files(dest)}

    def gh_delete(self, key):
        dest = (GH_DIR / key).resolve()
        if GH_DIR.resolve() in dest.parents and dest.exists():
            shutil.rmtree(dest)
        return self.gh_list()

    def gh_open(self, key, rel):
        """받아 둔 저장소의 파일을 문서로 연다 (이미 연 적 있으면 그 문서)"""
        root = (GH_DIR / key).resolve()
        p = (root / rel).resolve()
        if root not in p.parents or not p.is_file():
            return {"error": "저장소에 없는 파일입니다."}
        with db() as c:
            r = c.execute("SELECT id FROM docs WHERE path=?", (str(p),)).fetchone()
        if r:
            return {"id": r[0]}
        info = json.loads((root / ".codetutor-repo.json").read_text(encoding="utf-8"))
        return self._open_path(p, f"{p.name} · {info['repo']}", {"github": {"key": key, "owner": info["owner"], "repo": info["repo"],
                                                                             "ref": info.get("ref", ""), "path": p.relative_to(root).as_posix()}})

    def source_lookup(self, doc_id, dotted):
        """설치 없이 파일에서 정의 찾기 — GitHub 저장소 안의 모듈, 상대 import(.models.X), 같은 폴더의 모듈.
        찾으면 {rel, line, kind, name, sig, summary, open:{key, path}|{path}}"""
        d = self._doc(doc_id)
        if not d or not d["path"] or not dotted:
            return {"error": "파일에서 찾을 수 없는 문서입니다."}
        meta = json.loads(d["meta"] or "{}")
        gh = meta.get("github")
        here = Path(d["path"])
        root = (GH_DIR / gh["key"]).resolve() if gh else here.parent
        level = len(dotted) - len(dotted.lstrip("."))
        parts = [x for x in dotted.lstrip(".").split(".") if x]
        if level:
            base = here.parent
            for _ in range(level - 1):
                base = base.parent
            roots = [base]
        elif gh:
            roots = [root, root / "src"]
        else:                                       # 내 컴퓨터 파일: 프로젝트 맨 위 폴더까지 올라가며 자체 모듈을 찾는다
            roots, root = _project_roots(here.parent)
            root = root or here.parent              # 프로젝트 표시가 없으면 경로는 이 파일 폴더 기준으로
        f, rest = _py_module_file(roots, parts)
        if not f and not level and len(parts) == 1:
            f, rest = here, parts                   # 이 파일 안 이름
        r = _find_in_py(f, rest, roots) if f else None
        if not r:
            return {"error": f"'{dotted}'의 정의를 {'저장소' if gh else '프로젝트 폴더'}의 파일에서 찾지 못했습니다."}
        rf, root = r["file"].resolve(), root.resolve()
        if gh and root in rf.parents:
            rel, op = rf.relative_to(root).as_posix(), {"key": gh["key"], "path": rf.relative_to(root).as_posix()}
        else:
            rel = rf.relative_to(root).as_posix() if root in rf.parents else os.path.relpath(rf, here.parent)
            op = {"path": str(rf)}
        doc = (r.get("doc") or "").strip()
        return {"rel": rel, "line": r["line"], "kind": r["kind"], "name": r["name"], "sig": r.get("sig", ""),
                "summary": doc.split("\n\n")[0][:400], "doc": doc[:4000], "open": op, "github": bool(gh),
                "where": "github" if gh else "project", "root": root.name}

    def file_lookup(self, doc_id, name):
        """코드 속 파일 이름(config.ini 등)을 코드 파일 둘레·프로젝트 안에서 찾아 미리보기.
        {found:[{rel, path, open}], first:{미리보기·구조 요약·키}, writes: 코드가 이 파일을 쓰는지}"""
        d = self._doc(doc_id)
        if not d or not d["path"]:
            return {"error": "파일로 열지 않은 코드라 둘레 폴더를 찾을 수 없습니다. (붙여넣은 코드)"}
        meta = json.loads(d["meta"] or "{}")
        gh = meta.get("github")
        here = Path(d["path"]).parent
        top = (GH_DIR / gh["key"]).resolve() if gh else _project_roots(here)[1]
        try:
            found = find_data_file(name, here, top)
        except Exception as e:
            return {"error": f"찾는 중 오류 — {type(e).__name__}: {e}"}
        root = (top or here).resolve()
        items = []
        for f in found:
            rel = f.relative_to(root).as_posix() if root in f.parents else os.path.relpath(f, here)
            op = {"key": gh["key"], "path": f.relative_to(root).as_posix()} if gh and root in f.parents else {"path": str(f)}
            items.append({"rel": rel, "path": str(f), "open": op})
        return {"name": name, "found": items, "root": root.name, "github": bool(gh),
                "first": self.file_preview(items[0]["path"]) if items else None}

    def file_preview(self, path):
        p = Path(path)
        if not p.is_file():
            return {"error": "파일이 없습니다."}
        try:
            r = data_preview(p)
        except Exception as e:
            return {"error": f"읽지 못했습니다 — {type(e).__name__}: {e}"}
        return {**r, "path": str(p), "preview_ai": mask_secrets(r["preview"])}

    def open_found(self, op):
        """source_lookup·file_lookup이 돌려준 위치의 파일을 연다"""
        if op.get("key"):
            return self.gh_open(op["key"], op["path"])
        p = Path(op.get("path") or "")
        ok = p.suffix.lower() in (".py", ".pyi") or p.suffix.lower().lstrip(".") in DATA_EXTS + OFFICE_EXTS or p.name.lower() == ".env"
        if not ok or not p.is_file():
            return {"error": "열 수 없는 파일입니다."}
        if p.stat().st_size > (50_000_000 if office_read.kind(p) else 5_000_000):
            return {"error": f"파일이 너무 큽니다 ({p.stat().st_size // 1048576}MB) — 미리보기로 앞부분만 확인하세요."}
        with db() as c:
            r = c.execute("SELECT id FROM docs WHERE path=?", (str(p),)).fetchone()
        return {"id": r[0]} if r else self._open_path(p)

    # ---------- ModViz 연동: 가상환경·심볼 탐색 ----------
    def _auto_env(self, p):
        """파이썬 파일 위쪽 폴더에서 .venv를 찾아 탐색 환경으로 자동 연결 (VS Code처럼)."""
        for folder in list(p.parents)[:6]:
            for name in (".venv", "venv", "env"):
                if (folder / name / "pyvenv.cfg").exists():
                    try:
                        r = self._mv.env_add(str(folder / name))
                        if not r["ok"]:
                            return
                        if self._mv.env_list()["data"]["active"] == r["data"]["id"]:
                            return
                        self._js("toast", f"가상환경 연결 중: {folder.name}/{name} …", 4000)
                        s = self._mv.env_select(r["data"]["id"])
                        msg = (f"코드 탐색 환경: {folder.name}/{name} (Python {s['data'].get('python', '')})"
                               if s["ok"] else f"가상환경 연결 실패 — {s['error']}")
                        self._js("toast", msg, 5000)
                        self._js("onEnvChanged")
                    except Exception:
                        pass
                    return

    def _init_envs(self):
        """설치된 전역 파이썬을 찾아 탐색 환경으로 등록. 처음 한 번은 PATH의 전역 파이썬을 기본으로 선택."""
        try:
            found = discover_pythons()
            ids = []
            for py, label in found:
                r = self._mv.env_add(py, label)
                if r["ok"]:
                    ids.append(r["data"]["id"])
            cfg = load_cfg()
            if ids and not cfg.get("env_auto_done"):
                cur = self._mv.env_list()["data"]["active"]
                if cur == "local":
                    s = self._mv.env_select(ids[0])
                    if s["ok"]:
                        self._js("toast", f"코드 탐색 환경: {found[0][1]} — 이 PC에 설치된 라이브러리를 탐색합니다", 5000)
                        self._js("onEnvChanged")
                self.set_config({"env_auto_done": True})
        except Exception:
            pass

    def env_list(self):
        r = self._mv.env_list()
        if r["ok"]:
            for e in r["data"]["envs"]:
                if e.get("builtin"):
                    e["name"] = "Code Tutor 앱 환경 (.venv)"
        return r

    def env_pick_folder(self):
        self._mv._window = self._window
        return self._mv.env_pick_folder()

    def env_add(self, path):
        return self._mv.env_add(path)

    def env_select(self, eid):
        return self._mv.env_select(eid)

    def analyze_symbols(self, content, lang):
        try:
            r = symbols.analyze(content or "", lang)
        except Exception as e:
            r = {"syms": [], "defs": {}, "imports": {}, "error": f"{type(e).__name__}: {e}"}
        if (lang or "").lower() not in ("ladder-il", "json", "ini", "yaml", "xml"):      # 설정 파일 자체 안은 빼고
            r["syms"] = r["syms"] + file_refs(content or "")
        r["syms"] = utf16_cols(content or "", r["syms"])
        return r

    PROBE_MAX = 3     # 대체 탐색용으로 띄워 두는 환경별 작업 프로세스 수 (넘으면 오래 안 쓴 것부터 끔)

    def _probe(self, env):
        """대체 탐색용 작업 프로세스 (환경마다 하나, 목록 읽기 없이 바로 조회).
        탐색 엔진이 이미 그 환경 프로세스를 들고 있으면 그것을 같이 쓴다 (같은 환경을 두 번 띄우지 않게)"""
        shared = self._mv._pool.get(env["id"])
        if shared is not None:
            return shared
        b = self._probes.pop(env["id"], None)
        if b is None:
            b = modviz.local_backend() if env.get("builtin") else modviz.WorkerBackend(env["python"], env.get("root"))
        self._probes[env["id"]] = b                      # 최근에 쓴 것이 뒤로
        while len(self._probes) > self.PROBE_MAX:
            k = next(iter(self._probes))
            try:
                self._probes.pop(k).close()
            except Exception:
                pass
        return b

    @staticmethod
    def _env_has(py, top):
        """그 파이썬 환경에 top 패키지가 설치돼 있는지 파일로만 확인 (프로세스를 띄우지 않음). 판단할 수 없으면 True"""
        if top in getattr(sys, "stdlib_module_names", ()) or top in sys.builtin_module_names:
            return True                                    # 표준 라이브러리(json, os …)는 어느 환경에나 있음
        py = Path(py)
        base = py.parent.parent if py.parent.name.lower() in ("scripts", "bin") else py.parent
        sites = [base / "Lib" / "site-packages"] + list((base / "lib").glob("python3*/site-packages"))
        sites = [x for x in sites if x.is_dir()]
        if not sites:
            return True
        low = top.lower()
        for sp in sites:
            if (sp / top).is_dir() or (sp / (top + ".py")).is_file() or any(sp.glob(top + ".*.pyd")) or any(sp.glob(top + "*.so")):
                return True
            for f in sp.glob("*.pth"):                     # 편집 모드 설치 등 경로를 덧붙인 경우는 판단 불가 → 띄워서 확인
                if low.replace("_", "-") in f.name.lower().replace("_", "-"):
                    return True
        return False

    def symbol_lookup(self, dotted, doc_id=None):
        """이름의 정의 찾기: ① 이 파일의 실행 환경(파일 근처 .venv 등) ② 지금 탐색 환경 ③ 그 이름이 설치된 다른 등록 환경"""
        envs = self.env_list()
        envs = envs["data"] if envs["ok"] else {"active": "local", "envs": []}
        act = envs["active"]
        info = lambda e: {"id": e["id"], "name": e["name"], "version": e.get("version", "")}
        cur = next((e for e in envs["envs"] if e["id"] == act), None)
        guess = dotted.startswith("?.")            # 받는 쪽 타입을 모르는 멤버(s.split) — 이 파일의 객체 타입·내장 타입으로 추정
        top = "" if guess else dotted.lstrip(".").split(".")[0]
        same = lambda a, b: os.path.normcase(str(a)) == os.path.normcase(str(b))
        d = self._doc(doc_id) if doc_id else None
        hints = []
        if d and d.get("lang") == "python":
            try:
                a = symbols.analyze(d["content"], "python")
                hints = list(dict.fromkeys([v for v in (a.get("types") or {}).values() if not v.startswith("?")]
                                           + [v for v in (a.get("imports") or {}).values() if not v.startswith(".")]))[:60]
            except Exception:
                hints = []
        te = self._trace_env(d) if d else None
        own = None
        if te and te["source"] != "app" and not (cur and same(cur["python"], te["python"])):
            own = next((e for e in envs["envs"] if not e.get("builtin") and same(e["python"], te["python"])), None)
            if own is None:                                # 파일 근처 가상환경이 목록에 없으면 등록 (파일을 열 때 자동 연결과 같음)
                try:
                    reg = self._mv.env_add(te["python"])
                    if reg.get("ok"):
                        envs2 = self.env_list()["data"]["envs"]
                        own = next((e for e in envs2 if e["id"] == reg["data"]["id"]), None)
                except Exception:
                    own = None
        if own is not None and (guess or self._env_has(own["python"], top)):
            try:
                dd = self._probe(own).call("lookup", [dotted, hints])
                dd["env"] = info(own)
                return {"ok": True, "data": dd}
            except Exception:
                pass                                       # 이 파일 환경에 없으면 아래 순서대로
        r = self._mv.lookup(dotted, hints)
        if r["ok"]:
            r["data"]["env"] = info(cur) if cur else None
            return r
        if "찾지 못했습니다" not in r.get("error", ""):
            return r
        # 현재 환경에 없는 라이브러리 → 다른 등록 환경(전역 파이썬, 프로젝트 .venv 등) 중 그 패키지가 설치된 곳에서만 찾기
        tried = [cur["name"]] if cur else []
        others = [e for e in envs["envs"] if e["id"] != act and (own is None or e["id"] != own["id"])]
        for e in sorted(others, key=lambda e: e.get("builtin", False)):
            if guess or (not e.get("builtin") and not self._env_has(e["python"], top)):
                continue                                   # 설치돼 있지 않은 환경은 프로세스를 띄우지 않음 (추정은 이 파일 환경에서만)
            try:
                d = self._probe(e).call("lookup", [dotted, hints])
            except Exception:
                tried.append(e["name"])
                continue
            d["env"] = info(e)
            d["fallback_from"] = cur["name"] if cur else ""
            return {"ok": True, "data": d}
        r["error"] += f"\n\n등록된 모든 환경에서 찾지 못했습니다: {', '.join(tried)}\n설치된 파이썬이나 가상환경이 목록에 없다면 설정 → 코드 탐색 환경 → ＋ 폴더로 추가하세요."
        return r

    def _focus_main(self):
        """Code Tutor 창을 앞으로 (ModViz 창의 전환 버튼용)"""
        w = self._window
        if w is None:
            raise ValueError("Code Tutor 창을 찾을 수 없습니다.")
        modviz.bring_to_front(w)            # UI 스레드에서 (다른 스레드에서 on_top을 바꾸면 입력이 엉키거나 멈춤)

    def open_modviz(self, module, member=None, env_id=None):
        """ModViz 창에서 module을 열고 member를 선택. 이미 열린 ModViz 창이 있으면 그 창을 재사용한다.
        재사용할 때는 바로 돌아오고, 환경 바꾸기·이동은 뒤에서 한 번에 하나씩 (여러 번 눌러도 마지막 요청만)"""
        want = env_id or self._mv.env_list()["data"]["active"]
        w, mv = self._mv_win, self._mv_app
        if w is not None and mv is not None:
            modviz.bring_to_front(w)                  # 누르자마자 앞으로 (UI 스레드에서, 기다리지 않음)
            with self._mv_req_lock:
                self._mv_req = (module, member, want)
                if not self._mv_busy:
                    self._mv_busy = True
                    threading.Thread(target=self._mv_navigate_loop, daemon=True).start()
            return {"reused": True}
        mv = modviz.App()
        mv._pending_env = None if want == "local" else want
        mv._host = {"name": "Code Tutor", "focus": self._focus_main}   # ModViz 왼쪽 위 'Code Tutor' 버튼 → 이 창을 앞으로
        self._extra_apps.append(mv)
        w = webview.create_window(f"ModViz — {module}" if module else "ModViz", html=modviz.page_html(module or None, member or None), js_api=mv,
                                  width=1480, height=940, min_size=(1100, 700), background_color="#0f1218",
                                  text_select=True)
        mv._window = w      # 폴더 선택 대화 상자가 Code Tutor 창이 아니라 이 ModViz 창 위에 뜨게
        self._mv_win, self._mv_app = w, mv

        def closed():
            crashguard.crumb("ModViz 창: 닫힘")
            if self._mv_win is w:
                self._mv_win = self._mv_app = None
            try:
                mv.close_all()
                self._extra_apps.remove(mv)
            except Exception:
                pass
        try:
            w.events.closed += closed
        except Exception:
            pass
        return {"reused": False}

    def _mv_navigate_loop(self):
        """열려 있는 ModViz 창: 환경 바꾸기 → 모듈 이동. 처리하는 동안 새 요청이 오면 마지막 것만 이어서"""
        while True:
            with self._mv_req_lock:
                req, self._mv_req = self._mv_req, None
                if req is None:
                    self._mv_busy = False
                    return
            module, member, want = req
            w, mv = self._mv_win, self._mv_app
            if w is None or mv is None:
                continue
            try:
                switched = False
                if want != (mv._pending_env or mv._env_id):
                    switched = bool(mv.env_select(want).get("ok"))   # 그 창의 탐색 환경도 바꿈 (전에 쓴 환경이면 프로세스 재사용)
                if module or switched:
                    w.evaluate_js(f"window.mvNavigate({json.dumps(module or None)},{json.dumps(member or None)},{json.dumps(switched)}); true")
                if module:
                    w.set_title(f"ModViz — {module}")
            except Exception:  # noqa: BLE001  (창이 닫히는 중 등)
                pass

    # ── 앱 업데이트 (GitHub main → 이 폴더, updater.py) ──
    def _updater(self):
        if getattr(self, "_upd", None) is None:
            self._upd = updater.Updater(BASE, DATA, keystore.github_token)
            self._upd_last = None           # 마지막 확인·받기 결과 (화면용)
        return self._upd

    def _upd_view(self, info=None, applied=None, error=""):
        u = self._updater()
        st = u.state()
        info = info or st.get("last") or {}
        cur = u.current()
        v = {"mode": u.mode(), "current": cur[:7], "latest": (info.get("latest") or "")[:7],
             "available": bool(info.get("available")) and info.get("latest") != cur and info.get("latest") != st.get("sha"),
             "commits": info.get("commits") or [], "latest_msg": info.get("latest_msg", ""), "latest_date": info.get("latest_date", ""),
             "checked": st.get("last_check"), "dirty": info.get("dirty", False), "ahead": info.get("ahead", False),
             "pending_restart": bool(st.get("pending_restart")), "token": keystore.github_status(),
             "keystore": keystore.available(), "error": error, "repo": updater.REPO}
        if applied is not None:
            v["applied"] = applied
        self._upd_last = v
        return v

    def update_status(self):
        """업데이트 창용 상태 (네트워크 안 씀)"""
        return getattr(self, "_upd_last", None) or self._upd_view()

    def update_check(self):
        try:
            return self._upd_view(self._updater().check())
        except Exception as e:  # noqa: BLE001
            return self._upd_view(error=str(e))

    def update_apply(self):
        u = self._updater()
        try:
            r = u.apply()
        except Exception as e:  # noqa: BLE001
            return self._upd_view(error=f"업데이트를 받지 못했습니다 — {e}")
        if r.get("restart"):
            u._save(pending_restart=True)
        info = {**(u.state().get("last") or {}), "available": False}
        return self._upd_view(info, applied=r)

    def update_set_token(self, token):
        try:
            keystore.github_token_set(token or "")
        except Exception as e:  # noqa: BLE001
            return {**self._upd_view(), "error": f"토큰을 저장하지 못했습니다 — {e}"}
        return self.update_check() if token else self._upd_view()

    def _update_loop(self):
        """뒤에서 주기적으로 확인 — 새 버전이면 알림, 자동 받기면 받아 두고 '다시 시작하면 적용' 알림"""
        try:
            if self._updater().state().get("pending_restart"):
                self._upd._save(pending_restart=False)      # 앱이 새로 켜졌으니 받아 둔 버전이 이미 적용됨
        except Exception:
            pass
        time.sleep(20)
        tried = set()
        while True:
            cfg = load_cfg()
            u = self._updater()
            try:
                if keystore.github_token() or not u.state().get("needs_token"):
                    info = u.check()
                    u._save(needs_token=False)
                    if info["available"]:
                        auto = cfg.get("update_auto", "on") == "on" and not info.get("dirty") and info["latest"] not in tried
                        if auto:
                            tried.add(info["latest"])
                            self._js("onUpdate", self.update_apply())
                        else:
                            self._js("onUpdate", self._upd_view(info))
            except updater.UpdateError as e:
                if "토큰" in str(e):
                    u._save(needs_token=True)       # 토큰을 넣을 때까지 조용히 (넣으면 update_set_token이 바로 확인)
            except Exception:
                pass
            try:
                mins = max(5, int(cfg.get("update_interval") or 30))
            except (TypeError, ValueError):
                mins = 30
            time.sleep(mins * 60)

    def app_restart(self):
        """launch.pyw(없으면 run.bat)로 새로 띄우고(새 패키지가 있으면 설치) 이 앱은 끈다.
        터미널 창 없이 실행 — 'start run.bat'은 배치 파일을 cmd /K로 열어 창이 남았다. 창이 없으니 run.bat은
        CODETUTOR_QUIET이면 pause(보이지 않는 채로 멈춤)를 건너뛰고, 출력은 data/restart.log에"""
        try:
            py = BASE / ".venv" / "Scripts" / "python.exe"
            try:                                         # 원래 파이썬 pythonw로 실행기를 (uv 대리 실행 파일 python.exe는 자식을 작업 묶음에 넣는다)
                home = next((ln.split("=", 1)[1].strip() for ln in (BASE / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
                             if ln.split("=", 1)[0].strip().lower() == "home"), "")
                if home and (Path(home) / "pythonw.exe").is_file():
                    py = Path(home) / "pythonw.exe"
            except Exception:
                pass
            if os.name == "nt" and py.is_file() and (BASE / "launch.pyw").is_file():   # 실행기: 바뀐 패키지만 설치하고 콘솔 없는 원래 파이썬으로 켬
                kw = dict(cwd=str(BASE), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:                                     # 이 앱이 든 작업 묶음(Job)에서 빠져나와 — 이 앱이 끝날 때 새 앱까지 끝나지 않게
                    subprocess.Popen([str(py), str(BASE / "launch.pyw")], creationflags=0x08000000 | 0x00000200 | 0x01000000, **kw)
                except OSError:                          # 묶음이 허락하지 않으면 그냥 (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP)
                    subprocess.Popen([str(py), str(BASE / "launch.pyw")], creationflags=0x08000000 | 0x00000200, **kw)
            elif os.name == "nt":
                with open(DATA / "restart.log", "w", encoding="utf-8") as log:
                    subprocess.Popen(["cmd", "/c", str(BASE / "run.bat")], cwd=str(BASE),
                                     env={**os.environ, "CODETUTOR_QUIET": "1"},
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                     creationflags=0x08000000 | 0x00000200)     # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
            else:
                subprocess.Popen([sys.executable, str(BASE / "app.py")], cwd=str(BASE), start_new_session=True)
        except Exception as e:  # noqa: BLE001
            return {"error": f"다시 시작하지 못했습니다 — {e}"}
        self._updater()._save(pending_restart=False)

        def bye():
            try:
                crashguard.mark_clean("업데이트 뒤 다시 시작")
                self.monitor_stop()
                self.shutdown()
            finally:
                os._exit(0)
        threading.Timer(0.6, bye).start()
        return {"ok": True}

    def crash_info(self):
        """지난 실행이 갑자기 꺼졌으면 그때 기록 끝부분 {start, log, stderr} (한 번만), 아니면 None"""
        return crashguard.last_crash()

    def shutdown(self):
        for b in list(self._probes.values()):
            try:
                b.close()
            except Exception:
                pass
        for a in self._extra_apps + [self._mv]:
            try:
                a.close_all()
            except Exception:
                pass

    def open_source(self, path, line=1):
        """라이브러리 소스 파일을 문서로 열기 (이미 열었던 파일이면 그 문서 재사용)."""
        p = Path(path)
        if not p.exists():
            return {"error": f"파일이 없습니다: {path}"}
        with db() as c:
            r = c.execute("SELECT id FROM docs WHERE path=? AND kind='code'", (str(p),)).fetchone()
        if r:
            return {"id": r["id"], "line": int(line or 1)}
        title = f"📚 {p.parent.name}/{p.name}" if p.name == "__init__.py" else f"📚 {p.name}"
        d = self._create(title, read_text(p), EXT.get(p.suffix.lower(), ""), "code", str(p), {"library": True, **file_meta(p)})
        return {"id": d["id"], "line": int(line or 1)}

    # ---------- 원본 파일에 저장 ----------
    def _render_for_disk(self, d, meta):
        """문서 내용을 원본 파일 형식(인코딩·줄바꿈 / GX CSV / Jupyter 노트북)의 바이트로."""
        if meta.get("ipynb"):
            disk = Path(d["path"]).read_bytes() if d["path"] and Path(d["path"]).exists() else None
            if disk is not None:
                try:
                    if ipynb_to_text(disk) == d["content"]:
                        return disk                # 고친 게 없으면 원본 그대로 (형식·출력 보존)
                except Exception:
                    disk = None
            return text_to_ipynb(d["content"], disk)
        if d["kind"] == "ladder":
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                f = Path(td) / "x.csv"
                ladder.write_gx_csv(d["content"], f, meta.get("csv"))
                return f.read_bytes()
        enc = meta.get("enc")
        nl = meta.get("nl")
        if not enc and d["path"] and Path(d["path"]).exists():      # 예전에 연 문서: 지금 파일에서 형식 추정
            _, enc, nl = detect_text(Path(d["path"]).read_bytes())
        text = d["content"].replace("\n", nl or "\n")
        return text.encode(enc or "utf-8", errors="strict")

    def doc_status(self, doc_id):
        """원본에 저장 버튼 상태: 저장 가능 여부, 원본과 다른지, 원본이 바깥에서 바뀌었는지."""
        d = self._doc(doc_id)
        if not d:
            return {"can": False, "reason": "문서 없음"}
        meta = json.loads(d["meta"] or "{}")
        if meta.get("pdf"):
            return {"can": False, "reason": "PDF에서 가져온 래더는 원본(PDF)에 쓸 수 없습니다 — [파일로 저장]으로 .txt 저장"}
        if meta.get("office"):
            p = Path(d["path"]) if d["path"] else None
            changed = bool(p and p.is_file() and hashlib.sha1(p.read_bytes()).hexdigest() != meta.get("orig_hash"))
            return {"can": False, "reload": bool(p and not meta.get("github")), "disk_changed": changed, "missing": bool(p and not p.is_file()),
                    "path": str(p or ""), "reason": "엑셀·워드 파일은 읽기 전용입니다 — 원본을 고치려면 엑셀·워드에서 여세요"}
        if meta.get("github"):
            g = meta["github"]
            return {"can": False, "reason": f"GitHub({g['owner']}/{g['repo']})에서 받아 온 파일이라 원본에 저장하지 않습니다 — [파일로 저장]으로 내 컴퓨터에 저장"}
        if not d["path"]:
            return {"can": False, "reason": "붙여넣은 코드라 원본 파일이 없습니다 — [파일로 저장] 사용"}
        p = Path(d["path"])
        if not p.exists():
            return {"can": True, "path": str(p), "dirty": True, "missing": True, "library": bool(meta.get("library"))}
        disk = p.read_bytes()
        try:
            new = self._render_for_disk(d, meta)
        except UnicodeEncodeError as e:
            return {"can": True, "path": str(p), "dirty": True, "encode_error": str(e), "library": bool(meta.get("library"))}
        h = meta.get("orig_hash")
        return {"can": True, "path": str(p), "dirty": new != disk, "library": bool(meta.get("library")),
                "external": bool(h) and hashlib.sha1(disk).hexdigest() != h and new != disk,
                "disk_changed": bool(h) and hashlib.sha1(disk).hexdigest() != h}     # 새로고침 버튼 표시용

    # ---------- AI 코드 해설: 캐시·fixture (분석 호출은 다음 단계) ----------
    def _explain_cache_get(self, key, line_count):
        """캐시된 해설 — 읽을 때 다시 검증하고 구버전은 변환. 깨졌으면 없는 것으로"""
        with db() as c:
            r = c.execute("SELECT data FROM explain_cache WHERE key=?", (key,)).fetchone()
        if not r:
            return None
        try:
            data, errs = explain_schema.validate(json.loads(r[0]), line_count)
        except ValueError:
            return None
        return data if not errs else None

    def _explain_cache_put(self, key, doc_id, level, data):
        with db() as c:
            c.execute("INSERT OR REPLACE INTO explain_cache VALUES(?,?,?,?,?,?,?)",
                      (key, doc_id, data["level"], explain_schema.SCHEMA_VERSION, EXPLAIN_PROMPT_VERSION,
                       json.dumps(data, ensure_ascii=False), time.time()))

    def _explain_analysis(self, d, lv):
        """1차 분석(복잡도·응용 뺀 것)과 출처 — 개발용 fixture 모드 → 캐시. (분석 | None, 출처, fixture 전체 | None, 오류)"""
        code = d["content"]
        n = len(code.split("\n"))
        if os.environ.get(explain_schema.FIXTURE_ENV) == "1":
            hit = explain_schema.fixture_for(code)
            if hit:
                full, errs = explain_schema.validate({**hit[1], "level": lv}, n)
                if errs:
                    return None, "fixture", None, "fixture 검증 실패:\n" + "\n".join(errs)
                return explain_schema.strip_enrich(full), "fixture:" + hit[0], full, ""
        data = self._explain_cache_get(explain_schema.cache_key(code, lv, EXPLAIN_PROMPT_VERSION), n)
        return (explain_schema.strip_enrich(data) if data else None), "cache", None, ""

    def _enrich_key(self, d, lv, analysis):
        return explain_schema.enrich_key(d["content"], lv, EXPLAIN_PROMPT_VERSION, EXPLAIN_ENRICH_VERSION, analysis)

    def _with_enrich(self, d, lv, analysis):
        """캐시에 2차 결과가 있으면 합친 것, 없으면 1차 분석 그대로"""
        with db() as c:
            r = c.execute("SELECT data FROM explain_cache WHERE key=?", (self._enrich_key(d, lv, analysis),)).fetchone()
        if r:
            try:
                merged, errs = explain_schema.merge_enrich(analysis, json.loads(r[0]), len(d["content"].split("\n")))
            except ValueError:
                merged, errs = None, ["깨진 캐시"]
            if not errs:
                return merged
        return analysis

    def _doc_code(self, doc_id, code=None):
        """해설용 문서 — code를 주면 저장 안 된 작업본(화면 메모리)의 코드로 분석·측정한다 (캐시 키도 그 코드 지문)"""
        d = self._doc(doc_id)
        return {**d, "content": code.replace("\r\n", "\n")} if d and code is not None else d

    def explain_get(self, doc_id, level, code=None):
        """이 코드의 해설이 있으면 레벨에 맞춘 보기로 돌려준다 (복잡도·응용도 받아 둔 게 있으면 합쳐서). 없으면 {miss: True}"""
        d = self._doc_code(doc_id, code)
        if not d:
            return {"error": "문서가 없습니다."}
        lv = explain_schema.level_of(level) or "beginner"
        analysis, src, _, err = self._explain_analysis(d, lv)
        if err:
            return {"error": err}
        if not analysis:
            return {"miss": True, "level": lv}
        out = {"source": src.split(":")[0], "data": self._view(d, self._with_enrich(d, lv, analysis), lv)}
        if src.startswith("fixture:"):
            out["name"] = src.split(":", 1)[1]
        return out

    def explain_enrich_start(self, jid, doc_id, level, force=False, code=None):
        """복잡도·응용(2차 분석): 받아 둔 게 있으면 바로, 없으면 AI를 스레드로 부른다 (1차 분석이 먼저 있어야 함).
        진행·결과는 onEnrichProgress(jid, 글자 수, 시도) → onEnrichDone(jid, {data}) / onEnrichError(jid, {message, errors})"""
        d = self._doc_code(doc_id, code)
        bad = self._explain_ok_doc(d)
        if bad:
            return {"error": bad}
        lv = explain_schema.level_of(level) or "beginner"
        analysis, src, full, err = self._explain_analysis(d, lv)
        if err or not analysis:
            return {"error": err or "먼저 [해설]로 코드 분석을 만들어 주세요."}
        if not force:
            merged = self._with_enrich(d, lv, analysis)
            if explain_schema.is_enriched(merged):
                return {"data": self._view(d, merged, lv)}
        if full is not None:                                   # 개발용 fixture: AI 없이 정답 그대로
            self._enrich_cache_put(d, lv, analysis, explain_schema.enrich_part(full))
            return {"data": self._view(d, full, lv), "source": "fixture"}
        self._stops[jid] = False
        threading.Thread(target=self._run_enrich, args=(jid, d, lv, analysis), daemon=True).start()
        return {"started": True}

    def explain_measure(self, doc_id, level, chunk_id=None, code=None):
        """복잡도 직접 확인해보기: 함수를 입력 크기 10~10,000으로 실제 실행해 연산 횟수·시간을 재고 AI 설명과 비교.
        학생 코드를 실행하므로 화면에서 trace_risks로 먼저 확인받는다. 파일 쓰기·네트워크·프로그램 실행은 막혀 있다."""
        d = self._doc_code(doc_id, code)
        bad = self._explain_ok_doc(d)
        if bad:
            return {"error": bad}
        lv = explain_schema.level_of(level) or "beginner"
        analysis, src, full, err = self._explain_analysis(d, lv)
        if err or not analysis:
            return {"error": err or "먼저 [해설]로 코드 분석을 만들어 주세요."}
        data = full if full is not None else self._with_enrich(d, lv, analysis)
        if not data.get("input"):
            return {"error": "분석에 입력 형태가 없어 입력을 만들 수 없습니다 — [해설]을 다시 만들어 보세요."}
        py, env = self._trace_python(d)
        res = exmeasure.run(py, d["content"], data["input"])
        if res.get("error"):
            hint = self._env_hint(res["error"], env)
            return {"error": res["error"] + (f"\n{hint}" if hint else ""), "python": env}
        chunk = next((c for c in data["chunks"] if c["id"] == chunk_id), None) if chunk_id else None
        out = exmeasure.analyze(res, (data.get("overall") or {}).get("time"), chunk)
        out.update(python=env, input=data["input"])
        return out

    # ---------- AI 코드 해설 6단계: 작업본(주석 층) · 저장 · 최초 원본 ----------
    @staticmethod
    def _comment_syntax(lang):
        lang = (lang or "").lower()
        return BLOCK_COMMENT.get(lang, (LINE_COMMENT.get(lang, "//"), ""))

    def _view(self, d, data, lv):
        """화면에 보낼 해설: 레벨별 보기 + 직접 확인해보기를 할 수 있는지 (안 되면 이유)"""
        v = explain_schema.level_view(data, lv)
        ok, why = exmeasure.measurable(d["content"], data.get("input"))
        v["measure"] = {"ok": ok, "reason": why}
        return v

    def explain_comment_items(self, chunks, style, level):
        """[주석 달기] 미리보기 후보 — 청크 분석으로 조립 (AI 호출 없음)"""
        if style not in explain_edit.STYLES:
            style = "how"
        return explain_edit.comment_items(chunks or [], style, explain_schema.level_of(level) or "beginner")

    def explain_render(self, lang, code, comments):
        """코드 층 + 주석 층 → 보이는 코드·줄 대응표. 주석을 빼면 코드와 같고(파이썬이면 문법도 맞아야) 통과"""
        r, err = explain_edit.verify(code or "", comments or [], self._comment_syntax(lang), lang)
        return {"error": err} if err else r

    def explain_save_info(self, doc_id):
        """저장 확인 문구용: 파일 문서인지, 백업 설정, .bak이 이미 있는지"""
        d = self._doc(doc_id)
        if not d:
            return {"error": "문서가 없습니다."}
        meta = json.loads(d["meta"] or "{}")
        mode = load_cfg().get("save_backup", "first")
        if not d["path"] or meta.get("github") or meta.get("pdf"):
            return {"kind": "app", "backup": mode, "firstKept": "first_orig" in meta}
        p = Path(d["path"])
        bak = p.with_name(p.name + ".bak")
        return {"kind": "file", "path": str(p), "name": p.name, "backup": mode, "bak": str(bak), "bakName": bak.name, "bakExists": bak.exists()}

    def explain_save(self, doc_id, code, force=False):
        """작업본 저장: 파일 문서는 기존 [원본에 저장] 흐름(.bak 최초 1회) 그대로, 파일 없는 문서(붙여넣기·샘플)는 앱 안에만 저장.
        실패하면 앱 안 문서 내용도 저장 전으로 되돌린다."""
        d = self._doc(doc_id)
        if not d:
            return {"error": "문서가 없습니다."}
        meta = json.loads(d["meta"] or "{}")
        info = self.explain_save_info(doc_id)
        if info["kind"] == "app":
            if "first_orig" not in meta:              # 파일이 없으니 최초 원본은 문서에 한 번만 보관 (복원용)
                meta["first_orig"] = d["content"]
            self._save_meta(doc_id, meta, (code or "").replace("\r\n", "\n"))
            return {"ok": True, "where": "app"}
        old = d["content"]
        self.save_doc(doc_id, code, None, None)
        r = self.save_to_original(doc_id, force)
        if not r.get("ok"):
            self.save_doc(doc_id, old, None, None)
        return {**r, "where": "file"}

    def explain_origin(self, doc_id):
        """[최초 원본으로 복원]에 쓸 내용 — 파일 문서는 .bak, 파일 없는 문서는 처음 저장할 때 보관한 내용"""
        d = self._doc(doc_id)
        if not d:
            return {"error": "문서가 없습니다."}
        meta = json.loads(d["meta"] or "{}")
        if d["path"] and not meta.get("github") and not meta.get("pdf"):
            p = Path(d["path"])
            bak = p.with_name(p.name + ".bak")
            if not bak.is_file():
                return {"error": f"최초 원본 백업({bak.name})이 없습니다 — 아직 저장한 적이 없거나 백업을 끈 채 저장했습니다"}
            try:
                text = ipynb_to_text(bak.read_bytes()) if meta.get("ipynb") else read_text(bak)
            except Exception as e:
                return {"error": f"{bak.name}을 읽지 못했습니다 — {e}"}
            return {"code": text.replace("\r\n", "\n"), "source": "bak", "label": bak.name}
        if "first_orig" in meta:
            return {"code": meta["first_orig"], "source": "app", "label": "처음 저장하기 전 내용"}
        return {"error": "아직 저장한 적이 없어 지금 내용이 최초 원본입니다"}

    # ---------- AI 코드 해설 6단계 B: 코드 개선 제안 (diff · 덩어리별 수락 · 동작 비교) ----------
    def _fix_input(self, d, lv):
        """동작 비교에 쓸 입력 형태 (지금 코드의 해설 분석에서)"""
        try:
            analysis = self._explain_analysis(d, lv)[0]
        except Exception:
            analysis = None
        return (analysis or {}).get("input")

    def _behavior(self, d, lv, code2):
        """수정 전(d의 코드)·후(code2)를 같은 입력으로 실행해 비교 → {status: same|differ|unknown, note, cases}"""
        inp = self._fix_input(d, lv)
        if not inp:
            return {"status": "unknown", "note": "해설 분석에 입력 형태가 없어 실행해 볼 수 없습니다"}
        py, env = self._trace_python(d)
        r = exmeasure.compare(py, d["content"], code2, inp)
        if r.get("error"):
            return {"status": "unknown", "note": r["error"]}
        if r.get("note"):
            return {"status": "differ", "note": r["note"], "cases": r.get("cases", [])}
        return {"status": "same" if r["same"] else "differ", "cases": r.get("cases", []),
                "note": f"같은 입력 {len(r.get('cases', []))}가지로 실행해 비교 ({env})"}

    def comment_all_start(self, jid, doc_id, level, code=None, skip=None):
        """[📝 전체 주석]: 해설 없이 바로 — 난이도에 맞춰 줄마다 '왜'를 쓰는 주석을 AI에게 받는다 (긴 코드는 나눠서 차례로).
        onCmtAllProgress(jid, {done, total, n}) → onCmtAllDone(jid, {items:[{line, text}]}) / onCmtAllError(jid, {message}).
        code: 작업본 코드 층, skip: 이미 주석 층에 주석이 있는 줄. 넣는 것은 화면이 미리보기 뒤 작업본 이력에"""
        d = self._doc_code(doc_id, code)
        bad = self._explain_ok_doc(d)
        if bad:
            return {"error": bad.replace("AI 코드 해설은", "전체 주석은")}
        self._stops[jid] = False
        lv = explain_schema.level_of(level) or "beginner"
        n = len(d["content"].rstrip("\n").split("\n"))
        wins = explain_comment_prompt.windows(n)
        threading.Thread(target=self._run_cmtall, args=(jid, d, lv, wins, set(skip or [])), daemon=True).start()
        return {"started": True, "total": len(wins)}

    def _run_cmtall(self, jid, d, lv, wins, skip):
        code = d["content"]
        ok = explain_comment_prompt.comment_lines(code) - skip
        outline = explain_comment_prompt.outline(code) if len(wins) > 1 else ""
        system = explain_comment_prompt.system(lv)
        items = []
        try:
            cfg = load_cfg()
            for k, (lo, hi) in enumerate(wins):
                msgs = [{"role": "user", "content": explain_comment_prompt.user(d["title"], code, lo, hi, outline)}]
                out = []
                for piece in stream_ai(cfg, system, msgs, temperature=0.3):
                    if self._stops.get(jid):
                        self._js("onCmtAllError", jid, {"message": "전체 주석을 멈췄습니다.", "stopped": True,
                                                        "items": items})
                        return
                    if piece:
                        out.append(piece)
                got = [(n, t) for n, t in explain_comment_prompt.parse("".join(out), lo, hi) if n in ok]
                items += [{"line": n, "text": t} for n, t in got]
                self._js("onCmtAllProgress", jid, {"done": k + 1, "total": len(wins), "n": len(items)})
            if not items:
                self._js("onCmtAllError", jid, {"message": "AI 답에서 주석을 찾지 못했습니다 — 다른 모델로 다시 해 보세요."})
                return
            self._js("onCmtAllDone", jid, {"items": items, "level": lv})
        except Exception as e:  # noqa: BLE001
            self._js("onCmtAllError", jid, {"message": f"전체 주석 중 오류 — {e}", "items": items})
        finally:
            self._stops.pop(jid, None)

    def explain_fix_start(self, jid, doc_id, level, kind, request="", scope=None, code=None):
        """코드 개선 제안: AI가 고칠 덩어리를 내면 검증하고(1회 재시도), 덩어리마다 diff·문법·동작 비교를 붙여
        onFixDone(jid, {summary, edits}) / onFixError(jid, {message, errors})로 알린다. 자동 적용하지 않는다"""
        d = self._doc_code(doc_id, code)
        bad = self._explain_ok_doc(d)
        if bad:
            return {"error": bad}
        self._stops[jid] = False
        lv = explain_schema.level_of(level) or "beginner"
        threading.Thread(target=self._run_fix, args=(jid, d, lv, kind if kind in explain_fix_prompt.KINDS else "refactor", request or "", scope),
                         daemon=True).start()
        return {"started": True}

    def _run_fix(self, jid, d, lv, kind, request, scope):
        code = d["content"]
        msgs = [{"role": "user", "content": explain_fix_prompt.user(d["title"], numbered(code, 1, len(code.rstrip().split("\n"))), request)}]
        system = explain_fix_prompt.system(kind, lv, scope)
        errs = []
        try:
            cfg = load_cfg()
            for attempt in range(2):
                out = []
                for piece in stream_ai(cfg, system, msgs, json_mode=True, temperature=0.2):
                    if self._stops.get(jid):
                        self._js("onFixError", jid, {"message": "개선 제안을 멈췄습니다.", "stopped": True})
                        return
                    if piece:
                        out.append(piece)
                        if len(out) % 20 == 0:
                            self._js("onFixProgress", jid, sum(map(len, out)), attempt)
                raw = "".join(out)
                try:
                    data = parse_json(raw)
                    edits, errs = explain_edit.validate_edits(code, data.get("edits"))
                except (ValueError, AttributeError) as e:
                    data, edits, errs = {}, [], [f"JSON을 읽지 못했습니다 — {e}"]
                if scope and not errs:
                    errs = [f"edits({e['id']}): {e['startLine']}~{e['endLine']}줄은 고칠 범위({scope[0]}~{scope[1]}줄) 밖입니다"
                            for e in edits if e["startLine"] < scope[0] or e["endLine"] > scope[1]]
                if not errs:
                    for e in edits:                            # 덩어리마다: diff, 이것만 적용했을 때 문법·동작
                        alone = explain_edit.apply_edits(code, [e])["code"]
                        e["diff"] = explain_edit.edit_diff(code, e)
                        e["syntaxError"] = explain_edit.syntax_error(alone, d["lang"])
                        e["behavior"] = ({"status": "unknown", "note": "문법 오류라 실행해 보지 않았습니다"} if e["syntaxError"]
                                         else self._behavior(d, lv, alone))
                    self._js("onFixDone", jid, {"summary": str(data.get("summary") or "")[:300], "edits": edits, "kind": kind,
                                                "retried": attempt > 0})
                    return
                msgs = msgs[:1] + [{"role": "assistant", "content": raw[:10000]},
                                   {"role": "user", "content": explain_fix_prompt.retry(errs)}]
            self._js("onFixError", jid, {"message": "AI가 낸 수정 제안이 검사를 두 번 통과하지 못했습니다.", "errors": errs[:20]})
        except Exception as e:  # noqa: BLE001
            self._js("onFixError", jid, {"message": f"개선 제안 중 오류 — {e}"})
        finally:
            self._stops.pop(jid, None)

    def explain_fix_apply(self, doc_id, level, code, edits, orig=None):
        """수락한 덩어리만 적용해 본 결과: 새 코드·줄 대응표, 문법 검사(실패면 적용 막음), 수정 전·후 동작 비교. 실제 반영은 화면이 이력에 넣을 때"""
        d = self._doc_code(doc_id, code)
        if not d:
            return {"error": "문서가 없습니다."}
        clean, errs = explain_edit.validate_edits(code, [{k: e.get(k) for k in ("startLine", "endLine", "replacement", "reason", "behaviorChange")} for e in edits or []])
        if errs:
            return {"error": "\n".join(errs)}
        r = explain_edit.apply_edits(code, clean)
        se = explain_edit.syntax_error(r["code"], d["lang"])
        if se:
            return {"error": f"고친 코드의 문법이 맞지 않아 적용하지 않았습니다 ({se}) — 함께 받아야 하는 덩어리가 있는지 확인하세요", "syntax": True}
        lv = explain_schema.level_of(level) or "beginner"
        return {"code": r["code"], "map": r["map"], "behavior": self._behavior(d, lv, r["code"]),
                "hunks": explain_edit.count_hunks(orig if orig is not None else code, r["code"])}

    # ---------- AI 코드 해설 7단계: 실행 취소 이력을 앱을 다시 켜도 쓰게 (DB work_hist) ----------
    def work_hist_base(self, doc_id):
        """이력의 기준 지문 — 파일 문서는 지금 디스크 파일, 파일 없는 문서는 앱 안 내용. 다시 열 때 이것이 바뀌었으면 앱 밖에서 수정된 것"""
        d = self._doc(doc_id)
        if not d:
            return ""
        meta = json.loads(d["meta"] or "{}")
        if d["path"] and not meta.get("github") and not meta.get("pdf"):
            p = Path(d["path"])
            return "f:" + hashlib.sha1(p.read_bytes()).hexdigest() if p.is_file() else "f:없음"
        return "a:" + text_hash(d["content"])

    def work_hist_save(self, doc_id, rec, base):
        """작업본 이력 저장 (rec = {hist: WorkHistory.toJSON(), orig, mode, lang}). 문서당 2MB를 넘으면 오래된 단계부터 줄임"""
        if load_cfg().get("work_history", "on") == "off":
            return {"off": True}
        if not isinstance(rec, dict) or not work_store.valid(rec.get("hist")):
            return {"error": "이력 형식이 맞지 않습니다"}
        blob, dropped = work_store.pack_capped(rec)
        now = time.time()
        with db() as c:
            c.execute("INSERT OR REPLACE INTO work_hist VALUES(?,?,?,?,?,?)", (doc_id, blob, len(blob), base or "", now, now))
            work_hist_cleanup(c, now)
        return {"ok": True, "size": len(blob), "dropped": dropped}

    def work_hist_load(self, doc_id):
        """문서를 열 때: 남겨 둔 이력이 있으면 돌려준다. 파일이 앱 밖에서 바뀌었으면 폐기하고 {discarded}, 깨졌으면 지우고 {corrupt}"""
        if load_cfg().get("work_history", "on") == "off":
            return {}
        with db() as c:
            r = c.execute("SELECT data, base_hash FROM work_hist WHERE doc_id=?", (doc_id,)).fetchone()
        if not r:
            return {}
        rec = work_store.unpack(r[0])
        if rec is None:
            self.work_hist_clear(doc_id)
            return {"corrupt": True}
        try:
            base = self.work_hist_base(doc_id)
        except OSError:
            base = None
        if base != r[1]:
            self.work_hist_clear(doc_id)
            return {"discarded": True}
        with db() as c:
            c.execute("UPDATE work_hist SET opened=? WHERE doc_id=?", (time.time(), doc_id))
        return {**rec, "base": base}

    def work_hist_clear(self, doc_id):
        with db() as c:
            c.execute("DELETE FROM work_hist WHERE doc_id=?", (doc_id,))
        return True

    def _enrich_cache_put(self, d, lv, analysis, part):
        with db() as c:
            c.execute("INSERT OR REPLACE INTO explain_cache VALUES(?,?,?,?,?,?,?)",
                      (self._enrich_key(d, lv, analysis), d["id"], lv, explain_schema.SCHEMA_VERSION,
                       f"{EXPLAIN_PROMPT_VERSION}+e{EXPLAIN_ENRICH_VERSION}", json.dumps(part, ensure_ascii=False), time.time()))

    def _run_enrich(self, jid, d, lv, analysis):
        """복잡도·응용 AI 호출 → 1차 분석과 합쳐 검증 → 실패하면 오류를 알려 1회 재시도 → 캐시"""
        code = d["content"]
        n = len(code.split("\n"))
        msgs = [{"role": "user", "content": explain_enrich_prompt.user(d["title"], numbered(code, 1, len(code.rstrip().split("\n"))), analysis)}]
        system = explain_enrich_prompt.system(lv, explain_schema.techniques(desc=True))
        errs = []
        try:
            cfg = load_cfg()
            for attempt in range(2):
                out = []
                for piece in stream_ai(cfg, system, msgs, json_mode=True, temperature=0.2):
                    if self._stops.get(jid):
                        self._js("onEnrichError", jid, {"message": "복잡도·응용 분석을 멈췄습니다.", "stopped": True})
                        return
                    if piece:
                        out.append(piece)
                        if len(out) % 20 == 0:
                            self._js("onEnrichProgress", jid, sum(map(len, out)), attempt)
                raw = "".join(out)
                try:
                    data = parse_json(raw)
                except ValueError as e:
                    errs = [f"(최상위): JSON을 읽지 못했습니다 — {e}"]
                else:
                    merged, errs = explain_schema.merge_enrich(analysis, data, n)
                    if not errs:
                        self._enrich_cache_put(d, lv, analysis, explain_schema.enrich_part(merged))
                        self._js("onEnrichDone", jid, {"data": self._view(d, merged, lv), "retried": attempt > 0})
                        return
                msgs = msgs[:1] + [{"role": "assistant", "content": raw[:10000]},
                                   {"role": "user", "content": explain_enrich_prompt.retry(errs)}]
            self._js("onEnrichError", jid, {"message": "AI가 낸 복잡도·응용 분석이 형식 검사를 두 번 통과하지 못했습니다.", "errors": errs[:20]})
        except Exception as e:  # noqa: BLE001
            self._js("onEnrichError", jid, {"message": f"복잡도·응용 분석 중 오류 — {e}"})
        finally:
            self._stops.pop(jid, None)

    @staticmethod
    def _explain_ok_doc(d):
        if not d:
            return "문서가 없습니다."
        if d["kind"] == "ladder" or (d["lang"] or "").lower() not in ("python", "py"):
            return "AI 코드 해설은 지금은 Python 코드만 지원합니다."
        if not d["content"].strip():
            return "코드가 비어 있습니다."
        return ""

    def explain_start(self, jid, doc_id, level, force=False, code=None):
        """[해설]: fixture·캐시에 있으면 바로 돌려주고, 없으면(또는 force) AI 분석을 스레드로 시작한다.
        진행·결과는 onExplainProgress(jid, 받은 글자 수, 시도) → onExplainDone(jid, {source, data}) / onExplainError(jid, {message, errors})"""
        d = self._doc_code(doc_id, code)
        bad = self._explain_ok_doc(d)
        if bad:
            return {"error": bad}
        if not force:
            r = self.explain_get(doc_id, level, code)
            if r.get("data") or r.get("error"):
                return r
        self._stops[jid] = False
        threading.Thread(target=self._run_explain, args=(jid, d, explain_schema.level_of(level) or "beginner"), daemon=True).start()
        return {"started": True}

    def _run_explain(self, jid, d, lv):
        """AI 분석 → 검증 → 실패하면 검증 오류를 AI에 알려 1회 재시도 → 캐시"""
        code = d["content"]
        n = len(code.split("\n"))
        blocks = explain_schema.control_blocks(code) if d.get("lang") == "python" else []   # 반복문·조건문은 빠짐없이 청크로
        msgs = [{"role": "user", "content": explain_prompt.user(d["title"], numbered(code, 1, len(code.rstrip().split("\n"))), blocks)}]   # 끝 빈 줄은 빼고
        errs, best = [], None
        try:
            cfg = load_cfg()
            for attempt in range(2):
                out = []
                for piece in stream_ai(cfg, explain_prompt.system(lv), msgs, json_mode=True, temperature=0.2):
                    if self._stops.get(jid):
                        self._js("onExplainError", jid, {"message": "분석을 멈췄습니다.", "stopped": True})
                        return
                    if piece:
                        out.append(piece)
                        if len(out) % 20 == 0:
                            self._js("onExplainProgress", jid, sum(map(len, out)), attempt)
                raw = "".join(out)
                norm = None
                try:
                    data = parse_json(raw)
                except ValueError as e:
                    errs = [f"(최상위): JSON을 읽지 못했습니다 — {e}"]
                else:
                    if isinstance(data, dict):
                        data["level"] = lv                       # 요청한 레벨로 고정
                        for c in data.get("chunks") or []:      # 복잡도·응용은 이번 단계에서 만들지 않음
                            if isinstance(c, dict):
                                c["complexity"] = c["application"] = None
                    norm, errs = explain_schema.validate(data, n, code.split("\n"))
                    if not errs and blocks and attempt == 0:
                        errs = explain_schema.coverage_errors(norm, code)   # 빠진 반복문·조건문이 있으면 한 번 더 시킴
                        if errs:
                            best, norm = norm, None
                if norm is None and attempt == 1 and best:   # 두 번째가 형식 검사에 실패하면 첫 번째(형식은 통과)를 씀
                    norm = best
                if norm is not None:
                    added = 0
                    if blocks:                                    # 그래도 빠진 곳은 코드 문장으로 풀이한 태그를 붙임 (확신도 low)
                        norm, added = explain_schema.add_control_chunks(norm, code)
                    self._explain_cache_put(explain_schema.cache_key(code, lv, EXPLAIN_PROMPT_VERSION), d["id"], lv, norm)
                    self._js("onExplainDone", jid, {"source": "ai", "data": self._view(d, norm, lv), "retried": attempt > 0, "autoCtrl": added})
                    return
                msgs = msgs[:1] + [{"role": "assistant", "content": raw[:8000]},
                                   {"role": "user", "content": explain_prompt.retry(errs)}]
            self._js("onExplainError", jid, {"message": "AI가 낸 분석이 형식 검사를 두 번 통과하지 못했습니다.", "errors": errs[:20]})
        except Exception as e:  # noqa: BLE001  (AI 연결 오류 등)
            self._js("onExplainError", jid, {"message": f"AI 분석 중 오류 — {e}"})
        finally:
            self._stops.pop(jid, None)

    def reload_from_disk(self, doc_id, force=False):
        """원본 파일을 다시 읽어 문서 내용을 바꾼다 (다른 에디터에서 고친 것 반영).
        앱에서 고치고 원본에 저장하지 않은 내용이 있으면 force 없이는 {local: True}로 확인을 받는다."""
        d = self._doc(doc_id)
        if not d:
            return {"error": "문서가 없습니다."}
        meta = json.loads(d["meta"] or "{}")
        if meta.get("pdf"):
            return {"error": "PDF에서 가져온 래더는 다시 읽을 원본 코드 파일이 없습니다."}
        if meta.get("github"):
            return {"error": "GitHub에서 받은 파일입니다 — 최신 내용은 [GitHub]에서 저장소를 다시 받으세요."}
        if not d["path"]:
            return {"error": "붙여넣은 코드라 원본 파일이 없습니다."}
        p = Path(d["path"])
        if not p.is_file():
            return {"error": f"원본 파일이 없습니다 (옮기거나 지웠을 수 있음)\n{p}"}
        raw = p.read_bytes()
        try:
            if meta.get("ipynb"):
                text, upd = ipynb_to_text(raw), {"orig_hash": hashlib.sha1(raw).hexdigest()}
            elif meta.get("office"):                          # 엑셀·워드는 다시 풀어 읽기만 (앱 안에서 고칠 수 없음)
                text, upd = office_read.office_text(p), {"orig_hash": hashlib.sha1(raw).hexdigest()}
                force = True
            elif d["kind"] == "ladder" and meta.get("csv"):
                text, cm = ladder.read_gx_csv(p)
                upd = {"csv": cm, "orig_hash": hashlib.sha1(raw).hexdigest()}
            else:
                text, upd = read_text(p), file_meta(p)
        except Exception as e:
            return {"error": f"원본을 읽지 못했습니다 — {type(e).__name__}: {e}"}
        text = text.replace("\r\n", "\n")
        h, th = meta.get("orig_hash"), meta.get("text_hash")
        if not force and d["content"] != text:
            # 앱에서 고친 게 원본에 안 들어갔으면(마지막으로 읽거나 저장한 내용과 다름) 다시 읽을 때 사라지므로 확인
            if th:
                local = text_hash(d["content"]) != th
            elif h:                                  # 예전에 연 문서: 원본 형식으로 만들어 비교
                mine = self._render_for_disk_safe(d, meta)
                local = mine is None or (hashlib.sha1(mine).hexdigest() != h and mine != raw)
            else:
                local = False
            if local:
                return {"local": True, "path": str(p), "disk_changed": bool(h) and hashlib.sha1(raw).hexdigest() != h}
        upd["text_hash"] = text_hash(text)
        old = d["content"].split("\n")
        new = text.split("\n")
        added = removed = 0
        first = None
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if tag != "equal":
                removed += i2 - i1
                added += j2 - j1
                first = first or j1 + 1
        meta.update(upd)
        with db() as c:
            c.execute("UPDATE docs SET content=?, meta=?, updated=? WHERE id=?", (text, json.dumps(meta, ensure_ascii=False), time.time(), doc_id))
        return {"ok": True, "path": str(p), "same": first is None, "added": added, "removed": removed, "first": min(first or 1, len(new))}

    def _render_for_disk_safe(self, d, meta):
        try:
            return self._render_for_disk(d, meta)
        except Exception:                 # 원본 인코딩으로 못 쓰는 글자 등
            return None

    def save_to_original(self, doc_id, force=False):
        d = self._doc(doc_id)
        meta = json.loads(d["meta"] or "{}")
        st = self.doc_status(doc_id)
        if not st["can"]:
            return {"error": st["reason"]}
        if st.get("external") and not force:
            return {"conflict": True, "path": st["path"]}
        p = Path(d["path"])
        try:
            data = self._render_for_disk(d, meta)
        except UnicodeEncodeError:
            return {"error": f"원본 인코딩({meta.get('enc')})으로 쓸 수 없는 글자가 있습니다 — [파일로 저장]으로 UTF-8 저장하세요"}
        backup = None
        if p.exists() and load_cfg().get("save_backup", "first") != "off":     # 설정에서 끌 수 있음
            bak = p.with_name(p.name + ".bak")
            if not bak.exists():                      # 처음 저장할 때 한 번만, 손대기 전 원본을 보관 (이미 있으면 그게 최초 원본)
                try:
                    shutil.copy2(p, bak)
                except OSError as e:                  # 백업을 못 만들면 덮어쓰지 않는다
                    return {"error": f"원본 백업(.bak)을 만들지 못해 저장하지 않았습니다 — {e}"}
                backup = str(bak)
        tmp = p.with_name(p.name + ".tmp-codetutor")
        try:
            tmp.write_bytes(data)
            tmp.replace(p)                            # 다 쓴 뒤에 바꿔치기 → 중간에 실패해도 원본은 그대로
        except OSError as e:
            try:
                if tmp.is_file():
                    tmp.unlink()
            except OSError:
                pass
            return {"error": f"파일에 쓰지 못했습니다 (원본은 그대로입니다) — {e}"}
        meta["orig_hash"] = hashlib.sha1(data).hexdigest()
        meta["text_hash"] = text_hash(d["content"])
        with db() as c:
            c.execute("UPDATE docs SET meta=?, updated=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), time.time(), doc_id))
        return {"ok": True, "path": str(p), "backup": backup}

    def export_doc(self, doc_id):
        d = self._doc(doc_id)
        is_lad = d["kind"] == "ladder"
        meta = json.loads(d["meta"] or "{}")
        src = Path(d["path"]) if d["path"] else None
        from_pdf = bool(meta.get("pdf"))
        if from_pdf:
            src = None
        name = src.name if src else d["title"] + (".csv" if is_lad and not from_pdf else ".txt")
        office = meta.get("office")
        if office and src:                                 # 엑셀·워드: 읽어 낸 텍스트를 따로 저장 (원본 형식으로는 쓰지 않음)
            name = src.stem + (".md" if office == "docx" else ".txt")
        res = self._window.create_file_dialog(SAVE, directory=str(src.parent) if src else "", save_filename=name)
        if not res:
            return None
        out = res if isinstance(res, str) else res[0]
        if office:
            if office_read.kind(out) or Path(out).suffix.lower() in office_read.OLD:
                return {"error": "엑셀·워드 형식으로는 저장할 수 없습니다 — 읽어 낸 내용은 .txt·.md 같은 텍스트로 저장됩니다."}
            with open(out, "w", encoding="utf-8", newline="") as f:
                f.write(d["content"])
            return out                                     # 원본(엑셀·워드)과의 연결은 그대로
        if is_lad and out.lower().endswith(".csv"):
            ladder.write_gx_csv(d["content"], out, meta.get("csv"))
        elif out.lower().endswith(".ipynb"):
            orig = src.read_bytes() if meta.get("ipynb") and src and src.exists() else None
            Path(out).write_bytes(text_to_ipynb(d["content"], orig))
        else:
            with open(out, "w", encoding="utf-8", newline="") as f:
                f.write(d["content"])
        if not from_pdf:
            if meta.get("ipynb") != out.lower().endswith(".ipynb"):   # .ipynb ↔ .py로 바꿔 저장했으면 형식도 따라감
                meta["ipynb"] = out.lower().endswith(".ipynb")
                meta.update(enc="utf-8", nl="\n")
            elif not meta.get("ipynb") and not (is_lad and out.lower().endswith(".csv")):
                meta.update(enc="utf-8", nl="\n")             # 위에서 UTF-8·LF로 썼음
            # 이제 이 파일이 원본 — 새로고침·원본에 저장이 새 파일 기준으로 비교하도록
            meta["orig_hash"] = hashlib.sha1(Path(out).read_bytes()).hexdigest()
            meta["text_hash"] = text_hash(d["content"])
            with db() as c:
                c.execute("UPDATE docs SET path=?, meta=?, updated=? WHERE id=?", (out, json.dumps(meta, ensure_ascii=False), time.time(), doc_id))
        return out

    @staticmethod
    def annot_key(ln, text):
        return f"{int(ln)}|{' '.join(str(text).split())}"

    def _save_meta(self, doc_id, meta, content=None):
        with db() as c:
            if content is None:
                c.execute("UPDATE docs SET meta=?, updated=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), time.time(), doc_id))
            else:
                c.execute("UPDATE docs SET meta=?, content=?, updated=? WHERE id=?",
                          (json.dumps(meta, ensure_ascii=False), content, time.time(), doc_id))

    def annotate(self, doc_id, items):
        """AI 주석 적용. 되돌릴 수 있게 '무엇이 바뀌었는지'를 기록한다 (줄 번호가 밀려도 내용으로 찾아 되돌림)."""
        d = self._doc(doc_id)
        meta = json.loads(d["meta"] or "{}")
        annots = meta.setdefault("annots", {})
        lines = d["content"].split("\n")
        for ln, text in sorted(items, key=lambda x: -int(x[0])):
            key = self.annot_key(ln, text)
            i = int(ln) - 1
            if key in annots or not 0 <= i < len(lines):
                continue
            text = " ".join(str(text).split())
            orig = lines[i]
            if d["kind"] == "ladder":
                new = [ladder.set_note(orig, text)]
            else:
                new = comment_lines(orig, text, d["lang"])
            if new == [orig]:
                continue
            if len(new) == 2:                                   # 줄 위에 주석 줄을 새로 넣음
                rec = {"type": "insert", "line": i + 1, "text": new[0], "orig": orig}
            elif orig.strip() and new[0].startswith(orig.rstrip()) and d["kind"] != "ladder":
                rec = {"type": "suffix", "line": i + 1, "suffix": new[0][len(orig.rstrip()):], "orig": orig}
            else:                                               # 빈 줄에 넣음 / 래더 노트 교체
                rec = {"type": "replace", "line": i + 1, "orig": orig, "new": new[0]}
            lines[i:i + 1] = new
            annots[key] = rec
        content = "\n".join(lines)
        self._save_meta(doc_id, meta, content)
        return {"content": content, "annots": list(annots)}

    def unannotate(self, doc_id, keys):
        """적용했던 AI 주석 되돌리기. 그 사이 다른 줄이 추가·삭제돼도 내용으로 찾아서 되돌린다."""
        d = self._doc(doc_id)
        meta = json.loads(d["meta"] or "{}")
        annots = meta.setdefault("annots", {})
        lines = d["content"].split("\n")
        failed, done = [], []

        def nearest(cands, line):
            return min(cands, key=lambda j: abs(j - (line - 1))) if cands else None

        for key in sorted(keys, key=lambda k: -annots.get(k, {}).get("line", 0)):
            rec = annots.get(key)
            if not rec:
                continue
            if rec["type"] == "suffix":
                j = nearest([j for j, l in enumerate(lines) if rec["suffix"] in l], rec["line"])
                if j is not None:
                    k = lines[j].rfind(rec["suffix"])
                    lines[j] = lines[j][:k] + lines[j][k + len(rec["suffix"]):]
            elif rec["type"] == "insert":
                j = nearest([j for j, l in enumerate(lines) if l == rec["text"]], rec["line"])
                if j is not None:
                    del lines[j]
            else:
                j = nearest([j for j, l in enumerate(lines) if l == rec["new"]], rec["line"])
                if j is not None:
                    lines[j] = rec["orig"]
            if j is None:
                failed.append(key)        # 직접 고쳐서 주석이 더 이상 그대로 남아 있지 않음
            else:
                done.append(key)
            annots.pop(key, None)
        content = "\n".join(lines)
        self._save_meta(doc_id, meta, content)
        return {"content": content, "annots": list(annots), "failed": failed, "done": done}

    # 질문/답변
    def ask(self, qid, doc_id, question, level, parent_id=None, focus=None, plc=None, page=None, sel=None, hint=None, sim=None, mode=None, code=None):
        """mode: None(일반 대화) | "explain"(해설 화면에서 한 질문 — 해설 답변 원칙을 덧붙임) | "trace_error"(실행 추적 오류 해설)
        code: 화면에 보이는 코드 — 주면 AI에 이 코드로 줄 번호를 매겨 보낸다 (해설 작업본 등으로 DB 내용과 다를 때 줄 번호가 어긋나지 않게)"""
        self._stops[qid] = False
        threading.Thread(target=self._run_ask, args=(qid, doc_id, question, level, parent_id, focus, plc, page, sel, hint, sim, mode, code),
                         daemon=True).start()
        return qid

    def stop(self, qid):
        self._stops[qid] = True
        self.ai_wait_cancel()          # 서버 붐빔으로 기다리는 중이었으면 그것도 그만
        return True

    def ai_wait_cancel(self, key=None):
        """서버 붐빔 재시도 그만두기 (key 없으면 기다리는 것 모두)"""
        for k, w in list(WAITS.items()):
            if key in (None, k):
                w["cancel"] = True
        return True

    def _run_ask(self, qid, doc_id, question, level, parent_id, focus, plc, page=None, sel=None, hint=None, sim=None, mode=None, code=None):
        asked_focus = focus             # 학생이 정한 범위 (아래에서 로컬 모델용으로 추정해 채우기 전) — 질문 기록 꼬리표용
        try:
            cfg = load_cfg()
            d = self._doc_code(doc_id, code if isinstance(code, str) else None)   # 화면에 보이는 코드로 (줄 번호가 화면과 같게)
            with db() as c:
                rows = {r["id"]: dict(r) for r in c.execute("SELECT * FROM qa WHERE doc_id=?", (doc_id,))}
            cats = sorted({r["category"] for r in rows.values() if r["category"]})
            chain, cur = [], rows.get(parent_id)
            while cur:
                chain.insert(0, cur)
                cur = rows.get(cur["parent_id"])
            system = (f"당신은 프로그래밍을 공부하는 학생이 코드를 이해하도록 돕는 한국어 코드 튜터입니다.\n"
                      f"학생 수준({level}): {LEVELS.get(level, LEVELS['초급'])}\n"
                      + (PLC_NOTE if d["kind"] == "ladder" else "")
                      + ((PDF_VEC_NOTE if json.loads(d["meta"] or "{}").get("pdf", {}).get("source") == "vector" else PDF_NOTE)
                         if d["lang"] == "ladder-pdf" else "")
                      + RULES.replace("{cats}", ", ".join(cats) or "(없음)")
                      + (explain_prompt.CHAT if mode == "explain" else TRACE_ERROR if mode == "trace_error" else "")
                      + f"\n\n코드 제목: {d['title']}\n언어: {d['lang'] or '자동'}\n")
            local = is_local(cfg)
            msgs = []
            for a in chain[-2:] if local else chain[-6:]:     # 로컬은 이전 대화를 짧게
                msgs += [{"role": "user", "content": a["question"]},
                         {"role": "assistant", "content": a["answer"][:1500] if local else a["answer"]}]
            q = question
            if focus:
                q = f"[질문 대상 범위: L{focus[0]}-L{focus[1]}]\n{q}"
            if sel:
                q = f"[학생이 드래그로 선택한 코드 — 이 부분에 대한 질문입니다]\n```\n{sel[:4000]}\n```\n{q}"
            if hint:   # 화면에는 안 보이고 AI에게만 주는 참고 정보 (라이브러리 시그니처 등)
                q += f"\n\n[참고 정보 — 탐색 결과]\n{hint[:3000]}"
            if plc:
                q += "\n\n[현재 PLC 실측값] " + ", ".join(f"{k}={v}" for k, v in plc.items())
            if sim:
                q += ("\n\n[래더 시뮬레이터 현재 상태 — 실제 PLC가 아니라 학생이 입력을 바꿔 보며 실험 중인 값. "
                      "T0.v, C0.v처럼 .v가 붙은 것은 타이머·카운터 현재값] " + ", ".join(f"{k}={v}" for k, v in sim.items()))
            user = {"role": "user", "content": q}
            img = page_png(doc_id, page) if page else None
            if img and img.exists():
                user["content"] += f"\n\n[첨부: 원본 래더 PDF {page}페이지 이미지]"
                user["images"] = [base64.b64encode(img.read_bytes()).decode()]
            msgs.append(user)
            if not focus and local:            # 범위를 안 정했으면 질문에 나온 이름 둘레, 없으면 맨 앞부터
                ln = anchor_line(d["content"], f"{question}\n{sel or ''}") or 1
                focus = [ln, ln]
            listing, win = fit_code(cfg, d, len(system) + sum(len(m["content"]) for m in msgs), focus, 3072)
            system += listing
            self._js("onAiScope", scope_note(win))

            parts, buf, last = [], [], time.time()
            for piece in stream_ai(cfg, system, msgs):
                if self._stops.get(qid):
                    parts.append("\n\n(중단됨)")
                    buf.append("\n\n(중단됨)")
                    break
                if not piece:
                    continue
                parts.append(piece)
                buf.append(piece)
                if time.time() - last > 0.05:
                    self._js("onChunk", qid, "".join(buf))
                    buf, last = [], time.time()
            if buf:
                self._js("onChunk", qid, "".join(buf))
            full = "".join(parts)
            m = None
            for m in CAT_RE.finditer(full):
                pass
            if m:
                category, answer = m.group(1).strip(" *`_"), (full[:m.start()] + full[m.end():]).strip()
            else:
                category, answer = "기타", full.strip()
            title, tm = "", None
            for tm in TITLE_RE.finditer(answer):
                pass
            if tm:
                title, answer = tm.group(1).strip(" *`_\"'")[:60], (answer[:tm.start()] + answer[tm.end():]).strip()
            parent_scope = None
            if parent_id in rows and rows[parent_id].get("scope"):
                try:
                    parent_scope = json.loads(rows[parent_id]["scope"]) or None
                except ValueError:
                    pass
            scope = qa_scope(d, asked_focus, sel, parent_scope)
            qa = {"id": qid, "doc_id": doc_id, "parent_id": parent_id, "level": level, "category": category,
                  "question": question, "answer": answer, "focus": focus, "sel": sel or None, "created": time.time(),
                  "title": title or None, "scope": scope}
            with db() as c:
                c.execute("INSERT INTO qa(id,doc_id,parent_id,level,category,question,answer,focus,created,sel,title,scope) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          (qid, doc_id, parent_id, level, category, question, answer,
                           json.dumps(focus) if focus else None, qa["created"], sel or None, title or None,
                           json.dumps(scope or {}, ensure_ascii=False)))
            self._js("onDone", qa)
        except Exception as e:
            self._js("onError", qid, f"{type(e).__name__}: {e}")
        finally:
            self._stops.pop(qid, None)

    def delete_qa(self, qid):
        with db() as c:
            r = c.execute("SELECT parent_id FROM qa WHERE id=?", (qid,)).fetchone()
            if r:
                c.execute("UPDATE qa SET parent_id=? WHERE parent_id=?", (r["parent_id"], qid))
                c.execute("DELETE FROM qa WHERE id=?", (qid,))
                c.execute("DELETE FROM review WHERE src='qa' AND ref_id=?", (qid,))
        return True

    def set_category(self, qid, category):
        with db() as c:
            c.execute("UPDATE qa SET category=? WHERE id=?", (category.strip() or "기타", qid))
        return True

    # PDF
    def _import_pdf(self, p):
        try:
            import pdfplumber
            import pypdfium2
        except ImportError:
            return {"error": "pdfplumber/pypdfium2 미설치 — README의 실행 명령(--with pdfplumber --with pypdfium2)으로 실행하세요"}
        did, now = uuid.uuid4().hex, time.time()
        folder = PDF_DIR / did
        folder.mkdir(parents=True, exist_ok=True)
        texts, vec = [], {}
        with pdfplumber.open(str(p)) as pdf:
            n = len(pdf.pages)
            for i, pg in enumerate(pdf.pages, 1):
                t = pg.extract_text() or ""
                texts.append(t)
                (folder / f"p{i}.txt").write_text(t, encoding="utf-8")
                try:
                    data = ladder_pdf.parse_page(pg)
                except Exception:
                    data = None
                if data and data["rungs"]:
                    vec[i] = data
        doc = pypdfium2.PdfDocument(str(p))
        for i in range(n):
            pg = doc[i]
            w, h = pg.get_size()
            pg.render(scale=2200 / max(w, h)).to_pil().save(str(folder / f"p{i + 1}.png"))
        doc.close()
        failed = []
        if vec:
            source, content = "vector", ""
            for i in range(1, n + 1):
                if i in vec:
                    lines = ladder.rung_json_to_il(i, vec[i])
                else:
                    failed.append(i)
                    lines = [f"// [p{i} s- y0-0] 도면을 해석하지 못한 페이지 — 래더가 있는 페이지면 'AI로 판독' 사용"]
                content = ladder.set_page_block(content, i, lines)
        else:
            content = ladder.il_from_text("\n".join(texts)) or ""
            source = "text" if content else "vision"
        meta = {"pdf": {"pages": n, "source": source, "file": str(p)}}
        with db() as c:
            c.execute("INSERT INTO docs VALUES(?,?,?,?,?,?,?,?,?)",
                      (did, p.stem, "ladder", "ladder-pdf", content, str(p), json.dumps(meta, ensure_ascii=False), now, now))
        return {"id": did, "source": source, "pages": n, "vector_pages": len(vec), "failed": failed}

    def get_page(self, doc_id, n):
        f = page_png(doc_id, int(n))
        return "data:image/png;base64," + base64.b64encode(f.read_bytes()).decode() if f.exists() else ""

    def transcribe_pdf(self, doc_id, pages=None):
        d = self._doc(doc_id)
        total = json.loads(d["meta"] or "{}").get("pdf", {}).get("pages", 0)
        todo = [int(x) for x in pages] if pages else list(range(1, total + 1))
        threading.Thread(target=self._run_transcribe, args=(doc_id, todo, total), daemon=True).start()
        return len(todo)

    def _run_transcribe(self, doc_id, todo, total):
        cfg = load_cfg()
        vp, vm = vision_target(cfg)
        failed = []
        for k, n in enumerate(todo, 1):
            self._js("onPdfProgress", doc_id, f"{vm}로 {n}페이지 판독 중… ({k}/{len(todo)})")
            img = base64.b64encode(page_png(doc_id, n).read_bytes()).decode()
            txt_f = PDF_DIR / doc_id / f"p{n}.txt"
            layer = txt_f.read_text(encoding="utf-8")[:4000] if txt_f.exists() else ""
            msg = {"role": "user", "images": [img],
                   "content": f"페이지 {n}/{total}.\nPDF 텍스트 레이어(디바이스명·코멘트 철자 참고용):\n{layer or '(없음)'}"}
            data, err = None, ""
            for attempt in range(2):
                try:
                    out = "".join(stream_ai(cfg, VISION_SYSTEM, [msg], provider=vp, model=vm, json_mode=True))
                    data = parse_json(out)
                    break
                except Exception as e:
                    err = f"{type(e).__name__}: {e}"
                    msg = {**msg, "content": msg["content"] + "\n\n주의: 설명 없이 형식에 맞는 JSON 객체 하나만 출력하세요."}
            if data is None:
                failed.append(n)
                self._js("onPdfProgress", doc_id, f"{n}페이지 실패 — {err}")
                lines = [f"// [p{n} s- y0-0] 판독 실패 — 이 페이지 다시 변환 필요 ({err[:120]})"]
            else:
                lines = ladder.rung_json_to_il(n, data)
            content = ladder.set_page_block(self._doc(doc_id)["content"], n, lines)
            self.save_doc(doc_id, content)
            self._js("onPdfPage", doc_id, content)
        msg = f"변환 완료 — {len(todo) - len(failed)}/{len(todo)}페이지" + (f", 실패: {failed}" if failed else "")
        self._js("onPdfDone", doc_id, msg, not failed)


    # ---------- 실행 추적 (파이썬) ----------
    def _trace_python(self, d=None):
        """학생 코드를 실행할 파이썬 → (경로, 화면용 이름). 고르는 순서는 _trace_env"""
        e = self._trace_env(d)
        return e["python"], e["label"]

    def _mv_envs(self):
        """ModViz에 등록한 탐색 환경 [(env, 지금 선택된 것인지)] — 파이썬이 없어진 것은 뺌"""
        try:
            r = self._mv.env_list()
        except Exception:  # noqa: BLE001  (시험용 Api 등 ModViz 엔진이 없을 때)
            return []
        if not r.get("ok"):
            return []
        act = r["data"]["active"]
        return [(e, e["id"] == act) for e in r["data"]["envs"]
                if not e.get("builtin") and e.get("python") and Path(e["python"]).is_file()]

    @staticmethod
    def _near_venv(d):
        """원본 파일 폴더에서 위로 올라가며 가상환경(.venv·venv 등, pyvenv.cfg)을 찾음 → {python, venv, root} | None"""
        if not d or not d.get("path"):
            return None
        meta = json.loads(d.get("meta") or "{}")
        if meta.get("github") or meta.get("pdf"):              # GitHub 사본은 앱 data 폴더 안 → 앱 환경을 잘못 집지 않게
            return None
        cur = Path(d["path"]).parent
        for _ in range(12):
            if not cur.is_dir():
                break
            for n in (".venv", "venv", "env", ".env"):
                v = cur / n
                for c in (v / "Scripts" / "python.exe", v / "bin" / "python3", v / "bin" / "python"):
                    if (v / "pyvenv.cfg").is_file() and c.is_file():
                        return {"python": str(c), "venv": str(v), "root": str(cur)}
            if cur.parent == cur:
                break
            cur = cur.parent
        return None

    @staticmethod
    def _venv_version(venv):
        cfg = modviz.read_pyvenv_cfg(Path(venv))
        return cfg.get("version_info") or cfg.get("version") or ""

    def _trace_env(self, d=None):
        """실행 환경 고르기: ① 이 문서에 직접 고른 환경 ② 원본 파일 옆(위 폴더 포함) 가상환경
        ③ ModViz에서 선택한 탐색 환경 ④ Code Tutor 앱 환경.  → {python, label, name, why, source, choice}"""
        meta = json.loads((d or {}).get("meta") or "{}")
        app_env = {"python": sys.executable, "name": "Code Tutor 앱 환경", "source": "app",
                   "why": "앱에 딸린 파이썬 — 앱에 필요한 패키지만 있습니다"}
        pick, note = meta.get("trace_env"), ""
        if pick == "app":
            e = {**app_env, "why": "이 코드에 직접 고른 환경"}
        elif isinstance(pick, str) and pick.startswith("mv:"):
            e = next(({"python": x["python"], "name": x["name"], "source": "mv", "why": "이 코드에 직접 고른 환경"}
                      for x, _ in self._mv_envs() if x["id"] == pick[3:]), None)
            note = "" if e else "직접 골랐던 환경을 찾을 수 없어 자동으로 골랐습니다"
        elif isinstance(pick, str) and pick.startswith("py:"):
            py = Path(pick[3:])
            e = {"python": str(py), "name": self._env_name(py), "source": "path", "why": "이 코드에 직접 고른 환경"} if py.is_file() else None
            note = "" if e else f"직접 골랐던 환경을 찾을 수 없어 자동으로 골랐습니다 ({py})"
        else:
            e = None
        if e is None:
            near = self._near_venv(d)
            if near:
                e = {"python": near["python"], "name": self._env_name(Path(near["python"])), "source": "near",
                     "why": f"원본 파일 근처의 가상환경 ({near['venv']})"}
            else:
                act = next((x for x, on in self._mv_envs() if on), None)
                e = ({"python": act["python"], "name": act["name"], "source": "mv", "why": "ModViz에서 선택한 탐색 환경"}
                     if act else app_env)
        e.update(choice=pick or "auto", note=note)
        e["label"] = e["name"]
        return e

    def _env_name(self, py):
        """python 경로 → '프로젝트/.venv · Python 3.11' (가상환경이면 프로젝트 폴더 이름)"""
        py = Path(py)
        venv = py.parent.parent if py.parent.name.lower() in ("scripts", "bin") else py.parent
        if (venv / "pyvenv.cfg").is_file():
            ver = self._venv_version(venv)
            base = f"{venv.parent.name}/{venv.name}" if venv.name.lower() in (".venv", "venv", "env", ".env") else venv.name
            return base + (f" · Python {ver}" if ver else "")
        return str(py)

    def trace_env_info(self, doc_id=None):
        """실행 추적 화면의 환경 고르기: 지금 쓰는 환경과 고를 수 있는 것들"""
        d = self._doc(doc_id) if doc_id else None
        cur = self._trace_env(d)
        near = self._near_venv(d)
        opts = [{"choice": "auto", "name": "자동", "desc": "파일 근처 가상환경 → ModViz 탐색 환경 → 앱 환경 순서로"}]
        if near:
            opts.append({"choice": "py:" + near["python"], "name": self._env_name(Path(near["python"])), "desc": "원본 파일 근처"})
        for x, on in self._mv_envs():
            if not near or Path(x["python"]) != Path(near["python"]):
                opts.append({"choice": "mv:" + x["id"], "name": x["name"], "desc": "ModViz 탐색 환경" + (" (선택됨)" if on else "")})
        opts.append({"choice": "app", "name": "Code Tutor 앱 환경", "desc": "앱에 필요한 패키지만 있음"})
        return {"current": {k: cur[k] for k in ("name", "why", "source", "choice", "note", "python")}, "options": opts,
                "canPick": bool(d)}

    def trace_env_set(self, doc_id, choice):
        """이 문서의 실행 환경을 정한다: auto | app | mv:<id> | py:<python 경로> | browse(폴더 고르기)"""
        d = self._doc(doc_id)
        if not d:
            return {"error": "문서가 없습니다."}
        if choice == "browse":
            res = self._window.create_file_dialog(FOLDER_DLG) if getattr(self, "_window", None) else None
            if not res:
                return {"cancelled": True}
            try:
                py, _venv, _root = modviz.find_interpreter(res if isinstance(res, str) else res[0])
            except ValueError as e:
                return {"error": str(e)}
            choice = "py:" + str(py)
        elif not (choice in ("auto", "app") or choice.startswith(("mv:", "py:"))):
            return {"error": "알 수 없는 환경입니다."}
        meta = json.loads(d["meta"] or "{}")
        if choice == "auto":
            meta.pop("trace_env", None)
        else:
            meta["trace_env"] = choice
        with db() as c:                                        # 문서 순서(updated)는 그대로
            c.execute("UPDATE docs SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), doc_id))
        return self.trace_env_info(doc_id)

    @staticmethod
    def _env_hint(err, name):
        """실행 오류가 '모듈 없음'이면 고치는 법 안내"""
        m = re.search(r"No module named '([^']+)'", err or "")
        if not m:
            return ""
        mod = m.group(1).split(".")[0]
        return (f"이 환경({name})에 '{mod}' 모듈이 없습니다 — [실행 환경]에서 이 프로젝트의 가상환경을 고르거나, "
                f"프로젝트 폴더에서 'uv sync'(또는 'uv pip install {mod}')로 설치하세요.")

    # 불러오는 데만 몇 초씩 걸리는 라이브러리 — 이걸 쓰는 코드는 실행 추적 시간 제한을 늘림
    HEAVY_RE = re.compile(r"^\s*(?:import|from)\s+(tensorflow|torch|torchvision|keras|sklearn|cv2|pandas|matplotlib|scipy|seaborn|"
                          r"transformers|ultralytics|statsmodels|plotly|openvino|onnxruntime|jax)\b", re.M)

    def _run_tracer(self, py, code, stdin="", max_steps=3000, cwd=None, timeout=10, isolated=False):
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if platform.system() == "Windows" else {}
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        req = json.dumps({"code": code, "stdin": stdin or "", "max_steps": max_steps}, ensure_ascii=False).encode("utf-8")
        cmd = [py] + (["-I"] if isolated else []) + [str(BASE / "tracer.py")]
        if not cwd:                                   # 붙여넣은 코드가 만드는 파일이 앱 폴더에 섞이지 않게
            cwd = Path(tempfile.gettempdir()) / "codetutor_run"
            cwd.mkdir(exist_ok=True)
        try:
            r = subprocess.run(cmd, input=req, capture_output=True, timeout=timeout, cwd=str(cwd), env=env, **flags)
        except subprocess.TimeoutExpired:
            heavy = sorted(set(self.HEAVY_RE.findall(code)))
            return {"steps": [], "stdout": "", "error": f"{timeout}초 안에 끝나지 않아 멈췄습니다 (무한 반복, 긴 대기, 장비 응답 대기일 수 있음"
                    + (f" — {', '.join(heavy)} 불러오기·데이터 내려받기가 오래 걸렸을 수도 있습니다" if heavy else "") + ")"}
        except OSError as e:
            return {"steps": [], "stdout": "", "error": f"파이썬을 실행하지 못했습니다: {py} — {e}"}
        try:
            return json.loads(r.stdout.decode("utf-8"))
        except Exception:
            err = r.stderr.decode("utf-8", "ignore").strip()[-800:]
            return {"steps": [], "stdout": "", "error": f"추적기 오류: {err or '출력 없음'}"}

    def trace_risks(self, code):
        return code_risks(code or "")

    def trace_run(self, code, stdin="", doc_id=None):
        d = self._doc(doc_id) if doc_id else None
        env = self._trace_env(d)
        py, env_name = env["python"], env["label"]
        cwd = None
        if d and d["path"] and Path(d["path"]).parent.is_dir():
            cwd = str(Path(d["path"]).parent)       # 상대 경로 파일을 읽는 코드도 그대로 동작하도록
        try:
            compile(code, "<code>", "exec")
        except SyntaxError:                      # Jupyter 노트북의 %·! 줄은 건너뛰고 실행 (줄 번호는 그대로)
            code = symbols._notebook_safe(code)
        res = self._run_tracer(py, code, stdin, 3000, cwd, timeout=90 if self.HEAVY_RE.search(code) else 10)
        res["python"] = env_name
        res["env"] = {k: env[k] for k in ("name", "why", "source", "choice", "note")}
        hint = self._env_hint(res.get("error"), env_name)
        if hint:
            res["hint"] = hint
        return res

    # ---------- 퀴즈 · 결과 예측 ----------
    @staticmethod
    def _quiz_row(r):
        q = dict(r)
        q["data"] = json.loads(q["data"] or "{}")
        q["focus"] = json.loads(q["focus"]) if q["focus"] else None
        return q

    def quiz_list(self, doc_id):
        with db() as c:
            rows = c.execute("SELECT * FROM quiz WHERE doc_id=? ORDER BY created", (doc_id,)).fetchall()
            revs = {r[0] for r in c.execute("SELECT ref_id FROM review WHERE src='quiz' AND doc_id=?", (doc_id,))}
        out = [self._quiz_row(r) for r in rows]
        for q in out:
            q["in_review"] = q["id"] in revs
        return out

    def quiz_make(self, doc_id, kind, level, focus=None, qtype="choice"):
        """kind: concept(개념 퀴즈) | predict(결과 예측). qtype: choice | short | mix (개념 퀴즈 형식)."""
        try:
            return self._quiz_make(doc_id, kind, level, focus, qtype)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def _quiz_make(self, doc_id, kind, level, focus, qtype):
        cfg = load_cfg()
        d = self._doc(doc_id)
        is_lad, lang = d["kind"] == "ladder", d["lang"] or ""
        if kind == "predict":
            fmt = "predict_ladder" if is_lad else ("predict_py" if lang == "python" else "predict_code")
        else:
            fmt = qtype if qtype in ("choice", "short") else random.choice(["choice", "choice", "short"])
        with db() as c:
            prev = [json.loads(r[0] or "{}").get("question", "")
                    for r in c.execute("SELECT data FROM quiz WHERE doc_id=? ORDER BY created DESC LIMIT 8", (doc_id,))]
        # 로컬 모델은 문맥을 넘으면 앞부분이 잘려 지시문이 사라지고 같은 글자를 되풀이하다 멈춘다 → 코드 일부만
        listing, win = fit_code(cfg, d, 7000, focus)
        if focus:
            range_note = f"문제 범위: L{focus[0]}-L{focus[1]} 부분에서 내세요 (필요하면 연결된 다른 부분도 참고).\n"
        elif win:
            range_note = f"아래에 보낸 L{win[0]}-L{win[1]} 부분에서 학생이 꼭 이해해야 할 핵심을 골라 내세요.\n"
        else:
            range_note = "코드 전체에서 학생이 꼭 이해해야 할 핵심 부분을 골라 내세요.\n"
        self._js("onAiScope", scope_note(win))
        system = (QUIZ_COMMON.format(level=level, level_desc=LEVELS.get(level, LEVELS["초급"]), range_note=range_note,
                                     prev=" / ".join(x[:80] for x in prev if x) or "(없음)")
                  + (PLC_NOTE if is_lad else "") + QUIZ_KINDS[fmt] + "\nJSON 객체 하나만 출력하세요."
                  + f"\n\n코드 제목: {d['title']}\n언어: {lang or '자동'}\n{listing}")
        msgs = [{"role": "user", "content": "이 코드로 문제를 하나 만들어 주세요."}]
        err, data = "", None
        for _ in range(3):
            try:
                out = "".join(stream_ai(cfg, system, msgs, json_mode=True))
            except RuntimeError as e:          # Ollama가 같은 토큰 반복으로 중단 등 → 처음부터 다시
                err, msgs = f"AI 응답 중단 ({e})", msgs[:1]
                continue
            try:
                data = parse_json(out)
                err = self._check_quiz(fmt, data, d)
            except Exception as e:
                err = f"JSON 형식 오류 ({e})"
            if not err:
                break
            msgs = msgs[:1] + [{"role": "assistant", "content": out[:6000]},
                               {"role": "user", "content": f"문제가 있습니다: {err}\n고쳐서 JSON 객체 하나만 다시 출력하세요."}]
        else:
            return {"error": f"AI가 올바른 문제를 만들지 못했습니다 — {err}"}
        data["fmt"] = fmt
        qid, now = uuid.uuid4().hex, time.time()
        with db() as c:
            c.execute("INSERT INTO quiz(id,doc_id,kind,level,focus,data,created) VALUES(?,?,?,?,?,?,?)",
                      (qid, doc_id, kind, level, json.dumps(focus) if focus else None, json.dumps(data, ensure_ascii=False), now))
            r = c.execute("SELECT * FROM quiz WHERE id=?", (qid,)).fetchone()
        q = self._quiz_row(r)
        q["in_review"] = False
        return q

    def _check_quiz(self, fmt, data, d):
        """AI가 만든 문제를 검사·정리. 문제가 있으면 AI에게 돌려줄 설명을, 없으면 ''를 돌려준다."""
        if not isinstance(data, dict) or not str(data.get("question") or "").strip():
            return "question(문제)이 비어 있습니다"
        data["question"] = str(data["question"]).strip()
        n = d["content"].count("\n") + 1
        refs = []
        for r in data.get("refs") or []:
            try:
                a, b = (int(r[0]), int(r[-1])) if isinstance(r, (list, tuple)) else (int(r), int(r))
            except (TypeError, ValueError, IndexError):
                continue
            a, b = sorted((a, b))
            if 1 <= a <= n:
                refs.append([a, min(b, n)])
        data["refs"] = refs[:6]
        data["concept"] = str(data.get("concept") or "기타").strip()[:20]
        data["explanation"] = str(data.get("explanation") or "")
        if fmt == "choice":
            ch = [str(x).strip() for x in data.get("choices") or [] if str(x).strip()]
            if len(ch) < 2:
                return "choices(보기)가 2개 이상 필요합니다"
            ans = data.get("answer")
            if isinstance(ans, str) and ans.strip() in ch:
                ans = ch.index(ans.strip())
            try:
                ans = int(ans)
            except (TypeError, ValueError):
                return "answer는 정답 보기의 번호(0부터)여야 합니다"
            if not 0 <= ans < len(ch):
                return f"answer 번호가 보기 범위(0~{len(ch) - 1})를 벗어났습니다"
            data["choices"], data["answer"] = ch, ans
        elif fmt in ("short", "predict_code"):
            if not str(data.get("answer") or "").strip():
                return "answer(모범 답안/정확한 출력)가 비어 있습니다"
            data["answer"] = str(data["answer"]).strip()
        elif fmt == "predict_py":
            prog = str(data.get("program") or "").strip("\n")
            if not prog.strip():
                return "program(실행할 프로그램)이 비어 있습니다"
            risks = code_risks(prog)
            if risks or re.search(r"\binput\s*\(", prog):
                return "금지된 기능을 썼습니다: " + ", ".join(risks or ["input()"])
            res = self._run_tracer(sys.executable, prog, "", 20000, None, 8, isolated=True)
            if res.get("error"):
                return f"프로그램을 실제로 실행하니 오류가 납니다: {res['error']}"
            outp = res.get("stdout", "")
            if not outp.strip():
                return "프로그램이 아무것도 출력하지 않습니다. print()로 결과를 출력하세요"
            if len(outp) > 1500 or outp.count("\n") > 12:
                return "출력이 너무 깁니다. 1~6줄로 줄이세요"
            data["program"], data["answer"], data["verified"] = prog, outp, True
        elif fmt == "predict_ladder":
            devs = set(ladder.devices(d["content"]))
            steps = []
            for st in data.get("steps") or []:
                if not isinstance(st, dict):
                    continue
                sets = {}
                for k, v in (st.get("set") or {}).items():
                    k = str(k).upper().strip()
                    if k.startswith("X") and k in devs:
                        sets[k] = 1 if v in (1, True, "1", "ON", "on") else 0
                try:
                    wait = max(0, min(600000, int(st.get("wait_ms") or 0)))
                except (TypeError, ValueError):
                    wait = 0
                if sets or wait:
                    steps.append({"set": sets, "wait_ms": wait, "desc": str(st.get("desc") or "").strip()})
            if not steps:
                xs = ", ".join(sorted(x for x in devs if x.startswith("X"))) or "(X 입력 없음)"
                return f"steps가 비었습니다. 이 코드에 있는 X 입력만 쓰세요: {xs}"
            ask = [str(x).upper().strip() for x in data.get("ask") or []]
            ask = [x for x in dict.fromkeys(ask) if x in devs and not x.startswith("X")][:3]
            if not ask:
                ys = ", ".join(sorted(x for x in devs if not x.startswith("X")))
                return f"ask에는 이 코드에 있는 Y/M/T/C 디바이스를 넣으세요: {ys}"
            data["steps"], data["ask"] = steps[:12], ask
        return ""

    def quiz_update(self, qid, data):
        """시뮬레이터가 계산한 래더 예측 문제의 정답 등을 저장."""
        with db() as c:
            c.execute("UPDATE quiz SET data=? WHERE id=?", (json.dumps(data, ensure_ascii=False), qid))
        return True

    def quiz_hint(self, qid, level=None):
        """새 힌트 하나를 만들어 문제 기록(data.hints: [{t, lv}])에 붙인다. 이미 준 힌트와 다른 관점으로, 정답은 말하지 않게.
        level: 화면 상단 난이도 — 힌트 설명의 쉬운 정도. 같은 난이도의 힌트끼리 순서를 센다."""
        try:
            with db() as c:
                r = c.execute("SELECT * FROM quiz WHERE id=?", (qid,)).fetchone()
            if not r:
                return {"error": "문제를 찾을 수 없습니다"}
            q = self._quiz_row(r)
            data, cfg, d = q["data"], load_cfg(), self._doc(q["doc_id"])
            level = level if level in HINT_LEVELS else (q.get("level") if q.get("level") in HINT_LEVELS else "초급")
            allh = [h if isinstance(h, dict) else {"t": h, "lv": ""} for h in data.get("hints") or []]
            hints = [h["t"] for h in allh if h["lv"] in (level, "")]       # 이 난이도에서 이미 준 힌트
            f = data.get("fmt")
            # AI에게만 보여 주는 정답 (힌트에 새지 않게 하려고)
            if f == "choice":
                ch = data.get("choices") or []
                ans = ch[data["answer"]] if isinstance(data.get("answer"), int) and data["answer"] < len(ch) else ""
                leak, exact = ans, False
                secret = f"정답 보기: {data.get('answer', 0) + 1 if isinstance(data.get('answer'), int) else ''}번 {ans}"
            elif f == "predict_ladder":
                leak, exact = "", False
                secret = "정답: " + ", ".join(f"{k}={'ON' if v else 'OFF'}" for k, v in (data.get("truth") or {}).items())
            else:
                exact = f in ("predict_py", "predict_code")
                leak = data.get("answer") if exact else ""
                secret = f"정답: {data.get('answer', '')}"
            angles = HINT_ANGLES.get(f) or HINT_ANGLES["predict" if f in ("predict_py", "predict_code") else "short"]
            angle = (angles[len(hints)] if len(hints) < len(angles)
                     else random.choice(angles) + " — 앞 힌트들과 다른 부분·다른 예로")
            user = (f"문제: {data.get('question', '')}\n"
                    + ("보기:\n" + "\n".join(f"{i + 1}. {c}" for i, c in enumerate(data.get("choices") or [])) + "\n" if data.get("choices") else "")
                    + (f"예제 프로그램:\n{data['program']}\n" if data.get("program") else "")
                    + (f"시나리오: {json.dumps(data.get('steps'), ensure_ascii=False)}\n물을 디바이스: {', '.join(data.get('ask') or [])}\n" if data.get("steps") else "")
                    + f"\n[학생에게 비밀] {secret}\n해설: {data.get('explanation', '')}\n\n"
                    + ("이미 준 힌트:\n" + "\n".join(f"{i + 1}. {h}" for i, h in enumerate(hints)) + "\n\n" if hints else "")
                    + f"{len(hints) + 1}번째 힌트를 주세요.\n이번 힌트의 관점: {angle}\n{HINT_STYLE[level]}")
            system = HINT_SYSTEM + f"\n학생 수준({level}): {HINT_LEVELS[level]}\n" + (PLC_NOTE if d and d["kind"] == "ladder" else "")
            if d:
                focus = q.get("focus") or next(iter(data.get("refs") or []), None)
                listing, win = fit_code(cfg, d, len(system) + len(user), focus, 1024)
                system += f"\n\n코드 제목: {d['title']}\n{listing}"
            msgs, hint, short = [{"role": "user", "content": user}], "", ""
            for _ in range(3):
                try:
                    out = "".join(stream_ai(cfg, system, msgs, json_mode=True, temperature=0.8))
                    hint = str(parse_json(out).get("hint") or "").strip()
                except Exception:          # 중단·JSON 오류 → 다시
                    hint = ""
                    continue
                hint = re.sub(r"\[\[(\d+)(?:\s*-\s*L?(\d+))?\]\]", lambda m: f"[[L{m[1]}" + (f"-{m[2]}]]" if m[2] else "]]"), hint)
                bad = ("힌트가 비어 있습니다" if not hint
                       else "힌트에 정답이 그대로 들어 있습니다" if hint_leaks(hint, leak, exact)
                       else "앞서 준 힌트와 거의 같습니다. 이번 관점에 맞춰 다른 내용으로"
                       if any(difflib.SequenceMatcher(None, hint, h).ratio() > 0.6 for h in hints)
                       else f"{level} 학생에게는 너무 짧습니다. {HINT_STYLE[level]}" if len(hint) < HINT_MIN.get(level, 0) else "")
                if not bad:
                    break
                msgs = msgs[:1] + [{"role": "assistant", "content": out[:3000]},
                                   {"role": "user", "content": f"{bad}. 정답을 말하지 않는 힌트로 다시 JSON 하나만 출력하세요."}]
                if bad.endswith(HINT_STYLE[level]):
                    short = hint       # 짧기만 한 힌트는 끝내 못 고치면 그대로 쓴다
                hint = ""
            hint = hint or short
            if not hint:
                return {"error": "AI가 힌트를 만들지 못했습니다. 다시 눌러 보세요."}
            # 그 사이 다른 힌트가 붙었을 수 있으니 최신 기록에 덧붙인다
            with db() as c:
                cur = json.loads(c.execute("SELECT data FROM quiz WHERE id=?", (qid,)).fetchone()[0] or "{}")
                cur["hints"] = (cur.get("hints") or []) + [{"t": hint, "lv": level}]
                c.execute("UPDATE quiz SET data=? WHERE id=?", (json.dumps(cur, ensure_ascii=False), qid))
            return {"hint": hint, "hints": cur["hints"]}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def quiz_ask(self, cid, qid, question, level=None, mine=None):
        """문제 카드 안에서 이어서 묻기. 답은 onQzChunk/onQzDone/onQzError(cid, …)로 흘려보내고 data.chat에 쌓는다.
        mine: 화면의 학생 답 {answer, correct, feedback} (복습 중에는 원래 기록과 다를 수 있어서)."""
        self._stops[cid] = False
        threading.Thread(target=self._run_quiz_ask, args=(cid, qid, question, level, mine), daemon=True).start()
        return cid

    def _run_quiz_ask(self, cid, qid, question, level, mine):
        try:
            with db() as c:
                r = c.execute("SELECT * FROM quiz WHERE id=?", (qid,)).fetchone()
            if not r:
                raise ValueError("문제를 찾을 수 없습니다")
            q = self._quiz_row(r)
            data, cfg, d = q["data"], load_cfg(), self._doc(q["doc_id"])
            level = level if level in LEVELS else "초급"
            mine = mine or {"answer": q.get("answer"), "correct": q.get("correct"), "feedback": q.get("feedback")}
            f, ans = data.get("fmt"), data.get("answer")
            if f == "choice" and isinstance(ans, int):
                ans = f"{ans + 1}번 {(data.get('choices') or [''] * (ans + 1))[ans]}"
                my = mine.get("answer")
                my = f"{int(my) + 1}번 {data['choices'][int(my)]}" if str(my).isdigit() and int(my) < len(data["choices"]) else my
            elif f == "predict_ladder":
                ans = ", ".join(f"{k}={'ON' if v else 'OFF'}" for k, v in (data.get("truth") or {}).items())
                my = mine.get("answer")
            else:
                my = mine.get("answer")
            hints = [h["t"] if isinstance(h, dict) else h for h in data.get("hints") or []]
            info = (f"[학생이 방금 푼 문제]\n문제: {data.get('question', '')}\n"
                    + ("보기:\n" + "\n".join(f"{i + 1}. {c}" for i, c in enumerate(data.get("choices") or [])) + "\n" if data.get("choices") else "")
                    + (f"예제 프로그램:\n{data['program']}\n" if data.get("program") else "")
                    + (f"시나리오: {json.dumps(data.get('steps'), ensure_ascii=False)}\n" if data.get("steps") else "")
                    + f"정답: {ans}\n해설: {data.get('explanation', '')}\n"
                    + f"학생 답: {my} ({'정답' if mine.get('correct') else '오답'})\n"
                    + (f"채점 피드백: {mine['feedback']}\n" if mine.get("feedback") else "")
                    + ("학생이 본 힌트: " + " / ".join(hints) + "\n" if hints else ""))
            system = (f"당신은 프로그래밍을 공부하는 학생이 코드를 이해하도록 돕는 한국어 코드 튜터입니다.\n"
                      f"학생 수준({level}): {LEVELS[level]}\n"
                      "학생은 아래 문제를 풀고 나서 그 문제에 대해 묻고 있습니다. 학생 답의 어디가 맞고 어디가 틀렸는지, "
                      "왜 그런 결과가 되는지 코드를 따라가며 설명하세요. 코드 위치는 [[L시작-끝]] 형식으로 표시하세요 (줄 번호는 코드 목록 왼쪽 번호 그대로).\n"
                      + (PLC_NOTE if d and d["kind"] == "ladder" else "") + "\n" + info)
            local = is_local(cfg)
            msgs = []
            for x in (data.get("chat") or [])[-2 if local else -6:]:
                msgs += [{"role": "user", "content": x["q"]}, {"role": "assistant", "content": x["a"][:1500] if local else x["a"]}]
            msgs.append({"role": "user", "content": question})
            if d:
                focus = q.get("focus") or next(iter(data.get("refs") or []), None)
                listing, win = fit_code(cfg, d, len(system) + sum(len(m["content"]) for m in msgs), focus, 3072)
                system += f"\n코드 제목: {d['title']}\n{listing}"
                self._js("onAiScope", scope_note(win))
            parts, buf, last = [], [], time.time()
            for piece in stream_ai(cfg, system, msgs):
                if self._stops.get(cid):
                    parts.append("\n\n(중단됨)")
                    buf.append("\n\n(중단됨)")
                    break
                if not piece:
                    continue
                parts.append(piece)
                buf.append(piece)
                if time.time() - last > 0.05:
                    self._js("onQzChunk", cid, "".join(buf))
                    buf, last = [], time.time()
            if buf:
                self._js("onQzChunk", cid, "".join(buf))
            item = {"q": question, "a": "".join(parts).strip(), "at": time.time()}
            with db() as c:       # 최신 기록에 덧붙인다 (그 사이 힌트 등이 붙었을 수 있음)
                cur = json.loads(c.execute("SELECT data FROM quiz WHERE id=?", (qid,)).fetchone()[0] or "{}")
                cur["chat"] = (cur.get("chat") or []) + [item]
                c.execute("UPDATE quiz SET data=? WHERE id=?", (json.dumps(cur, ensure_ascii=False), qid))
            self._js("onQzDone", cid, cur["chat"])
        except Exception as e:
            self._js("onQzError", cid, f"{type(e).__name__}: {e}")
        finally:
            self._stops.pop(cid, None)

    def quiz_chat_remove(self, qid, i):
        with db() as c:
            cur = json.loads(c.execute("SELECT data FROM quiz WHERE id=?", (qid,)).fetchone()[0] or "{}")
            ch = cur.get("chat") or []
            if 0 <= i < len(ch):
                ch.pop(i)
                c.execute("UPDATE quiz SET data=? WHERE id=?", (json.dumps(cur, ensure_ascii=False), qid))
        return ch

    def quiz_delete(self, qid):
        with db() as c:
            c.execute("DELETE FROM quiz WHERE id=?", (qid,))
            c.execute("DELETE FROM review WHERE src='quiz' AND ref_id=?", (qid,))
        return {"due_count": self.review_count()}

    def quiz_answer(self, qid, answer, correct=None, review=False):
        """학생 답 채점. correct를 주면(객관식·래더처럼 화면에서 채점) 그대로, 없으면 출력 비교 또는 AI 채점.
        review=True(복습 중)면 원래 문제 기록은 바꾸지 않는다."""
        try:
            with db() as c:
                r = c.execute("SELECT * FROM quiz WHERE id=?", (qid,)).fetchone()
            if not r:
                return {"error": "문제를 찾을 수 없습니다"}
            q = self._quiz_row(r)
            data, feedback = q["data"], ""
            if correct is None:
                if data.get("fmt") == "predict_py":
                    correct = norm_out(answer) == norm_out(data.get("answer", ""))
                else:
                    correct, feedback = self._grade(q, str(answer))
            correct = bool(correct)
            in_review = False
            if not review:
                with db() as c:
                    c.execute("UPDATE quiz SET answer=?, correct=?, feedback=?, answered=? WHERE id=?",
                              (answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False),
                               int(correct), feedback, time.time(), qid))
                if not correct:
                    self.review_add("quiz", qid)
                    in_review = True
            return {"correct": correct, "feedback": feedback, "in_review": in_review, "due_count": self.review_count()}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def _grade(self, q, answer):
        cfg = load_cfg()
        d = self._doc(q["doc_id"])
        data = q["data"]
        user = (f"문제: {data.get('question', '')}\n"
                + (f"예제 프로그램:\n{data['program']}\n" if data.get("program") else "")
                + f"모범 답안: {data.get('answer', '')}\n해설: {data.get('explanation', '')}\n\n학생 답: {answer}")
        system = GRADE_SYSTEM
        if d:
            focus = q.get("focus") or next(iter(data.get("refs") or []), None)
            listing, win = fit_code(cfg, d, len(GRADE_SYSTEM) + len(user), focus, 1024)
            system += f"\n\n코드 제목: {d['title']}\n{listing}"
        for i in range(2):
            try:
                out = "".join(stream_ai(cfg, system, [{"role": "user", "content": user}], json_mode=True))
                break
            except RuntimeError:            # 로컬 모델이 반복하다 중단 등 → 한 번 더
                if i:
                    raise
        res = parse_json(out)
        c = res.get("correct")
        if isinstance(c, str):
            c = c.strip().lower() in ("true", "1", "yes", "정답")
        return bool(c), str(res.get("feedback") or "")

    # ---------- 복습 노트 (간격 반복) ----------
    def review_add(self, src, ref_id):
        with db() as c:
            if src == "qa":
                r = c.execute("SELECT doc_id, question AS t FROM qa WHERE id=?", (ref_id,)).fetchone()
                title = r["t"] if r else ""
            else:
                r = c.execute("SELECT doc_id, data FROM quiz WHERE id=?", (ref_id,)).fetchone()
                title = json.loads(r["data"] or "{}").get("question", "") if r else ""
            if not r:
                return {"error": "항목을 찾을 수 없습니다"}
            now = time.time()
            c.execute("INSERT OR IGNORE INTO review(id,doc_id,src,ref_id,title,box,due,created,reps,lapses) "
                      "VALUES(?,?,?,?,?,0,?,?,0,0)",
                      (uuid.uuid4().hex, r["doc_id"], src, ref_id, title[:300], now + REVIEW_DAYS[0] * 86400, now))
        return {"ok": True, "due_count": self.review_count()}

    def review_remove_ref(self, src, ref_id):
        with db() as c:
            c.execute("DELETE FROM review WHERE src=? AND ref_id=?", (src, ref_id))
        return {"ok": True, "due_count": self.review_count()}

    def review_remove(self, rid):
        with db() as c:
            c.execute("DELETE FROM review WHERE id=?", (rid,))
        return {"ok": True, "due_count": self.review_count()}

    def review_count(self):
        with db() as c:
            return c.execute("SELECT COUNT(*) FROM review WHERE due<=?", (time.time(),)).fetchone()[0]

    def review_list(self):
        with db() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT r.*, d.title AS doc_title, d.kind AS doc_kind FROM review r "
                "LEFT JOIN docs d ON d.id=r.doc_id ORDER BY r.due")]
            for r in rows:
                if r["src"] == "qa":
                    x = c.execute("SELECT question, answer, focus, category, level FROM qa WHERE id=?", (r["ref_id"],)).fetchone()
                    if x:
                        r["qa"] = {**dict(x), "focus": json.loads(x["focus"]) if x["focus"] else None}
                else:
                    x = c.execute("SELECT * FROM quiz WHERE id=?", (r["ref_id"],)).fetchone()
                    if x:
                        r["quiz"] = self._quiz_row(x)
        rows = [r for r in rows if r.get("qa") or r.get("quiz")]
        boxes = [0] * (len(REVIEW_DAYS) + 1)
        for r in rows:
            boxes[min(r["box"], len(boxes) - 1)] += 1
        return {"items": rows, "now": time.time(), "boxes": boxes, "days": REVIEW_DAYS}

    def review_grade(self, rid, result):
        """result: again(모름·틀림 → 10분 뒤 다시) | hard(헷갈림 → 지금 간격의 절반) | good(기억남 → 다음 상자)"""
        now = time.time()
        with db() as c:
            r = c.execute("SELECT * FROM review WHERE id=?", (rid,)).fetchone()
            if not r:
                return {"error": "복습 항목이 없습니다"}
            box, lapses = r["box"], r["lapses"]
            days = REVIEW_DAYS[min(box, len(REVIEW_DAYS) - 1)]
            if result == "again":
                box, lapses, due = 0, lapses + 1, now + 10 * 60
            elif result == "hard":
                due = now + max(1, days / 2) * 86400
            else:
                due = now + days * 86400
                box = min(box + 1, len(REVIEW_DAYS))
            c.execute("UPDATE review SET box=?, due=?, last=?, reps=reps+1, lapses=? WHERE id=?", (box, due, now, lapses, rid))
        return {"box": box, "due": due, "due_count": self.review_count()}

    # 래더
    def ladder_parse(self, text):
        return {"rungs": ladder.rungs(text), "devices": ladder.devices(text)}

    # 설정
    def set_ui_zoom(self, pct):
        """앱 전체 글자·화면 배율 — WebView2 확대 배율(ZoomFactor)을 바꾼다 (모든 요소가 함께 커져 위치 계산이 어긋나지 않음)"""
        try:
            f = min(200, max(70, float(pct))) / 100
        except (TypeError, ValueError):
            return {"error": "배율 값이 올바르지 않습니다."}
        form = getattr(getattr(self, "_window", None), "native", None)
        wv = getattr(form, "webview", None)
        if wv is None:
            return {"error": "창이 아직 준비되지 않았습니다."}
        try:
            from System import Action  # pythonnet (pywebview Windows)
            form.Invoke(Action(lambda: setattr(wv, "ZoomFactor", f)))
        except Exception as e:  # noqa: BLE001
            return {"error": f"배율을 바꾸지 못했습니다 — {e}"}
        return {"ok": True, "zoom": round(f * 100)}

    def get_config(self):
        """화면용 설정 — API 키 값은 보내지 않고 저장 여부·출처·끝 4글자만."""
        c = load_cfg()
        for k in keystore.SECRETS:
            c[k] = ""
        c["secrets"] = keystore.status(c["openai_url"])
        c["keystore"] = keystore.available()
        c["ai_local"] = is_local(c)
        return c

    def set_config(self, cfg):
        """키 칸이 비어 있으면 기존 키 유지, 값이 있으면 자격 증명 관리자에 저장, <키>_clear면 삭제.
        키·주소·모델은 ModViz와 공유하는 곳에도 쓴다. key_url: 키를 지울 때 화면에 입력돼 있던 주소 (저장 안 함)."""
        cfg = dict(cfg or {})
        url = cfg.pop("key_url", None) or cfg.get("openai_url") or load_cfg()["openai_url"]
        try:
            for k in keystore.SECRETS:
                v, clear = cfg.pop(k, None), cfg.pop(k + "_clear", False)
                if clear:
                    keystore.delete(k, url)
                elif v and str(v).strip():
                    keystore.put(k, str(v), url)
        except Exception as e:
            return {"error": f"API 키를 저장하지 못했습니다 — {e}"}
        for k in ("secrets", "keystore", "ai_local"):
            cfg.pop(k, None)
        _write_cfg_file({**DEFAULT_CFG, **_read_cfg_file(), **cfg})
        try:
            _push_shared(cfg)
        except Exception as e:
            return {"error": f"ModViz와 공유하는 AI 설정을 저장하지 못했습니다 — {e}"}
        return self.get_config()

    def list_models(self, provider, cfg=None):
        """설정 창에 입력 중인 값(cfg)으로 제공자의 사용 가능 모델 목록을 받아온다. 키 칸이 비어 있으면 저장된 키 사용."""
        c = {**load_cfg(), **{k: v for k, v in (cfg or {}).items() if v or k not in keystore.SECRETS}}
        if provider == "openai" and not (cfg or {}).get("openai_key"):    # 입력 중인 주소에 맞는 저장된 키
            c["openai_key"] = keystore.get("openai_key", c["openai_url"])[0]
        try:
            if provider == "openrouter":   # 무료 먼저(순서 유지)
                return {"models": modviz.list_models("openrouter", modviz.PROVIDERS["openrouter"]["base"], ""), "error": ""}
            if provider == "ollama":
                d = _get(c["ollama_url"].rstrip("/") + "/api/tags")
                names = [m["name"] for m in d.get("models", [])]
            elif provider == "gemini":
                if not c["gemini_key"]:
                    return {"models": [], "error": "API 키를 먼저 입력하세요"}
                names, token = [], ""
                while True:
                    url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000"
                    if token:
                        url += "&pageToken=" + urllib.parse.quote(token)
                    d = _get(url, {"x-goog-api-key": c["gemini_key"]})
                    names += [m["name"].removeprefix("models/") for m in d.get("models", [])
                              if "generateContent" in m.get("supportedGenerationMethods", [])]
                    token = d.get("nextPageToken")
                    if not token:
                        break
            else:
                headers = {"Authorization": f"Bearer {c['openai_key']}"} if c["openai_key"] else {}
                d = _get(c["openai_url"].rstrip("/") + "/models", headers)
                names = [m["id"] for m in d.get("data", [])
                         if not any(s in m["id"].lower() for s in NON_CHAT)]
            return {"models": sorted(set(names)), "error": ""}
        except Exception as e:
            return {"models": [], "error": f"{type(e).__name__}: {e}"}

    # PLC 모니터
    def monitor_start(self, doc_id):
        self.monitor_stop()
        devs = ladder.devices(self._doc(doc_id)["content"])
        if not devs:
            return 0
        self._mon = Monitor(self, load_cfg(), devs)
        self._mon.start()
        return len(devs)

    def monitor_stop(self):
        if self._mon:
            self._mon.stop_ev.set()
            self._mon = None
        return True


def _crumb_api(cls):
    """화면이 부르는 Api 메서드마다 이름만 마지막 동작에 남김 (인자 값은 안 남김 — 코드·키가 파일에 안 들어가게)"""
    for name, fn in list(vars(cls).items()):
        if name.startswith("_") or not inspect.isfunction(fn):
            continue

        def make(fn, name):
            @functools.wraps(fn)
            def w(self, *a, **k):
                crashguard.crumb(name)
                return fn(self, *a, **k)
            return w
        setattr(cls, name, make(fn, name))


def main():
    crashguard.setup(DATA)
    _crumb_api(Api)                      # 갑자기 꺼질 때 기록 (data/crash.log) — 다음 실행 때 화면이 알림
    modviz.require_webview2("Code Tutor")
    init_db()
    crashguard.install_dotnet()                 # WinForms·WebView2 예외로 프로세스가 통째로 꺼지지 않게 (창 만들기 전에)
    api = Api()
    win = webview.create_window("Code Tutor — 코드·래더 학습 리뷰", str(BASE / "ui" / "index.html"),
                                js_api=api, width=1580, height=950, min_size=(1100, 700),
                                text_select=True)  # 기본값 False면 코드 드래그 선택이 막힘
    api._window = win
    win.events.loaded += lambda: (crashguard.crumb("창: 화면 다 불러옴"), crashguard.watch_webview(win))   # 화면 프로세스가 죽으면 기록·다시 불러오기
    win.events.closing += lambda: crashguard.crumb("창: 닫는 중")
    win.events.closed += api.monitor_stop
    win.events.closed += api.shutdown
    win.events.closed += lambda: (crashguard.crumb("창: 닫힘"), setattr(api, "_window", None))   # 닫힌 창에 화면 호출(evaluate_js)을 보내지 않게
    threading.Thread(target=api._update_loop, daemon=True).start()     # GitHub 새 버전 확인 (설정 update_auto·update_interval)
    webview.start()
    crashguard.mark_clean()


if __name__ == "__main__":
    main()
