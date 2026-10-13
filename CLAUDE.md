# Code Tutor

학생이 코드와 미쓰비시 GX Works2 래더를 AI와 대화하며 이해하도록 돕는 Windows 데스크톱 앱 (pywebview + WebView2).
사용자 문서는 `README.md` (한국어). 사용자와의 대화, UI 문구, 코드 주석, 커밋 메시지는 모두 한국어로 쓴다.

## 실행

- `run.bat` — `uv`로 `.venv`를 만들고 `pywebview pymcprotocol pdfplumber pypdfium2 keyring` 설치 후 `app.py` 실행
- 오류 확인: `.venv\Scripts\python app.py`
- 창(GUI)은 Windows에서만 뜬다. WSL·클라우드 환경에서는 앱을 띄울 수 없으니 import·단위 수준으로만 검증한다.
- 패키지를 추가하면 `run.bat`의 `uv pip install` 줄에도 넣는다 (requirements 파일 없음).

## 구조

| 파일 | 역할 |
|---|---|
| `app.py` | 백엔드. `Api` 클래스의 public 메서드가 그대로 JS에서 `window.pywebview.api.<이름>()`으로 호출된다. SQLite(`data/codetutor.db`), AI 스트리밍(`stream_ai`: Ollama / Gemini / OpenAI 호환), PLC 모니터, 퀴즈·복습·실행 추적 API |
| `ui/index.html` | 화면 전체 (HTML·CSS·JS 한 파일, 빌드 도구·프레임워크 없음). 상태는 전역 `S`, `$`/`$$`는 querySelector |
| `ui/ladsim.js` | 래더 시뮬레이터 엔진 (`LadderSim`, `runScenario`). 브라우저와 node 양쪽에서 쓰도록 `module.exports`도 둠 |
| `ladder.py` | 니모닉(IL) 파싱, 렁 구조, GX CSV 읽기·쓰기, 샘플 래더 |
| `ladder_pdf.py` | GX Works2 인쇄 PDF(벡터 도면) → 래더 해석 |
| `symbols.py` | ast로 이름을 직접 정의 / 라이브러리 / 내장으로 구분 |
| `modviz.py` | ModViz — 라이브러리 탐색 엔진·창. 단독 실행도 가능해야 하므로 이 파일만으로 동작하게 유지 |
| `tracer.py` | 실행 추적기. 학생이 고른 파이썬 환경에서 별도 프로세스로 실행되므로 **Python 3.6 문법만** 사용 |
| `keystore.py` | API 키 보관 (Windows 자격 증명 관리자, keyring). ModViz와 같은 항목(서비스 `ModViz`, 이름=공급자 id)을 씀 |

- 백엔드 → 화면 알림: `Api._js("함수명", 인자…)` → `window.함수명(...)` (예: `onChunk`, `onDone`, `onPlc`)
- 긴 작업(AI 답변, PDF 판독)은 스레드에서 돌리고 `_js`로 진행 상황을 보낸다
- AI가 코드 위치를 `[[L12-18]]`로 표시하면 화면이 하이라이트·이동한다 (`RULES`, `REF_RE`)
- DB 스키마 변경은 `init_db()`에서 `CREATE TABLE IF NOT EXISTS` / `ALTER TABLE ADD COLUMN`으로 (기존 사용자 DB 유지)
- AI 키·서버 주소·공급자별 모델은 ModViz와 공유한다: 주소·모델은 `~/.modviz/config.json`의 `providers`(`load_cfg()`의 `_overlay_shared`가 덮어 읽고 `set_config()`의 `_push_shared`가 씀), 키는 `keystore`. 이 파일은 두 앱이 같이 쓰므로 고칠 때는 `modviz.update_config(fn)`(다시 읽고 고쳐 저장)로. 우클릭 끌기 스크롤(`drag_scroll`, `drag_scroll_speed` — `modviz.UI_KEYS`)도 같은 파일 최상위에 두고 같은 방식으로 공유

## 지켜야 할 것

- **API 키는 파일에 쓰지 않는다.** `load_cfg()`는 키를 포함한 내부용, `Api.get_config()`는 키를 뺀 화면용. 설정 파일은 `_write_cfg_file()`로만 쓴다 (키 제거). 화면에 키 값을 보내지 않는다 (끝 4글자만).
- **`data/`, `.venv/`는 커밋하지 않는다** (`.gitignore`). `data/`에 설정과 학생 질문 기록이 있다.
- **PLC에는 쓰지 않는다.** 모니터는 읽기 전용 — 실제 설비가 움직일 수 있다.
- **실행 추적은 학생 코드를 실제로 실행한다.** 실행 전 `code_risks()`로 장비 통신·파일 삭제 등을 경고하고 확인받는 흐름을 유지한다.
- 예측 문제의 정답은 AI가 아니라 실제 실행(파이썬, `_check_quiz`) / 시뮬레이터(`runScenario`)로 정한다.
- 주변 코드의 밀도와 스타일을 따른다: 짧은 한국어 주석, 긴 한 줄 JS, 외부 라이브러리 최소화 (highlight.js만 CDN).

## 검증 방법 (자동 테스트 없음)

- 문법: `python -c "import ast; ast.parse(open('app.py', encoding='utf-8').read())"`, JS는 `<script>` 본문을 뽑아 `node --check`
- 시뮬레이터: `node`에서 `require('./ui/ladsim.js')`로 `ladder.SAMPLE`을 돌려 자기유지·타이머(K1=100ms)·카운터 확인
- 실행 추적기: `echo '{"code":"print(1)"}' | python tracer.py`
- 백엔드: `app.DB_PATH`, `app.CFG_PATH`를 임시 경로로 바꾼 뒤 `app.Api()` 메서드를 직접 호출 (실제 사용자 DB·설정·자격 증명을 건드리지 않게)
- 화면: `Api`를 HTTP로 중계하고 `window.pywebview.api`를 fetch로 흉내 내는 임시 서버를 띄워 Edge 헤드리스(DevTools 프로토콜)로 클릭·스크린샷 확인
