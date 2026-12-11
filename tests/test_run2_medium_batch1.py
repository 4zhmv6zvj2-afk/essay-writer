"""Regression tests for Run 2 Medium Batch 1 (M01, M02, M07-M10, M14-M16, M23)."""

from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path

from helpers import ESSAY, card_digest_for, open_sequence, write_upload

from essay_writer import (
    debug_log,
    known_paths,
    mac_keys_dialog,
    mark_scheme_fit,
    sequence_handoff,
    setup,
    writer_markers,
)


def test_m01_m02_debug_log_redacts_escaped_json_quoted_kv_apikey_and_short_cli_line() -> None:
    escaped = r"{\"api_key\":\"secret-escaped-1\",\"x-api-key\":\"secret-xapi-2\"}"
    red_escaped = debug_log.redact_text(escaped)
    assert "secret-escaped-1" not in red_escaped
    assert "secret-xapi-2" not in red_escaped

    single_quoted = "{'api_key': 'secret-single-3', 'x-api-key': 'secret-xapi-4'}"
    red_single = debug_log.redact_text(single_quoted)
    assert "secret-single-3" not in red_single
    assert "secret-xapi-4" not in red_single

    quoted_mid = (
        "err api_key=\"secret-q5\" token=\\'secret-q6\\' authorization=Basic secret-b7 done"
    )
    red_mid = debug_log.redact_text(quoted_mid)
    assert "secret-q5" not in red_mid
    assert "secret-b7" not in red_mid

    hdr_multi = "Authorization: ApiKey multi-secret-tail"
    red_hdr = debug_log.redact_text(hdr_multi)
    assert "multi-secret-tail" not in red_hdr

    long_tail = ("x " * 100) + "token=topsecret999"
    short = debug_log._short_cli_line(long_tail)
    assert "topsecret999" not in short
    assert debug_log.REDACTED in short


def test_m07_m08_known_paths_repo_fallback_and_case_insensitive_versions(
    workspace, tmp_path, monkeypatch
) -> None:
    write_upload(workspace)
    seq1 = open_sequence()
    seq2 = open_sequence()
    assert seq1 != seq2

    # Mixed-case "VeRsIoNs" sibling sequence path must be blocked
    sibling_upper = (
        workspace / "Essay-writer" / ESSAY / "VeRsIoNs" / "2" / "tracking" / "stage.json"
    )
    sibling_upper.parent.mkdir(parents=True, exist_ok=True)
    sibling_upper.write_text("{}\n", encoding="utf-8")
    assert known_paths._is_cross_essay_product_path(seq1, sibling_upper) is True

    # Simulate workspace == repo_root() fallback
    fake_repo = workspace
    (fake_repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (fake_repo / "src" / "essay_writer").mkdir(parents=True, exist_ok=True)
    (fake_repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    monkeypatch.setattr(known_paths, "repo_root", lambda: fake_repo)

    assert known_paths.allow_research_path(seq1, str(fake_repo / ".env"))["allowed"] is False
    assert (
        known_paths.allow_research_path(seq1, str(fake_repo / "Essay-writer" / "incident.jsonl"))[
            "allowed"
        ]
        is False
    )
    assert known_paths.allow_research_path(seq1, str(sibling_upper))["allowed"] is False


def test_m14_m15_sequence_handoff_case_insensitive_and_blocks_mac_deliverables(
    workspace, tmp_path
) -> None:
    write_upload(workspace)
    seq = open_sequence()

    manifest = {
        "format": sequence_handoff.HANDOFF_FORMAT,
        "version": sequence_handoff.HANDOFF_VERSION,
        "essay_id": seq,
        "module": ESSAY,
        "sequence": 1,
        "stage": "1",
        "files": [{"arcname": "sequence/mac-deliverables.json", "sha256": "0" * 64, "bytes": 2}],
    }
    bad_deliv = json.dumps({"paths": ["/Volumes/Data/secret.docx"]}).encode("utf-8")
    err_root = sequence_handoff._validate_embedded_json_paths(
        "sequence/MAC-DELIVERABLES.JSON", bad_deliv, ESSAY
    )
    assert err_root is not None

    bad_state = json.dumps({"word": {"path": "/Users/alice/secret.docx"}}).encode("utf-8")
    err_case = sequence_handoff._validate_embedded_json_paths(
        "SEQUENCE/STATE.JSON", bad_state, ESSAY
    )
    assert err_case is not None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("sequence/mac-deliverables.json", bad_deliv)
    zpath = tmp_path / "handoff.zip"
    zpath.write_bytes(buf.getvalue())
    _parsed, refused = sequence_handoff._inspect_archive(zpath)
    assert refused is not None
    assert refused["ok"] is False


def test_m09_m16_beside_mirror_safety_and_preview_disclosure(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setattr("essay_writer.paths.CLOUD_WORKSPACE", tmp_path / "missing-cloud")
    docs = tmp_path / "home" / "Documents"
    docs.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert setup.safe_beside_mirror_dir(docs) is False
    assert setup.safe_beside_mirror_dir(docs / "sub") is False
    assert setup.safe_beside_mirror_dir(Path("/tmp")) is False

    app = tmp_path / "safe-root" / "app"
    kb1 = tmp_path / "safe-root" / "KB1"
    record = tmp_path / "home" / ".essay-writer" / "setup.json"
    monkeypatch.setattr("essay_writer.paths.local_setup_record", lambda: record)

    preview = setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        consensus_api_key="test-key-123",
        consensus_plan="pro",
        acknowledge_skipped_searches=True,
    )
    assert preview["ok"] is True
    assert "beside_setup" in preview
    assert "mirrored beside that folder" in preview["next"]

    # mac_keys_dialog skips creating beside setup.secrets.json when beside setup.json is absent
    mac_parent = tmp_path / "isolated-parent"
    mac_app = mac_parent / "app"
    mac_app.mkdir(parents=True)
    home_rec = tmp_path / "home" / ".essay-writer" / "setup.json"
    home_rec.parent.mkdir(parents=True, exist_ok=True)
    home_rec.write_text(json.dumps({"app_path": str(mac_app)}), encoding="utf-8")
    mirrored = mac_keys_dialog._persist_updates(
        home_rec,
        home_rec.parent / "setup.secrets.json",
        {"OPENALEX_API_KEY": "oa-123"},
    )
    assert mirrored is False
    assert not (mac_parent / "setup.secrets.json").exists()


def test_m10_m23_redos_patterns_run_in_linear_time() -> None:
    hostile_weight = "A" + ("   " * 2000) + "notpct"
    t0 = time.monotonic()
    assert mark_scheme_fit.weighted_sections(hostile_weight) == []
    assert time.monotonic() - t0 < 0.25

    hostile_ref = "(2020) " + ("word " * 4000) + "no_url_here"
    t1 = time.monotonic()
    assert writer_markers._has_available_ref_entry(hostile_ref) is False
    assert time.monotonic() - t1 < 0.25
    assert card_digest_for  # keep helper import intentionally referenced
