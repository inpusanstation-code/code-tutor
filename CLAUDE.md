# Code Tutor

학생이 코드와 미쓰비시 GX Works2 래더를 AI와 대화하며 이해하도록 돕는 Windows 데스크톱 앱 (pywebview + WebView2).
사용자 문서는 `README.md` (한국어). 사용자와의 대화, UI 문구, 코드 주석, 커밋 메시지는 모두 한국어로 쓴다.

## 실행

- `run.bat` — `uv`로 `.venv`를 만들고 `pywebview pymcprotocol pdfplumber pypdfium2 keyring` 설치 후 `app.py` 실행
- 오류 확인: `.venv\Scripts\python app.py`
- 터미널 없이: `launch.pyw` — uv 가상환경의 `Scripts\pythonw.exe`는 대리 실행 파일이라 콘솔이 붙는다(사용자 PC에서 확인). 그래서 앱은 `.venv\pyvenv.cfg`의 `home`에 있는 원래 파이썬 `pythonw.exe`를 `__PYVENV_LAUNCHER__=<.venv\Scripts\pythonw.exe>`로 띄운다(가상환경 대리 실행 파일이 원래 하는 방식, CPython getpath — 파이썬이 시작하며 변수를 지움). 바로가기 `Code Tutor` = 원래 파이썬 pythonw.exe + launch.pyw, run.bat은 `launch.pyw --spawn`(원래 파이썬으로 창 없이 다시 띄우고 바로 끝), `app_restart`는 원래 파이썬 pythonw로 launch.pyw. **uv 대리 실행 파일은 자식을 KILL_ON_JOB_CLOSE 작업 묶음에 넣는다**(uv-trampoline bounce.rs) — 앱이 그 묶음에 들면 바깥에서 기록 없이 강제 종료되므로, 앱·실행기는 `CREATE_BREAKAWAY_FROM_JOB`으로 띄우고(`popen_free`, 안 되면 그냥) 대리 실행 파일을 거치지 않는다. crash.log 시작 줄에 '작업 묶음(Job) 안' 여부. run.bat의 `uv pip install` 줄 패키지 목록 지문(`data/launch_pkgs.txt`)이 바뀌었을 때만 창 없이 설치, 켜지자마자 꺼지면 `data/app_err.log` 끝을 메시지 상자로. run.bat이 설치 뒤 `--setup`으로 지문·바로가기(앱 폴더 늘 새로, 바탕화면은 처음 한 번). 표준 라이브러리만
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
| `office_read.py` | 엑셀(.xlsx/.xlsm)·워드(.docx) **읽기 전용** — 표준 라이브러리로 zip 안 XML을 풀어 코드 화면용 텍스트(시트 표·문단)와 미리보기 요약을 만든다. 문서 meta `office`면 편집·원본 저장 없음, 새로고침만. 시험 파일 `fixtures/office/` |
| `symbols.py` | ast로 이름을 직접 정의 / 라이브러리 / 내장으로 구분. `scope_of`·`sel_lines`: 질문한 범위가 걸친 함수·클래스·역할(질문 기록 꼬리표, DB `qa.scope`). AI 답의 `TITLE:` 줄은 `qa.title`(목록 제목) |
| `modviz.py` | ModViz — 라이브러리 탐색 엔진·창. 단독 실행도 가능해야 하므로 이 파일만으로 동작하게 유지. **실습 탭**: `practice_brief`(실습 가이드)·`practice_guide`(Ctrl+/ 코드 읽어 주기, 정답은 쓰지 않음)·`practice_run`(지금 환경의 파이썬으로 실행, `practice_risks`로 확인)·`practice.json` 저장, 편집기는 textarea를 색칠한 pre 위에 겹친 VS Code 비슷한 것(`prKey`) |
| `tracer.py` | 실행 추적기. 학생이 고른 파이썬 환경에서 별도 프로세스로 실행되므로 **Python 3.6 문법만** 사용 |
| `keystore.py` | API 키 보관 (Windows 자격 증명 관리자, keyring). ModViz와 같은 항목(서비스 `ModViz`, 이름=공급자 id)을 씀 |
| `explain_schema.py` | AI 코드 해설 결과의 스키마(v2)·검증·구버전 변환·캐시 키. AI 호출·화면과 분리된 순수 함수 (표준 라이브러리만). technique 목록은 `explain_techniques.json`, 개발용 정답 분석은 `fixtures/explain/` (환경변수 `CODETUTOR_EXPLAIN_FIXTURE=1`) |
| `explain_prompt.py` | AI 코드 해설 분석 프롬프트와 버전(`VERSION` — 바꾸면 올림, 캐시 키에 들어감)·레벨별 깊이·재시도 문구. 반복문·조건문은 `explain_schema.control_blocks`(AST) 목록을 함께 주고 `coverage_errors`로 재시도, 그래도 빠지면 `add_control_chunks`로 채움 |
| `explain_enrich_prompt.py` | AI 코드 해설 2차 분석(청크별 복잡도·응용 + 전체 복잡도) 프롬프트와 버전 — 1차 분석과 따로 받고 따로 캐시. 레벨별로 보여 줄 필드는 `explain_schema.level_view` |
| `explain_measure.py` · `complexity_probe.py` | 복잡도 직접 확인해보기: 학생 파이썬으로 `complexity_probe.py`를 별도 프로세스(-I, 임시 폴더)로 실행해 크기 10~10,000의 실행 줄 수·시간을 재고 증가율을 AI 설명과 비교. probe는 감사 훅으로 파일 쓰기·삭제·네트워크·프로그램 실행을 막는다 (3.8+), 크기마다 3초 제한 |
| `eval_explain.py` | AI 코드 해설 품질 평가 (정답 `fixtures/explain_eval/expected.json`과 일치율, 틀린 유형, 첫 응답의 형식 오류). 실제 AI 호출 |
| `explain_edit.py` · `ui/exhist.js` | AI 코드 해설 작업본: 주석 층(청크 분석으로 조립, 시작 줄 위·같은 들여쓰기) 넣기·빼기·검증(빼면 원본과 같고 파이썬은 AST도 같아야), 코드 줄→보이는 줄 대응표. 화면의 실행 취소 이력은 `WorkHistory`(50단계, 바닥=최초 원본; node로도 테스트). 원본은 그대로 두고 [저장]할 때만 기존 `save_to_original`로 씀 (.bak 최초 1회) |
| `explain_comment_prompt.py` | 📝 전체 주석 프롬프트(버전 따로): 해설 없이 바로, 난이도별로 줄마다 '왜'를 쓰는 주석 — 출력 `L줄번호: 주석`, 120줄씩 나눠 받음(`windows`, 앞 20줄 참고·전체 구성 `outline`), `parse`·`comment_lines`(빈 줄·주석 줄·여러 줄 문자열 안쪽 제외)로 거름. `Api.comment_all_start`→`onCmtAllProgress/Done/Error`, 화면은 미리보기 후 해설 작업본 주석 층(`explain_render` 검증)·이력에 넣는다. 이 주석은 `pos:'auto'` — `explain_edit._eol_plan`이 짧으면 줄 끝(오른쪽, 연속 줄은 칸 맞춤), 길거나 넣을 수 없는 줄이면 줄 위 (`render`의 `eol`, `strip`이 떼어 냄). 해설 청크 주석은 pos 없음 = 줄 위 |
| `explain_fix_prompt.py` | AI 코드 개선 제안 프롬프트(버전 따로) — 결과는 줄 범위 수정 덩어리. 앱은 덩어리마다 diff·문법 검사·수정 전후 동작 비교(`complexity_probe.py`의 compare 모드, 같은 안전장치)를 붙이고, 화면에서 수락한 것만 작업본 이력에 넣는다 |
| `updater.py` | 앱 업데이트 (Hearth 모바일의 🔔과 같은 생각): GitHub API로 main 최신 커밋 확인 → zip 설치면 그 커밋 zipball에서 바뀐 파일만 덮어쓰고 저장소에서 지운 파일은 지움(먼저 `data/update_backup/`에 백업, 최근 3번), git clone이면 `git pull --ff-only`. `data/`·`.venv/`·`.git/`은 안 건드림. 지금 버전은 `data/update.json`의 sha(zip) / HEAD(git). 공개 저장소라 토큰 없이 받음 — 토큰(`keystore.github_token`, 자격 증명 관리자)은 선택(요청 한도), 만료된 토큰이면 토큰 없이 다시 시도. `Api._update_loop`(main()에서 시작 — 테스트의 `Api()`는 네트워크 안 씀)가 `update_interval`분마다 확인, `update_auto`면 받아 두고 `onUpdate` 알림 → 화면 🔔 → `app_restart`(run.bat으로 다시 띄우고 종료). 표준 라이브러리만 |
| `crashguard.py` | 갑자기 꺼짐 진단·완화: `data/crash.log`에 네이티브 충돌(faulthandler, 모든 스레드)·처리 안 된 예외(메인·스레드)·.NET 예외를 기록, WinForms UI 스레드 예외는 `CatchException`으로 잡아 앱 유지(`install_dotnet` — 창 만들기 전, pywebview와 같은 pythonnet 런타임 순서), WebView2 렌더러가 죽으면 기록·`Reload`(`watch_webview`). `data/session.json`으로 지난 실행이 정상 종료(`mark_clean` — webview.start 끝·업데이트 재시작·atexit, 메인 예외는 제외)했는지 보고 아니면 `Api.crash_info`→화면이 알리고 기록 복사. 표준 라이브러리만 |
| `work_store.py` | 해설 작업본 실행 취소 이력을 앱을 다시 켜도 쓰게 저장하는 형식(zlib 압축 JSON, 문서당 2MB·전체 50MB·30일). DB 표 `work_hist`(문서별 1행)에 기준 지문(파일 바이트 또는 앱 안 내용)과 함께 저장하고, 다시 열 때 지문이 다르면(앱 밖 수정) 폐기, 깨졌으면 무시. 설정 `work_history` |

- 백엔드 → 화면 알림: `Api._js("함수명", 인자…)` → `window.함수명(...)` (예: `onChunk`, `onDone`, `onPlc`). `_js`는 줄에 넣고 전용 스레드(`_js_pump`)가 순서대로 보낸다 — 부른 스레드는 화면을 기다리지 않음(같은 답변의 밀린 onChunk는 합침). AI 스트리밍 중 창 전환에서 멈추던 원인이라 `evaluate_js`를 다른 스레드에서 직접 부르지 않는다. 화면은 onChunk를 모아 0.12초마다 그린다
- 긴 작업(AI 답변, PDF 판독)은 스레드에서 돌리고 `_js`로 진행 상황을 보낸다
- AI가 코드 위치를 `[[L12-18]]`로 표시하면 화면이 하이라이트·이동한다 (`RULES`, `REF_RE`)
- DB 스키마 변경은 `init_db()`에서 `CREATE TABLE IF NOT EXISTS` / `ALTER TABLE ADD COLUMN`으로 (기존 사용자 DB 유지)
- AI 키·서버 주소·공급자별 모델은 ModViz와 공유한다: 주소·모델은 `~/.modviz/config.json`의 `providers`(`load_cfg()`의 `_overlay_shared`가 덮어 읽고 `set_config()`의 `_push_shared`가 씀), 키는 `keystore`. 이 파일은 두 앱이 같이 쓰므로 고칠 때는 `modviz.update_config(fn)`(다시 읽고 고쳐 저장)로. 우클릭 끌기 스크롤(`drag_scroll`, `drag_scroll_speed` — `modviz.UI_KEYS`)도 같은 파일 최상위에 두고 같은 방식으로 공유

## 지켜야 할 것

- **API 키는 파일에 쓰지 않는다.** `load_cfg()`는 키를 포함한 내부용, `Api.get_config()`는 키를 뺀 화면용. 설정 파일은 `_write_cfg_file()`로만 쓴다 (키 제거). 화면에 키 값을 보내지 않는다 (끝 4글자만).
- **`data/`, `.venv/`는 커밋하지 않는다** (`.gitignore`). `data/`에 설정과 학생 질문 기록이 있다.
- **PLC에는 쓰지 않는다.** 모니터는 읽기 전용 — 실제 설비가 움직일 수 있다.
- **실행 추적은 학생 코드를 실제로 실행한다.** 실행 전 `code_risks()`로 장비 통신·파일 삭제 등을 경고하고 확인받는 흐름을 유지한다. 실행 파이썬은 `Api._trace_env(doc)`가 고른다: 문서 meta `trace_env`(직접 고름) → 원본 파일 근처 가상환경 → ModViz 선택 환경 → 앱 환경. 복잡도 확인·개선 제안 동작 비교도 같은 함수를 쓴다.
- 예측 문제의 정답은 AI가 아니라 실제 실행(파이썬, `_check_quiz`) / 시뮬레이터(`runScenario`)로 정한다.
- **창을 앞으로 가져올 때는 `modviz.bring_to_front(w)`** (그 창 UI 스레드에서 BeginInvoke). pywebview의 `w.on_top`·`w.restore()`를 JS API 스레드에서 쓰지 않는다 — `set_on_top`은 UI 스레드를 거치지 않고 TopMost를 바꿔 마우스 입력이 한 창에 붙잡히거나 '응답 없음'이 된다. ModViz 창 이동(`open_modviz`)은 바로 돌아오고 뒤에서 한 번에 하나씩(마지막 요청만), 환경별 분석 프로세스는 `modviz.App._pool`(최근 3개)·`Api._probes`(3개)로 재사용한다
- 주변 코드의 밀도와 스타일을 따른다: 짧은 한국어 주석, 긴 한 줄 JS, 외부 라이브러리 최소화 (highlight.js만 CDN).

## 검증 방법

- AI 코드 해설: `python -m unittest tests.test_explain_schema tests.test_explain_ai tests.test_explain_eval tests.test_explain_measure tests.test_explain_edit tests.test_explain_fix tests.test_work_hist tests.test_trace_env tests.test_office tests.test_mv_pool tests.test_practice tests.test_updater tests.test_qa_title tests.test_comment_all tests.test_launch tests.test_crashguard` (작업본 이력은 `node tests/exhist_test.js`도 함께 돈다) (임시 DB, 가짜 AI 서버 — 실제 키·설정 안 씀)
- AI 코드 해설 품질(실제 AI 호출): `python eval_explain.py --delay 5` — 정답 샘플 `fixtures/explain_eval/`과의 일치율. 프롬프트를 고치면 전후를 비교

- 문법: `python -c "import ast; ast.parse(open('app.py', encoding='utf-8').read())"`, JS는 `<script>` 본문을 뽑아 `node --check`
- 시뮬레이터: `node`에서 `require('./ui/ladsim.js')`로 `ladder.SAMPLE`을 돌려 자기유지·타이머(K1=100ms)·카운터 확인
- 실행 추적기: `echo '{"code":"print(1)"}' | python tracer.py`
- 백엔드: `app.DB_PATH`, `app.CFG_PATH`를 임시 경로로 바꾼 뒤 `app.Api()` 메서드를 직접 호출 (실제 사용자 DB·설정·자격 증명을 건드리지 않게)
- 화면: `Api`를 HTTP로 중계하고 `window.pywebview.api`를 fetch로 흉내 내는 임시 서버를 띄워 Edge 헤드리스(DevTools 프로토콜)로 클릭·스크린샷 확인
