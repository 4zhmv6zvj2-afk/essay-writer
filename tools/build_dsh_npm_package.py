"""Build the publishable `dsh-essay-writer` npm package and DSH Discover Format 1 index.

Verifies the release wheel SHA-256 against ``SHA256SUMS`` before rendering the
``mode="npm"`` plugin bundle and updating ``dsh-market-index.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from essay_writer.install.dsh_plugin import (  # noqa: E402
    DSH_NPM_PACKAGE_NAME,
    render_dsh_bundle,
    render_dsh_market_index,
    validate_dsh_semver,
    validate_dsh_sha256,
    write_dsh_bundle,
    write_dsh_market_index,
)
from essay_writer.workspace.paths import has_symlink_ancestor, is_link  # noqa: E402

_WHEEL_NAME_RE = re.compile(r"^essay_writer-([0-9A-Za-z._+-]+)-py3-none-any\.whl\Z")


def _assert_safe_input_file(label: str, path: Path) -> Path:
    expanded = Path(path).expanduser()
    abs_path = Path(os.path.abspath(str(expanded)))
    if (
        is_link(expanded)
        or has_symlink_ancestor(expanded)
        or has_symlink_ancestor(abs_path)
        or (not expanded.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        raise ValueError(f"Input {label} cannot be or live under a symbolic link: {path}")
    if not expanded.is_file():
        raise ValueError(f"Input {label} must be a regular non-symlink file: {path}")
    return expanded


def _assert_outside_repo_checkout(label: str, target: Path, repo_root: Path = _REPO_ROOT) -> None:
    expanded = Path(target).expanduser()
    abs_target = Path(os.path.abspath(str(expanded)))
    if (
        is_link(expanded)
        or has_symlink_ancestor(expanded)
        or has_symlink_ancestor(abs_target)
        or (not expanded.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        raise ValueError(f"Output {label} cannot be or live under a symbolic link: {target}")
    repo_abs = Path(os.path.abspath(str(repo_root)))
    candidates: list[tuple[Path, Path]] = [(abs_target, repo_abs)]
    try:
        candidates.append((abs_target.resolve(), repo_root.resolve()))
    except OSError:
        pass
    for target_cand, repo_cand in candidates:
        if target_cand == repo_cand or target_cand.is_relative_to(repo_cand):
            raise ValueError(
                f"Output {label} must live outside the git repository checkout: {target}"
            )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _lookup_sha256sum(sums_text: str, filename: str) -> str:
    """Return the verified lowercase SHA-256 digest for ``filename`` or raise ``ValueError``."""
    found: str | None = None
    for line in sums_text.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        entry_name = parts[1].lstrip("*").strip()
        if entry_name != filename and Path(entry_name).name != filename:
            continue
        digest = validate_dsh_sha256(parts[0].casefold())
        if found is not None and found != digest:
            raise ValueError(f"SHA256SUMS has conflicting entries for {filename}.")
        found = digest
    if found is None:
        raise ValueError(f"SHA256SUMS does not contain an entry for {filename}.")
    return found


def _extract_version_from_wheel(wheel_path: Path) -> str:
    match = _WHEEL_NAME_RE.fullmatch(wheel_path.name)
    if match is None:
        raise ValueError(
            f"Wheel filename {wheel_path.name!r} must match "
            "'essay_writer-<version>-py3-none-any.whl'."
        )
    return validate_dsh_semver(match.group(1))


def build_dsh_npm_artifacts(
    *,
    wheel_path: Path,
    sha256sums_path: Path,
    requirements_path: Path,
    license_path: Path,
    out_dir: Path,
    market_index_out: Path,
    existing_market_index_path: Path | None = None,
    publish_timestamp: int | None = None,
    package_name: str = DSH_NPM_PACKAGE_NAME,
) -> dict[str, Any]:
    """Verify release wheel checksums and emit the npm package and market index."""
    safe_wheel = _assert_safe_input_file("wheel", wheel_path)
    safe_sums = _assert_safe_input_file("SHA256SUMS", sha256sums_path)
    safe_reqs = _assert_safe_input_file("requirements", requirements_path)
    safe_license = _assert_safe_input_file("LICENSE", license_path)

    _assert_outside_repo_checkout("--out-dir", out_dir)
    _assert_outside_repo_checkout("--market-index-out", market_index_out)

    version = _extract_version_from_wheel(safe_wheel)
    sums_text = safe_sums.read_text(encoding="utf-8")
    expected_sha = _lookup_sha256sum(sums_text, safe_wheel.name)
    actual_sha = _sha256_file(safe_wheel)
    if actual_sha != expected_sha:
        raise ValueError(
            f"Wheel SHA-256 mismatch for {safe_wheel.name}: "
            f"SHA256SUMS has {expected_sha}, actual file is {actual_sha}."
        )

    requirements_text = safe_reqs.read_text(encoding="utf-8")
    license_text = safe_license.read_text(encoding="utf-8")

    existing_index: dict[str, Any] | None = None
    if existing_market_index_path is not None:
        safe_existing = _assert_safe_input_file("existing market index", existing_market_index_path)
        parsed_existing = json.loads(safe_existing.read_text(encoding="utf-8"))
        if not isinstance(parsed_existing, dict):
            raise ValueError("Existing market index must be a JSON object.")
        existing_index = parsed_existing

    ts = int(time.time()) if publish_timestamp is None else publish_timestamp

    # Validate and render both artifacts in memory before writing anything to disk.
    market_index = render_dsh_market_index(
        version=version,
        publish_timestamp=ts,
        existing_index=existing_index,
        package_name=package_name,
    )
    bundle = render_dsh_bundle(
        package_name=package_name,
        reviewer=True,
        mode="npm",
        version=version,
        wheel_sha256=actual_sha,
        requirements_text=requirements_text,
        license_text=license_text,
    )
    written_bundle = write_dsh_bundle(out_dir, bundle)
    written_index = write_dsh_market_index(market_index_out, market_index)

    return {
        "ok": True,
        "package_name": package_name,
        "version": version,
        "wheel_filename": wheel_path.name,
        "wheel_sha256": actual_sha,
        "publish_timestamp": ts,
        "out_dir": str(out_dir),
        "market_index_out": str(written_index),
        "written_count": len(written_bundle),
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build verified dsh-essay-writer npm package and DSH Discover Format 1 index."
    )
    parser.add_argument("--wheel", type=Path, required=True, help="Path to the built .whl file.")
    parser.add_argument("--sha256sums", type=Path, required=True, help="Path to SHA256SUMS.")
    parser.add_argument(
        "--requirements",
        type=Path,
        required=True,
        help="Path to hash-pinned requirements-runtime.txt.",
    )
    parser.add_argument("--license", type=Path, required=True, help="Path to LICENSE.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Output directory for the npm package (must live outside the git checkout).",
    )
    parser.add_argument(
        "--market-index-out",
        type=Path,
        required=True,
        help="Output path for dsh-market-index.json (must live outside the git checkout).",
    )
    parser.add_argument(
        "--existing-market-index",
        type=Path,
        default=None,
        help="Optional existing dsh-market-index.json to merge versions from.",
    )
    parser.add_argument(
        "--publish-timestamp",
        type=int,
        default=None,
        help="Optional integer Unix timestamp in seconds for the market index entry.",
    )
    parser.add_argument(
        "--package-name",
        type=str,
        default=DSH_NPM_PACKAGE_NAME,
        help=f"npm package name (default: {DSH_NPM_PACKAGE_NAME}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        summary = build_dsh_npm_artifacts(
            wheel_path=args.wheel,
            sha256sums_path=args.sha256sums,
            requirements_path=args.requirements,
            license_path=args.license,
            out_dir=args.out_dir,
            market_index_out=args.market_index_out,
            existing_market_index_path=args.existing_market_index,
            publish_timestamp=args.publish_timestamp,
            package_name=args.package_name,
        )
    except Exception as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
