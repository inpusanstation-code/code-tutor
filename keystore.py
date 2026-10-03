"""API 키 보관 — 설정 파일(평문) 대신 Windows 자격 증명 관리자(keyring)에 저장한다.

키를 읽는 순서: 자격 증명 관리자 → 환경변수. 설정 파일(data/config.json)에는 키를 쓰지 않는다.
"""
import os

SERVICE = "CodeTutor"
SECRETS = {"gemini_key": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
           "openai_key": ("OPENAI_API_KEY",)}

try:
    import keyring
    from keyring.errors import PasswordDeleteError
except ImportError:          # run.bat으로 실행하면 설치됨
    keyring = None


class KeyStoreError(Exception):
    pass


def available():
    return keyring is not None


def stored(name):
    """자격 증명 관리자에 저장된 키만 (환경변수 제외)."""
    if keyring is None:
        return ""
    try:
        return keyring.get_password(SERVICE, name) or ""
    except Exception:
        return ""


def get(name):
    """(키, 출처) — 출처: 'keyring' | '환경변수 이름' | ''"""
    v = stored(name)
    if v:
        return v, "keyring"
    for e in SECRETS.get(name, ()):
        if os.environ.get(e):
            return os.environ[e], e
    return "", ""


def put(name, value):
    if keyring is None:
        raise KeyStoreError("keyring 패키지가 없어 키를 안전하게 저장할 수 없습니다 — run.bat으로 실행하세요 "
                            "(또는 환경변수 " + " / ".join(SECRETS.get(name, ())) + " 사용)")
    keyring.set_password(SERVICE, name, value.strip())


def delete(name):
    if keyring is None:
        return
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass


def status():
    """화면에 보여줄 상태 (키 값은 돌려주지 않음)."""
    out = {}
    for name in SECRETS:
        v, src = get(name)
        out[name] = {"set": bool(v), "source": src,
                     "masked": ("…" + v[-4:]) if len(v) > 12 else ("설정됨" if v else "")}
    return out
