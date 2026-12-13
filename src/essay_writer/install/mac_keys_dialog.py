"""macOS native dialog helper for collecting optional search credentials privately."""

from __future__ import annotations

import http.client
import subprocess
import sys
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

from essay_writer.research import safe_url
from essay_writer.workspace import setup_store
from essay_writer.workspace.durable import RepoSaveRefused

VALID_KEY_CHOICES: tuple[str, str, str] = ("openalex", "unpaywall", "consensus")
OSASCRIPT_PATH = "/usr/bin/osascript"
DIALOG_TIMEOUT_SECONDS = 300
PROBE_TIMEOUT_SECONDS = 10.0
PROBE_MAX_BYTES = 256 * 1024

_ENV_OPENALEX = "OPENALEX_API_KEY"
_ENV_UNPAYWALL = "ESSAY_WRITER_UNPAYWALL_EMAIL"
_ENV_CONSENSUS = "CONSENSUS_API_KEY"
_ENV_CONSENSUS_PAID = "ESSAY_WRITER_CONSENSUS_PAID"

_OPENALEX_PROBE_URL = "https://api.openalex.org/works"
_UNPAYWALL_PROBE_DOI = "10.1038/nature12373"
_UNPAYWALL_PROBE_BASE = "https://api.unpaywall.org/v2/"
_CONSENSUS_PROBE_URL = "https://api.consensus.app/v1/search"

_CHOICE_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "openalex": (_ENV_OPENALEX,),
    "unpaywall": (_ENV_UNPAYWALL,),
    "consensus": (_ENV_CONSENSUS, _ENV_CONSENSUS_PAID),
}

_CHOICE_PRIMARY_KEY: dict[str, str] = {
    "openalex": _ENV_OPENALEX,
    "unpaywall": _ENV_UNPAYWALL,
    "consensus": _ENV_CONSENSUS,
}

_HELPER_LABELS: dict[str, tuple[str, str]] = {
    "openalex": ("OpenAlex", "OpenAlex API key"),
    "unpaywall": ("Unpaywall", "Unpaywall email"),
    "consensus": ("Consensus", "Consensus API key"),
}

_PICKER_LABELS: tuple[tuple[str, str], ...] = (
    ("OpenAlex API key (free)", "openalex"),
    ("Unpaywall email (free PDFs)", "unpaywall"),
    ("Consensus API key (optional)", "consensus"),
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


def _secrets_present(secrets: dict[str, str]) -> dict[str, bool]:
    """Return non-secret boolean presence flags for stored search helpers."""
    return {
        "openalex": bool(secrets.get(_ENV_OPENALEX, "").strip()),
        "unpaywall": bool(secrets.get(_ENV_UNPAYWALL, "").strip()),
        "consensus": bool(secrets.get(_ENV_CONSENSUS, "").strip()),
        "consensus_plan": secrets.get(_ENV_CONSENSUS_PAID, "").strip() in {"0", "1"},
    }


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
) -> tuple[dict[str, str], bool, bool]:
    """Re-read disk secrets inside setup_lock, apply delta, and persist atomically.

    Returns ``(final_secrets, wrote, mirrored)``.
    """
    if remove and not updates and not secret_path.is_file():
        return {}, False, False
    with setup_store.setup_lock(record_path):
        current = setup_store.read_secret_dict(secret_path)
        if remove and not updates and not any(key in current for key in remove):
            return current, False, False
        merged = {k: v for k, v in current.items() if k not in remove}
        if updates:
            merged.update(updates)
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
    if active_platform != "darwin":
        return {
            "ok": False,
            "canceled": False,
            "saved": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present({}),
            "reason": "The native search-keys dialog is only available on macOS.",
        }

    if only is not None and only not in VALID_KEY_CHOICES:
        return {
            "ok": False,
            "canceled": False,
            "saved": [],
            "secret_file_written": False,
            "secrets_present": _secrets_present({}),
            "reason": "Choose openalex, unpaywall, or consensus.",
        }

    record_path = _resolve_record_path()
    secret_path = setup_store.secrets_path(record_path)
    existing_secrets = setup_store.read_secret_dict(secret_path)
    exec_runner = runner if runner is not None else subprocess.run

    if only is None:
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
        targets = _parse_picker_selection(detail or "")
        if not targets:
            return {
                "ok": True,
                "canceled": True,
                "saved": [],
                "secret_file_written": False,
                "secrets_present": _secrets_present(existing_secrets),
            }
    else:
        targets = [only]

    updates: dict[str, str] = {}
    saved: list[str] = []

    for choice in targets:
        if choice == "openalex":
            status, detail = _run_osascript(_OPENALEX_DIALOG_SCRIPT, exec_runner)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            raw_value = _strip_osascript_newline(detail)
            if not raw_value.strip():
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
            status, detail = _run_osascript(_UNPAYWALL_DIALOG_SCRIPT, exec_runner)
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
            status, detail = _run_osascript(_CONSENSUS_DIALOG_SCRIPT, exec_runner)
            if status == "error":
                return _fail_result(detail or "Dialog failed.", existing_secrets)
            if status == "canceled":
                continue
            raw_value = _strip_osascript_newline(detail)
            if not raw_value.strip():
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
            plan_status, plan_detail = _run_osascript(_CONSENSUS_PLAN_SCRIPT, exec_runner)
            if plan_status == "error":
                return _fail_result(plan_detail or "Dialog failed.", existing_secrets)
            if plan_status == "canceled":
                continue
            button = (plan_detail or "").rstrip("\r\n").strip()
            if button == "Free":
                paid_flag = "0"
            elif button == "Pro / Paid":
                paid_flag = "1"
            else:
                continue
            updates[_ENV_CONSENSUS] = raw_value
            updates[_ENV_CONSENSUS_PAID] = paid_flag
            saved.append("consensus")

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
            "reason": "Choose openalex, unpaywall, or consensus.",
        }

    record_path = _resolve_record_path()
    secret_path = setup_store.secrets_path(record_path)
    target_keys = _CHOICE_ENV_KEYS[choice]

    try:
        updated, wrote, mirrored = _apply_secret_delta(
            record_path,
            secret_path,
            remove=target_keys,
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


def _probe_request(choice: str, value: str) -> tuple[str, dict[str, str]]:
    """Build one minimal read-only probe URL and headers matching research/ request patterns."""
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
    """Send one minimal read-only probe through safe_url without leaking secrets or URLs."""
    service, _label = _HELPER_LABELS[choice]
    url, headers = _probe_request(choice, value)
    try:
        response = probe_fetch(
            url,
            timeout=PROBE_TIMEOUT_SECONDS,
            max_bytes=PROBE_MAX_BYTES,
            headers=headers,
            max_attempts=1,
        )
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
            "reason": "Choose openalex, unpaywall, or consensus.",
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
