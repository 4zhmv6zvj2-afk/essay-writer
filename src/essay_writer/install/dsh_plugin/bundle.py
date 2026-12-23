"""DeepSeek Harness plugin bundle rendering and safe leaf-first writing."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

import essay_ui
from essay_writer import __version__
from essay_writer.install.host_env import serving_interpreter
from essay_writer.workspace.durable import refuse_repo_write, replace_text
from essay_writer.workspace.paths import has_symlink_ancestor, is_link

from .validation import (
    DSH_CLIENT_INJECT_PACKAGES,
    DSH_FORWARDED_ENV_VARS,
    DSH_GITHUB_REPO,
    DSH_NPM_DSH_ENGINE,
    DSH_NPM_FORWARDED_RUNTIME_ENV_VARS,
    DSH_NPM_KEYWORDS,
    DSH_NPM_NODE_ENGINE,
    DSH_NPM_STARTUP_TIMEOUT_MS,
    DSH_PLUGIN_DESCRIPTION,
    DSH_REVIEWER_SERVER_NAME,
    DSH_REVIEWER_TIMEOUT_MS,
    DSH_UI_BRIDGE_ROW_ID,
    DSH_WRITER_SERVER_NAME,
    DSH_WRITER_TIMEOUT_MS,
    PACKAGE_NAME_PLACEHOLDER,
    WHEEL_FILENAME_RE,
    has_control_chars,
    has_yaml_control_chars,
    resolve_package_name,
    validate_dsh_profile_name,
    validate_dsh_semver,
    validate_dsh_sha256,
    validate_mode,
    yaml_single_quote,
)


def dsh_launch_entry(
    name: str,
    *,
    interpreter: str | Path | None = None,
) -> dict[str, Any]:
    """Build a local stdio MCP launch entry using an absolute Python interpreter."""
    if name in {DSH_REVIEWER_SERVER_NAME, "essay-reviewer"}:
        args = ["-m", "essay_writer", "--reviewer"]
    elif name in {DSH_WRITER_SERVER_NAME, "essay-writer"}:
        args = ["-m", "essay_writer"]
    else:
        raise ValueError(f"Unknown DeepSeek Harness server name: {name!r}")
    if interpreter is not None:
        command = str(interpreter)
    else:
        resolved_interp = serving_interpreter()
        command = (
            str(resolved_interp) if resolved_interp is not None else os.path.abspath(sys.executable)
        )
    if has_control_chars(command) or any(has_control_chars(arg) for arg in args):
        raise ValueError("DeepSeek Harness launch command contains an unsafe control character.")
    return {"command": command, "args": args}


def render_dsh_env_js() -> str:
    """Render the ``!!js`` expression forwarding trimmed API key env vars."""
    keys = ", ".join(yaml_single_quote(key) for key in DSH_FORWARDED_ENV_VARS)
    return (
        f"Object.fromEntries([{keys}].flatMap((k) => "
        "(process.env[k] && process.env[k].trim()) ? [[k, process.env[k].trim()]] : []))"
    )


def render_dsh_npm_env_js() -> str:
    """Render the ``!!js`` expression forwarding runtime and API key env vars for npm mode."""
    all_keys = (*DSH_FORWARDED_ENV_VARS, *DSH_NPM_FORWARDED_RUNTIME_ENV_VARS)
    keys = ", ".join(yaml_single_quote(key) for key in all_keys)
    return (
        "Object.assign({ ELECTRON_RUN_AS_NODE: '1' }, "
        f"Object.fromEntries([{keys}].flatMap((k) => "
        "(process.env[k] && process.env[k].trim()) ? [[k, process.env[k].trim()]] : [])))"
    )


def _render_mcp_row(
    *,
    row_id: str,
    server_name: str,
    timeout_ms: int,
    entry: dict[str, Any],
) -> list[str]:
    command = yaml_single_quote(str(entry["command"]))
    args_list = ", ".join(yaml_single_quote(str(arg)) for arg in entry["args"])
    return [
        f"    - id: {row_id}",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        f"        serverName: {server_name}",
        "        transport: stdio",
        f"        command: {command}",
        f"        args: [{args_list}]",
        "        env: !!js >-",
        f"          {render_dsh_env_js()}",
        "        failOnStartupError: true",
        f"        toolCallTimeoutMs: {timeout_ms}",
    ]


def _render_npm_mcp_row(
    *,
    row_id: str,
    server_name: str,
    timeout_ms: int,
    package_name: str,
    extra_args: tuple[str, ...] = (),
) -> list[str]:
    launcher_specifier = f"{package_name}/launcher"
    resolve_expr = (
        'process.getBuiltinModule("node:module")'
        f'.createRequire(baseUrl).resolve("{launcher_specifier}")'
    )
    arg_lines = [f"          - !!js {yaml_single_quote(resolve_expr)}"]
    for extra in extra_args:
        arg_lines.append(f"          - {yaml_single_quote(extra)}")
    return [
        f"    - id: {row_id}",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        f"        serverName: {server_name}",
        "        transport: stdio",
        "        command: !!js process.execPath",
        "        args:",
        *arg_lines,
        "        env: !!js >-",
        f"          {render_dsh_npm_env_js()}",
        f"        startupTimeoutMs: {DSH_NPM_STARTUP_TIMEOUT_MS}",
        "        failOnStartupError: false",
        f"        toolCallTimeoutMs: {timeout_ms}",
    ]


def read_packaged_asset(filename: str) -> str:
    """Read a UTF-8 asset bundled under ``essay_writer.install.dsh_plugin/assets``."""
    return (
        files("essay_writer.install.dsh_plugin")
        .joinpath("assets", filename)
        .read_text(encoding="utf-8")
    )


def render_dsh_runtime_manifest(
    *,
    version: str | None = None,
    wheel_sha256: str,
    wheel_filename: str | None = None,
    wheel_url: str | None = None,
) -> dict[str, str]:
    """Render validated ``runtime-manifest.json`` for the ``mode="npm"`` launcher."""
    validated_version = validate_dsh_semver(__version__ if version is None else version)
    validated_sha = validate_dsh_sha256(wheel_sha256)
    filename = (
        f"essay_writer-{validated_version}-py3-none-any.whl"
        if wheel_filename is None
        else wheel_filename
    )
    if (
        not isinstance(filename, str)
        or ".." in filename
        or WHEEL_FILENAME_RE.fullmatch(filename) is None
    ):
        raise ValueError(f"Invalid wheel filename for runtime manifest: {filename!r}")
    expected_prefix = f"https://github.com/{DSH_GITHUB_REPO}/releases/download/"
    url = f"{expected_prefix}v{validated_version}/{filename}" if wheel_url is None else wheel_url
    if (
        not isinstance(url, str)
        or has_yaml_control_chars(url)
        or "?" in url
        or "#" in url
        or ".." in url.split("/")
        or not url.startswith(expected_prefix)
        or not url.endswith(f"/{filename}")
    ):
        raise ValueError(f"Invalid release wheel URL for runtime manifest: {url!r}")
    return {
        "version": validated_version,
        "wheel_filename": filename,
        "wheel_sha256": validated_sha,
        "wheel_url": url,
    }


def render_dsh_package_json(
    *,
    package_name: str | None = None,
    mode: Literal["local", "npm"] = "local",
    version: str | None = None,
) -> dict[str, Any]:
    """Render ``package.json`` for the DeepSeek Harness plugin bundle."""
    validated_mode = validate_mode(mode)
    validated_name = resolve_package_name(package_name, validated_mode)
    validated_version = (
        __version__
        if version is None and validated_mode == "local"
        else validate_dsh_semver(__version__ if version is None else version)
    )
    exports: dict[str, str] = {
        ".": "./lib/index.js",
        "./client": "./lib/client.js",
        "./locale/*.json": "./locale/*.json",
        "./icon": "./icon.svg",
        "./package.json": "./package.json",
    }
    files_list = [
        "cordis.patch.yml",
        "lib/**",
        "assets/sources.html",
        "locale/*.json",
        "icon.svg",
        "README.md",
    ]
    dsh_block: dict[str, Any] = {
        "bundle": {"patch": "./cordis.patch.yml"},
        "client": {"platform": "web", "inject": list(DSH_CLIENT_INJECT_PACKAGES)},
    }
    if validated_mode == "local":
        pkg: dict[str, Any] = {"name": validated_name, "version": validated_version}
        if validated_name.startswith("@local/"):
            pkg["private"] = True
        pkg.update(
            {
                "description": DSH_PLUGIN_DESCRIPTION,
                "type": "module",
                "main": "lib/index.js",
                "icon": "icon.svg",
                "exports": exports,
                "files": files_list,
                "dsh": dsh_block,
            }
        )
        return pkg

    repo_url = f"https://github.com/{DSH_GITHUB_REPO}"
    return {
        "name": validated_name,
        "version": validated_version,
        "license": "Apache-2.0",
        "description": DSH_PLUGIN_DESCRIPTION,
        "repository": {"type": "git", "url": f"git+{repo_url}.git"},
        "homepage": repo_url,
        "bugs": {"url": f"{repo_url}/issues"},
        "keywords": list(DSH_NPM_KEYWORDS),
        "engines": {"node": DSH_NPM_NODE_ENGINE, "dsh": DSH_NPM_DSH_ENGINE},
        "type": "module",
        "main": "lib/index.js",
        "icon": "icon.svg",
        "exports": {
            ".": "./lib/index.js",
            "./client": "./lib/client.js",
            "./launcher": "./lib/launcher.mjs",
            "./locale/*.json": "./locale/*.json",
            "./icon": "./icon.svg",
            "./package.json": "./package.json",
        },
        "files": [
            *files_list[:-1],
            "runtime-manifest.json",
            "requirements-runtime.txt",
            "LICENSE",
            "README.md",
        ],
        "dsh": dsh_block,
    }


def render_dsh_cordis_patch(
    *,
    package_name: str | None = None,
    reviewer: bool = True,
    interpreter: str | Path | None = None,
    mode: Literal["local", "npm"] = "local",
) -> str:
    """Render ``cordis.patch.yml`` mounting writer, optional reviewer, and UI bridge.

    Uses a single ``!!js`` expression returning a pure ``Record<string, string>``
    with only non-empty trimmed values because ``@deepseek-ai/dsh-mcp-client``
    validates ``env`` against ``z.dict(String)`` and rejects ``undefined``.
    """
    validated_mode = validate_mode(mode)
    validated_name = resolve_package_name(package_name, validated_mode)
    if validated_mode == "npm":
        lines = [
            "- insert:",
            *_render_npm_mcp_row(
                row_id="essay-writer-mcp",
                server_name=DSH_WRITER_SERVER_NAME,
                timeout_ms=DSH_WRITER_TIMEOUT_MS,
                package_name=validated_name,
            ),
        ]
        if reviewer:
            lines.extend(
                _render_npm_mcp_row(
                    row_id="essay-writer-reviewer-mcp",
                    server_name=DSH_REVIEWER_SERVER_NAME,
                    timeout_ms=DSH_REVIEWER_TIMEOUT_MS,
                    package_name=validated_name,
                    extra_args=("--reviewer",),
                )
            )
    else:
        writer_entry = dsh_launch_entry(DSH_WRITER_SERVER_NAME, interpreter=interpreter)
        lines = [
            "- insert:",
            *_render_mcp_row(
                row_id="essay-writer-mcp",
                server_name=DSH_WRITER_SERVER_NAME,
                timeout_ms=DSH_WRITER_TIMEOUT_MS,
                entry=writer_entry,
            ),
        ]
        if reviewer:
            reviewer_entry = dsh_launch_entry(DSH_REVIEWER_SERVER_NAME, interpreter=interpreter)
            lines.extend(
                _render_mcp_row(
                    row_id="essay-writer-reviewer-mcp",
                    server_name=DSH_REVIEWER_SERVER_NAME,
                    timeout_ms=DSH_REVIEWER_TIMEOUT_MS,
                    entry=reviewer_entry,
                )
            )
    lines.extend(
        [
            f"    - id: {DSH_UI_BRIDGE_ROW_ID}",
            f"      name: {yaml_single_quote(validated_name)}",
            "      config: {}",
        ]
    )
    return "\n".join(lines) + "\n"


def render_dsh_locale_en() -> dict[str, Any]:
    """Render ``locale/en.json`` with the student-facing plugin title and description."""
    return {
        "meta": {
            "title": "Essay Writer",
            "description": DSH_PLUGIN_DESCRIPTION,
        }
    }


def render_dsh_icon_svg() -> str:
    """Return the static self-contained quill SVG icon with no scripts or external URLs."""
    return read_packaged_asset("icon.svg")


def _readme_components_section(*, reviewer: bool, mode: Literal["local", "npm"]) -> str:
    if reviewer:
        reviewer_bullet = (
            "- **Independent Reviewer (`essay-writer-reviewer-mcp`)** — a separate, read-only "
            "checker that inspects your draft against your saved sources so the final review "
            "stays independent.\n"
        )
        intro = (
            "This plugin includes three parts, which is why you will see two `MCP client` "
            "entries alongside the sidebar panel:\n\n"
        )
    else:
        reenable = (
            " Re-run `essay-writer --attach-dsh` without `--no-reviewer` to enable it."
            if mode == "local"
            else ""
        )
        reviewer_bullet = f"- **Independent Reviewer** — disabled in this bundle.{reenable}\n"
        intro = "This plugin includes the following parts:\n\n"
    return (
        "## What's included\n\n"
        f"{intro}"
        "- **Writer (`essay-writer-mcp`)** — researches real sources, saves your brief and "
        "notes, helps you draft, verifies quotes and citations, and exports formatted Word "
        "`.docx` files and Camp Cite reference lists.\n"
        f"{reviewer_bullet}"
        "- **Companion Sidebar (`essay-writer-ui`)** — opens the **Essay Writer** panel in "
        "the right sidebar with four tabs: **Progress & Review**, **Citations & Sources**, "
        "**Writing Sheet**, and **Draft**.\n\n"
    )


def _readme_overview_and_start() -> str:
    return (
        "# Essay Writer\n\n"
        "Essay Writer helps university students research real journal articles, books, and "
        "reports, write in their own voice, verify quotes and citations against saved PDFs, "
        "and export formatted Microsoft Word (`.docx`) essays. It also includes **Camp Cite** "
        "for standalone reference lists.\n\n"
        "## Getting started\n\n"
        "1. Drop your assignment brief into a new chat.\n"
        "2. Open **Essay Writer** in the right sidebar to follow progress, check sources, "
        "jot planning notes, and read or edit your draft.\n"
        "3. Choose your referencing style: **UK Harvard** (Cite Them Right, 13th ed.), "
        "**Australian Harvard** (UNSW), or **APA 7th Edition**.\n"
        "4. Chat in **English**, **Traditional Chinese / Cantonese**, or **Simplified Chinese** "
        "(final Word essays stay in academic English).\n\n"
    )


def _render_npm_readme(*, validated_name: str, reviewer: bool) -> str:
    return (
        _readme_overview_and_start()
        + _readme_components_section(reviewer=reviewer, mode="npm")
        + "## First launch, privacy, and updates\n\n"
        "- **First launch:** Prepares an isolated, verified Python runtime in about 15 seconds "
        "so Essay Writer can run locally on your computer.\n"
        "- **Privacy and cost:** Free out of the box with no accounts or API keys required. "
        "Your essays, settings, and any optional API keys stay local on your computer in "
        "`~/.essay-writer`.\n"
        f"- **Updates:** Update `{validated_name}` inside DeepSeek Harness under "
        "**Plugins → Installed → Essay Writer**. Your saved essays and settings stay untouched.\n"
        f"- **More help:** https://github.com/{DSH_GITHUB_REPO}\n"
    )


def _render_local_readme(*, validated_name: str, reviewer: bool, profile: str) -> str:
    return (
        _readme_overview_and_start()
        + _readme_components_section(reviewer=reviewer, mode="local")
        + "## First launch, privacy, and updates\n\n"
        f"- **Local setup:** This local bundle (`{validated_name}`) targets your `{profile}` "
        "DeepSeek Harness profile.\n"
        "- **Privacy and cost:** Free out of the box with no accounts or API keys required. "
        "Your essays, settings, and any optional API keys stay local on your computer in "
        "`~/.essay-writer`.\n"
        "- **Updates:** Refresh this bundle with `essay-writer --update` (preserving whether "
        "the independent reviewer is enabled), or re-run `essay-writer --attach-dsh`. If "
        "DeepSeek Harness Desktop is open and holds the profile lock, quit it first and "
        "re-run `essay-writer --attach-dsh`, or add this folder from **Plugins → Add plugin**.\n"
        f"- **More help:** https://github.com/{DSH_GITHUB_REPO}\n"
    )


def render_dsh_readme(
    *,
    package_name: str | None = None,
    reviewer: bool = True,
    profile: str = "desktop",
    mode: Literal["local", "npm"] = "local",
) -> str:
    """Render student-facing README guidance for the local or npm plugin bundle."""
    validated_mode = validate_mode(mode)
    validated_name = resolve_package_name(package_name, validated_mode)
    if validated_mode == "npm":
        return _render_npm_readme(validated_name=validated_name, reviewer=reviewer)
    return _render_local_readme(
        validated_name=validated_name,
        reviewer=reviewer,
        profile=profile,
    )


def render_dsh_bundle(
    *,
    package_name: str | None = None,
    reviewer: bool = True,
    profile: str = "desktop",
    interpreter: str | Path | None = None,
    mode: Literal["local", "npm"] = "local",
    version: str | None = None,
    wheel_sha256: str | None = None,
    requirements_text: str | None = None,
    license_text: str | None = None,
) -> dict[str, str]:
    """Render DeepSeek Harness plugin bundle files in leaf-first write order.

    ``mode="local"`` emits the exact 8 local-attach files.
    ``mode="npm"`` emits the 12 publishable ``dsh-essay-writer`` package files
    including ``lib/launcher.mjs``, ``runtime-manifest.json``,
    ``requirements-runtime.txt``, and ``LICENSE``.

    Leaf assets are ordered before ``cordis.patch.yml`` and ``package.json`` so an
    interrupted write or mid-write reload never leaves manifests pointing at missing
    assets. Loads ``sources.html`` with ``env={}`` so ambient overrides never leak
    into emitted bundles.
    """
    validated_mode = validate_mode(mode)
    validated_name = resolve_package_name(package_name, validated_mode)
    validated_profile = validate_dsh_profile_name(profile)

    host_js = read_packaged_asset("host.mjs")
    client_template = read_packaged_asset("client.cjs")
    if PACKAGE_NAME_PLACEHOLDER not in client_template:
        raise ValueError("Packaged DeepSeek Harness client asset is missing package placeholder.")
    client_js = client_template.replace(PACKAGE_NAME_PLACEHOLDER, validated_name)
    sources_html = essay_ui.load_sources_html(env={})
    locale_json = json.dumps(render_dsh_locale_en(), indent=2) + "\n"
    icon_svg = render_dsh_icon_svg()
    readme_md = render_dsh_readme(
        package_name=validated_name,
        reviewer=reviewer,
        profile=validated_profile,
        mode=validated_mode,
    )
    cordis_patch = render_dsh_cordis_patch(
        package_name=validated_name,
        reviewer=reviewer,
        interpreter=interpreter,
        mode=validated_mode,
    )
    package_json = (
        json.dumps(
            render_dsh_package_json(
                package_name=validated_name,
                mode=validated_mode,
                version=version,
            ),
            indent=2,
        )
        + "\n"
    )

    if validated_mode == "local":
        return {
            "lib/index.js": host_js,
            "lib/client.js": client_js,
            "assets/sources.html": sources_html,
            "locale/en.json": locale_json,
            "icon.svg": icon_svg,
            "README.md": readme_md,
            "cordis.patch.yml": cordis_patch,
            "package.json": package_json,
        }

    if not wheel_sha256:
        raise ValueError("wheel_sha256 is required when rendering a mode='npm' bundle.")
    if not isinstance(requirements_text, str) or not requirements_text.strip():
        raise ValueError("requirements_text is required when rendering a mode='npm' bundle.")
    if not isinstance(license_text, str) or not license_text.strip():
        raise ValueError("license_text is required when rendering a mode='npm' bundle.")

    launcher_mjs = read_packaged_asset("launcher.mjs")
    runtime_manifest = render_dsh_runtime_manifest(version=version, wheel_sha256=wheel_sha256)
    runtime_manifest_json = json.dumps(runtime_manifest, indent=2) + "\n"

    return {
        "lib/index.js": host_js,
        "lib/client.js": client_js,
        "lib/launcher.mjs": launcher_mjs,
        "assets/sources.html": sources_html,
        "locale/en.json": locale_json,
        "icon.svg": icon_svg,
        "runtime-manifest.json": runtime_manifest_json,
        "requirements-runtime.txt": requirements_text,
        "LICENSE": license_text,
        "README.md": readme_md,
        "cordis.patch.yml": cordis_patch,
        "package.json": package_json,
    }


def write_dsh_bundle(target: Path, bundle: Mapping[str, str]) -> list[Path]:
    """Validate target safety and write ``bundle`` files in leaf-first order.

    Refuses symlinks/junctions on the target directory, any ancestor, any
    emitted subdirectory (``lib/``, ``assets/``, ``locale/``), or any emitted
    file, and refuses writes inside the repository checkout.
    """
    resolved_target = Path(target).expanduser()
    abs_target = Path(os.path.abspath(str(resolved_target)))
    if (
        has_symlink_ancestor(resolved_target)
        or has_symlink_ancestor(abs_target)
        or (not resolved_target.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        raise ValueError("DeepSeek Harness plugin path cannot be or live under a symbolic link.")

    ordered_paths: list[tuple[Path, str]] = []
    dirs_to_check: list[Path] = [resolved_target]
    seen_dirs: set[Path] = {resolved_target}
    for rel_path, content in bundle.items():
        file_path = resolved_target / rel_path
        ordered_paths.append((file_path, content))
        cur = file_path.parent
        while cur != resolved_target and cur != cur.parent:
            if cur not in seen_dirs:
                seen_dirs.add(cur)
                dirs_to_check.append(cur)
            cur = cur.parent

    for candidate in (*dirs_to_check, *(p for p, _ in ordered_paths)):
        if is_link(candidate):
            raise ValueError("DeepSeek Harness plugin path cannot be a symbolic link.")

    refuse_repo_write(abs_target)
    for file_path, _ in ordered_paths:
        refuse_repo_write(file_path)

    written: list[Path] = []
    for file_path, content in ordered_paths:
        replace_text(file_path, content, mkdir=True, host_config=True)
        written.append(file_path)
    return written


def _strip_yaml_comment(line: str) -> str:
    quote: str | None = None
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote == "'":
            if ch == "'":
                if i + 1 < n and line[i + 1] == "'":
                    i += 2
                    continue
                quote = None
        elif quote == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = None
        elif ch in {"'", '"'}:
            if i == 0 or line[i - 1] in (" ", "\t", ":", "[", ",", "{"):
                quote = ch
        elif ch == "#":
            if i == 0 or line[i - 1] in (" ", "\t"):
                return line[:i]
        i += 1
    return line


def _strip_yaml_comments(content: str) -> str:
    active_lines: list[str] = []
    for line in content.splitlines():
        stripped = _strip_yaml_comment(line).strip()
        if stripped:
            active_lines.append(stripped)
    return "\n".join(active_lines)


def dsh_reviewer_enabled(bundle_dir: Path) -> bool:
    """Return whether ``bundle_dir/cordis.patch.yml`` mounts ``essay_reviewer``.

    Defaults to ``True`` when the patch file is missing, unreadable, or symlinked.
    """
    patch_path = Path(bundle_dir).expanduser() / "cordis.patch.yml"
    if is_link(patch_path) or has_symlink_ancestor(patch_path):
        return True
    if not patch_path.is_file():
        return True
    try:
        content = patch_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return True
    active = _strip_yaml_comments(content)
    return DSH_REVIEWER_SERVER_NAME in active or "essay-writer-reviewer-mcp" in active
