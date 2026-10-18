"""AI 코드 해설 작업본의 실행 취소 이력을 앱을 다시 켜도 쓸 수 있게 저장하는 형식 (순수 함수 — DB 읽기·쓰기는 app.py).

이력 = {steps: [{code, comments, chunks, label, diffN}], pos, saved, max} (ui/exhist.js의 WorkHistory.toJSON과 같은 모양)
저장 = zlib으로 압축한 JSON. 문서당 상한을 넘으면 가장 오래된 단계부터 지우고 최초 원본(0번)은 남긴다.
"""
import json
import zlib

DOC_MAX = 2 * 1024 * 1024        # 문서당 압축 후 2MB
TOTAL_MAX = 50 * 1024 * 1024     # 전체 50MB (넘으면 가장 오래 안 연 문서부터 지움)
KEEP_DAYS = 30                   # 이만큼 안 연 문서의 이력은 앱을 켤 때 지움


def valid(h):
    """이력 모양이 맞는지 (깨진 기록은 무시하려고)"""
    try:
        steps = h["steps"]
        if not isinstance(steps, list) or not steps:
            return False
        for s in steps:
            if not isinstance(s.get("code"), str) or not isinstance(s.get("comments", []), list) or not isinstance(s.get("label", ""), str):
                return False
            for c in s.get("comments", []):
                if not isinstance(c.get("line"), int) or not isinstance(c.get("text"), str):
                    return False
        pos, saved = h["pos"], h["saved"]
        return isinstance(pos, int) and isinstance(saved, int) and 0 <= pos < len(steps) and -1 <= saved < len(steps)
    except (KeyError, TypeError, AttributeError):
        return False


def pack(rec):
    return zlib.compress(json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)


def unpack(blob):
    """압축 기록 → dict, 깨졌으면 None"""
    try:
        rec = json.loads(zlib.decompress(blob).decode("utf-8"))
    except Exception:
        return None
    return rec if isinstance(rec, dict) and valid(rec.get("hist")) else None


def drop_oldest(h):
    """단계 하나를 지운다 — 바닥(최초 원본)과 지금 보고 있는 단계는 남긴다.
    지금 단계보다 앞(되돌릴 수 있는 것)의 가장 오래된 것부터, 없으면 다시 실행할 것 중 가장 먼 것"""
    st, pos = h["steps"], h["pos"]
    if pos >= 2:
        idx = 1
    elif len(st) - 1 > pos:
        idx = len(st) - 1
    else:
        return False
    del st[idx]
    if idx < pos:
        h["pos"] -= 1
    if h["saved"] == idx:
        h["saved"] = -1
    elif h["saved"] > idx:
        h["saved"] -= 1
    return True


def pack_capped(rec, cap=DOC_MAX):
    """상한 안에 들어올 때까지 오래된 단계를 지우며 압축 → (bytes, 지운 단계 수)"""
    rec = json.loads(json.dumps(rec))
    blob, dropped = pack(rec), 0
    while len(blob) > cap and drop_oldest(rec["hist"]):
        dropped += 1
        blob = pack(rec)
    return blob, dropped
