"""First-run folders. Draft writes nothing. Confirm creates the door tree.

The front office says the replies. File work stays Grok Build and does not own the chat.
Save on the cloud computer, or on a path the user names on this computer.
A path the user did not name is refused. Documents is not a fallback and is never labelled as the cloud.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_writer.diagnostics.debug_log import record_requests_debug
from essay_writer.prompt_loader import render_tokens, text
from essay_writer.student_voice import speak
from essay_writer.workspace import known_paths as essay_known_paths
from essay_writer.workspace import paths as essay_paths
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.paths import recommended_paths

TOOL = "essay_setup"
SHELL_GROK_BUILD = "grok_build"


def persisted_shell() -> str:
    """File-work program later tools read.

    Setup always uses Grok Build; any legacy saved setup record is left as it
    is on disk while using Grok Build.
    """
    return SHELL_GROK_BUILD


def mid_office() -> str:
    """Operator name for the file-work host."""
    return "Grok Build"


_ORDINARY_SETUP_MARKER = "{{install:ordinary_setup}}"


def _render_setup_prompt(*, include_ordinary_setup: bool = True) -> str:
    template = text("install/operator.md", "setup_prompt")
    if not include_ordinary_setup:
        template = "\n\n".join(
            block for block in template.split("\n\n") if block.strip() != _ORDINARY_SETUP_MARKER
        )
    return render_tokens(template) + "\n"


SETUP_PROMPT = _render_setup_prompt(include_ordinary_setup=True)
_SETUP_PROMPT_WITHOUT_ORDINARY = _render_setup_prompt(include_ordinary_setup=False)


def setup_prompt(shell: str | None = None, *, include_ordinary_setup: bool = True) -> str:
    """Check text for Grok Build setup."""
    del shell
    if include_ordinary_setup:
        return SETUP_PROMPT
    return _SETUP_PROMPT_WITHOUT_ORDINARY


def grokbuild_binary() -> str | None:
    found = shutil.which("grok")
    if found:
        return found
    home = Path.home()
    for candidate in (
        home / ".grok" / "bin" / "grok",
        home / ".local" / "bin" / "grok",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def grokbuild_version(binary: str) -> str | None:
    try:
        completed = subprocess.run(
            [binary, "version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (completed.stdout or completed.stderr or "").strip()
    return text.splitlines()[0] if text else None


def unified_grok_2(version_line: str | None) -> bool:
    """True when the version line is the unified 2.x build."""
    if not version_line:
        return False
    text = " ".join(version_line.split()).casefold()
    return "grok 2." in text and "[unified]" in text


def _file_work_report(where: str) -> dict[str, object]:
    """Version check for Grok Build. This door never installs it."""
    binary = grokbuild_binary()
    version = grokbuild_version(binary) if binary else None
    return {
        "grokbuild": {
            "installed": binary is not None,
            "path": binary,
            "version": version,
            "unified": unified_grok_2(version),
            "where": where,
            "ran_install": False,
        }
    }


def secrets_path(record_path: Path) -> Path:
    return record_path.parent / "setup.secrets.json"


def read_secret_dict(path: Path) -> dict[str, str]:
    """Secrets already on disk. A missing, damaged, or non-object file keeps none."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        key: value
        for key, value in data.items()
        if isinstance(key, str) and isinstance(value, str) and value.strip()
    }


def is_valid_api_key(value: str) -> bool:
    """True when an API key is non-empty printable ASCII without whitespace or control chars."""
    if not isinstance(value, str) or not value:
        return False
    return all(not ch.isspace() and 32 <= ord(ch) < 127 for ch in value)


def write_secret_text(path: Path, text: str) -> None:
    """Create or replace a secret file atomically with mode 0600 before any content exists.

    tempfile.mkstemp creates the temp file at mode 0600 in the target folder,
    fchmod tightens it, bytes are fsynced, and os.replace swaps it in atomically.
    The caller owns mkdir and maps OSError onto its existing failure message.
    """
    essay_known_paths.refuse_repo_write(path)
    if path.is_symlink():
        raise OSError("refusing symlink secret path")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        try:
            os.fchmod(fd, 0o600)
        except AttributeError:
            pass
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd = -1
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise OSError("refusing symlink secret path")
        os.replace(tmp_path, path)
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def read_setup_secret(name: str) -> str | None:
    """Local setup secret. Never returned from a door reply.

    When ESSAY_WRITER_ROOT is set, this still reads the file confirm wrote
    beside the chosen app folder, including when the cloud workspace is missing.
    """
    if os.environ.get("ESSAY_WRITER_ROOT"):
        record = essay_paths.setup_record_for_run()
    else:
        record = essay_paths.resolve_setup_record()
    if record is None:
        return None
    path = secrets_path(record)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _mkdir(path: Path) -> str | None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return str(exc)
    return None


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _internal_volume(path: Path) -> bool:
    return essay_paths.refuse_internal_volume(path)


def _host_cloud_setup() -> Path:
    return Path("/workspace") / essay_paths.SETUP_DIRNAME / "setup.json"


def _setup_record_path(app: Path) -> Path:
    """Where this confirm writes the record later tools read.

    A named save on the cloud computer uses that record. A test root does not
    write the host cloud record. With no cloud workspace, the record is the
    home file later tools read, and a copy stays beside the named app folder.
    """
    cloud = essay_paths.saved_setup_path()
    if cloud is None:
        return app.parent / "setup.json"
    if os.environ.get("ESSAY_WRITER_ROOT"):
        try:
            if cloud.resolve() == _host_cloud_setup().resolve():
                return app.parent / "setup.json"
        except OSError:
            return app.parent / "setup.json"
    return cloud


def _save_where(app: Path, kb1: Path) -> str | None:

    if not essay_paths.CLOUD_WORKSPACE.is_dir():
        return "user-local"
    cloud = essay_paths.CLOUD_WORKSPACE.resolve()
    app_cloud = _under(app, cloud)
    kb1_cloud = _under(kb1, cloud)
    if app_cloud and kb1_cloud:
        return "grokbot-cloud-computer"
    if app_cloud or kb1_cloud:
        return None
    return "user-local"


def _check_path(path: Path) -> str | None:
    if _internal_volume(path):
        return (
            "That folder is not a named save path on this computer. "
            "Save on a folder you name on this computer, or on the cloud computer."
        )
    if not path.is_absolute():
        return (
            "That path is not absolute. Name a full path, or omit both paths on the cloud computer."
        )
    if essay_known_paths.is_roam_root(path):
        return "Name a dedicated folder, not home, whole Documents, or whole Volumes."
    try:
        resolved = path.resolve()
        ws = essay_paths.workspace_root().resolve()
        uploads_tree = (ws / "uploads").resolve()
        if resolved == uploads_tree or uploads_tree in resolved.parents:
            return "Choose a save folder outside uploads."
        ew_tree = (ws / essay_paths.SETUP_DIRNAME).resolve()
        if ew_tree in resolved.parents:
            rel = resolved.relative_to(ew_tree).parts
            if rel and essay_paths.ESSAY_ID.fullmatch(rel[0]):
                return "Choose a save folder outside an essay module folder."
    except OSError:
        pass
    if path.exists() and not path.is_dir():
        return "That path is a file, so the folder was not created."
    if path.name.casefold() == "open":
        return "Name the save folder. The word open is not a folder."
    return None


def safe_beside_mirror_dir(app_parent: Path) -> bool:
    """True only when mirroring setup files into app_parent stays off shared, home, or workspace trees."""
    if (
        app_parent.is_symlink()
        or (app_parent / "setup.json").is_symlink()
        or (app_parent / "setup.secrets.json").is_symlink()
    ):
        return False
    try:
        resolved = app_parent.expanduser().resolve()
    except OSError:
        return False
    if (
        essay_known_paths.repo_save_refused(resolved / "setup.secrets.json")
        or essay_known_paths.is_roam_root(resolved)
        or essay_paths.refuse_internal_volume(resolved)
    ):
        return False
    if resolved in {
        Path(tempfile.gettempdir()).resolve(),
        Path("/", "tmp").resolve(),
        Path("/", "var", "tmp").resolve(),
    }:
        return False
    try:
        docs_root = (Path.home() / "Documents").resolve()
        if resolved == docs_root or resolved.is_relative_to(docs_root):
            return False
    except OSError:
        return False
    try:
        if essay_paths.CLOUD_WORKSPACE.is_dir() and resolved.is_relative_to(
            essay_paths.CLOUD_WORKSPACE.resolve()
        ):
            return False
    except OSError:
        return False
    if resolved.name.casefold() in {"essay-writer", "uploads", "kb1", "loose"}:
        return False
    try:
        ws = essay_paths.workspace_root().resolve()
        if resolved.is_relative_to(ws) and resolved != ws:
            rel = resolved.relative_to(ws).parts
            if rel and rel[0].casefold() in {"essay-writer", "uploads", "kb1", "loose"}:
                return False
    except OSError:
        return False
    return True


def _door_dirs(app: Path, kb1: Path) -> list[Path]:
    return [app, app / "Essay-writer", app / "uploads", app / "loose", kb1]


def parse_consensus_plan(plan: object) -> tuple[str | None, str | None]:
    """Map a named plan onto ESSAY_WRITER_CONSENSUS_PAID. Omitted is unset."""
    if plan is None or (isinstance(plan, str) and not plan.strip()):
        return None, None
    if not isinstance(plan, str):
        return None, "Say whether the Consensus plan is Free or Pro."
    folded = plan.strip().casefold()
    if folded == "free":
        return "0", None
    if folded in {"pro", "teams", "deep", "enterprise"}:
        return "1", None
    return None, (
        "Say whether the Consensus plan is Free or Pro. "
        "Teams, Deep, and Enterprise use the same paid flag as Pro."
    )


def search_warning(has_key: bool, has_email: bool, has_openalex: bool) -> str | None:
    """Name a skipped search. OpenAlex still runs without a key, on a shared budget."""
    if has_key and has_email and has_openalex:
        return None
    parts: list[str] = []
    if not has_key:
        parts.append("Consensus dig will not run, because no Consensus key was given.")
    if not has_email:
        parts.append(
            "Unpaywall free PDF lookup will not run, because no Unpaywall email was given."
        )
    if has_openalex:
        parts.append("OpenAlex uses the stored key.")
    else:
        parts.append("OpenAlex still runs.")
        parts.append(
            "Those calls share a small daily budget with everyone on the same network address "
            "and can be rate-limited."
        )
    parts.append("Skip is saved only after this warning is confirmed.")
    return " ".join(parts)


def _sha256_text(value: str) -> str:
    """SHA-256 of a normalised secret. The value itself never enters a payload."""
    if not value:
        return ""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _resolve_save_folders(
    app_path: str | None, kb1_path: str | None
) -> tuple[Path, Path, str] | dict[str, Any]:
    """The two save folders and where they sit, or a refusal when the pair is not usable."""
    if app_path is None and kb1_path is None:
        recommended = recommended_paths()
        if recommended is None:
            return refuse(
                "setup",
                "This computer has no cloud workspace. "
                "Name both app_path and kb1_path to save on this computer. "
                "Documents is not used, and it is not labelled as the cloud computer.",
                next="Provide both app_path and kb1_path on this computer, then run setup again.",
            )
        app, kb1 = recommended
    elif (
        isinstance(app_path, str)
        and app_path.strip()
        and isinstance(kb1_path, str)
        and kb1_path.strip()
    ):
        app = Path(app_path).expanduser()
        kb1 = Path(kb1_path).expanduser()
    else:
        return refuse(
            "setup",
            "Give both app_path and kb1_path, or omit both to use the cloud computer.",
            next=(
                "Provide both app_path and kb1_path, or leave both blank "
                "to use the cloud workspace."
            ),
        )

    for path in (app, kb1):
        if essay_known_paths.repo_save_refused(path):
            return refuse(
                "repo-not-save",
                "The code checkout is not a student save.",
                next="Choose a folder outside the code checkout, then run setup again.",
                wrote=False,
            )
        problem = _check_path(path)
        if problem:
            return refuse(
                "setup",
                problem,
                next="Choose a valid writable folder, then run setup again.",
                wrote=False,
            )
    where = _save_where(app, kb1)
    if where is None:
        return refuse(
            "setup",
            "Save both folders on the cloud computer, or both on this computer. "
            "A split between the two is refused.",
            next=(
                "Keep both folders on this computer or both in the cloud workspace, "
                "then run setup again."
            ),
            wrote=False,
        )
    return app, kb1, where


@dataclass(frozen=True)
class _SetupContext:
    app: Path
    kb1: Path
    where: str
    record_path: Path
    secret_path: Path
    existing_secrets: dict[str, str]
    key: str
    email: str
    oa: str
    paid: str | None
    has_key: bool
    has_email: bool
    has_openalex: bool
    warning: str | None
    skipped: list[str]
    acked: bool
    beside: Path
    will_mirror: bool


def _should_mirror_beside(app: Path, record_path: Path) -> tuple[Path, bool]:
    beside = app.parent / "setup.json"
    if essay_paths.CLOUD_WORKSPACE.is_dir() or not safe_beside_mirror_dir(app.parent):
        return beside, False
    try:
        return beside, beside.resolve() != record_path.resolve()
    except OSError:
        return beside, False


def _prepare_setup_context(
    app: Path,
    kb1: Path,
    where: str,
    *,
    step: str | None,
    consensus_api_key: str | None,
    unpaywall_email: str | None,
    openalex_api_key: str | None,
    acknowledge_skipped_searches: bool,
    consensus_plan: str | None,
) -> _SetupContext | dict[str, Any]:
    raw_key = consensus_api_key if isinstance(consensus_api_key, str) else ""
    key = raw_key.strip()
    email = unpaywall_email.strip() if isinstance(unpaywall_email, str) else ""
    raw_oa = openalex_api_key if isinstance(openalex_api_key, str) else ""
    oa = raw_oa.strip()
    if key and not is_valid_api_key(raw_key):
        return refuse(
            "setup",
            "The Consensus API key is not usable. Skip it, or give an API key without spaces "
            "or control characters. The value is not repeated here.",
            next="Give a valid Consensus API key or leave it blank, then run setup again.",
            wrote=False,
        )
    if oa and not is_valid_api_key(raw_oa):
        return refuse(
            "setup",
            "The OpenAlex API key is not usable. Skip it, or give an API key without spaces "
            "or control characters. The value is not repeated here.",
            next="Give a valid OpenAlex API key or leave it blank, then run setup again.",
            wrote=False,
        )
    if email and "@" not in email:
        return refuse(
            "setup",
            "The Unpaywall email is not usable. Skip it, or give an email address. "
            "The value is not repeated here.",
            next="Give a valid email address or leave it blank, then run setup again.",
            wrote=False,
        )
    paid, plan_error = parse_consensus_plan(consensus_plan)
    if plan_error:
        return refuse(
            "setup",
            plan_error,
            next="Choose Free or Pro for the Consensus plan, then run setup again.",
            wrote=False,
        )
    if key and paid is None and step == SAVE:
        return refuse(
            "setup",
            "Say whether the Consensus plan is Free or Pro before the key is saved. "
            "Teams, Deep, and Enterprise use the same paid flag as Pro. Nothing was written.",
            next="Tell me whether your Consensus plan is Free or Pro, then save setup again.",
            wrote=False,
            needs_consensus_plan=True,
        )
    record_path = _setup_record_path(app)
    secret_path = secrets_path(record_path)
    existing_secrets = read_secret_dict(secret_path)
    # A secret already on disk counts as present, so adding one key later does
    # not warn about the keys and the email that setup already stored.
    # The reply boolean stays "passed or stored". The warning follows what
    # essay_search will call, so an environment-only Consensus key is not described
    # as a search that will not run.
    has_key = bool(key) or "CONSENSUS_API_KEY" in existing_secrets
    has_email = bool(email) or "ESSAY_WRITER_UNPAYWALL_EMAIL" in existing_secrets
    has_openalex = bool(oa) or "OPENALEX_API_KEY" in existing_secrets
    consensus_will_run = has_key or bool(os.environ.get("CONSENSUS_API_KEY", "").strip())
    warning = search_warning(consensus_will_run, has_email, has_openalex)
    skipped = [
        name
        for name, present in (
            ("consensus", consensus_will_run),
            ("unpaywall", has_email),
            ("openalex", has_openalex),
        )
        if not present
    ]
    acked = acknowledge_skipped_searches is True
    if warning and step == SAVE and not acked:
        return refuse(
            "setup",
            "Skip is not saved until the warning is confirmed. Nothing was written.",
            wrote=False,
            search_warning=warning,
            skipped_searches=skipped,
            next="Confirm the warning, then skip.",
        )

    phase = phase_refusal(step)
    if phase:
        return phase

    beside, will_mirror = _should_mirror_beside(app, record_path)
    return _SetupContext(
        app=app,
        kb1=kb1,
        where=where,
        record_path=record_path,
        secret_path=secret_path,
        existing_secrets=existing_secrets,
        key=key,
        email=email,
        oa=oa,
        paid=paid,
        has_key=has_key,
        has_email=has_email,
        has_openalex=has_openalex,
        warning=warning,
        skipped=skipped,
        acked=acked,
        beside=beside,
        will_mirror=will_mirror,
    )


def _build_setup_draft(
    ctx: _SetupContext, step: str | None
) -> tuple[dict[str, Any], dict[str, Any], dict[str, object], bool]:
    payload: dict[str, Any] = {
        "action": "setup",
        "app": str(ctx.app),
        "kb1": str(ctx.kb1),
        "where": ctx.where,
        "consensus_key": ctx.has_key,
        "unpaywall_email": ctx.has_email,
        "openalex_key": ctx.has_openalex,
        # The keys and the email are bound by hash only. The values are never
        # in the payload, the reply, or the draft record.
        "consensus_key_sha256": _sha256_text(ctx.key),
        "unpaywall_email_sha256": _sha256_text(ctx.email),
        "openalex_key_sha256": _sha256_text(ctx.oa),
        "consensus_paid": ctx.paid or "",
        "acknowledge_skipped_searches": ctx.acked if ctx.warning else False,
    }
    try:
        current_setup_sha256 = (
            hashlib.sha256(ctx.record_path.read_bytes()).hexdigest()
            if ctx.record_path.is_file()
            else ""
        )
    except OSError:
        current_setup_sha256 = ""
    fingerprint: dict[str, Any] = {**payload, "current_setup_sha256": current_setup_sha256}
    body: dict[str, object] = {
        "ok": True,
        "app": str(ctx.app),
        "app_path": str(ctx.app),
        "kb1": str(ctx.kb1),
        "door": ["Essay-writer", "uploads", "loose"],
        "step": step,
        "wrote": False,
        "stored": False,
        "wrote_notes": False,
        "where": ctx.where,
        "consensus_key": ctx.has_key,
        "unpaywall_email": ctx.has_email,
        "openalex_key": ctx.has_openalex,
        "consensus_paid": ctx.paid,
        "grokbuild": {"where": ctx.where, "ran_install": False},
    }
    if ctx.warning:
        body["search_warning"] = ctx.warning
        body["skipped_searches"] = ctx.skipped
    if ctx.key and ctx.paid is None:
        body["needs_consensus_plan"] = True
    from essay_writer.research.search import consensus_api_key as stored_consensus_key
    from essay_writer.research.search import consensus_paid_flag, consensus_status_for

    # The preview follows what essay_search will use, including an environment key.
    # The stored-or-passed check above decides what setup warns about and records.
    preview = consensus_status_for(stored_consensus_key() is not None or bool(ctx.key))
    body["consensus"] = {
        "switch": preview["switch"],
        "enabled": preview["enabled"],
        "key_present": preview["key_present"],
        "remind": preview["remind"],
        "paid": ctx.paid if ctx.paid else consensus_paid_flag(),
    }
    if ctx.will_mirror:
        body["beside_setup"] = str(ctx.beside)
    return payload, fingerprint, body, bool(preview["enabled"])


def _preview_setup_reply(
    ctx: _SetupContext,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    body: dict[str, object],
    *,
    consensus_enabled: bool,
) -> dict[str, object]:
    body["digest"] = save_draft("setup", TOOL, payload, fingerprint)
    if consensus_enabled:
        consensus_line = " Consensus is on for essay_search."
    else:
        consensus_line = " Consensus stays off for essay_search."
    extra = ""
    if ctx.will_mirror and (ctx.key or ctx.email or ctx.oa):
        extra += " Optional keys are also mirrored beside that folder."
    if ctx.key and ctx.paid is None:
        extra += (
            " Say whether the Consensus plan is Free or Pro before the key is saved."
            " Teams, Deep, and Enterprise use the same paid flag as Pro."
        )
    if ctx.warning and not ctx.acked:
        extra += " Show search_warning. The skip is not kept until that warning is confirmed."
    body["next"] = (
        "Nothing has been written. Say yes to create these folders. "
        "A Consensus key, an Unpaywall email, and an OpenAlex key are not repeated."
        + consensus_line
        + extra
    )
    return speak(body)


def _write_setup_tree_and_record(ctx: _SetupContext) -> dict[str, Any] | None:
    created: list[Path] = []

    def ensure(path: Path) -> str | None:
        existed = path.exists()
        error = _mkdir(path)
        if error:
            return error
        if not existed:
            created.append(path)
        return None

    def rollback() -> None:
        for path in reversed(created):
            try:
                path.rmdir()
            except OSError:
                return

    for path in _door_dirs(ctx.app, ctx.kb1):
        error = ensure(path)
        if error:
            rollback()
            return refuse(
                "setup",
                "Could not create the folders. Allow file access, then try setup again.",
                app=str(ctx.app),
                kb1=str(ctx.kb1),
                wrote=False,
                next="Allow file access, then try setup again.",
            )

    record: dict[str, object] = {
        "app_path": str(ctx.app.resolve()),
        "app": str(ctx.app.resolve()),
        "kb1": str(ctx.kb1.resolve()),
        "grokbuild": "grok",
        "where": ctx.where,
        "consensus_key": ctx.has_key,
        "unpaywall_email": ctx.has_email,
        "openalex_key": ctx.has_openalex,
    }
    record_parent_existed = ctx.record_path.parent.exists()
    try:
        ctx.record_path.parent.mkdir(parents=True, exist_ok=True)
        if not record_parent_existed and ctx.record_path.parent.name == ".essay-writer":
            with contextlib.suppress(OSError):
                os.chmod(ctx.record_path.parent, 0o700)
    except OSError:
        rollback()
        return refuse(
            "setup",
            "Folders were not kept because the setup record could not be written.",
            wrote=False,
            next="Allow file access, then try setup again.",
        )
    if record_requests_debug(ctx.record_path):
        record["debug"] = True
    try:
        replace_text(ctx.record_path, json.dumps(record, indent=2) + "\n")
    except OSError:
        rollback()
        return refuse(
            "setup",
            "Folders were not kept because the setup record could not be written.",
            wrote=False,
            next="Allow file access, then try setup again.",
        )
    except essay_known_paths.RepoSaveRefused:
        rollback()
        return refuse(
            "setup",
            "Folders were not kept because the setup record was not written. "
            "Choose a folder outside the code checkout, then run setup again.",
            next="Choose a folder outside the code checkout, then run setup again.",
            wrote=False,
        )
    return None


def _store_setup_secrets_and_mirror(ctx: _SetupContext) -> dict[str, Any] | None:
    if ctx.key or ctx.email or ctx.oa:
        # A later setup for one secret keeps the other stored secrets: the
        # Mac handoff folder, the Unpaywall email, the Consensus key, and the
        # OpenAlex key.
        secrets = dict(ctx.existing_secrets)
        if ctx.key:
            secrets["CONSENSUS_API_KEY"] = ctx.key
            secrets["ESSAY_WRITER_CONSENSUS_PAID"] = ctx.paid or "0"
        if ctx.email:
            secrets["ESSAY_WRITER_UNPAYWALL_EMAIL"] = ctx.email
        if ctx.oa:
            secrets["OPENALEX_API_KEY"] = ctx.oa
        try:
            write_secret_text(ctx.secret_path, json.dumps(secrets, indent=2) + "\n")
        except OSError:
            return refuse(
                "setup",
                "The tool folders exist, but the optional key could not be stored.",
                wrote=False,
                next="Check file access, then try setup again.",
            )

    if ctx.will_mirror:
        try:
            ctx.beside.parent.mkdir(parents=True, exist_ok=True)
            replace_text(ctx.beside, ctx.record_path.read_text(encoding="utf-8"))
            secret_src = secrets_path(ctx.record_path)
            if secret_src.is_file():
                write_secret_text(secrets_path(ctx.beside), secret_src.read_text(encoding="utf-8"))
        except (OSError, essay_known_paths.RepoSaveRefused):
            return refuse(
                "setup",
                "The tool folders exist, but the setup copy beside the folder could not be written.",
                wrote=False,
                next="Check file access, then try setup again.",
            )
    return None


def essay_setup(
    install_grokbuild: bool = False,
    app_path: str | None = None,
    kb1_path: str | None = None,
    step: str | None = None,
    consensus_api_key: str | None = None,
    unpaywall_email: str | None = None,
    openalex_api_key: str | None = None,
    acknowledge_skipped_searches: bool = False,
    consensus_plan: str | None = None,
) -> dict[str, object]:
    """Draft shows the door tree and writes nothing. Confirm creates it.

    Omit the paths on the cloud computer. Name both paths to save on this
    computer. A Consensus key, an Unpaywall email, and an OpenAlex key are
    collected on the secret card and are not repeated in the reply. A skip
    writes nothing until acknowledge_skipped_searches is true on a matching
    draft and confirm.
    """
    if install_grokbuild:
        return refuse(
            "setup",
            "The file-work program stays where it is already installed. "
            "This step does not install it, and it does not install it on the Mac. "
            "Set up again without asking me to install it.",
            next="Set up again without asking me to install it.",
        )

    resolved = _resolve_save_folders(app_path, kb1_path)
    if isinstance(resolved, dict):
        return resolved
    app, kb1, where = resolved

    ctx = _prepare_setup_context(
        app,
        kb1,
        where,
        step=step,
        consensus_api_key=consensus_api_key,
        unpaywall_email=unpaywall_email,
        openalex_api_key=openalex_api_key,
        acknowledge_skipped_searches=acknowledge_skipped_searches,
        consensus_plan=consensus_plan,
    )
    if isinstance(ctx, dict):
        return ctx

    payload, fingerprint, body, consensus_enabled = _build_setup_draft(ctx, step)
    if step == PREVIEW:
        return _preview_setup_reply(
            ctx,
            payload,
            fingerprint,
            body,
            consensus_enabled=consensus_enabled,
        )

    ready = confirm_ready("setup", TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        ready["wrote"] = False
        return ready

    tree_error = _write_setup_tree_and_record(ctx)
    if tree_error is not None:
        return tree_error

    secret_error = _store_setup_secrets_and_mirror(ctx)
    if secret_error is not None:
        return secret_error

    body["app"] = str(ctx.app.resolve())
    body["kb1"] = str(ctx.kb1.resolve())
    body["setup"] = str(ctx.record_path.resolve())
    body["wrote"] = True
    body["stored"] = True
    body.update(_file_work_report(ctx.where))
    body["digest"] = ready["digest"]
    consume_draft("setup", TOOL, payload)
    return speak(body)
