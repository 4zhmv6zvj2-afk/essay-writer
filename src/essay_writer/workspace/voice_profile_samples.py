"""Confined sample path validation, bounded reading, and excerpt extraction."""

from __future__ import annotations

import hashlib
import stat
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from essay_writer.install.mac_handoff import mac_deliverables_dir
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    docx_style_names,
    iter_body_paragraphs,
    open_docx_safe,
    paragraph_style_name,
    paragraph_text,
    read_docx_bytes_bounded,
)
from essay_writer.workspace.durable import is_link, repo_save_refused
from essay_writer.workspace.known_paths import is_roam_root
from essay_writer.workspace.lexical_guards import (
    has_control_chars,
    has_parent_traversal,
    is_backslash_rooted,
)
from essay_writer.workspace.paths import (
    documents_root,
    has_symlink_ancestor,
    user_documents_dir,
    workspace_root,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES as _SENSITIVE_FILENAMES
from essay_writer.workspace.system_paths import (
    is_unc_or_non_drive_device_path,
    is_windows_drive_prefix,
)
from essay_writer.workspace.voice_profile_presets import read_bounded_bytes_no_symlink
from essay_writer.workspace.voice_profile_text import (
    MAX_EXCERPT_WORDS,
    MAX_EXCERPTS,
    MAX_SOURCE_LABELS,
    MAX_TEXT_SAMPLE_BYTES,
    extract_excerpts_from_paragraphs,
    is_heading_style,
    split_plain_paragraphs,
)

_HARD_SYSTEM_PREFIXES = ("/etc", "/private/etc", "/proc", "/sys", "/dev", "/system", "/library")
_SUPPORTED_SAMPLE_SUFFIXES = frozenset({".txt", ".md", ".docx"})
_ERR_SYSTEM = (
    "System files cannot be used as writing samples.",
    "Choose a past essay saved as .docx, .md, or .txt.",
)
_ERR_LOCATION = (
    "That file location cannot be used as a writing sample.",
    "Choose a past essay file from your essay folder or documents.",
)


def _is_probable_file_path(raw: str) -> Path | None:
    """Resolve a single-line string as a sample file path when it points to .txt/.md/.docx."""
    stripped = raw.strip()
    if not stripped or "\n" in stripped or "\r" in stripped or len(stripped) > 1024:
        return None
    candidate = Path(stripped).expanduser()
    suffix = candidate.suffix.casefold()
    if suffix not in _SUPPORTED_SAMPLE_SUFFIXES:
        return None
    if is_link(candidate) or candidate.exists():
        return candidate
    looks_like_path = (
        stripped.startswith(("/", "~", "./", "../"))
        or (
            len(stripped) >= 3
            and stripped[0].isalpha()
            and stripped[1] == ":"
            and stripped[2] in "/\\"
        )
        or ("/" in stripped or "\\" in stripped)
    )
    if looks_like_path and " " not in stripped:
        return candidate
    return None


def _docx_bytes_to_paragraphs(raw_bytes: bytes) -> list[tuple[str, bool]]:
    try:
        document = open_docx_safe(raw_bytes)
    except DOCX_OPEN_ERRORS as exc:
        raise ValueError(f"Could not read Word sample: {exc}") from exc
    styles = docx_style_names(document)
    result: list[tuple[str, bool]] = []
    total_chars = 0
    for para in iter_body_paragraphs(document):
        text = paragraph_text(para)
        if not text.strip():
            continue
        total_chars += len(text)
        if total_chars > MAX_DOCX_TEXT_CHARS:
            break
        style_name = paragraph_style_name(para, styles)
        if style_name.strip().casefold().startswith("toc"):
            continue
        result.append((text, is_heading_style(style_name)))
    return result


def _read_sample_file_paragraphs_and_sha(path: Path) -> tuple[list[tuple[str, bool]], str]:
    """Read one sample file once with O_NOFOLLOW + size cap, returning (paragraphs, sha256)."""
    if is_link(path):
        raise ValueError("Sample file must not be a symlink.")
    if not path.exists():
        raise FileNotFoundError(path)
    if not path.is_file():
        raise ValueError("Sample path must be a regular file.")
    suffix = path.suffix.casefold()
    if suffix not in _SUPPORTED_SAMPLE_SUFFIXES:
        raise ValueError(f"Unsupported sample file type: {suffix or '(none)'}")
    if suffix == ".docx":
        try:
            raw_bytes = read_docx_bytes_bounded(path)
        except DOCX_OPEN_ERRORS as exc:
            raise ValueError(f"Could not read Word sample: {exc}") from exc
        digest = hashlib.sha256(raw_bytes).hexdigest()
        return _docx_bytes_to_paragraphs(raw_bytes), digest
    raw_bytes_opt = read_bounded_bytes_no_symlink(path, MAX_TEXT_SAMPLE_BYTES)
    if raw_bytes_opt is None:
        raise ValueError("Sample text file is unreadable or exceeds the size limit.")
    digest = hashlib.sha256(raw_bytes_opt).hexdigest()
    if raw_bytes_opt.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            raw_text = raw_bytes_opt.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ValueError("Sample text file is not valid UTF-8.") from exc
    else:
        if b"\x00" in raw_bytes_opt:
            raise ValueError("Sample text file is not valid UTF-8.")
        try:
            raw_text = raw_bytes_opt.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                raw_text = raw_bytes_opt.decode("cp1252")
            except UnicodeDecodeError as exc:
                raise ValueError("Sample text file is not valid UTF-8.") from exc
    return split_plain_paragraphs(raw_text), digest


def _read_sample_paragraphs(
    source: str | Path, *, allow_file: bool = True
) -> list[tuple[str, bool]]:
    """Return ``(paragraph_text, is_heading_style)`` pairs from plain text or a supported file."""
    if isinstance(source, Path):
        if not allow_file:
            raise ValueError("Sample text must be plain text.")
        path: Path = source
    elif isinstance(source, str):
        if not allow_file:
            return split_plain_paragraphs(source)
        probable = _is_probable_file_path(source)
        if probable is None:
            return split_plain_paragraphs(source)
        path = probable
    else:
        raise ValueError("Sample source must be a string or Path.")

    paragraphs, _digest = _read_sample_file_paragraphs_and_sha(path)
    return paragraphs


def extract_sample_excerpts(
    source: str | Path,
    *,
    max_excerpts: int = MAX_EXCERPTS,
    max_words: int = MAX_EXCERPT_WORDS,
    allow_file: bool = True,
) -> list[str]:
    """Extract up to ``max_excerpts`` clean body excerpts from text or a ``.txt``/``.md``/``.docx`` file."""
    if isinstance(max_excerpts, bool) or not isinstance(max_excerpts, int) or max_excerpts < 1:
        raise ValueError("max_excerpts must be a positive integer.")
    if isinstance(max_words, bool) or not isinstance(max_words, int) or max_words < 1:
        raise ValueError("max_words must be a positive integer.")

    raw_paragraphs = _read_sample_paragraphs(source, allow_file=allow_file)
    return extract_excerpts_from_paragraphs(
        raw_paragraphs,
        max_excerpts=max_excerpts,
        max_words=max_words,
    )


def _matches_prefix(posix_folded: str, prefixes: Sequence[str]) -> bool:
    return any(
        posix_folded == prefix or posix_folded.startswith(prefix + "/") for prefix in prefixes
    )


def _is_system_path(path: Path, *, allowed_root: Path | None = None) -> bool:
    folded = path.as_posix().casefold()
    if _matches_prefix(folded, _HARD_SYSTEM_PREFIXES):
        return True
    if _matches_prefix(folded, ("/private/var",)):
        if allowed_root is not None:
            try:
                temp_root = Path(tempfile.gettempdir()).resolve()
                allowed_root.resolve().relative_to(temp_root)
                return False
            except (OSError, ValueError):
                return True
        return True
    return False


def sample_allowed_roots(
    *,
    workspace_root_fn: Callable[[], Path] = workspace_root,
    documents_root_fn: Callable[[], Path | None] = documents_root,
    mac_deliverables_dir_fn: Callable[[], Path | None] = mac_deliverables_dir,
) -> list[tuple[Path, Path]]:
    """Explicit allowlist of roots from which student writing samples may be read."""
    candidates: list[Path] = [workspace_root_fn()]
    docs = documents_root_fn()
    if docs is not None:
        candidates.append(docs)
    mac = mac_deliverables_dir_fn()
    if mac is not None:
        candidates.append(mac)
    user_docs = user_documents_dir()
    candidates.append(user_docs)
    home_docs = Path.home() / "Documents"
    if home_docs != user_docs:
        candidates.append(home_docs)
    roots: list[tuple[Path, Path]] = []
    seen: set[Path] = set()
    for base in candidates:
        try:
            if (
                not base.exists()
                or is_link(base)
                or has_symlink_ancestor(base)
                or not base.is_dir()
            ):
                continue
            resolved = base.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        roots.append((base, resolved))
    return roots


def _match_allowed_root(
    candidate: Path,
    allowed_roots: Sequence[tuple[Path, Path]],
) -> tuple[Path, Path, tuple[str, ...]] | None:
    """Match an absolute candidate path lexically against an allowed root."""
    cand_posix = candidate.as_posix()
    for raw_root, resolved_root in allowed_roots:
        for base in (raw_root, resolved_root):
            try:
                rel = candidate.relative_to(base)
            except ValueError:
                continue
            return base, resolved_root, rel.parts
        resolved_posix = resolved_root.as_posix()
        if resolved_posix.startswith("/private/var/") and cand_posix.startswith("/var/"):
            unprefixed = Path(resolved_posix[len("/private") :])
            try:
                rel = candidate.relative_to(unprefixed)
            except ValueError:
                continue
            return unprefixed, resolved_root, rel.parts
    return None


def _reject_unsafe_lexical_sample_path(text: str) -> tuple[str, str] | None:
    if has_control_chars(text):
        return (
            "That sample file path is not valid.",
            "Choose a valid .docx, .md, or .txt writing sample file, then try again.",
        )
    if has_parent_traversal(text):
        return (
            "Sample paths cannot climb out of their folder.",
            "Choose a direct path to a .docx, .md, or .txt sample file.",
        )
    if is_backslash_rooted(text) or is_unc_or_non_drive_device_path(text):
        return _ERR_LOCATION
    if text.startswith("/") and not Path(text).is_absolute():
        return _ERR_LOCATION
    if is_windows_drive_prefix(text) and (
        len(text) < 3 or text[2] not in ("/", "\\") or not Path(text).is_absolute()
    ):
        return _ERR_LOCATION
    return None


def _resolve_sample_candidate_root(
    text: str,
    candidate: Path,
    workspace_root_fn: Callable[[], Path],
    allowed_roots_fn: Callable[[], list[tuple[Path, Path]]] | None,
) -> tuple[Path, Path, tuple[str, ...], Path] | tuple[str, str]:
    if not candidate.is_absolute():
        if candidate.root or candidate.drive:
            return _ERR_LOCATION
        matched_base = workspace_root_fn()
        try:
            matched_resolved = matched_base.resolve()
        except OSError:
            return (
                "That writing sample file could not be opened.",
                "Check the sample file permissions and try again.",
            )
        normalized = text.replace("\\", "/")
        return matched_base, matched_resolved, Path(normalized).parts, matched_base / normalized
    if _matches_prefix(candidate.as_posix().casefold(), _HARD_SYSTEM_PREFIXES):
        return _ERR_SYSTEM
    roots_fn = allowed_roots_fn if allowed_roots_fn is not None else sample_allowed_roots
    matched = _match_allowed_root(candidate, roots_fn())
    if matched is None:
        return _ERR_SYSTEM if _is_system_path(candidate) else _ERR_LOCATION
    matched_base, matched_resolved, rel_parts = matched
    return matched_base, matched_resolved, rel_parts, candidate


def validate_sample_path_raw(
    raw: object,
    *,
    workspace_root_fn: Callable[[], Path] = workspace_root,
    allowed_roots_fn: Callable[[], list[tuple[Path, Path]]] | None = None,
) -> tuple[Path | None, tuple[str, str] | None]:
    """Validate one user-provided sample file path against explicit roots with no symlinks or hidden dirs."""
    if not isinstance(raw, str) or not raw.strip():
        return None, (
            "Each sample file must be a file path.",
            "Choose a .docx, .md, or .txt writing sample file, then try again.",
        )
    text = raw.strip()
    lexical_err = _reject_unsafe_lexical_sample_path(text)
    if lexical_err is not None:
        return None, lexical_err
    resolved_target = _resolve_sample_candidate_root(
        text,
        Path(text).expanduser(),
        workspace_root_fn,
        allowed_roots_fn,
    )
    if len(resolved_target) == 2:
        return None, resolved_target
    matched_base, matched_resolved, rel_parts, candidate = resolved_target

    if candidate.name.startswith(".") or candidate.name.casefold() in _SENSITIVE_FILENAMES:
        return None, (
            "Hidden or setup files cannot be used as writing samples.",
            "Choose a past essay saved as .docx, .md, or .txt.",
        )
    if candidate.suffix.casefold() not in _SUPPORTED_SAMPLE_SUFFIXES:
        return None, (
            "Writing samples must be .docx, .md, or .txt files.",
            "Choose a past essay saved as .docx, .md, or .txt.",
        )

    current = matched_base
    for part in rel_parts:
        if part in ("", "."):
            continue
        if part.startswith("."):
            return None, (
                "Hidden files cannot be used as writing samples.",
                "Choose a regular .docx, .md, or .txt sample file.",
            )
        current = current / part
        if is_link(current):
            return None, (
                "Sample files cannot pass through symbolic links.",
                "Choose the regular .docx, .md, or .txt sample file itself.",
            )

    try:
        st = candidate.lstat()
    except OSError:
        return None, (
            "That writing sample file could not be found.",
            "Check the sample file and try again.",
        )
    if stat.S_ISLNK(st.st_mode):
        return None, (
            "Sample files cannot be symbolic links.",
            "Choose the regular .docx, .md, or .txt sample file itself.",
        )
    if not stat.S_ISREG(st.st_mode):
        return None, (
            "That sample path is not a regular file.",
            "Choose a regular .docx, .md, or .txt writing sample file.",
        )
    try:
        resolved = candidate.resolve()
        resolved.relative_to(matched_resolved)
    except (OSError, ValueError):
        return None, _ERR_LOCATION
    if is_roam_root(resolved) or repo_save_refused(resolved):
        return None, _ERR_LOCATION
    if _is_system_path(resolved, allowed_root=matched_resolved):
        return None, _ERR_SYSTEM
    return candidate, None


def collect_sample_inputs(
    sample_paths: list[str] | None,
    sample_text: str | None,
    *,
    validate_path_fn: Callable[[object], tuple[Path | None, dict[str, Any] | None]],
    refuse_fn: Callable[[str, str], dict[str, Any]],
) -> tuple[list[str], list[list[str]], list[str]] | dict[str, Any]:
    extracted_excerpts: list[str] = []
    file_hashes: list[list[str]] = []
    derived_labels: list[str] = []
    if sample_paths is not None:
        raw_sample_paths: object = sample_paths
        if isinstance(raw_sample_paths, (str, bytes)) or not isinstance(raw_sample_paths, Sequence):
            return refuse_fn(
                "sample_paths must be a list of file paths.",
                "Send a list of .docx, .md, or .txt sample file paths, then try again.",
            )
        if len(sample_paths) > MAX_SOURCE_LABELS:
            return refuse_fn(
                f"Send at most {MAX_SOURCE_LABELS} writing sample files at once.",
                "Choose one or two past essays to sample, then try again.",
            )
        for raw_sample in sample_paths:
            validated, failure = validate_path_fn(raw_sample)
            if failure is not None or validated is None:
                return failure or refuse_fn(
                    "That writing sample path could not be validated.",
                    "Choose a valid .docx, .md, or .txt sample file, then try again.",
                )
            try:
                raw_paragraphs, digest = _read_sample_file_paragraphs_and_sha(validated)
                file_hashes.append([validated.name, digest])
                found = extract_excerpts_from_paragraphs(raw_paragraphs)
            except (ValueError, OSError) as exc:
                return refuse_fn(
                    f"Could not read writing sample {validated.name}: {exc}",
                    "Choose a readable .docx, .md, or .txt essay file, then try again.",
                )
            extracted_excerpts.extend(found)
            derived_labels.append(validated.name)

    if sample_text is not None:
        raw_sample_text: object = sample_text
        if not isinstance(raw_sample_text, str):
            return refuse_fn(
                "sample_text must be plain text.",
                "Paste one or two paragraphs of your own writing as plain text.",
            )
        if len(sample_text.encode("utf-8")) > MAX_TEXT_SAMPLE_BYTES:
            return refuse_fn(
                "The pasted writing sample exceeds the size limit.",
                "Paste one or two paragraphs of your own writing instead of a very large file.",
            )
        if sample_text.strip():
            extracted_excerpts.extend(extract_sample_excerpts(sample_text, allow_file=False))

    return extracted_excerpts, file_hashes, derived_labels
