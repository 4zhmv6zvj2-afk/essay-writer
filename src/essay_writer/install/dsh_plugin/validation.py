"""Constants, path helpers, and validators for the DeepSeek Harness plugin."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Final, Literal

from essay_writer.workspace.paths import is_link

DSH_PACKAGE_NAME: Final[str] = "@local/essay-writer-mcp"
DSH_NPM_PACKAGE_NAME: Final[str] = "dsh-essay-writer"
DSH_WRITER_SERVER_NAME: Final[str] = "essay_writer"
DSH_REVIEWER_SERVER_NAME: Final[str] = "essay_reviewer"
DSH_UI_BRIDGE_ROW_ID: Final[str] = "essay-writer-ui"
DSH_WRITER_TIMEOUT_MS: Final[int] = 300_000
DSH_REVIEWER_TIMEOUT_MS: Final[int] = 120_000
DSH_NPM_STARTUP_TIMEOUT_MS: Final[int] = 180_000
DSH_NPM_NODE_ENGINE: Final[str] = "^22.19.0 || >=24.0.0"
DSH_NPM_DSH_ENGINE: Final[str] = ">=0.3.0-rc.2"
DSH_GITHUB_REPO: Final[str] = "4zhmv6zvj2-afk/essay-writer"
DSH_PLUGIN_DESCRIPTION: Final[str] = (
    "Go from an assignment to a Harvard or APA Word (.docx) essay: "
    "research and download journal articles, then draft with optional decision model checks."
)
DSH_NPM_KEYWORDS: Final[tuple[str, ...]] = (
    "dsh-plugin",
    "deepseek-harness",
    "dsh",
    "cordis",
    "mcp",
    "essay",
    "academic",
)
DSH_NPM_FORWARDED_RUNTIME_ENV_VARS: Final[tuple[str, ...]] = (
    "DSH_HOME",
    "DSH_PRIMARY_RUNTIME",
)
DSH_MARKET_ICON_MAX_BYTES: Final[int] = 32 * 1024
DSH_MARKET_MAX_PUBLISH_TIMESTAMP: Final[int] = 100_000_000_000
DSH_FORWARDED_ENV_VARS: Final[tuple[str, ...]] = (
    "OPENALEX_API_KEY",
    "CONSENSUS_API_KEY",
    "GEMINI_API_KEY",
    "TYPESAFE_API_KEY",
    "OPENROUTER_API_KEY",
)
DSH_CLIENT_INJECT_PACKAGES: Final[tuple[str, ...]] = (
    "@deepseek-ai/dsh-api-remotes",
    "@deepseek-ai/dsh-client-connection",
    "@deepseek-ai/dsh-client-locale",
    "@deepseek-ai/dsh-client-ui-conversation",
    "@deepseek-ai/dsh-client-ui-sidebar-right",
    "@deepseek-ai/dsh-client-ui-slots",
)

PACKAGE_NAME_PLACEHOLDER: Final[str] = "__DSH_PACKAGE_NAME__"
PACKAGE_NAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,127}\Z"
)
PROFILE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
SEMVER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)
SHA256_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}\Z")
WHEEL_FILENAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^essay_writer-[0-9A-Za-z._-]+-py3-none-any\.whl\Z"
)


def default_dsh_plugin_dir() -> Path:
    """Stable default DeepSeek Harness plugin bundle directory outside the repo."""
    return Path.home() / ".essay-writer" / "dsh-plugin"


def dsh_home() -> Path:
    """DeepSeek Harness home directory (``$DSH_HOME`` when set, else ``~/.dsh``)."""
    raw = os.environ.get("DSH_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".dsh"


def has_control_chars(value: str) -> bool:
    """Return True when ``value`` contains CR, LF, or NUL control characters."""
    return any(ch in value for ch in ("\n", "\r", "\x00"))


def has_yaml_control_chars(value: str) -> bool:
    """Return True when ``value`` contains C0/C1 controls or Unicode line separators."""
    return any(
        ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F or ch in ("\u2028", "\u2029") for ch in value
    )


def yaml_single_quote(value: str) -> str:
    """Quote a YAML scalar in single quotes after rejecting unsafe control characters."""
    if has_yaml_control_chars(value):
        raise ValueError("DeepSeek Harness YAML value contains an unsafe control character.")
    return "'" + value.replace("'", "''") + "'"


def validate_dsh_profile_name(name: str) -> str:
    """Validate a DeepSeek Harness profile name or raise ``ValueError``."""
    if not isinstance(name, str) or ".." in name or PROFILE_NAME_RE.fullmatch(name) is None:
        raise ValueError(
            "DeepSeek Harness profile name must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ "
            "and must not contain '..'."
        )
    return name


def validate_dsh_package_name(name: str) -> str:
    """Validate a DeepSeek Harness plugin package name or raise ``ValueError``."""
    if (
        not isinstance(name, str)
        or not name
        or ".." in name
        or has_yaml_control_chars(name)
        or PACKAGE_NAME_RE.fullmatch(name) is None
    ):
        raise ValueError(
            "DeepSeek Harness package name must be a valid scoped or unscoped lowercase "
            "npm package name without quotes, whitespace, or control characters."
        )
    return name


def validate_dsh_semver(version: str) -> str:
    """Validate a strict SemVer string for npm/market metadata or raise ``ValueError``."""
    if (
        not isinstance(version, str)
        or not version
        or ".." in version
        or has_yaml_control_chars(version)
        or SEMVER_RE.fullmatch(version) is None
    ):
        raise ValueError(f"Invalid SemVer version for DeepSeek Harness package: {version!r}")
    return version


def compare_semver(left: str, right: str) -> int:
    """Compare two validated SemVer strings according to SemVer 2.0.0 precedence."""
    m_left = SEMVER_RE.fullmatch(left)
    m_right = SEMVER_RE.fullmatch(right)
    if m_left is None or m_right is None:
        raise ValueError("Cannot compare invalid SemVer strings.")
    core_left = (int(m_left.group(1)), int(m_left.group(2)), int(m_left.group(3)))
    core_right = (int(m_right.group(1)), int(m_right.group(2)), int(m_right.group(3)))
    if core_left != core_right:
        return -1 if core_left < core_right else 1
    pre_left = m_left.group(4)
    pre_right = m_right.group(4)
    if pre_left == pre_right:
        return 0
    if pre_left is None:
        return 1
    if pre_right is None:
        return -1
    left_ids = pre_left.split(".")
    right_ids = pre_right.split(".")
    for lid, rid in zip(left_ids, right_ids, strict=False):
        if lid == rid:
            continue
        l_num = lid.isdigit()
        r_num = rid.isdigit()
        if l_num and r_num:
            return -1 if int(lid) < int(rid) else 1
        if l_num != r_num:
            return -1 if l_num else 1
        return -1 if lid < rid else 1
    if len(left_ids) == len(right_ids):
        return 0
    return -1 if len(left_ids) < len(right_ids) else 1


def validate_mode(mode: str) -> Literal["local", "npm"]:
    """Validate bundle mode (``'local'`` or ``'npm'``)."""
    if mode == "local":
        return "local"
    if mode == "npm":
        return "npm"
    raise ValueError(f"Unsupported DeepSeek Harness bundle mode: {mode!r}")


def resolve_package_name(package_name: str | None, mode: Literal["local", "npm"]) -> str:
    """Resolve and validate the target DSH package name for ``mode``."""
    default_name = DSH_NPM_PACKAGE_NAME if mode == "npm" else DSH_PACKAGE_NAME
    return validate_dsh_package_name(default_name if package_name is None else package_name)


def validate_dsh_sha256(digest: str) -> str:
    """Validate a lowercase 64-character SHA-256 hex digest or raise ``ValueError``."""
    if not isinstance(digest, str) or SHA256_RE.fullmatch(digest) is None:
        raise ValueError("SHA-256 digest must be 64 lowercase hexadecimal characters.")
    return digest


def resolve_dsh_profile(profile: str | None = None, *, home: Path | None = None) -> str:
    """Resolve the target DeepSeek Harness profile name.

    Precedence: explicit ``profile`` > ``DSH_PROFILE`` env var > existing
    non-symlink ``desktop`` profile > existing non-symlink ``web`` profile >
    fallback ``"desktop"``.
    """
    if profile is not None:
        return validate_dsh_profile_name(profile)
    env_profile = os.environ.get("DSH_PROFILE", "").strip()
    if env_profile:
        return validate_dsh_profile_name(env_profile)
    base = Path(home).expanduser() if home is not None else dsh_home()
    profiles_dir = base / "profiles"
    if not is_link(base) and not is_link(profiles_dir) and profiles_dir.is_dir():
        for candidate in ("desktop", "web"):
            candidate_dir = profiles_dir / candidate
            if not is_link(candidate_dir) and candidate_dir.is_dir():
                return candidate
    return "desktop"
