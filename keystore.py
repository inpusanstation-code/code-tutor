"""API 키 보관 — 설정 파일(평문) 대신 Windows 자격 증명 관리자(keyring)에 저장한다.

ModViz와 같은 항목(서비스 'ModViz', 이름은 공급자 id)을 쓰므로 어느 쪽에서 키를 넣거나 지워도 둘 다 같이 바뀐다.
Code Tutor의 'OpenAI 호환' 한 칸은 주소가 api.openai.com이면 ModViz의 'openai', 아니면 'compat'(OpenAI 호환) 키를 쓴다.
키를 읽는 순서: 자격 증명 관리자 → 환경변수. 설정 파일(data/config.json)에는 키를 쓰지 않는다.
"""
import os

SERVICE = "ModViz"           # ModViz(modviz.KEY_SERVICE)와 공유
LEGACY = "CodeTutor"         # 예전 Code Tutor 전용 항목 — migrate()가 옮기고 지운다
SECRETS = {"gemini_key": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
           "openai_key": ("OPENAI_API_KEY",),
           "openrouter_key": ("OPENROUTER_API_KEY",)}
ENV = {"gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "openai": ("OPENAI_API_KEY",),
       "compat": ("OPENROUTER_API_KEY",), "openrouter": ("OPENROUTER_API_KEY",)}   # ModViz PROVIDERS의 env와 같게

try:
    import keyring
    from keyring.errors import PasswordDeleteError
except ImportError:          # run.bat으로 실행하면 설치됨
    keyring = None


class KeyStoreError(Exception):
    pass


def available():
    return keyring is not None


def pid(name, url=""):
    """Code Tutor 키 이름 → ModViz 공급자 id"""
    if name == "gemini_key":
        return "gemini"
    if name == "openrouter_key":
        return "openrouter"
    return "openai" if "api.openai.com" in (url or "https://api.openai.com/v1") else "compat"


def stored(name, url=""):
    """자격 증명 관리자에 저장된 키만 (환경변수 제외)."""
    if keyring is None:
        return ""
    try:
        return keyring.get_password(SERVICE, pid(name, url)) or ""
    except Exception:
        return ""


def get(name, url=""):
    """(키, 출처) — 출처: 'keyring' | '환경변수 이름' | ''"""
    v = stored(name, url)
    if v:
        return v, "keyring"
    for e in ENV[pid(name, url)]:
        if os.environ.get(e):
            return os.environ[e], e
    return "", ""


def put(name, value, url=""):
    if keyring is None:
        raise KeyStoreError("keyring 패키지가 없어 키를 안전하게 저장할 수 없습니다 — run.bat으로 실행하세요 "
                            "(또는 환경변수 " + " / ".join(ENV[pid(name, url)]) + " 사용)")
    keyring.set_password(SERVICE, pid(name, url), value.strip())


def delete(name, url=""):
    if keyring is None:
        return
    try:
        keyring.delete_password(SERVICE, pid(name, url))
    except PasswordDeleteError:
        pass


def migrate(url=""):
    """예전 Code Tutor 전용 항목의 키를 공유 항목으로 옮긴다 (공유 항목에 이미 있으면 그대로 두고 예전 것만 지움)."""
    if keyring is None:
        return
    for name in SECRETS:
        try:
            v = keyring.get_password(LEGACY, name)
            if not v:
                continue
            if not stored(name, url):
                put(name, v, url)
            keyring.delete_password(LEGACY, name)
        except Exception:
            pass


def status(url=""):
    """화면에 보여줄 상태 (키 값은 돌려주지 않음)."""
    out = {}
    for name in SECRETS:
        v, src = get(name, url)
        out[name] = {"set": bool(v), "source": src,
                     "masked": ("…" + v[-4:]) if len(v) > 12 else ("설정됨" if v else "")}
    return out


# ── 앱 업데이트용 GitHub 토큰 (선택 — 공개 저장소라 없어도 되고, 넣으면 요청 한도가 늘어남) — AI 키와 같은 자격 증명 관리자, 이름만 따로 ──
GH_NAME = "codetutor-github"
GH_ENV = "CODETUTOR_GITHUB_TOKEN"


def github_token():
    if keyring is not None:
        try:
            v = keyring.get_password(SERVICE, GH_NAME)
            if v:
                return v
        except Exception:
            pass
    return os.environ.get(GH_ENV, "")


def github_token_set(value):
    if keyring is None:
        raise KeyStoreError(f"keyring 패키지가 없어 토큰을 안전하게 저장할 수 없습니다 — run.bat으로 실행하세요 (또는 환경변수 {GH_ENV})")
    if value and value.strip():
        keyring.set_password(SERVICE, GH_NAME, value.strip())
    else:
        try:
            keyring.delete_password(SERVICE, GH_NAME)
        except PasswordDeleteError:
            pass


def github_status():
    v = github_token()
    return {"set": bool(v), "masked": ("…" + v[-4:]) if len(v) > 12 else ("설정됨" if v else "")}
