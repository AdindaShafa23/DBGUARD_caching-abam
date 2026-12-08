"""Mask SQL literals so query text can be shown in the UI without leaking values."""
import re

_STRING = re.compile(r"'(?:[^']|'')*'")
_DOLLAR = re.compile(r"\$\$.*?\$\$", re.S)
_NUMBER = re.compile(r"(?<![\w$.])-?\d+(?:\.\d+)?\b")
_WS = re.compile(r"\s+")
_SECRET = re.compile(r"(password|passwd|pwd)\s*(=|\s)\s*\S+", re.I)


def mask_sql(sql: str | None, max_len: int = 600) -> str:
    if not sql:
        return ""
    s = _SECRET.sub(r"\1 ***", sql)
    s = _DOLLAR.sub("$$?$$", s)
    s = _STRING.sub("'?'", s)
    s = _NUMBER.sub("?", s)
    s = _WS.sub(" ", s).strip()
    return s if len(s) <= max_len else s[: max_len - 1] + "…"
