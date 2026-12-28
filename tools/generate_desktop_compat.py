"""Generate deterministic ``desktop-compat.json`` release compatibility manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path

_TOOLS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TOOLS_DIR.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from check_release_version import pyproject_version  # noqa: E402

from essay_writer.workspace.paths import has_symlink_ancestor, is_link  # noqa: E402

SCHEMA_VERSION = 1
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")

RAW_INPUT_SPECS: tuple[tuple[str, str], ...] = (
    ("mcp_schemas_sha256", "tests/snapshots/mcp_schemas.json"),
    ("openrouter_policy_sha256", "contracts/openrouter-policy.json"),
    ("i18n_shared_sha256", "contracts/i18n-shared.json"),
    ("security_vectors_sha256", "contracts/security-vectors.json"),
    ("camp_cite_schema_sha256", "contracts/camp-cite-schema.json"),
    ("client_responses_sha256", "contracts/client-responses.json"),
    ("runtime_launcher_sha256", "src/essay_writer/install/dsh_plugin/assets/launcher.mjs"),
    ("runtime_requirements_sha256", "requirements-runtime.txt"),
)

UI_STYLE_GUIDE_REL = "docs/ui-style.md"
UI_STYLESHEET_REL = "ui/sources/src/styles.css"

REQUIRED_STYLE_GUIDE_MENTIONS: tuple[str, ...] = (
    "ui/sources/src/styles.css",
    "--ui-bg-primary",
    "--ui-text-primary",
    "--ui-border-primary",
    "--ui-ring-primary",
    "--ui-font-sans",
    "success",
    "info",
    "warning",
    "danger",
)

REQUIRED_SEMANTIC_TOKENS: tuple[str, ...] = (
    "--ui-bg-primary",
    "--ui-bg-secondary",
    "--ui-bg-tertiary",
    "--ui-bg-info",
    "--ui-bg-success",
    "--ui-bg-warning",
    "--ui-bg-danger",
    "--ui-text-primary",
    "--ui-text-secondary",
    "--ui-text-tertiary",
    "--ui-text-info",
    "--ui-text-success",
    "--ui-text-warning",
    "--ui-text-danger",
    "--ui-border-primary",
    "--ui-border-secondary",
    "--ui-border-info",
    "--ui-border-warning",
    "--ui-border-danger",
    "--ui-ring-primary",
)

_UI_DECL_NAME_RE = re.compile(r"^(--ui-[a-z0-9-]+)\s*:\s*([\s\S]+)$")
_OUTSIDE_UI_DECL_RE = re.compile(r"--ui-[a-z0-9-]+\s*:")
_VAR_FALLBACK_RE = re.compile(r"^var\(\s*--(?:color|font)-[a-z0-9-]+\s*,\s*([\s\S]+)\)$")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _assert_no_symlink(label: str, path: Path) -> Path:
    expanded = Path(path).expanduser()
    abs_path = Path(os.path.abspath(str(expanded)))
    if (
        is_link(expanded)
        or has_symlink_ancestor(expanded)
        or has_symlink_ancestor(abs_path)
        or (not expanded.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        raise ValueError(f"Refused symlink or symlink ancestor for {label}: {path}")
    return expanded


def _read_safe_repo_file(root: Path, rel_path: str) -> bytes:
    if not rel_path or rel_path.startswith("/") or "\\" in rel_path or "\x00" in rel_path:
        raise ValueError(f"Invalid relative repository path: {rel_path!r}")
    parts = rel_path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Invalid relative repository path: {rel_path!r}")
    safe_root = _assert_no_symlink("repository root", root)
    if not safe_root.is_dir():
        raise ValueError(f"Repository root does not exist: {root}")
    root_resolved = safe_root.resolve()
    cursor = safe_root
    for index, part in enumerate(parts):
        cursor = cursor / part
        if is_link(cursor):
            raise ValueError(f"Refused symlink inside repository: {rel_path}")
        if index < len(parts) - 1:
            if not cursor.is_dir():
                raise ValueError(f"Missing directory for repository file: {rel_path}")
        elif not cursor.is_file():
            raise ValueError(f"Missing regular repository file: {rel_path}")
    resolved = cursor.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Repository path escapes root: {rel_path}") from exc
    return cursor.read_bytes()


def _read_safe_wheel(wheel_path: Path) -> bytes:
    safe_wheel = _assert_no_symlink("wheel", wheel_path)
    if not safe_wheel.is_file():
        raise ValueError(f"Wheel file does not exist: {wheel_path}")
    return safe_wheel.read_bytes()


def _strip_css_comments(css_text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(css_text)
    quote: str | None = None
    while i < n:
        ch = css_text[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(css_text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and css_text[i + 1] == "*":
            end = css_text.find("*/", i + 2)
            if end == -1:
                raise ValueError("Unterminated CSS comment")
            i = end + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_css_strings(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
                out.append(ch)
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _iter_top_level_css_rules(css_text: str) -> list[tuple[str, str]]:
    rules: list[tuple[str, str]] = []
    i = 0
    n = len(css_text)
    depth = 0
    quote: str | None = None
    sel_start = 0
    body_start = 0
    selector = ""
    while i < n:
        ch = css_text[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            i += 1
            continue
        if ch == ";" and depth == 0:
            sel_start = i + 1
        elif ch == "{":
            if depth == 0:
                selector = css_text[sel_start:i]
                body_start = i + 1
            depth += 1
        elif ch == "}":
            if depth == 0:
                raise ValueError("Unbalanced closing brace in CSS")
            depth -= 1
            if depth == 0:
                rules.append((selector, css_text[body_start:i]))
                sel_start = i + 1
        i += 1
    if depth != 0:
        raise ValueError("Unbalanced opening brace in CSS")
    return rules


def _split_declarations(body: str) -> list[str]:
    parts: list[str] = []
    start = 0
    i = 0
    n = len(body)
    quote: str | None = None
    paren_depth = 0
    while i < n:
        ch = body[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
        elif ch == "(":
            paren_depth += 1
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
        elif ch == ";" and paren_depth == 0:
            parts.append(body[start:i])
            start = i + 1
        i += 1
    tail = body[start:]
    if tail.strip():
        parts.append(tail)
    return parts


def _unwrap_fallback(raw_value: str) -> str:
    trimmed = raw_value.strip()
    match = _VAR_FALLBACK_RE.match(trimmed)
    if match is not None:
        return match.group(1).strip()
    return trimmed


def _parse_ui_tokens_block(body: str, theme: str) -> dict[str, str]:
    tokens: dict[str, str] = {}
    for decl in _split_declarations(body):
        match = _UI_DECL_NAME_RE.match(decl.strip())
        if match is not None:
            tokens[match.group(1)] = _unwrap_fallback(match.group(2))
    for required in REQUIRED_SEMANTIC_TOKENS:
        if not tokens.get(required):
            raise ValueError(f"Missing required {theme} semantic token: {required}")
    return tokens


def extract_ui_tokens(style_guide_text: str, stylesheet_text: str) -> dict[str, dict[str, str]]:
    """Extract light and dark ``--ui-*`` token maps, ignoring metadata and non-token CSS."""
    for needle in REQUIRED_STYLE_GUIDE_MENTIONS:
        if needle not in style_guide_text:
            raise ValueError(f"{UI_STYLE_GUIDE_REL} is missing required reference: {needle}")
    css_no_comments = _strip_css_comments(stylesheet_text)
    light_body: str | None = None
    dark_body: str | None = None
    for raw_selector, body in _iter_top_level_css_rules(css_no_comments):
        selector = " ".join(raw_selector.strip().split())
        if selector == ":root":
            if light_body is not None:
                raise ValueError("Duplicate :root CSS rule block")
            light_body = body
        elif selector == '[data-theme="dark"]':
            if dark_body is not None:
                raise ValueError('Duplicate [data-theme="dark"] CSS rule block')
            dark_body = body
        elif _OUTSIDE_UI_DECL_RE.search(_strip_css_strings(body)):
            raise ValueError(f"Unexpected --ui-* declaration outside token block: {selector}")
    if light_body is None:
        raise ValueError("Could not find CSS block for :root")
    if dark_body is None:
        raise ValueError('Could not find CSS block for [data-theme="dark"]')
    light = _parse_ui_tokens_block(light_body, "light")
    dark = _parse_ui_tokens_block(dark_body, "dark")
    return {"dark": dark, "light": light}


def _utf16_key(text: str) -> bytes:
    # RFC 8785 §3.2.3 sorts object member names by UTF-16 code units.
    return text.encode("utf-16-be")


def canonical_ui_tokens_json(tokens: Mapping[str, Mapping[str, str]]) -> bytes:
    """Serialize only ``dark`` and ``light`` token maps as RFC 8785 JCS UTF-8 bytes."""
    for theme in ("dark", "light"):
        if theme not in tokens or not isinstance(tokens[theme], Mapping):
            raise ValueError(f"UI tokens mapping is missing required {theme!r} map")
    ordered: dict[str, dict[str, str]] = {}
    for theme in sorted(("dark", "light"), key=_utf16_key):
        theme_map = tokens[theme]
        entries: dict[str, str] = {}
        for key in sorted(theme_map.keys(), key=_utf16_key):
            value = theme_map[key]
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError(f"UI token entries for {theme!r} must map str -> str")
            entries[key] = value
        ordered[theme] = entries
    return json.dumps(
        ordered,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=False,
    ).encode("utf-8")


def compute_ui_tokens_sha256(style_guide_text: str, stylesheet_text: str) -> str:
    """Compute SHA-256 over canonical RFC 8785 JCS bytes of extracted UI token values."""
    return _sha256_hex(
        canonical_ui_tokens_json(extract_ui_tokens(style_guide_text, stylesheet_text))
    )


def _project_version(root: Path) -> str:
    raw = _read_safe_repo_file(root, "pyproject.toml").decode("utf-8")
    version = pyproject_version(raw)
    if not SEMVER_RE.fullmatch(version):
        raise ValueError(f"Invalid pyproject.toml [project].version: {version!r}")
    return version


def build_manifest(
    *,
    root: Path,
    wheel_path: Path,
    tag: str | None = None,
) -> dict[str, object]:
    """Build a deterministic compatibility manifest bound to the repository and wheel."""
    project_version = _project_version(root)
    if tag is not None:
        tag_version = tag[1:] if tag.startswith("v") else tag
        if not SEMVER_RE.fullmatch(tag_version):
            raise ValueError(f"Invalid non-prerelease release tag: {tag!r}")
        if tag_version != project_version:
            raise ValueError(
                f"Tag {tag!r} ({tag_version}) does not match pyproject.toml version {project_version!r}"
            )
    expected_wheel_name = f"essay_writer-{project_version}-py3-none-any.whl"
    if wheel_path.name != expected_wheel_name:
        raise ValueError(
            f"Wheel filename {wheel_path.name!r} does not match expected {expected_wheel_name!r}"
        )
    wheel_sha256 = _sha256_hex(_read_safe_wheel(wheel_path))
    raw_hashes = {
        key: _sha256_hex(_read_safe_repo_file(root, rel_path)) for key, rel_path in RAW_INPUT_SPECS
    }
    style_guide_text = _read_safe_repo_file(root, UI_STYLE_GUIDE_REL).decode("utf-8")
    stylesheet_text = _read_safe_repo_file(root, UI_STYLESHEET_REL).decode("utf-8")
    ui_tokens_sha256 = compute_ui_tokens_sha256(style_guide_text, stylesheet_text)
    return {
        "schema_version": SCHEMA_VERSION,
        "core_version": project_version,
        "wheel_filename": wheel_path.name,
        "wheel_sha256": wheel_sha256,
        "inputs": {
            "mcp_schemas_sha256": raw_hashes["mcp_schemas_sha256"],
            "ui_tokens_sha256": ui_tokens_sha256,
            "openrouter_policy_sha256": raw_hashes["openrouter_policy_sha256"],
            "i18n_shared_sha256": raw_hashes["i18n_shared_sha256"],
            "security_vectors_sha256": raw_hashes["security_vectors_sha256"],
            "camp_cite_schema_sha256": raw_hashes["camp_cite_schema_sha256"],
            "client_responses_sha256": raw_hashes["client_responses_sha256"],
            "runtime_launcher_sha256": raw_hashes["runtime_launcher_sha256"],
            "runtime_requirements_sha256": raw_hashes["runtime_requirements_sha256"],
        },
    }


def render_manifest(manifest: Mapping[str, object]) -> str:
    """Render the manifest as deterministic pretty-printed UTF-8 JSON with trailing newline."""
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=_REPO_ROOT,
        help="Repository root containing pyproject.toml and contract inputs.",
    )
    parser.add_argument(
        "--wheel",
        type=Path,
        required=True,
        help="Path to the built essay_writer-<version>-py3-none-any.whl artifact.",
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="Optional release tag (e.g. v1.2.3) verified against pyproject.toml.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write the manifest JSON to this path instead of stdout.",
    )
    args = parser.parse_args(argv)
    try:
        manifest = build_manifest(root=args.root, wheel_path=args.wheel, tag=args.tag)
        rendered = render_manifest(manifest)
        if args.output is not None:
            safe_output = _assert_no_symlink("--output", args.output)
            _assert_no_symlink("--output parent", safe_output.parent)
            safe_output.parent.mkdir(parents=True, exist_ok=True)
            safe_output.write_text(rendered, encoding="utf-8")
        else:
            sys.stdout.write(rendered)
    except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
