"""macOS native dialog helper for collecting optional search credentials privately."""

from __future__ import annotations

import http.client
import os
import subprocess
import sys
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

from essay_writer.decisions import adapter as decision_client
from essay_writer.install import keys_dialog_win
from essay_writer.research import safe_url
from essay_writer.workspace import setup_store
from essay_writer.workspace.durable import RepoSaveRefused

VALID_KEY_CHOICES: tuple[str, ...] = (
    "openalex",
    "unpaywall",
    "consensus",
    "google_cloud",
    "gemini",
    "typesafe",
    "openrouter",
)
VALID_PROVIDER_PREFERENCES: tuple[str, ...] = decision_client.VALID_PROVIDER_PREFERENCES
normalize_provider_preference = decision_client.normalize_provider_preference
OSASCRIPT_PATH = "/usr/bin/osascript"
DIALOG_TIMEOUT_SECONDS = 300
PROBE_TIMEOUT_SECONDS = 10.0
PROBE_MAX_BYTES = 256 * 1024

_ENV_OPENALEX = "OPENALEX_API_KEY"
_ENV_UNPAYWALL = "ESSAY_WRITER_UNPAYWALL_EMAIL"
_ENV_CONSENSUS = "CONSENSUS_API_KEY"
_ENV_CONSENSUS_PAID = "ESSAY_WRITER_CONSENSUS_PAID"
_ENV_GOOGLE_CLOUD_PROJECT = "GOOGLE_CLOUD_PROJECT"
_ENV_GEMINI_API_KEY = "GEMINI_API_KEY"
_ENV_TYPESAFE_API_KEY = "TYPESAFE_API_KEY"
_ENV_OPENROUTER_API_KEY = "OPENROUTER_API_KEY"
_ENV_DECISION_RERANK = "ESSAY_WRITER_DECISION_RERANK"
_ENV_DECISION_AUDIT = decision_client.AUDIT_ENV
_ENV_DECISION_PROVIDER = decision_client.PROVIDER_ENV

VALID_AUDIT_VALUES: tuple[str, ...] = ("on", "off")
_AUDIT_ON_INPUTS: frozenset[str] = frozenset({"on", "1", "true"})
_AUDIT_OFF_INPUTS: frozenset[str] = frozenset({"off", "0", "false"})
_INVALID_AUDIT_REASON = "Choose on or off."

_DECISION_CHOICES: frozenset[str] = frozenset({"google_cloud", "gemini", "typesafe", "openrouter"})
_RERANK_OFF_VALUES: frozenset[str] = frozenset({"0", "false", "off", "no"})
_DECISION_ENV_KEYS: tuple[str, ...] = (
    _ENV_GOOGLE_CLOUD_PROJECT,
    _ENV_GEMINI_API_KEY,
    _ENV_TYPESAFE_API_KEY,
    _ENV_OPENROUTER_API_KEY,
)
_INVALID_CHOICE_REASON = (
    "Choose openalex, unpaywall, consensus, google_cloud, gemini, typesafe, or openrouter."
)
_INVALID_PROVIDER_REASON = "Choose auto, google_cloud, gemini, typesafe, openrouter, or local."

_OPENALEX_PROBE_URL = "https://api.openalex.org/works"
_UNPAYWALL_PROBE_DOI = "10.1038/nature12373"
_UNPAYWALL_PROBE_BASE = "https://api.unpaywall.org/v2/"
_CONSENSUS_PROBE_URL = "https://api.consensus.app/v1/search"
_GEMINI_PROBE_URL = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
_TYPESAFE_PROBE_URL = "https://api.typesafe.ai/v1/models"
_OPENROUTER_PROBE_URL = "https://openrouter.ai/api/v1/key"

_PROBE_ALLOWED_HOSTS: dict[str, frozenset[str]] = {
    "openalex": frozenset({"api.openalex.org"}),
    "unpaywall": frozenset({"api.unpaywall.org"}),
    "consensus": frozenset({"api.consensus.app"}),
    "google_cloud": decision_client.OAUTH_ALLOWED_HOSTS,
    "gemini": frozenset({"generativelanguage.googleapis.com"}),
    "typesafe": decision_client.TYPESAFE_ALLOWED_HOSTS,
    "openrouter": frozenset({"openrouter.ai"}),
}

_CHOICE_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "openalex": (_ENV_OPENALEX,),
    "unpaywall": (_ENV_UNPAYWALL,),
    "consensus": (_ENV_CONSENSUS, _ENV_CONSENSUS_PAID),
    "google_cloud": (_ENV_GOOGLE_CLOUD_PROJECT,),
    "gemini": (_ENV_GEMINI_API_KEY,),
    "typesafe": (_ENV_TYPESAFE_API_KEY,),
    "openrouter": (_ENV_OPENROUTER_API_KEY,),
}

_CHOICE_PRIMARY_KEY: dict[str, str] = {
    "openalex": _ENV_OPENALEX,
    "unpaywall": _ENV_UNPAYWALL,
    "consensus": _ENV_CONSENSUS,
    "google_cloud": _ENV_GOOGLE_CLOUD_PROJECT,
    "gemini": _ENV_GEMINI_API_KEY,
    "typesafe": _ENV_TYPESAFE_API_KEY,
    "openrouter": _ENV_OPENROUTER_API_KEY,
}

_HELPER_LABELS: dict[str, tuple[str, str]] = {
    "openalex": ("OpenAlex", "OpenAlex API key"),
    "unpaywall": ("Unpaywall", "Unpaywall email"),
    "consensus": ("Consensus", "Consensus API key"),
    "google_cloud": ("Google Cloud", "Google Cloud project ID"),
    "gemini": ("Google AI Studio", "Google AI Studio API key"),
    "typesafe": ("TypeSafe AI", "TypeSafe AI API key"),
    "openrouter": ("OpenRouter", "OpenRouter API key"),
}

_PICKER_LABELS: tuple[tuple[str, str], ...] = (
    ("OpenAlex API key (free)", "openalex"),
    ("Unpaywall email (free PDFs)", "unpaywall"),
    ("Consensus API key (optional)", "consensus"),
    ("Google Cloud Project (Gemini Decision 2)", "google_cloud"),
    ("Google AI Studio API key (Gemini Decision 2)", "gemini"),
    ("TypeSafe AI API key (Jev 1.16 text only)", "typesafe"),
    ("OpenRouter API key (auto-fallback models)", "openrouter"),
)
_PICKER_SAVED_SUFFIX = " — saved"

_OPENALEX_DIALOG_SCRIPT = """\
activate
set reply to display dialog "A free OpenAlex key gives you a higher daily search limit for academic papers, and it is completely optional (leave blank or click Skip to use OpenAlex without a key):" with title "Essay Writer — OpenAlex" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip" with hidden answer
return text returned of reply
"""

_UNPAYWALL_DIALOG_SCRIPT = """\
activate
set reply to display dialog "Unpaywall uses your email address to unlock free legal PDF copies of journal articles, and it is completely optional (leave blank or click Skip):" with title "Essay Writer — Unpaywall" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip"
return text returned of reply
"""

_CONSENSUS_DIALOG_SCRIPT = """\
activate
set reply to display dialog "A Consensus key adds an extra evidence-focused academic search alongside OpenAlex, and it is completely optional (leave blank or click Skip):" with title "Essay Writer — Consensus" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip" with hidden answer
return text returned of reply
"""

_CONSENSUS_PLAN_SCRIPT = """\
activate
set reply to display dialog "Choose your Consensus plan so Essay Writer stays within your account's search limits (optional — click Cancel to skip saving this key):" with title "Essay Writer — Consensus Plan" buttons {"Cancel", "Free", "Pro / Paid"} default button "Free" cancel button "Cancel"
return button returned of reply
"""

_GOOGLE_CLOUD_DIALOG_SCRIPT = """\
activate
set reply to display dialog "Enter your Google Cloud Project ID to turn on optional smarter paper filtering with Gemini Decision 2 (leave blank or click Skip):" with title "Essay Writer — Google Cloud Project" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip"
return text returned of reply
"""

_GEMINI_DIALOG_SCRIPT = """\
activate
set reply to display dialog "Enter your Google AI Studio API key to turn on optional smarter paper filtering with Gemini Decision 2 (leave blank or click Skip):" with title "Essay Writer — Google AI Studio" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip" with hidden answer
return text returned of reply
"""

_TYPESAFE_DIALOG_SCRIPT = """\
activate
set reply to display dialog "Enter your TypeSafe AI API key to turn on optional smarter paper filtering and text checks with Jev 1.16 (leave blank or click Skip):" with title "Essay Writer — TypeSafe AI" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip" with hidden answer
return text returned of reply
"""

_OPENROUTER_DIALOG_SCRIPT = """\
activate
set reply to display dialog "Enter your OpenRouter API key to turn on optional smarter paper filtering (leave blank or click Skip):" with title "Essay Writer — OpenRouter" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip" with hidden answer
return text returned of reply
"""


def _secrets_present(secrets: dict[str, str]) -> dict[str, bool]:
    """Return non-secret boolean presence flags for stored search and reranker helpers."""
    present = setup_store.secrets_present(secrets)
    present["consensus_plan"] = secrets.get(_ENV_CONSENSUS_PAID, "").strip() in {"0", "1"}
    return present


def _fail_result(
    reason: str,
    existing_secrets: dict[str, str],
) -> dict[str, Any]:
    return {
        "ok": False,
        "canceled": False,
        "saved": [],
        "secret_file_written": False,
        "secrets_present": _secrets_present(existing_secrets),
        "reason": reason,
    }


def _resolve_record_path() -> Path:
    """Resolve setup.json path, honoring saved setup, ESSAY_WRITER_ROOT, and Path.home()."""
    return setup_store.canonical_record_path()


def _run_osascript(
    script: str,
    runner: Any,
) -> tuple[str, str | None]:
    """Execute a static AppleScript via stdin. Returns (status, stdout_or_reason).

    status is one of: "ok", "canceled", "error".
    Never echoes stdout on error.
    """
    try:
        completed = runner(
            [OSASCRIPT_PATH, "-"],
            input=script,
            shell=False,
            capture_output=True,
            text=True,
            check=False,
            timeout=DIALOG_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return "error", "macOS dialog helper (/usr/bin/osascript) is not available."
    except subprocess.TimeoutExpired:
        return "error", "The macOS search-keys dialog timed out before saving."
    except OSError:
        return "error", "Could not open the macOS search-keys dialog."

    returncode = getattr(completed, "returncode", 1)
    stderr = getattr(completed, "stderr", "") or ""
    stdout = getattr(completed, "stdout", "") or ""

    if returncode != 0:
        if "-128" in stderr:
            return "canceled", None
        if "-1713" in stderr:
            return (
                "error",
                "No interactive macOS desktop session is available to show the search-keys dialog.",
            )
        return "error", f"The macOS search-keys dialog failed (exit code {returncode})."

    return "ok", stdout


def _build_picker_script(existing_secrets: dict[str, str]) -> str:
    """Build the StandardAdditions picker script with non-secret saved indicators."""
    present = _secrets_present(existing_secrets)
    items = ", ".join(
        f'"{label}{_PICKER_SAVED_SUFFIX if present.get(choice) else ""}"'
        for label, choice in _PICKER_LABELS
    )
    return (
        "activate\n"
        f"set chosen to choose from list {{{items}}} "
        'with title "Essay Writer — Search Keys" '
        'with prompt "These optional helpers find more academic papers and free PDFs for your essay — pick any to add or update, or click Cancel to skip for now:" '
        "with multiple selections allowed\n"
        "if chosen is false then\n"
        '    return "false"\n'
        "end if\n"
        "set AppleScript's text item delimiters to linefeed\n"
        "return chosen as text\n"
    )


def _parse_picker_selection(raw_output: str) -> list[str] | None:
    """Parse StandardAdditions choose-from-list output into ordered key choices."""
    cleaned = raw_output.strip()
    if not cleaned or cleaned.casefold() == "false":
        return None
    if "\n" in cleaned or "\r" in cleaned:
        tokens = [line.strip() for line in cleaned.splitlines() if line.strip()]
    else:
        tokens = [part.strip() for part in cleaned.split(",") if part.strip()]
    token_set = set(tokens)
    selected = [
        choice
        for label, choice in _PICKER_LABELS
        if label in token_set or f"{label}{_PICKER_SAVED_SUFFIX}" in token_set
    ]
    return selected or None


def _is_valid_unpaywall_email(email: str) -> bool:
    """Validate an Unpaywall email without whitespace or control characters."""
    if not email or "@" not in email:
        return False
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in email):
        return False
    local, sep, domain = email.partition("@")
    return bool(sep and local and domain and "@" not in domain)


def _persist_updates(
    record_path: Path,
    secret_path: Path,
    merged: dict[str, str],
) -> bool:
    """Write setup.secrets.json (0600) and sync an existing beside-app setup.json if safe."""
    _saved, mirrored = setup_store.update_setup_secrets(
        lambda _current: dict(merged),
        record_path=record_path,
        secret_path=secret_path,
        sync_record_booleans=True,
        mirror_beside=True,
    )
    return mirrored


def _apply_secret_delta(
    record_path: Path,
    secret_path: Path,
    *,
    updates: dict[str, str] | None = None,
    remove: tuple[str, ...] = (),
    clear_decision_opt_in_if_empty: bool = False,
    cleared_decision_provider: str | None = None,
    ensure_decision_opt_in_if_present: bool = False,
) -> tuple[dict[str, str], bool, bool]:
    """Re-read disk secrets inside setup_lock, apply delta, and persist atomically.

    Returns ``(final_secrets, wrote, mirrored)``.
    """
    if remove and not updates and not secret_path.is_file():
        return {}, False, False
    with setup_store.setup_lock(record_path):
        current = setup_store.read_secret_dict(secret_path)
        merged = {k: v for k, v in current.items() if k not in remove}
        if updates:
            merged.update(updates)
        has_decision_keys = any(merged.get(key, "").strip() for key in _DECISION_ENV_KEYS)
        if ensure_decision_opt_in_if_present and has_decision_keys:
            merged[_ENV_DECISION_RERANK] = "1"
        if cleared_decision_provider is not None:
            saved_pref = decision_client.normalize_provider_preference(
                merged.get(_ENV_DECISION_PROVIDER)
            )
            if saved_pref == cleared_decision_provider:
                merged.pop(_ENV_DECISION_PROVIDER, None)
        if clear_decision_opt_in_if_empty and not has_decision_keys:
            merged.pop(_ENV_DECISION_RERANK, None)
            merged.pop(_ENV_DECISION_AUDIT, None)
            saved_pref = decision_client.normalize_provider_preference(
                merged.get(_ENV_DECISION_PROVIDER)
            )
            if saved_pref != "local":
                merged.pop(_ENV_DECISION_PROVIDER, None)
        if not updates and merged == current:
            return current, False, False
        mirrored = _persist_updates(record_path, secret_path, merged)
        return merged, True, mirrored


def _strip_osascript_newline(raw: str | None) -> str:
    text = raw or ""
    if text.endswith("\r\n"):
        return text[:-2]
    if text.endswith(("\n", "\r")):
        return text[:-1]
    return text


def _invalid_entry_reply(
    label: str,
    record_path: Path,
    secret_path: Path,
    existing_secrets: dict[str, str],
    updates: dict[str, str],
    saved: list[str],
) -> dict[str, Any]:
    if not saved:
        return _fail_result(
            f"The entered {label} is not valid. Nothing was saved.",
            setup_store.read_secret_dict(secret_path),
        )
    try:
        partial_merged, _wrote, partial_mirrored = _apply_secret_delta(
            record_path,
            secret_path,
            updates=updates,
        )
    except (OSError, RepoSaveRefused):
        return _fail_result(
            f"The entered {label} is not valid, and could not write the local search-keys file.",
            setup_store.read_secret_dict(secret_path),
        )
    saved_note = (
        "Your other entered key was saved."
        if len(saved) == 1
        else "Your other entered keys were saved."
    )
    partial_reply: dict[str, Any] = {
        "ok": False,
        "canceled": False,
        "saved": saved,
        "secret_file_written": True,
        "secrets_present": _secrets_present(partial_merged),
        "reason": f"The entered {label} is not valid and was not saved. {saved_note}",
    }
    if partial_mirrored:
        partial_reply["mirrored_beside_app"] = True
    return partial_reply


def set_keys_via_mac_dialog(
    *,
    only: str | None = None,
    runner: Any = None,
    platform: str | None = None,
) -> dict[str, Any]:
    """Collect optional OpenAlex, Unpaywall, and Consensus credentials via native macOS dialogs.

    Stores values locally in setup.secrets.json (mode 0600) and never returns or echoes raw secrets.
    """
    active_platform = platform if platform is not None else sys.platform
    if active_platform not in {"darwin", "win32"}:
        return {
            "ok": False,
            "canceled": False,
            "saved": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present({}),
            "reason": "The native search-keys dialog is only available on macOS and Windows.",
        }
    is_win = active_platform == "win32"

    if only is not None and only not in VALID_KEY_CHOICES:
        return {
            "ok": False,
            "canceled": False,
            "saved": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present({}),
            "reason": _INVALID_CHOICE_REASON,
        }

    record_path = _resolve_record_path()
    secret_path = setup_store.secrets_path(record_path)
    existing_secrets = setup_store.read_secret_dict(secret_path)
    exec_runner = runner if runner is not None else subprocess.run

    def _prompt_input(choice: str, mac_script: str) -> tuple[str, str | None]:
        if is_win:
            return keys_dialog_win.run_win_input(choice, exec_runner)
        return _run_osascript(mac_script, exec_runner)

    def _prompt_consensus_plan() -> tuple[str, str | None]:
        if is_win:
            return keys_dialog_win.run_win_consensus_plan(exec_runner)
        return _run_osascript(_CONSENSUS_PLAN_SCRIPT, exec_runner)

    if only is None:
        if is_win:
            status, picked = keys_dialog_win.run_win_picker(
                _secrets_present(existing_secrets), exec_runner
            )
            if status == "error":
                return _fail_result(
                    picked if isinstance(picked, str) and picked else "Dialog failed.",
                    existing_secrets,
                )
            if status == "canceled" or not isinstance(picked, list) or not picked:
                return {
                    "ok": True,
                    "canceled": True,
                    "saved": [],
                    "secret_file_written": False,
                    "secrets_present": _secrets_present(existing_secrets),
                }
            targets = picked
        else:
            status, detail = _run_osascript(_build_picker_script(existing_secrets), exec_runner)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                return {
                    "ok": True,
                    "canceled": True,
                    "saved": [],
                    "secret_file_written": False,
                    "secrets_present": _secrets_present(existing_secrets),
                }
            parsed_targets = _parse_picker_selection(detail or "")
            if not parsed_targets:
                return {
                    "ok": True,
                    "canceled": True,
                    "saved": [],
                    "secret_file_written": False,
                    "secrets_present": _secrets_present(existing_secrets),
                }
            targets = parsed_targets
    else:
        targets = [only]

    updates: dict[str, str] = {}
    saved: list[str] = []

    for choice in targets:
        if choice == "openalex":
            status, detail = _prompt_input(choice, _OPENALEX_DIALOG_SCRIPT)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            raw_value = _strip_osascript_newline(detail).strip()
            if not raw_value:
                continue
            if not setup_store.is_valid_api_key(raw_value):
                return _invalid_entry_reply(
                    "OpenAlex API key",
                    record_path,
                    secret_path,
                    existing_secrets,
                    updates,
                    saved,
                )
            updates[_ENV_OPENALEX] = raw_value
            saved.append("openalex")
        elif choice == "unpaywall":
            status, detail = _prompt_input(choice, _UNPAYWALL_DIALOG_SCRIPT)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            email = (detail or "").rstrip("\r\n").strip()
            if not email:
                continue
            if not _is_valid_unpaywall_email(email):
                return _invalid_entry_reply(
                    "Unpaywall email address",
                    record_path,
                    secret_path,
                    existing_secrets,
                    updates,
                    saved,
                )
            updates[_ENV_UNPAYWALL] = email
            saved.append("unpaywall")
        elif choice == "consensus":
            status, detail = _prompt_input(choice, _CONSENSUS_DIALOG_SCRIPT)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            raw_value = _strip_osascript_newline(detail).strip()
            if not raw_value:
                continue
            if not setup_store.is_valid_api_key(raw_value):
                return _invalid_entry_reply(
                    "Consensus API key",
                    record_path,
                    secret_path,
                    existing_secrets,
                    updates,
                    saved,
                )
            plan_status, plan_detail = _prompt_consensus_plan()
            if plan_status == "error":
                return _fail_result(plan_detail or "Dialog failed.", existing_secrets)
            if plan_status == "canceled":
                continue
            button = (plan_detail or "").rstrip("\r\n").strip()
            if is_win:
                if button == "free":
                    paid_flag = "0"
                elif button == "paid":
                    paid_flag = "1"
                else:
                    continue
            elif button == "Free":
                paid_flag = "0"
            elif button == "Pro / Paid":
                paid_flag = "1"
            else:
                continue
            updates[_ENV_CONSENSUS] = raw_value
            updates[_ENV_CONSENSUS_PAID] = paid_flag
            saved.append("consensus")
        elif choice == "google_cloud":
            status, detail = _prompt_input(choice, _GOOGLE_CLOUD_DIALOG_SCRIPT)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            project_id = _strip_osascript_newline(detail).strip()
            if not project_id:
                continue
            if not decision_client.is_valid_gcp_project_id(project_id):
                return _invalid_entry_reply(
                    "Google Cloud project ID",
                    record_path,
                    secret_path,
                    existing_secrets,
                    updates,
                    saved,
                )
            updates[_ENV_GOOGLE_CLOUD_PROJECT] = project_id
            updates[_ENV_DECISION_RERANK] = "1"
            saved.append("google_cloud")
        elif choice == "gemini":
            status, detail = _prompt_input(choice, _GEMINI_DIALOG_SCRIPT)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            raw_value = _strip_osascript_newline(detail).strip()
            if not raw_value:
                continue
            if not setup_store.is_valid_api_key(raw_value):
                return _invalid_entry_reply(
                    "Google AI Studio API key",
                    record_path,
                    secret_path,
                    existing_secrets,
                    updates,
                    saved,
                )
            updates[_ENV_GEMINI_API_KEY] = raw_value
            updates[_ENV_DECISION_RERANK] = "1"
            saved.append("gemini")
        elif choice == "typesafe":
            status, detail = _prompt_input(choice, _TYPESAFE_DIALOG_SCRIPT)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            raw_value = _strip_osascript_newline(detail).strip()
            if not raw_value:
                continue
            if not setup_store.is_valid_api_key(raw_value):
                return _invalid_entry_reply(
                    "TypeSafe AI API key",
                    record_path,
                    secret_path,
                    existing_secrets,
                    updates,
                    saved,
                )
            updates[_ENV_TYPESAFE_API_KEY] = raw_value
            updates[_ENV_DECISION_RERANK] = "1"
            saved.append("typesafe")
        elif choice == "openrouter":
            status, detail = _prompt_input(choice, _OPENROUTER_DIALOG_SCRIPT)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            raw_value = _strip_osascript_newline(detail).strip()
            if not raw_value:
                continue
            if not setup_store.is_valid_api_key(raw_value):
                return _invalid_entry_reply(
                    "OpenRouter API key",
                    record_path,
                    secret_path,
                    existing_secrets,
                    updates,
                    saved,
                )
            updates[_ENV_OPENROUTER_API_KEY] = raw_value
            updates[_ENV_DECISION_RERANK] = "1"
            saved.append("openrouter")

    if not saved:
        latest = setup_store.read_secret_dict(secret_path)
        return {
            "ok": True,
            "canceled": True,
            "saved": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present(latest),
        }

    try:
        merged, _wrote, mirrored = _apply_secret_delta(
            record_path,
            secret_path,
            updates=updates,
        )
    except (OSError, RepoSaveRefused):
        return _fail_result(
            "Could not write the local search-keys file.",
            setup_store.read_secret_dict(secret_path),
        )

    reply: dict[str, Any] = {
        "ok": True,
        "canceled": False,
        "saved": saved,
        "secret_file_written": True,
        "secrets_present": _secrets_present(merged),
    }
    if "google_cloud" in saved:
        adc_ready = decision_client.adc_authorized_user_present()
        reply["adc_ready"] = adc_ready
        if not adc_ready:
            reply["next"] = (
                "Your Google Cloud project ID is saved, but Google Cloud sign-in "
                "(Application Default Credentials) is not ready yet. Follow "
                "docs/decision-reranker-setup.md to finish one-time sign-in, then run "
                "the key check."
            )
    if mirrored:
        reply["mirrored_beside_app"] = True
    return reply


def clear_saved_key(choice: str) -> dict[str, Any]:
    """Remove one saved search credential from setup.secrets.json without echoing secrets."""
    if choice not in VALID_KEY_CHOICES:
        return {
            "ok": False,
            "cleared": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present({}),
            "reason": _INVALID_CHOICE_REASON,
        }

    record_path = _resolve_record_path()
    secret_path = setup_store.secrets_path(record_path)
    target_keys = _CHOICE_ENV_KEYS[choice]

    try:
        updated, wrote, mirrored = _apply_secret_delta(
            record_path,
            secret_path,
            remove=target_keys,
            clear_decision_opt_in_if_empty=(choice in _DECISION_CHOICES),
            cleared_decision_provider=(choice if choice in _DECISION_CHOICES else None),
        )
    except (OSError, RepoSaveRefused):
        return {
            "ok": False,
            "cleared": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present(setup_store.read_secret_dict(secret_path)),
            "reason": "Could not write the local search-keys file.",
        }

    if not wrote:
        return {
            "ok": True,
            "cleared": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present(updated),
        }

    reply: dict[str, Any] = {
        "ok": True,
        "cleared": [choice],
        "secret_file_written": True,
        "secrets_present": _secrets_present(updated),
    }
    if mirrored:
        reply["mirrored_beside_app"] = True
    return reply


def _env_override_note(normalized: str) -> str | None:
    parts: list[str] = []
    raw_rerank = os.environ.get(_ENV_DECISION_RERANK, "").strip().casefold()
    if raw_rerank in _RERANK_OFF_VALUES:
        parts.append(
            f"{_ENV_DECISION_RERANK} is disabled in your environment, which overrides "
            "the saved preference and keeps neural paper filtering off for the current session."
        )
    raw_env_provider = os.environ.get(_ENV_DECISION_PROVIDER, "").strip()
    if raw_env_provider:
        effective_env_pref = (
            decision_client.normalize_provider_preference(raw_env_provider) or "auto"
        )
        if effective_env_pref != normalized:
            parts.append(
                f"{_ENV_DECISION_PROVIDER} is set to {effective_env_pref!r} in your environment, "
                "which overrides the saved preference for the current session."
            )
    return " ".join(parts) if parts else None


def _missing_provider_credentials_note(provider: str, health: dict[str, Any]) -> str | None:
    if provider == "google_cloud":
        if not health.get("google_cloud_project_present"):
            return (
                "Google Cloud is selected, but no Google Cloud project ID is configured yet. "
                "Save one with search-keys setup or set GOOGLE_CLOUD_PROJECT; until then, "
                "Essay Writer uses the free local filter."
            )
        if not health.get("adc_authorized_user"):
            return (
                "Google Cloud is selected and your project ID is saved, but Google Cloud sign-in "
                "(Application Default Credentials) is not ready yet. Follow "
                "docs/decision-reranker-setup.md to finish one-time sign-in; until then, "
                "Essay Writer uses the free local filter."
            )
        return None
    if provider == "gemini":
        if not health.get("gemini_key_present"):
            return (
                "Google AI Studio is selected, but no Gemini API key is configured yet. "
                "Save one with search-keys setup or set GEMINI_API_KEY; until then, "
                "Essay Writer uses the free local filter."
            )
        return None
    if provider == "typesafe":
        if not health.get("typesafe_key_present"):
            return (
                "TypeSafe AI is selected, but no TypeSafe AI API key is configured yet. "
                "Save one with search-keys setup or set TYPESAFE_API_KEY; until then, "
                "Essay Writer uses the free local filter."
            )
        return None
    if provider == "openrouter":
        if not health.get("openrouter_key_present"):
            return (
                "OpenRouter is selected, but no OpenRouter API key is configured yet. "
                "Save one with search-keys setup or set OPENROUTER_API_KEY; until then, "
                "Essay Writer uses the free local filter."
            )
        return None
    if provider == "auto":
        has_any = (
            bool(health.get("google_cloud_project_present") and health.get("adc_authorized_user"))
            or bool(health.get("gemini_key_present"))
            or bool(health.get("typesafe_key_present"))
            or bool(health.get("openrouter_key_present"))
        )
        if not has_any:
            return (
                "Automatic provider selection is active, with no neural reranker credentials "
                "configured yet. Essay Writer uses the free built-in local filter until you "
                "configure a provider."
            )
    return None


def normalize_audit_toggle(raw: object) -> str | None:
    """Normalize an audit toggle value (on|off|1|0|true|false) to 'on'/'off', or None."""
    if not isinstance(raw, str):
        return None
    folded = raw.strip().casefold()
    if folded in _AUDIT_ON_INPUTS:
        return "on"
    if folded in _AUDIT_OFF_INPUTS:
        return "off"
    return None


def set_decision_audit(value: str) -> dict[str, Any]:
    """Persist the independent semantic plan/claim audit opt-in toggle without touching keys."""
    normalized = normalize_audit_toggle(value)
    if normalized is None:
        return {
            "ok": False,
            "secret_file_written": False,
            "secrets_present": _secrets_present({}),
            "reason": _INVALID_AUDIT_REASON,
        }

    record_path = _resolve_record_path()
    secret_path = setup_store.secrets_path(record_path)
    stored_flag = "1" if normalized == "on" else "0"

    try:
        updated, wrote, mirrored = _apply_secret_delta(
            record_path,
            secret_path,
            updates={_ENV_DECISION_AUDIT: stored_flag},
        )
    except (OSError, RepoSaveRefused):
        return {
            "ok": False,
            "secret_file_written": False,
            "secrets_present": _secrets_present(setup_store.read_secret_dict(secret_path)),
            "reason": "Could not write the local search-keys file.",
        }

    health = decision_client.decision_audit_health()
    reply: dict[str, Any] = {
        "ok": True,
        "audit": normalized,
        "decision_audit": health,
        "secret_file_written": wrote,
        "secrets_present": _secrets_present(updated),
    }
    if mirrored:
        reply["mirrored_beside_app"] = True
    notes: list[str] = []
    raw_env_audit = os.environ.get(_ENV_DECISION_AUDIT, "").strip()
    if raw_env_audit:
        env_norm = normalize_audit_toggle(raw_env_audit)
        if env_norm != normalized:
            notes.append(
                f"{_ENV_DECISION_AUDIT} is set in your environment, which overrides the saved "
                "semantic audit setting for the current session."
            )
    if normalized == "on" and health.get("enabled") is not True:
        notes.append(
            "Semantic plan and claim auditing is opted in, but no active decision provider is "
            "ready yet (or provider is paused to local). Save a decision provider key or switch "
            "off local mode to activate it."
        )
    if notes:
        reply["note"] = " ".join(notes)
    return reply


def set_decision_provider(provider: str) -> dict[str, Any]:
    """Persist the cross-platform decision provider preference without deleting saved keys."""
    normalized = decision_client.normalize_provider_preference(provider)
    if normalized is None:
        return {
            "ok": False,
            "secret_file_written": False,
            "secrets_present": _secrets_present({}),
            "reason": _INVALID_PROVIDER_REASON,
        }

    record_path = _resolve_record_path()
    secret_path = setup_store.secrets_path(record_path)

    try:
        if normalized == "auto":
            updated, wrote, mirrored = _apply_secret_delta(
                record_path,
                secret_path,
                remove=(_ENV_DECISION_PROVIDER,),
                ensure_decision_opt_in_if_present=True,
            )
        elif normalized == "local":
            updated, wrote, mirrored = _apply_secret_delta(
                record_path,
                secret_path,
                updates={_ENV_DECISION_PROVIDER: "local"},
            )
        else:
            updated, wrote, mirrored = _apply_secret_delta(
                record_path,
                secret_path,
                updates={
                    _ENV_DECISION_PROVIDER: normalized,
                    _ENV_DECISION_RERANK: "1",
                },
            )
    except (OSError, RepoSaveRefused):
        return {
            "ok": False,
            "secret_file_written": False,
            "secrets_present": _secrets_present(setup_store.read_secret_dict(secret_path)),
            "reason": "Could not write the local search-keys file.",
        }

    health = decision_client.decision_reranker_health()
    reply: dict[str, Any] = {
        "ok": True,
        "provider": normalized,
        "decision_reranker": health,
        "secret_file_written": wrote,
        "secrets_present": _secrets_present(updated),
    }
    if mirrored:
        reply["mirrored_beside_app"] = True
    notes: list[str] = []
    env_note = _env_override_note(normalized)
    if env_note is not None:
        notes.append(env_note)
    cred_note = _missing_provider_credentials_note(normalized, health)
    if cred_note is not None:
        notes.append(cred_note)
    if notes:
        reply["note"] = " ".join(notes)
    return reply


def _probe_request(choice: str, value: str) -> tuple[str, dict[str, str]]:
    """Build one minimal free read-only probe URL and headers."""
    if choice == "openalex":
        url = _OPENALEX_PROBE_URL + "?" + urllib.parse.urlencode({"per_page": 1, "api_key": value})
        return url, {"User-Agent": "essay-writer"}
    if choice == "unpaywall":
        url = (
            _UNPAYWALL_PROBE_BASE
            + urllib.parse.quote(_UNPAYWALL_PROBE_DOI, safe="")
            + "?"
            + urllib.parse.urlencode({"email": value})
        )
        return url, {"User-Agent": "essay-writer"}
    if choice == "gemini":
        return _GEMINI_PROBE_URL, {"x-goog-api-key": value, "User-Agent": "essay-writer"}
    if choice == "typesafe":
        return _TYPESAFE_PROBE_URL, {
            "Authorization": f"Bearer {value}",
            "User-Agent": "essay-writer",
        }
    if choice == "openrouter":
        return _OPENROUTER_PROBE_URL, {
            "Authorization": f"Bearer {value}",
            "User-Agent": "essay-writer",
        }
    url = _CONSENSUS_PROBE_URL + "?" + urllib.parse.urlencode({"query": "sleep"})
    return url, {"x-api-key": value, "User-Agent": "essay-writer"}


def _classify_probe_status(choice: str, status: int) -> dict[str, Any]:
    """Map an HTTP status code to a structured, secret-free plain-English result."""
    service, label = _HELPER_LABELS[choice]
    if 200 <= status < 300:
        return {
            "configured": True,
            "status": "ok",
            "message": f"{label} worked.",
        }
    if status in {401, 403}:
        item_name = label.removeprefix(f"{service} ")
        return {
            "configured": True,
            "status": "unauthorized",
            "message": (
                f"{service} rejected the saved {item_name} (HTTP {status}). "
                "Check or clear it and try again."
            ),
        }
    if status == 429:
        return {
            "configured": True,
            "status": "rate_limited",
            "message": f"{service} rate-limited the check. Wait a moment and try again.",
        }
    if status > 0:
        return {
            "configured": True,
            "status": "error",
            "message": f"{service} returned HTTP {status} during the check.",
        }
    return {
        "configured": True,
        "status": "error",
        "message": f"Could not verify the saved {label}. Check your connection and try again.",
    }


def _probe_helper(choice: str, value: str, probe_fetch: Any) -> dict[str, Any]:
    """Send one minimal free probe through safe_url without leaking secrets or URLs."""
    service, label = _HELPER_LABELS[choice]
    fetch_kwargs: dict[str, Any] = {
        "timeout": PROBE_TIMEOUT_SECONDS,
        "max_bytes": PROBE_MAX_BYTES,
        "max_attempts": 1,
        "allowed_hosts": _PROBE_ALLOWED_HOSTS[choice],
        "allow_redirects": False,
    }
    if choice == "google_cloud":
        if not decision_client.is_valid_gcp_project_id(value):
            return {
                "configured": True,
                "status": "error",
                "message": (
                    "The saved Google Cloud project ID is not valid. "
                    "Update or clear it and try again."
                ),
            }
        adc_state, form_bytes = decision_client.adc_oauth_probe_state()
        if adc_state == "missing":
            return {
                "configured": True,
                "status": "adc_missing",
                "message": (
                    "Google Cloud sign-in (Application Default Credentials) is missing on this "
                    "computer. Follow docs/decision-reranker-setup.md to finish one-time sign-in, "
                    "then try again."
                ),
            }
        if adc_state != "ok" or form_bytes is None:
            return {
                "configured": True,
                "status": "error",
                "message": (
                    "Local Google Cloud sign-in credentials are not a valid user login. "
                    "Follow docs/decision-reranker-setup.md to refresh Application Default "
                    "Credentials (skip service-account JSON keys), then try again."
                ),
            }
        url = decision_client.OAUTH_TOKEN_URL
        fetch_kwargs["method"] = "POST"
        fetch_kwargs["data"] = form_bytes
        fetch_kwargs["max_bytes"] = decision_client.MAX_ADC_FILE_BYTES
        fetch_kwargs["headers"] = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "essay-writer",
        }
    else:
        if choice in {"gemini", "typesafe", "openrouter"} and not setup_store.is_valid_api_key(
            value
        ):
            return {
                "configured": True,
                "status": "error",
                "message": f"The saved {label} is not valid. Update or clear it and try again.",
            }
        url, headers = _probe_request(choice, value)
        fetch_kwargs["headers"] = headers

    try:
        response = probe_fetch(url, **fetch_kwargs)
    except urllib.error.HTTPError as exc:
        return _classify_probe_status(choice, int(exc.code or 0))
    except safe_url.GaveUp as exc:
        if str(exc) == safe_url.RATE_COPY:
            return _classify_probe_status(choice, 429)
        if str(exc) == safe_url.TIMEOUT_COPY:
            return {
                "configured": True,
                "status": "error",
                "message": (
                    f"{service} timed out during the check. Check your connection and try again."
                ),
            }
        return {
            "configured": True,
            "status": "error",
            "message": (
                f"Could not reach {service} during the check. Check your connection and try again."
            ),
        }
    except TimeoutError:
        return {
            "configured": True,
            "status": "error",
            "message": (
                f"{service} timed out during the check. Check your connection and try again."
            ),
        }
    except (
        safe_url.Refused,
        urllib.error.URLError,
        http.client.HTTPException,
        OSError,
        ValueError,
    ) as exc:
        if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
            return {
                "configured": True,
                "status": "error",
                "message": (
                    f"{service} timed out during the check. Check your connection and try again."
                ),
            }
        return {
            "configured": True,
            "status": "error",
            "message": (
                f"Could not reach {service} during the check. Check your connection and try again."
            ),
        }

    if hasattr(response, "__enter__") and hasattr(response, "__exit__"):
        with response as opened:
            status = int(getattr(opened, "status", getattr(opened, "code", 0)) or 0)
    else:
        status = int(getattr(response, "status", getattr(response, "code", 0)) or 0)
    return _classify_probe_status(choice, status)


def test_saved_keys(
    *,
    only: str | None = None,
    fetcher: Any = None,
) -> dict[str, Any]:
    """Verify saved search credentials with one minimal read-only probe per configured helper."""
    if only is not None and only not in VALID_KEY_CHOICES:
        return {
            "ok": False,
            "results": {},
            "secrets_present": _secrets_present({}),
            "reason": _INVALID_CHOICE_REASON,
        }

    record_path = _resolve_record_path()
    secret_path = setup_store.secrets_path(record_path)
    existing_secrets = setup_store.read_secret_dict(secret_path)
    probe_fetch = fetcher if fetcher is not None else safe_url.open_url
    targets = (only,) if only is not None else VALID_KEY_CHOICES

    results: dict[str, dict[str, Any]] = {}
    for choice in targets:
        raw_value = existing_secrets.get(_CHOICE_PRIMARY_KEY[choice], "").strip()
        if not raw_value:
            _service, label = _HELPER_LABELS[choice]
            results[choice] = {
                "configured": False,
                "status": "not_configured",
                "message": f"No saved {label} is configured.",
            }
            continue
        results[choice] = _probe_helper(choice, raw_value, probe_fetch)

    all_ok = all(entry["status"] in {"ok", "not_configured"} for entry in results.values())
    return {
        "ok": all_ok,
        "results": results,
        "secrets_present": _secrets_present(existing_secrets),
    }


test_saved_keys.__dict__["__test__"] = False
