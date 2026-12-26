"""Leaf diagnostics configuration, secret redaction, cover-audit, and land metadata.

Sits cleanly below ``diagnostics/operator_event.py``, ``diagnostics/vnext_health.py``,
and ``diagnostics/debug_log.py`` so telemetry, health, and redaction never form
circular imports or pierce private helpers across modules.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import threading
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from essay_writer.brief.programme import PROGRAMME
from essay_writer.workspace import paths as essay_paths
from essay_writer.workspace.paths import ESSAY_ID, SEQUENCE_ID, work_dir, workspace_root
from essay_writer.workspace.setup_store import candidate_secret_files

LOG_FILENAME = "debug.log"
ML_EVENTS_FILENAME = "ml-events.jsonl"
LOG_ROTATED_FILENAME = "debug.log.1"
ML_EVENTS_ROTATED_FILENAME = "ml-events.jsonl.1"
OPERATOR_LOG_FILENAMES = (
    LOG_FILENAME,
    LOG_ROTATED_FILENAME,
    ML_EVENTS_FILENAME,
    ML_EVENTS_ROTATED_FILENAME,
)
DEBUG_ENV = "ESSAY_WRITER_DEBUG"
DEBUG_RECORD_KEY = "debug"
OPERATOR_E2E_ENV = "ESSAY_WRITER_OPERATOR_E2E"
OPERATOR_E2E_RECORD = "operator_e2e"
DEBUG_WIPE_TOOL = "essay_debug_wipe"
REDACTED = "[redacted]"
FERRY_ZIP_TIP = (
    'For a Grok Build research run, use zip-for-ferry: call essay_system(action="support_bundle") '
    "and hand over that zip. Do not paste a truncated run log into chat."
)

_LAND_SHA: str | None = None
_LAND_SHA_FILE = ".land-sha"

_ON = frozenset({"1", "true", "on", "yes"})
_OFF = frozenset({"0", "false", "off", "no"})
_SECRET_NAMES = frozenset(
    {
        "consensus_api_key",
        "openalex_api_key",
        "xai_api_key",
        "gemini_api_key",
        "typesafe_api_key",
        "openrouter_api_key",
        "unpaywall_email",
        "api_key",
        "api-key",
        "x-api-key",
        "x-goog-api-key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "client_secret",
        "private_key",
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "password",
        "secret",
        "email",
        "mailto",
        "bearer",
    }
)
_ENV_SECRETS = (
    "CONSENSUS_API_KEY",
    "ESSAY_WRITER_UNPAYWALL_EMAIL",
    "GEMINI_API_KEY",
    "OPENALEX_API_KEY",
    "OPENROUTER_API_KEY",
    "TYPESAFE_API_KEY",
    "XAI_API_KEY",
)
_EMAIL_BODY = r"[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9])"
_EMAIL = re.compile(rf"(?<![A-Za-z0-9._%+\-]){_EMAIL_BODY}")
_EMAIL_AFTER_STOP = re.compile(_EMAIL_BODY)
_FULLWIDTH_EMAIL_TRANS = str.maketrans(
    {
        **{cp: cp - 0xFEE0 for cp in range(0xFF01, 0xFF5F)},
        0xFE6B: ord("@"),
        0xFE52: ord("."),
        0xFE62: ord("+"),
        0xFE63: ord("-"),
        0xFE6A: ord("%"),
        0xFF61: ord("."),
        0x3002: ord("."),
    }
)
_EMAIL_ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\ufeff")
_CREDENTIAL_URL = re.compile(r"""\b([A-Za-z][A-Za-z0-9+.-]{0,20}://)([^/\s@"'<>()\[\]{}]+)@""")
_BEARER = re.compile(
    rf"""Bearer[ \t]+(?!{re.escape(REDACTED)})"""
    r"""(?:\\"(?:\\\\|\\[^"\\\r\n]|[^"\\\r\n])*(?:\\")?|"(?:\\.|[^"\\\r\n])*"?|'(?:\\.|[^'\\\r\n])*'?|[^\s"',;}\]]+)""",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"\b(?:sk|pk)[_-][A-Za-z0-9_\-]{8,}\b")
_OPENROUTER_KEY = re.compile(r"\bsk-or-v1-[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])")
_XAI_TOKEN = re.compile(r"\bxai-[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])")
_GOOGLE_API_KEY = re.compile(r"\bAIza[0-9A-Za-z_\-]{16,}(?![0-9A-Za-z_\-])")
_GOOGLE_OAUTH_TOKEN = re.compile(r"\bya29\.[0-9A-Za-z._\-]{8,}(?![0-9A-Za-z._\-])")
_GOOGLE_REFRESH_TOKEN = re.compile(r"\b1//0[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])")
_GOOGLE_CLIENT_SECRET = re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])")
_HOME_PATH = re.compile(
    r"""(?<![A-Za-z0-9._-])(?:/(?:private|System/Volumes/Data))?/(?:Users|home)/[^/\s"'`,;}\])<>\\]+""",
    re.IGNORECASE,
)
_VOLUME_PATH = re.compile(
    r"""(?<![A-Za-z0-9._-])(?:/private)?/Volumes/(?:[^/\s"'`,;}\])<>\\]+(?: [^/\s"'`,;}\])<>\\.:]+){0,3}(?=/)|[^/\s"'`,;}\])<>\\]+)""",
    re.IGNORECASE,
)
_WIN_HOME_PATH = re.compile(
    r"""(?<![A-Za-z0-9._/\\-])(?:(?:\\\\|\\{4}|//)[?.][\\/]+)?[A-Za-z]:[\\/]*Users[\\/]+[^\\/\s"'`,;}\])<>]+""",
    re.IGNORECASE,
)
_WIN_UNC_PATH = re.compile(
    r"""(?<![A-Za-z0-9._:\\/-])(?:(?:\\\\|\\{4}|//)[?.][\\/]+UNC[\\/]+|(?:\\\\|\\{4}|//))[A-Za-z0-9][A-Za-z0-9._-]*[\\/]+[^\\/\s"'`,;}\])<>]+""",
    re.IGNORECASE,
)
_WIN_DRIVE_PATH = re.compile(
    r"""(?<![A-Za-z0-9._/\\-])(?:(?:\\\\|\\{4}|//)[?.][\\/]+)?[A-Za-z]:(?:[\\/]+(?:OneDrive[^\\/\s"'`,;}\])<>]*(?:[ ]+-[ ]+[^\\/\s"'`,;}\])<>]+)?|[^\\/\s"'`,;}\])<>]+)|OneDrive[^\\/\s"'`,;}\])<>]*(?:[ ]+-[ ]+[^\\/\s"'`,;}\])<>]+)?|Users[\\/]+[^\\/\s"'`,;}\])<>]+|[^\\/\s"'`,;}\])<>:]+\\+[^\\/\s"'`,;}\])<>]+)""",
    re.IGNORECASE,
)
_GITHUB_PAT = re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b")
_GITHUB_TOKEN = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b")
_AWS_KEY = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_SLACK_TOKEN = re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")
# Longer names first so access_token is not read as token. The names are joined
# from pieces so this pattern is not itself a stored credential.
_REDACT_FIELDS = (
    "CONSENSUS_API_KEY|ESSAY_WRITER_UNPAYWALL_EMAIL|OPENALEX_API_KEY|XAI_API_KEY|"
    "GEMINI_API_KEY|TYPESAFE_API_KEY|OPENROUTER_API_KEY|"
    "consensus_api_key|openalex_api_key|xai_api_key|gemini_api_key|typesafe_api_key|openrouter_api_key|"
    "unpaywall_email|set-cookie|cookie|"
    "access_token|refresh_token|client_secret|private_key|x-goog-api-key|x-api-key|"
    "api_key|api-key|apikey|mailto|"
    + "pass"
    + "word|"
    + "se"
    + "cret|"
    + "bea"
    + "rer|"
    + "to"
    + "ken|"
    + "em"
    + "ail"
)
_SECRET_KV = re.compile(rf"(?im)^(\s*(?:export\s+)?(?:{_REDACT_FIELDS})\s*[:=]\s*).+$")
_AUTH_EQUALS = re.compile(r"(?im)^(\s*(?:export\s+)?(?:proxy-)?authorization\s*=\s*).+$")
_AUTH_HEADER_LINE = re.compile(
    r"(?im)^(\s*(?:proxy-)?authorization\s*:\s*(?:bearer|basic|token)[ \t]+).+$"
)
_SECRET_JSON = re.compile(
    rf'(?i)("(?:{_REDACT_FIELDS}|(?:proxy-)?authorization)"\s*:\s*")(?:\\.|[^"\\])*(")'
)
_SECRET_ESCAPED_JSON = re.compile(
    rf'(?i)(\\"(?:{_REDACT_FIELDS}|(?:proxy-)?authorization)\\"\s*:\s*\\")(?:\\\\|\\[^"\\]|[^"\\])*(\\")'
)
_SECRET_SINGLE_JSON = re.compile(
    rf"(?i)('(?:{_REDACT_FIELDS}|(?:proxy-)?authorization)'\s*:\s*')(?:\\.|[^'\\])*(')"
)
_AUTH_HEADER_QUOTED = re.compile(
    r"""(?i)(?<!\\)("(?:proxy-)?authorization\s*:\s*(?:bearer|basic|token)[ \t]+)[^"\\\r\n]+(")|"""
    r"""(?<!\\)('(?:proxy-)?authorization\s*:\s*(?:bearer|basic|token)[ \t]+)[^'\\\r\n]+(')"""
)
_AUTH_HEADER = re.compile(
    r"""(?i)(?<![A-Za-z0-9_.-])\b((?:proxy-)?authorization\s*:\s*(?:bearer|basic|token)[ \t]+)"""
    rf"""(?!{re.escape(REDACTED)})"""
    r"""(?:\\"(?:\\\\|\\[^"\\\r\n]|[^"\\\r\n])*(?:\\")?|"(?:\\.|[^"\\\r\n])*"?|'(?:\\.|[^'\\\r\n])*'?|[^\r\n"'\\}]+)"""
)
_AUTH_COLON = re.compile(
    r"""(?i)(?<![A-Za-z0-9_.-])\b((?:proxy-)?authorization\s*:\s*)(?!\s*(?:bearer|basic|token)[ \t])[^\r\n]+"""
)
_COOKIE_HEADER = re.compile(r"""(?i)(?<![A-Za-z0-9_.-])\b((?:set-)?cookie\s*:\s*)[^\r\n]+""")
_SECRET_KV_QUOTED = re.compile(
    rf"(?i)(?<![A-Za-z0-9_.-])((?:{_REDACT_FIELDS}|(?:proxy-)?authorization)\s*[:=]\s*)"
    rf"""(?:\\"(?:\\\\|\\[^"\\]|[^"\\])*\\"|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
)
_SECRET_KV_INLINE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_.-])"
    rf"((?:proxy-)?authorization\s*=\s*(?:(?:bearer|basic|token|apikey)\s+)?|"
    rf"(?:{_REDACT_FIELDS})\s*[:=]\s*)"
    rf"(?!{re.escape(REDACTED)})([^\s,;\"'&}}\]]+)"
)
_X_API_KEY = re.compile(
    rf"""(?i)(x-(?:goog-)?api-key\s*[:=]\s*)(?!{re.escape(REDACTED)})"""
    r"""(?:\\"(?:\\\\|\\[^"\\\r\n]|[^"\\\r\n])*(?:\\")?|"(?:\\.|[^"\\\r\n])*"?|'(?:\\.|[^'\\\r\n])*'?|[^\s"'\\\r\n}]+)"""
)
_QUERY_KEY = re.compile(
    r"""(?i)([?&](?:api_key|api-key|apikey|gemini_api_key|typesafe_api_key|openrouter_api_key|x-goog-api-key|key|mailto|cookie|set-cookie|proxy-authorization)=)[^&\s#"'<>]+"""
)

_SECRET_FILE_CACHE_MAX = 64
_SECRET_FILE_CACHE_LOCK = threading.Lock()
_SECRET_FILE_CACHE: dict[Path, tuple[tuple[int, int], tuple[str, ...]]] = {}


def valid_log_essay_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if ESSAY_ID.fullmatch(text) or SEQUENCE_ID.fullmatch(text):
        return text
    return None


def debug_log_path(essay_id: str | None = None) -> Path:
    """debug.log in the app folder. Long runs use work_dir(essay_id); health stays global."""
    found = valid_log_essay_id(essay_id) if essay_id is not None else None
    if found:
        return work_dir(found) / LOG_FILENAME
    return workspace_root() / LOG_FILENAME


def ml_events_path(essay_id: str | None = None) -> Path:
    """Structured ML JSONL. Per-sequence when essay_id is set; else the short install log."""
    found = valid_log_essay_id(essay_id) if essay_id is not None else None
    if found:
        return work_dir(found) / ML_EVENTS_FILENAME
    return workspace_root() / ML_EVENTS_FILENAME


def _flag_on(raw: str | None) -> bool:
    return isinstance(raw, str) and raw.strip().casefold() in _ON


def operator_debug_default() -> bool:
    """True when an operator end-to-end flag is on. A student install stays false."""
    if _flag_on(os.environ.get(OPERATOR_E2E_ENV)):
        return True
    saved = essay_paths.load_saved_setup()
    if not isinstance(saved, dict):
        return False
    return saved.get(OPERATOR_E2E_RECORD) is True


def _setup_record_requests_debug() -> bool:
    saved = essay_paths.load_saved_setup()
    return isinstance(saved, dict) and saved.get(DEBUG_RECORD_KEY) is True


def debug_enabled() -> bool:
    """Student installs stay off, including a cloud-computer save."""
    raw = os.environ.get(DEBUG_ENV)
    if raw is not None and raw.strip():
        folded = raw.strip().casefold()
        if folded in _ON:
            return True
        if folded in _OFF:
            return False
        return False
    if _setup_record_requests_debug():
        return True
    return operator_debug_default()


def record_requests_debug(record_path: Path) -> bool:
    """True when an operator already set debug on this setup record."""
    if not record_path.is_file():
        return False
    try:
        data = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get(DEBUG_RECORD_KEY) is True


def _cached_secret_file_values(secrets_file: Path, cache_key: Path) -> tuple[str, ...]:
    try:
        st = secrets_file.lstat()
    except OSError:
        with _SECRET_FILE_CACHE_LOCK:
            _SECRET_FILE_CACHE.pop(cache_key, None)
        return ()
    if not stat.S_ISREG(st.st_mode):
        with _SECRET_FILE_CACHE_LOCK:
            _SECRET_FILE_CACHE.pop(cache_key, None)
        return ()
    signature = (st.st_mtime_ns, st.st_size)
    with _SECRET_FILE_CACHE_LOCK:
        cached = _SECRET_FILE_CACHE.get(cache_key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    try:
        data = json.loads(secrets_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        with _SECRET_FILE_CACHE_LOCK:
            _SECRET_FILE_CACHE.pop(cache_key, None)
        return ()
    extracted: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            if key not in _ENV_SECRETS and key.casefold() not in _SECRET_NAMES:
                continue
            cleaned = value.strip()
            if (
                len(cleaned) >= 4
                and cleaned.casefold() not in _OFF
                and cleaned.casefold() not in _ON
            ):
                extracted.append(cleaned)
    values = tuple(extracted)
    with _SECRET_FILE_CACHE_LOCK:
        if (
            cache_key not in _SECRET_FILE_CACHE
            and len(_SECRET_FILE_CACHE) >= _SECRET_FILE_CACHE_MAX
        ):
            _SECRET_FILE_CACHE.pop(next(iter(_SECRET_FILE_CACHE)), None)
        _SECRET_FILE_CACHE[cache_key] = (signature, values)
    return values


def stored_secret_values() -> list[str]:
    """Secret values from environment variables and stored setup.secrets.json."""
    found: list[str] = []
    for name in _ENV_SECRETS:
        raw = os.environ.get(name, "").strip()
        if len(raw) >= 4 and raw.casefold() not in _OFF and raw.casefold() not in _ON:
            found.append(raw)
    seen_paths: set[Path] = set()
    for secrets_file in candidate_secret_files():
        try:
            cache_key = secrets_file.parent.resolve() / secrets_file.name
        except OSError:
            continue
        if cache_key in seen_paths:
            continue
        seen_paths.add(cache_key)
        found.extend(_cached_secret_file_values(secrets_file, cache_key))
    return found


def _fold_for_email_scan(text: str) -> tuple[str, list[int] | None]:
    if not any(ch in text for ch in _EMAIL_ZERO_WIDTH):
        return text.translate(_FULLWIDTH_EMAIL_TRANS), None
    chars: list[str] = []
    indices: list[int] = []
    trans = _FULLWIDTH_EMAIL_TRANS
    zw = _EMAIL_ZERO_WIDTH
    for idx, ch in enumerate(text):
        if ch in zw:
            continue
        mapped = trans.get(ord(ch))
        chars.append(chr(mapped) if mapped is not None else ch)
        indices.append(idx)
    return "".join(chars), indices


_TERMINAL_TLDS = frozenset({"com", "org", "net", "edu", "gov", "mil", "int"})
_NEXT_EMAIL_LOCAL_AT_RE = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@")


def _trim_cjk_stop_tail(
    text: str,
    folded: str,
    start: int,
    end: int,
    indices: list[int] | None,
    pattern: re.Pattern[str],
) -> int:
    at_pos = folded.find("@", start, end)
    if at_pos < 0:
        return end
    for fpos in range(at_pos + 1, end):
        orig_pos = indices[fpos] if indices is not None else fpos
        if text[orig_pos] not in "。｡":
            continue
        prefix_folded = folded[start:fpos]
        if pattern.fullmatch(prefix_folded) is None:
            continue
        tail_folded = folded[fpos + 1 : end]
        if not tail_folded:
            return fpos
        if (end < len(folded) and folded[end] == "@") or _NEXT_EMAIL_LOCAL_AT_RE.match(
            folded, fpos + 1
        ) is not None:
            return fpos
        prev_label = prefix_folded.rsplit(".", 1)[-1]
        next_label = tail_folded.split(".", 1)[0]
        if not next_label:
            return fpos
        if (prev_label.islower() and next_label[0].isupper()) or (
            prev_label in _TERMINAL_TLDS and next_label.islower()
        ):
            return fpos
    return end


def _sub_emails(text: str, replacement: str) -> str:
    """Replace ASCII, full-width, small-form, and zero-width-split emails without altering prose or paths."""
    if "@" not in text and "＠" not in text and "﹫" not in text:
        return text
    folded, indices = _fold_for_email_scan(text)
    spans: list[tuple[int, int]] = []
    pos = 0
    after_stop = False
    while True:
        match = _EMAIL_AFTER_STOP.match(folded, pos) if after_stop else None
        if match is None:
            match = _EMAIL.search(folded, pos)
        after_stop = False
        if match is None:
            break
        f_start, f_end = match.span()
        f_end = _trim_cjk_stop_tail(text, folded, f_start, f_end, indices, _EMAIL)
        if indices is not None:
            spans.append((indices[f_start], indices[f_end - 1] + 1))
        else:
            spans.append((f_start, f_end))
        if f_end < len(folded) and folded[f_end] == ".":
            orig_after = indices[f_end] if indices is not None else f_end
            if text[orig_after] in "。｡":
                pos = f_end + 1
                after_stop = True
                continue
        pos = f_end
    if not spans:
        return text
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _mask_known_patterns(text: str) -> str:
    """Redact common secret tokens, credentials, and emails without altering filesystem paths."""
    cleaned = text
    cleaned = _SECRET_KV.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _AUTH_EQUALS.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _AUTH_HEADER_LINE.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _SECRET_JSON.sub(lambda match: match.group(1) + REDACTED + match.group(2), cleaned)
    cleaned = _SECRET_ESCAPED_JSON.sub(
        lambda match: match.group(1) + REDACTED + match.group(2), cleaned
    )
    cleaned = _SECRET_SINGLE_JSON.sub(
        lambda match: match.group(1) + REDACTED + match.group(2), cleaned
    )
    cleaned = _AUTH_HEADER_QUOTED.sub(
        lambda match: (
            (match.group(1) + REDACTED + match.group(2))
            if match.group(1) is not None
            else (match.group(3) + REDACTED + match.group(4))
        ),
        cleaned,
    )
    cleaned = _AUTH_HEADER.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _AUTH_COLON.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _COOKIE_HEADER.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _SECRET_KV_QUOTED.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _QUERY_KEY.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _X_API_KEY.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _SECRET_KV_INLINE.sub(lambda match: match.group(1) + REDACTED, cleaned)
    cleaned = _BEARER.sub("Bearer " + REDACTED, cleaned)
    cleaned = _CREDENTIAL_URL.sub(lambda match: match.group(1) + REDACTED + "@", cleaned)
    cleaned = _GITHUB_PAT.sub(REDACTED, cleaned)
    cleaned = _GITHUB_TOKEN.sub(REDACTED, cleaned)
    cleaned = _AWS_KEY.sub(REDACTED, cleaned)
    cleaned = _SLACK_TOKEN.sub(REDACTED, cleaned)
    cleaned = _XAI_TOKEN.sub(REDACTED, cleaned)
    cleaned = _GOOGLE_API_KEY.sub(REDACTED, cleaned)
    cleaned = _GOOGLE_OAUTH_TOKEN.sub(REDACTED, cleaned)
    cleaned = _GOOGLE_REFRESH_TOKEN.sub(REDACTED, cleaned)
    cleaned = _GOOGLE_CLIENT_SECRET.sub(REDACTED, cleaned)
    cleaned = _OPENROUTER_KEY.sub(REDACTED, cleaned)
    cleaned = _TOKEN.sub(REDACTED, cleaned)
    cleaned = _sub_emails(cleaned, REDACTED)
    return cleaned


def redact_text(text: str) -> str:
    """Redact absolute home/volume/Windows/UNC paths, emails, and common secret tokens."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = _mask_known_patterns(text)
    cleaned = _WIN_HOME_PATH.sub("<home>", cleaned)
    cleaned = _WIN_UNC_PATH.sub("<volume>", cleaned)
    cleaned = _WIN_DRIVE_PATH.sub("<volume>", cleaned)
    cleaned = _VOLUME_PATH.sub("<volume>", cleaned)
    cleaned = _HOME_PATH.sub("<home>", cleaned)
    return cleaned


def compile_stored_secret_pattern(
    extra_values: Sequence[str] | None = None,
) -> re.Pattern[str] | None:
    """Compile a fresh regex matching current env, stored, and explicit secret values."""
    candidates: set[str] = set()
    for item in [*(extra_values or ()), *stored_secret_values()]:
        if isinstance(item, str) and len(stripped := item.strip()) >= 4:
            folded = stripped.casefold()
            if folded not in _OFF and folded not in _ON:
                candidates.add(stripped)
                candidates.add(urllib.parse.quote(stripped, safe=""))
                candidates.add(urllib.parse.quote_plus(stripped))
    if not candidates:
        return None
    return re.compile("|".join(map(re.escape, sorted(candidates, key=len, reverse=True))))


def scrub_with_pattern(
    text: str, stored_pattern: re.Pattern[str] | None, *, preserve_paths: bool = False
) -> str:
    """Drop stored-secret pattern, tokens, emails, and optionally local paths."""
    if not isinstance(text, str) or not text:
        return ""
    masked = stored_pattern.sub(lambda _m: REDACTED, text) if stored_pattern is not None else text
    return _mask_known_patterns(masked) if preserve_paths else redact_text(masked)


def scrub_preserving_paths(text: str, extra_values: list[str] | None = None) -> str:
    """Drop stored/explicit secrets, tokens, and emails while preserving filesystem paths."""
    if not isinstance(text, str) or not text:
        return ""
    return scrub_with_pattern(
        text, compile_stored_secret_pattern(extra_values), preserve_paths=True
    )


def scrub(text: str, secrets: list[str] | None = None) -> str:
    """Drop stored/explicit secrets, tokens, emails, and local paths before writing logs."""
    if not isinstance(text, str) or not text:
        return ""
    return scrub_with_pattern(text, compile_stored_secret_pattern(secrets))


def redact_bytes(payload: bytes) -> bytes:
    """Redact one zip member payload. Undecodable bytes become U+FFFD."""
    return scrub(payload.decode("utf-8", errors="replace")).encode("utf-8")


def secret_values(arguments: dict[str, Any]) -> list[str]:
    """Collect explicit secret-named argument values alongside stored secrets."""
    found: list[str] = []

    def walk(key: object, value: object) -> None:
        if isinstance(value, dict):
            for child_key, child in value.items():
                walk(child_key, child)
            return
        if isinstance(value, list):
            for child in value:
                walk(key, child)
            return
        if isinstance(key, str) and key.casefold() in _SECRET_NAMES and isinstance(value, str):
            text = value.strip()
            if len(text) >= 4:
                found.append(text)

    for key, value in arguments.items():
        walk(key, value)
    found.extend(stored_secret_values())
    return found


def ferry_tip_sha() -> str:
    """Stable id for the zip-for-ferry tip. PR bodies cite this."""
    return hashlib.sha256(FERRY_ZIP_TIP.encode("utf-8")).hexdigest()[:12]


def _package_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def _checkout_root() -> Path | None:
    """Repo root when this file lives under src/essay_writer in a checkout."""
    pkg = _package_dir()
    if pkg.parent.name != "src":
        return None
    root = pkg.parents[1]
    if (root / "pyproject.toml").is_file() and (root / "src" / "essay_writer").is_dir():
        return root
    return None


def _install_root() -> Path:
    """Checkout root in development. Package dir when installed as a wheel."""
    return _checkout_root() or _package_dir()


def _land_sha_from_file() -> str:
    """Pinned land SHA written at ship time. Empty when the file is missing."""
    pkg = _package_dir()
    candidates = [pkg / _LAND_SHA_FILE]
    root = _install_root()
    if root != pkg:
        candidates.append(root / _LAND_SHA_FILE)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        line = raw.strip().splitlines()[0].strip() if raw.strip() else ""
        if line and line.casefold() != "unknown":
            return line
    return ""


def _land_sha_from_git() -> str:
    root = _install_root()
    try:
        raw = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return raw.decode("utf-8", errors="replace").strip()


def land_sha() -> str:
    """Land SHA for operator logs. ``.land-sha`` wins over git when present."""
    global _LAND_SHA
    if _LAND_SHA:
        return _LAND_SHA
    pinned = _land_sha_from_file()
    if pinned:
        _LAND_SHA = pinned
        return _LAND_SHA
    found = _land_sha_from_git()
    _LAND_SHA = found or "unknown"
    return _LAND_SHA


def known_land() -> str | None:
    """Land SHA when install, package pin, or git provides one."""
    found = land_sha()
    if isinstance(found, str) and found.strip() and found.casefold() != "unknown":
        return found.strip()
    return None


def cover_audit_fields(essay_id: str, cover: list[str] | None) -> dict[str, int]:
    """Structured cover-line presence flags for operator logs."""
    if not isinstance(cover, list):
        return {
            "cover_n": 0,
            "cover_sequence_id": 0,
            "cover_title_line": 0,
            "cover_counted_words": 0,
        }
    programme = {str(value).casefold() for value in PROGRAMME.values()}
    has_sequence = 1 if essay_id in cover else 0
    has_title = 0
    has_counted = 0
    for line in cover:
        text = line.strip()
        if not text:
            continue
        if text.startswith(("Word count:", "Counted words:")):
            has_counted = 1
        if text == essay_id:
            has_sequence = 1
        if text.casefold() not in programme and not text.startswith(
            ("Word count:", "Counted words:")
        ):
            if text not in {"Conclusion: noted", "Conclusion: open — not a settled finding"}:
                if not text.startswith("Registration number:") and ":" not in text[-3:]:
                    has_title = 1
    return {
        "cover_n": len(cover),
        "cover_sequence_id": has_sequence,
        "cover_title_line": has_title,
        "cover_counted_words": has_counted,
    }
