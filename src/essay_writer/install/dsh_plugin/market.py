"""DSH Discover Format 1 plugin market index rendering and atomic writing."""

from __future__ import annotations

import base64
import functools
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from essay_writer import __version__
from essay_writer.workspace.durable import refuse_repo_write, replace_text
from essay_writer.workspace.paths import has_symlink_ancestor, is_link

from .bundle import render_dsh_icon_svg
from .validation import (
    DSH_GITHUB_REPO,
    DSH_MARKET_ICON_MAX_BYTES,
    DSH_MARKET_MAX_PUBLISH_TIMESTAMP,
    DSH_NPM_DSH_ENGINE,
    DSH_NPM_KEYWORDS,
    DSH_NPM_NODE_ENGINE,
    DSH_NPM_PACKAGE_NAME,
    DSH_PLUGIN_DESCRIPTION,
    compare_semver,
    validate_dsh_package_name,
    validate_dsh_semver,
)


def _validate_publish_timestamp(ts: int) -> int:
    if (
        isinstance(ts, bool)
        or not isinstance(ts, int)
        or ts < 0
        or ts >= DSH_MARKET_MAX_PUBLISH_TIMESTAMP
    ):
        raise ValueError(
            "DeepSeek Harness market publishTimestamp must be an integer Unix timestamp "
            f"in [0, {DSH_MARKET_MAX_PUBLISH_TIMESTAMP})."
        )
    return ts


def _build_icon_data_uri() -> str:
    icon_svg = render_dsh_icon_svg()
    icon_bytes = icon_svg.encode("utf-8")
    if len(icon_bytes) == 0 or len(icon_bytes) > DSH_MARKET_ICON_MAX_BYTES:
        raise ValueError(f"DeepSeek Harness market icon exceeds {DSH_MARKET_ICON_MAX_BYTES} bytes.")
    return "data:image/svg+xml;base64," + base64.b64encode(icon_bytes).decode("ascii")


def _parse_existing_plugin_versions(
    raw_plugin: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    raw_versions = raw_plugin.get("versions")
    if not isinstance(raw_versions, list):
        raise ValueError("Existing market index plugin versions must be a list.")
    versions_by_semver: dict[str, dict[str, Any]] = {}
    for raw_ver in raw_versions:
        if not isinstance(raw_ver, Mapping):
            raise ValueError("Existing market index version entry must be a JSON object.")
        ver_str = validate_dsh_semver(str(raw_ver.get("version") or ""))
        ver_ts = _validate_publish_timestamp(raw_ver.get("publishTimestamp"))  # type: ignore[arg-type]
        source_obj = raw_ver.get("source")
        if not isinstance(source_obj, Mapping) or source_obj.get("type") != "npm":
            raise ValueError(
                f"Existing market index version {ver_str!r} must have source.type == 'npm'."
            )
        entry_copy: dict[str, Any] = {
            "version": ver_str,
            "publishTimestamp": ver_ts,
            "source": {"type": "npm"},
        }
        if isinstance(raw_ver.get("engines"), Mapping):
            entry_copy["engines"] = {str(k): str(v) for k, v in raw_ver["engines"].items()}
        versions_by_semver[ver_str] = entry_copy
    return versions_by_semver


def _parse_existing_market_index(
    existing_index: Mapping[str, Any],
    validated_name: str,
) -> tuple[
    dict[str, str],
    dict[str, str],
    dict[str, Any],
    dict[str, dict[str, Any]],
    list[dict[str, Any]],
]:
    if not isinstance(existing_index, Mapping):
        raise ValueError("Existing DeepSeek Harness market index must have format == 1.")
    existing_format = existing_index.get("format")
    if (
        isinstance(existing_format, bool)
        or not isinstance(existing_format, int)
        or existing_format != 1
    ):
        raise ValueError("Existing DeepSeek Harness market index must have format == 1.")
    raw_plugins = existing_index.get("plugins")
    if not isinstance(raw_plugins, list):
        raise ValueError("Existing DeepSeek Harness market index must have a plugins list.")

    title: dict[str, str] = {"en": "Essay Writer"}
    description: dict[str, str] = {"en": "Official Essay Writer plugin index for DeepSeek Harness."}
    metadata: dict[str, Any] = {}
    if isinstance(existing_index.get("title"), Mapping) and isinstance(
        existing_index["title"].get("en"), str
    ):
        title = {str(k): str(v) for k, v in existing_index["title"].items()}
    if isinstance(existing_index.get("description"), Mapping) and isinstance(
        existing_index["description"].get("en"), str
    ):
        description = {str(k): str(v) for k, v in existing_index["description"].items()}
    if isinstance(existing_index.get("metadata"), Mapping):
        metadata = dict(existing_index["metadata"])

    versions_by_semver: dict[str, dict[str, Any]] = {}
    other_plugins: list[dict[str, Any]] = []
    for raw_plugin in raw_plugins:
        if not isinstance(raw_plugin, Mapping):
            raise ValueError("Existing market index plugin entry must be a JSON object.")
        if raw_plugin.get("name") != validated_name:
            other_plugins.append(dict(raw_plugin))
            continue
        versions_by_semver.update(_parse_existing_plugin_versions(raw_plugin))
    return title, description, metadata, versions_by_semver, other_plugins


def render_dsh_market_index(
    *,
    version: str | None = None,
    publish_timestamp: int,
    existing_index: Mapping[str, Any] | None = None,
    package_name: str = DSH_NPM_PACKAGE_NAME,
) -> dict[str, Any]:
    """Render or merge a DSH Discover Format 1 plugin market index JSON object.

    Validates SemVer versions, deduplicates by version, sorts versions descending
    by SemVer precedence, and embeds the packaged SVG icon as a base64 data URI
    strictly within the 32 KiB decoded size limit.
    """
    validated_name = validate_dsh_package_name(package_name)
    validated_version = validate_dsh_semver(__version__ if version is None else version)
    validated_ts = _validate_publish_timestamp(publish_timestamp)
    icon_data_uri = _build_icon_data_uri()

    new_version_entry: dict[str, Any] = {
        "version": validated_version,
        "publishTimestamp": validated_ts,
        "source": {"type": "npm"},
        "engines": {
            "node": DSH_NPM_NODE_ENGINE,
            "dsh": DSH_NPM_DSH_ENGINE,
        },
    }

    if existing_index is None:
        title: dict[str, str] = {"en": "Essay Writer"}
        description: dict[str, str] = {
            "en": "Official Essay Writer plugin index for DeepSeek Harness."
        }
        metadata: dict[str, Any] = {}
        versions_by_semver: dict[str, dict[str, Any]] = {}
        other_plugins: list[dict[str, Any]] = []
    else:
        title, description, metadata, versions_by_semver, other_plugins = (
            _parse_existing_market_index(existing_index, validated_name)
        )

    versions_by_semver[validated_version] = new_version_entry
    sorted_versions = [
        versions_by_semver[ver]
        for ver in sorted(
            versions_by_semver.keys(),
            key=functools.cmp_to_key(compare_semver),
            reverse=True,
        )
    ]

    plugin_entry: dict[str, Any] = {
        "name": validated_name,
        "title": {"en": "Essay Writer"},
        "description": {"en": DSH_PLUGIN_DESCRIPTION},
        "icon": icon_data_uri,
        "author": "Ron",
        "homepage": f"https://github.com/{DSH_GITHUB_REPO}",
        "repository": {"url": f"https://github.com/{DSH_GITHUB_REPO}"},
        "metadata": {
            "keywords": list(DSH_NPM_KEYWORDS),
        },
        "versions": sorted_versions,
    }

    return {
        "format": 1,
        "title": title,
        "description": description,
        "metadata": metadata,
        "plugins": [plugin_entry, *other_plugins],
    }


def write_dsh_market_index(target: Path, index: Mapping[str, Any]) -> Path:
    """Validate target safety and atomically write ``dsh-market-index.json``."""
    resolved_target = Path(target).expanduser()
    abs_target = Path(os.path.abspath(str(resolved_target)))
    if (
        is_link(resolved_target)
        or has_symlink_ancestor(resolved_target)
        or has_symlink_ancestor(abs_target)
        or (not resolved_target.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        raise ValueError(
            "DeepSeek Harness market index path cannot be or live under a symbolic link."
        )
    refuse_repo_write(abs_target)
    payload = json.dumps(index, indent=2) + "\n"
    replace_text(resolved_target, payload, mkdir=True, host_config=True)
    return resolved_target
