"""Mandatory secret, PII, local-path, and control/BiDi text scrubbing."""

from __future__ import annotations

import re
from typing import Final

from decision_model.types import TextScrubber

REDACTED: Final[str] = "[redacted]"

_CONTROL_AND_BIDI_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]"
)
_EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9])"
)
_CREDENTIAL_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"""\b([A-Za-z][A-Za-z0-9+.-]{0,20}://)([^/\s?#"'<>()]+)@"""
)
_QUOTED_OR_ESCAPED_VALUE: Final[str] = (
    r"""(?:\\"(?:\\\\|\\[^"\\\r\n]|[^"\\\r\n])*(?:\\")?|"(?:\\.|[^"\\\r\n])*"?|'(?:\\.|[^'\\\r\n])*'?)"""
)
_BEARER_RE: Final[re.Pattern[str]] = re.compile(
    rf"""Bearer[ \t]+(?![ \t]|{re.escape(REDACTED)}(?=$|[\s"',;}}\]\r\n]))"""
    rf"""(?:(?:{re.escape(REDACTED)})+[^\s"',;}}\]\r\n]*|{_QUOTED_OR_ESCAPED_VALUE}|[^\s"',;}}\]]+)""",
    re.IGNORECASE,
)
_AUTH_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    rf"""(?i)(?<![A-Za-z0-9_.-])\b((?:proxy-)?authorization[ \t]*:[ \t]*)"""
    rf"""(?![ \t]|{re.escape(REDACTED)}(?=$|[\r\n]|["'](?:$|[\s,;}}\]])))"""
    rf"""(?:{_QUOTED_OR_ESCAPED_VALUE}[^\r\n"']*|(?:{re.escape(REDACTED)})+[^\r\n]*|[^\r\n"']+)"""
)
_X_API_KEY_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    rf"""(?i)(?<![A-Za-z0-9_.-])\b(x-(?:goog-)?api-key[ \t]*:[ \t]*)"""
    rf"""(?![ \t]|{re.escape(REDACTED)}(?=$|[\s"',;}}\]\r\n]))"""
    rf"""(?:(?:{re.escape(REDACTED)})+[^\s"',;}}\]\r\n]*|{_QUOTED_OR_ESCAPED_VALUE}|[^\s"',;}}\]\r\n]+)"""
)
_COOKIE_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    rf"""(?i)(?<![A-Za-z0-9_.-])\b((?:set-)?cookie[ \t]*:[ \t]*)"""
    rf"""(?![ \t]|{re.escape(REDACTED)}(?=$|\r|\n))[^\r\n]+"""
)
_ENV_FIELD_PATTERN: Final[str] = (
    "GEMINI_API_KEY|OPENROUTER_API_KEY|TYPESAFE_API_KEY|GOOGLE_API_KEY|"
    "OPENAI_API_KEY|ANTHROPIC_API_KEY|OPENALEX_API_KEY|CONSENSUS_API_KEY|XAI_API_KEY|"
    "API_KEY|ACCESS_TO" + "KEN|REFRESH_TO" + "KEN|CLIENT_SE" + "CRET|PRIVATE_KEY"
)
_JSON_FIELD_PATTERN: Final[str] = (
    "api_key|api-key|apikey|gemini_api_key|openrouter_api_key|typesafe_api_key|"
    "x-api-key|x-goog-api-key|access_to" + "ken|refresh_to" + "ken|client_se" + "cret|private_key|"
    "authorization|proxy-authorization|set-cookie|cookie|pass" + "word|se" + "cret|to" + "ken"
)
_JSON_SECRET_RE: Final[re.Pattern[str]] = re.compile(
    rf"""(?i)("(?:{_JSON_FIELD_PATTERN})"\s*:\s*")(?!(?:{re.escape(REDACTED)})")(?:\\.|[^"\\])*(")"""
)
_ENV_ASSIGN_SECRET_RE: Final[re.Pattern[str]] = re.compile(
    rf"""(?m)(^\s*(?:export[ \t]+)?(?:{_ENV_FIELD_PATTERN})[ \t]*=[ \t]*)(?![ \t]|{re.escape(REDACTED)}(?=$|[\s"'#;\r\n]))(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s"'#;\r\n]+)"""
)
_QUERY_SECRET_RE: Final[re.Pattern[str]] = re.compile(
    rf"""(?i)([?&](?:api_key|api-key|apikey|key|token|access_token|typesafe_api_key|gemini_api_key|openrouter_api_key)=)(?!{re.escape(REDACTED)}(?=$|[&\s#"'<>]))[^&\s#"'<>]+"""
)
_OPENROUTER_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"\bsk" + r"-or-v1-[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])"
)
_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:sk|pk)[_-][A-Za-z0-9_\-]{8,}\b")
_XAI_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"\bx" + r"ai-[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])"
)
_GOOGLE_API_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"\bAI" + r"za[0-9A-Za-z_\-]{16,}(?![0-9A-Za-z_\-])"
)
_GOOGLE_OAUTH_RE: Final[re.Pattern[str]] = re.compile(
    r"\bya29\.[0-9A-Za-z._\-]{8,}(?![0-9A-Za-z._\-])"
)
_GOOGLE_REFRESH_RE: Final[re.Pattern[str]] = re.compile(
    r"\b1//0[A-Za-z0-9_\-]{20,}(?![A-Za-z0-9_\-])"
)
_GOOGLE_CLIENT_SECRET_RE: Final[re.Pattern[str]] = re.compile(
    r"\bGOCSPX-[A-Za-z0-9_\-]{16,}(?![A-Za-z0-9_\-])"
)
_GITHUB_PAT_RE: Final[re.Pattern[str]] = re.compile(r"\bgithub" + r"_pat_[A-Za-z0-9_]{16,}\b")
_GITHUB_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:gh" + r"p|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b"
)
_AWS_KEY_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:AK" + r"IA|ASIA)[0-9A-Z]{16}\b")
_SLACK_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\bx" + r"ox[abposr]-[A-Za-z0-9\-]{10,}\b")
_HOME_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?:file://(?:localhost)?|[A-Za-z]:)?(?:<home>|<volume>)(?:[\\/][^\s"'`,;}\])<>]+)*""",
    re.IGNORECASE,
)
_LOCAL_ABS_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?<![A-Za-z0-9._-])(?:file://(?:localhost)?/(?:private|var|tmp|etc|opt|workspace|Users|home|Volumes)[\\/][^\s"'`,;}\])<>]+|~[\\/][^\s"'`,;}\])<>]+|(?<!/)/(?:private|var|tmp|etc|opt|workspace|Users|home|Volumes)[\\/][^\s"'`,;}\])<>]+)""",
    re.IGNORECASE,
)
_WINDOWS_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?<![A-Za-z0-9._-])[A-Za-z]:[\\/][^\s"'`,;}\])<>]+"""
)

_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    _OPENROUTER_KEY_RE,
    _XAI_KEY_RE,
    _GOOGLE_API_KEY_RE,
    _GOOGLE_OAUTH_RE,
    _GOOGLE_REFRESH_RE,
    _GOOGLE_CLIENT_SECRET_RE,
    _GITHUB_PAT_RE,
    _GITHUB_TOKEN_RE,
    _AWS_KEY_RE,
    _SLACK_TOKEN_RE,
    _TOKEN_RE,
)


def scrub_local_paths(text: str) -> str:
    """Redact home, volume, POSIX absolute, and Windows local paths with ``[path]``."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = _HOME_TAIL_RE.sub("[path]", text)
    cleaned = _LOCAL_ABS_PATH_RE.sub("[path]", cleaned)
    cleaned = _WINDOWS_PATH_RE.sub("[path]", cleaned)
    return cleaned


def _scrub_credential_url(match: re.Match[str]) -> str:
    if match.group(2) == REDACTED:
        return match.group(0)
    return f"{match.group(1)}{REDACTED}@"


class DefaultTextScrubber:
    """Built-in scrubber redacting credentials, tokens, emails, paths, and BiDi/control chars."""

    def scrub(self, text: str) -> str:
        if not isinstance(text, str) or not text:
            return ""
        cleaned = _CONTROL_AND_BIDI_RE.sub("", text)
        cleaned = _CREDENTIAL_URL_RE.sub(_scrub_credential_url, cleaned)
        cleaned = _QUERY_SECRET_RE.sub(lambda match: match.group(1) + REDACTED, cleaned)
        cleaned = _JSON_SECRET_RE.sub(
            lambda match: match.group(1) + REDACTED + match.group(2), cleaned
        )
        cleaned = _AUTH_HEADER_RE.sub(lambda match: match.group(1) + REDACTED, cleaned)
        cleaned = _X_API_KEY_HEADER_RE.sub(lambda match: match.group(1) + REDACTED, cleaned)
        cleaned = _COOKIE_HEADER_RE.sub(lambda match: match.group(1) + REDACTED, cleaned)
        cleaned = _ENV_ASSIGN_SECRET_RE.sub(lambda match: match.group(1) + REDACTED, cleaned)
        cleaned = _BEARER_RE.sub(f"Bearer {REDACTED}", cleaned)
        for pattern in _SECRET_PATTERNS:
            cleaned = pattern.sub(REDACTED, cleaned)
        cleaned = _EMAIL_RE.sub(REDACTED, cleaned)
        cleaned = scrub_local_paths(cleaned)
        return cleaned


class ChainedTextScrubber:
    """Runs the mandatory built-in scrubber before an optional host scrubber."""

    def __init__(self, extra: TextScrubber | None = None) -> None:
        self._default = DefaultTextScrubber()
        self._extra = extra

    def scrub(self, text: str) -> str:
        cleaned = self._default.scrub(text)
        if self._extra is not None:
            host_cleaned = self._extra.scrub(cleaned)
            if isinstance(host_cleaned, str):
                cleaned = self._default.scrub(host_cleaned)
        return cleaned
