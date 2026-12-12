"""Regression tests for Security Audit Low Batch D (secret redaction and path scrubbing)."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from helpers import ESSAY, append_sample_references, write_upload
from mcp.server.mcpserver.utilities.types import Image

from essay_writer import (
    debug_log,
    paths,
    referencing_guide,
    sequence_handoff,
    server,
)
from essay_writer.debug_log import REDACTED, redact_text
from essay_writer.install import first_run_mac, setup
from essay_writer.review import essay_review
from essay_writer.specialists.grok_bot import front_office_call
from essay_writer.student_voice import say, speak
from essay_writer.user_place import NAMED_PLACE, chat_place


def test_debug_log_redacts_midline_secrets_auth_schemes_and_escaped_json() -> None:
    midline = "failed step token=abc12345secret password=my-pass authorization=rawval done"
    cleaned_mid = redact_text(midline)
    assert "abc12345secret" not in cleaned_mid
    assert "my-pass" not in cleaned_mid
    assert "rawval" not in cleaned_mid
    assert f"token={REDACTED}" in cleaned_mid
    assert f"password={REDACTED}" in cleaned_mid
    assert f"authorization={REDACTED}" in cleaned_mid

    headers = (
        "req Authorization: Basic dXNlcjpwYXNz\n"
        "req Authorization: Token tok987654\n"
        "req Authorization: rawheaderval done\n"
    )
    cleaned_hdr = redact_text(headers)
    assert "dXNlcjpwYXNz" not in cleaned_hdr
    assert "tok987654" not in cleaned_hdr
    assert "rawheaderval" not in cleaned_hdr
    assert f"Authorization: Basic {REDACTED}" in cleaned_hdr
    assert f"Authorization: Token {REDACTED}" in cleaned_hdr

    escaped_json = '{"api_key": "part1\\"secret\\"part2", "ok": true}'
    cleaned_json = redact_text(escaped_json)
    assert "part1" not in cleaned_json
    assert "part2" not in cleaned_json
    assert f'"api_key": "{REDACTED}"' in cleaned_json


def test_student_chat_path_and_chat_place_hide_non_documents_home_and_any_volume(
    monkeypatch,
) -> None:
    monkeypatch.setenv("HOME", "/Users/student")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/Users/student")))

    assert paths.student_chat_path("/Users/student/Documents/Essays/MOD1004AA") == (
        "Documents/Essays/MOD1004AA"
    )
    assert paths.student_chat_path("/Users/student/.ssh/id_ed25519") == (
        "a folder you named on this computer"
    )
    assert paths.student_chat_path("/Users/alice/my-app") == ("a folder you named on this computer")
    assert paths.student_chat_path("/home/bob/Desktop/notes.docx") == (
        "a folder you named on this computer"
    )
    assert paths.student_chat_path("/home/bob/Documents/notes.docx") == "Documents/notes.docx"
    assert paths.student_chat_path("/Volumes/Data SSD/Essay Bot/draft.docx") == (
        "a folder you named on this computer"
    )

    assert chat_place("/Users/student/private-dir") == NAMED_PLACE
    assert chat_place("/home/alice/work") == NAMED_PLACE
    assert chat_place("/Volumes/Data/Essays") == NAMED_PLACE
    assert chat_place("/opt/custom/folder") == NAMED_PLACE
    assert chat_place("/Users/student/Documents/Essays") == "Documents/Essays"


def test_student_voice_scrubs_home_and_space_volume_paths_in_prose_and_nested_replies(
    monkeypatch,
) -> None:
    monkeypatch.setenv("HOME", "/Users/student")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/Users/student")))

    prose = say(
        "Read /home/alice/secret/a.docx then save under "
        "/Volumes/Data storage/student/out.zip and "
        "/Volumes/Data Drive/b.zip and "
        "/Users/student/Documents/Essay Bot/MOD1004AA/draft.docx"
    )
    assert "/home/alice" not in prose
    assert "Data storage" not in prose
    assert "Data Drive" not in prose
    assert "/Users/student" not in prose
    assert "Documents/Essay Bot/MOD1004AA/draft.docx" in prose

    sample_b64 = base64.b64encode(b"docx-payload").decode("ascii")
    reply = speak(
        {
            "ok": True,
            "python_executable": "/Users/student/project/.venv/bin/python",
            "show_image": "/Users/student/Desktop/secret.png",
            "sequence_mac_folder": {
                "ok": True,
                "path": "/Users/student/Desktop/handoff/MOD1004AA-1",
                "module_path": "/Volumes/Data storage/MOD1004AA",
                "shared_path": "/home/alice/shared",
                "reason": "Failed at /home/alice/Desktop/fail.txt",
            },
            "mac_copy": {
                "ok": False,
                "source": "/Users/student/Essay-writer/MOD1004AA/out.docx",
                "path": "/Volumes/Data/Essay Bot/out.docx",
                "reason": "mac-not-mounted",
                "files": [
                    {
                        "source": "/Users/student/work/a.docx",
                        "path": "/Users/student/Documents/Essay Bot/a.docx",
                    }
                ],
            },
            "grokbuild": {"installed": True, "path": "/Users/alice/.local/bin/grok"},
            "referencing": {
                "handbook": "/Users/alice/checkout/docs/referencing-harvard.md",
                "csl": "/Users/alice/checkout/docs/style.csl",
            },
            "local": [{"path": "/Users/student/Desktop/a.docx", "sha256": "abc123"}],
            "targets": ["your computer: /Users/student/Desktop/a.docx"],
            "local_notice": "Delete /Volumes/Data Disk/a.docx now.",
            "local_discovery": "Checked /home/bob/a.docx only.",
            "computer_list": ["/Users/student/Desktop/a.docx"],
            "removed_local": ["/Volumes/Data Disk/a.docx"],
            "card": {"text": "Confirm delete of /Users/student/Desktop/a.docx"},
            "delivery": {
                "findings": {"name": "MOD1004AA-findings.docx", "docx_base64": sample_b64}
            },
        }
    )

    assert "show_image" not in reply
    assert reply["python_executable"] == "python"
    assert "/Users/" not in str(reply["sequence_mac_folder"])
    assert "/Volumes/" not in str(reply["sequence_mac_folder"])
    assert "/home/" not in str(reply["sequence_mac_folder"])
    assert reply["mac_copy"]["reason"] == "mac-not-mounted"
    assert "/Users/" not in str(reply["mac_copy"])
    assert "/Volumes/" not in str(reply["mac_copy"])
    assert reply["mac_copy"]["files"][0]["path"] == "Documents/Essay Bot/a.docx"
    assert reply["grokbuild"]["path"] == "grok"
    assert reply["referencing"]["handbook"] == "docs/referencing-harvard.md"
    assert reply["referencing"]["csl"] == "docs/style.csl"
    assert reply["local"][0]["sha256"] == "abc123"
    assert "/Users/" not in reply["local"][0]["path"]
    assert "/Users/" not in reply["targets"][0]
    assert "/Volumes/" not in reply["local_notice"]
    assert "/home/" not in reply["local_discovery"]
    assert "/Users/" not in reply["computer_list"][0]
    assert "/Volumes/" not in reply["removed_local"][0]
    assert "/Users/" not in reply["card"]["text"]
    assert reply["delivery"]["findings"]["docx_base64"] == sample_b64


def test_front_office_health_scrubs_executable_and_referencing_paths(
    workspace, tmp_path, monkeypatch
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    handbook = docs / "referencing-harvard.md"
    csl = docs / "harvard.csl"
    csl.write_text("<style/>", encoding="utf-8")
    handbook.write_text(
        "EndNote style to select: **Harvard**\n- CSL file: harvard.csl\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(referencing_guide, "handbook_path", lambda: handbook)

    reply = front_office_call("essay_health", {})
    assert reply["python_executable"] == Path(reply["python_executable"]).name
    assert "/" not in reply["python_executable"]
    assert reply["referencing"]["handbook"] == "docs/referencing-harvard.md"
    assert reply["referencing"]["csl"] == "docs/harvard.csl"


def test_intake_with_image_pops_show_image_and_keeps_image_attachment(workspace) -> None:
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR"
        b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
        b"\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
        b"\x18\xdd\x8d\xb0"
        b"\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)
    (loose / "brief.png").write_bytes(png_bytes)

    shown = server.intake_with_image("brief.png", "preview")
    assert isinstance(shown, list)
    body, image = shown
    assert "show_image" not in body
    assert isinstance(image, Image)
    assert body["needs_reading"] is True


def test_build_review_server_scrubs_findings_mac_copy_paths(
    workspace, tmp_path, monkeypatch
) -> None:
    mac = tmp_path / "home_outside" / "Desktop" / "mac-handoff"
    mac.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home_outside"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home_outside"))
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac))

    from docx import Document
    from helpers import open_sequence, plant_gathered_source

    write_upload(workspace)
    seq = open_sequence()
    plant_gathered_source(seq)
    out_doc = paths.work_dir(seq) / "output" / f"{seq}.docx"
    out_doc.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph("How do chokepoints constrain the corridor? [@S1].")
    append_sample_references(document, seq)
    document.save(str(out_doc))

    reviewer = server.build_review_server()
    mounted = reviewer._tool_manager._tools["essay_review"].fn

    # Verify direct REVIEW_HANDLERS stays untouched while mounted MCP tool runs speak()
    assert server.REVIEW_HANDLERS["essay_review"] is essay_review
    mounted(seq, "6", "PASS", "preview")
    spoken = mounted(seq, "6", "PASS", "save")
    mac_copy = spoken["findings_file"]["mac_copy"]
    assert mac_copy["copied"] is True
    assert str(tmp_path / "home_outside") not in mac_copy["path"]
    assert str(tmp_path / "home_outside") not in mac_copy["source"]


def test_oserror_refusals_do_not_leak_exception_paths(workspace, tmp_path, monkeypatch) -> None:
    secret_path = "/Users/alice/private-dir/secret.txt"
    mac_root = tmp_path / "mac-root"
    mac_root.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac_root))

    def fail_mkdir(self, *args, **kwargs):
        raise OSError(13, f"Permission denied: '{secret_path}'")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    res_mac = first_run_mac.ensure_sequence_mac_folder(ESSAY)
    assert res_mac["ok"] is False
    assert secret_path not in res_mac["reason"]
    assert "/Users/alice" not in res_mac["reason"]

    fake_source = tmp_path / "out.docx"
    fake_source.write_bytes(b"docx")
    res_copy = first_run_mac.copy_deliverable_to_mac(fake_source, mac_dir=tmp_path / "missing-mac")
    assert res_copy["ok"] is False
    assert secret_path not in res_copy["reason"]

    monkeypatch.undo()
    zip_target = tmp_path / "bad.zip"
    zip_target.write_bytes(b"zip")
    monkeypatch.setattr(
        sequence_handoff,
        "file_sha256",
        lambda _p: (_ for _ in ()).throw(OSError(13, f"cannot open {secret_path}")),
    )
    _parsed, refused_zip = sequence_handoff._inspect_archive(zip_target)
    assert refused_zip is not None
    assert refused_zip["ok"] is False
    assert secret_path not in refused_zip["reason"]

    monkeypatch.setattr(
        setup,
        "replace_text",
        lambda _p, _t: (_ for _ in ()).throw(OSError(13, f"failed writing {secret_path}")),
    )
    app = tmp_path / "app"
    kb1 = tmp_path / "kb1"
    app.mkdir()
    kb1.mkdir()
    setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    refused_setup = setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert refused_setup["ok"] is False
    assert secret_path not in refused_setup["reason"]


def test_scrub_caches_unchanged_secret_file_and_invalidates_on_edit_or_delete(
    workspace, monkeypatch
) -> None:
    secrets_file = workspace / paths.SETUP_DIRNAME / "setup.secrets.json"
    secrets_file.parent.mkdir(parents=True, exist_ok=True)
    secret_v1 = "consensus-val-alpha-1111"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": secret_v1}), encoding="utf-8")

    read_count = 0
    orig_read_text = Path.read_text
    target = secrets_file.resolve()

    def counted_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal read_count
        if self.resolve() == target:
            read_count += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted_read_text)

    # Repeated scrub() calls on unchanged file read from disk only once.
    for _ in range(3):
        cleaned = debug_log.scrub(f"payload value={secret_v1}")
        assert secret_v1 not in cleaned
        assert REDACTED in cleaned
    assert read_count == 1

    # Modifying the file (different size) invalidates immediately and drops the old secret.
    secret_v2 = "consensus-val-beta-22222222"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": secret_v2}), encoding="utf-8")
    cleaned_v2 = debug_log.scrub(f"prev={secret_v1} curr={secret_v2}")
    assert secret_v1 in cleaned_v2
    assert secret_v2 not in cleaned_v2
    assert read_count == 2

    # Unchanged after edit stays cached.
    cleaned_v2_again = debug_log.scrub(f"curr={secret_v2}")
    assert secret_v2 not in cleaned_v2_again
    assert read_count == 2

    # Same-size rotation with updated mtime_ns also invalidates immediately.
    secret_v3 = "consensus-val-gama-33333333"
    assert len(secret_v3) == len(secret_v2)
    prior_stat = secrets_file.stat()
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": secret_v3}), encoding="utf-8")
    os.utime(secrets_file, ns=(prior_stat.st_atime_ns, prior_stat.st_mtime_ns + 1_000_000))
    cleaned_v3 = debug_log.scrub(f"prev={secret_v2} curr={secret_v3}")
    assert secret_v2 in cleaned_v3
    assert secret_v3 not in cleaned_v3
    assert read_count == 3

    # Deleting the file immediately invalidates cached secrets without reading disk.
    secrets_file.unlink()
    cleaned_deleted = debug_log.scrub(f"deleted={secret_v3}")
    assert secret_v3 in cleaned_deleted
    assert read_count == 3


def test_scrub_env_secrets_take_effect_immediately_without_re_reading_file(
    workspace, monkeypatch
) -> None:
    secrets_file = workspace / paths.SETUP_DIRNAME / "setup.secrets.json"
    secrets_file.parent.mkdir(parents=True, exist_ok=True)
    file_secret = "stored-openalex-val-9999"
    secrets_file.write_text(json.dumps({"OPENALEX_API_KEY": file_secret}), encoding="utf-8")

    read_count = 0
    orig_read_text = Path.read_text
    target = secrets_file.resolve()

    def counted_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal read_count
        if self.resolve() == target:
            read_count += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted_read_text)
    monkeypatch.delenv("CONSENSUS_API_KEY", raising=False)

    assert file_secret not in debug_log.scrub(f"f={file_secret}")
    assert read_count == 1

    env_v1 = "env-consensus-val-1111"
    monkeypatch.setenv("CONSENSUS_API_KEY", env_v1)
    cleaned_1 = debug_log.scrub(f"e={env_v1} f={file_secret}")
    assert env_v1 not in cleaned_1
    assert file_secret not in cleaned_1
    assert read_count == 1

    env_v2 = "env-consensus-val-2222"
    monkeypatch.setenv("CONSENSUS_API_KEY", env_v2)
    cleaned_2 = debug_log.scrub(f"prev={env_v1} curr={env_v2} f={file_secret}")
    assert env_v1 in cleaned_2
    assert env_v2 not in cleaned_2
    assert file_secret not in cleaned_2
    assert read_count == 1

    monkeypatch.delenv("CONSENSUS_API_KEY", raising=False)
    cleaned_3 = debug_log.scrub(f"gone={env_v2} f={file_secret}")
    assert env_v2 in cleaned_3
    assert file_secret not in cleaned_3
    assert read_count == 1


def test_scrub_handles_symlink_and_unreadable_secret_file_without_stale_cache(
    workspace, tmp_path, monkeypatch
) -> None:
    secrets_file = workspace / paths.SETUP_DIRNAME / "setup.secrets.json"
    secrets_file.parent.mkdir(parents=True, exist_ok=True)
    regular_secret = "regular-secret-val-4444"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": regular_secret}), encoding="utf-8")
    assert regular_secret not in debug_log.scrub(f"v={regular_secret}")

    # Replacing the cached regular file with a symlink evicts the stale cache and ignores the target.
    symlink_target = tmp_path / "outside-secrets.json"
    symlink_secret = "symlink-secret-val-5555"
    symlink_target.write_text(json.dumps({"CONSENSUS_API_KEY": symlink_secret}), encoding="utf-8")
    secrets_file.unlink()
    secrets_file.symlink_to(symlink_target)
    cleaned_link = debug_log.scrub(f"old={regular_secret} link={symlink_secret}")
    assert regular_secret in cleaned_link
    assert symlink_secret in cleaned_link

    # A transient read error must not poison the cache for the same (mtime_ns, st_size).
    secrets_file.unlink()
    retry_secret = "retry-secret-val-6666"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": retry_secret}), encoding="utf-8")
    target = secrets_file.resolve()
    orig_read_text = Path.read_text
    fail_once = {"fail": True}

    def flaky_read_text(self: Path, *args, **kwargs) -> str:
        if self.resolve() == target and fail_once["fail"]:
            fail_once["fail"] = False
            raise PermissionError("temporary read failure")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    assert retry_secret in debug_log.scrub(f"v={retry_secret}")
    assert retry_secret not in debug_log.scrub(f"v={retry_secret}")

    # Overwriting a cached file with malformed JSON evicts the stale secret.
    secrets_file.write_text("{not-valid-json", encoding="utf-8")
    assert retry_secret in debug_log.scrub(f"v={retry_secret}")
