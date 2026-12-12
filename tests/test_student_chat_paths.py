"""Student chat paths and speech locks."""

import base64
from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    TOPIC,
    append_sample_references,
    card_digest_for,
    confirm_download_words,
    open_sequence,
    plant_gathered_source,
    source,
    write_upload,
)
from mcp.server.mcpserver.utilities.types import Image

from essay_writer import server
from essay_writer.install import first_run_mac, setup
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.research.research import essay_research_summary
from essay_writer.server import INSTRUCTIONS
from essay_writer.specialists.grok_bot import CHECKLIST_WALK
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.student_voice import say, speak
from essay_writer.tools import DOORS
from essay_writer.word.review import essay_review
from essay_writer.workspace import paths, sequence_handoff
from essay_writer.workspace.paths import student_chat_path
from essay_writer.workspace.user_place import NAMED_PLACE, chat_place

MCP_DOWN_SPEECH = prompt_text("chat/chat.md", "mcp_down_speech")

JOURNAL_TEXT = (
    "Smith, J. (2020) Chokepoints and crude. Maritime Policy 12(3) pp. 4-9. doi:10.1000/strait\n"
    "The Strait handles a large share of flows.\n"
)


def _docx(path: Path) -> str:
    return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)


def test_student_chat_path_never_shows_tilde_internal_volume_or_ssd(monkeypatch):
    monkeypatch.setenv("HOME", "/Users/student")
    monkeypatch.setattr(Path, "home", lambda: Path("/Users/student"))
    assert "~/" not in student_chat_path("~/Documents/Essays/MOD1004AA")
    assert student_chat_path("~/Documents/Essays/MOD1004AA") == "Documents/Essays/MOD1004AA"
    assert student_chat_path("/Users/student/Documents/work") == "Documents/work"
    assert student_chat_path("/Users/student/my-app") == "a folder you named on this computer"
    assert "ResearchDrive" not in student_chat_path("/Volumes/ResearchDrive/out/essay.docx")
    assert (
        student_chat_path("/Volumes/ResearchDrive/out/essay.docx")
        == "a folder you named on this computer"
    )
    assert student_chat_path("/Volumes/ArchiveDrive/app") == "a folder you named on this computer"
    spoken = say("Save copies under ~/Documents/zips and /Volumes/ResearchDrive/out.zip")
    assert "~/" not in spoken
    assert "ResearchDrive" not in spoken
    assert "Documents/zips" in spoken


def test_speak_scrubs_path_fields(monkeypatch):
    monkeypatch.setenv("HOME", "/Users/student")
    body = speak(
        {
            "ok": True,
            "app_path": "/Volumes/ResearchDrive/app",
            "localPaths": ["~/Documents/paper.zip"],
        }
    )
    assert body["app_path"] == "a folder you named on this computer"
    assert body["localPaths"] == ["Documents/paper.zip"]


def test_checklist_walk_and_instructions_carry_path_speech():
    assert "Student chat never shows ~/…" in CHECKLIST_WALK
    assert MCP_DOWN_SPEECH in INSTRUCTIONS
    assert "hand-write annotation.docx" in INSTRUCTIONS
    assert "option C: Download leftovers first" in INSTRUCTIONS
    overlay_4a = stage_settings("annotated-bibliography")["prompt_overlay"]
    assert "leftovers only" in overlay_4a.casefold()
    assert "speech only" in overlay_4a
    overlay_4b = stage_settings("critical-review")["prompt_overlay"]
    assert "option C: Download leftovers first" in overlay_4b
    overlay_5 = stage_settings("5")["prompt_overlay"]
    assert "Do not set the conclusion label" not in overlay_5
    assert "independent re-review" in overlay_5.casefold()
    summary = next(
        door["description"] for door in DOORS if door["tool"] == "essay_research_summary"
    )
    assert "leftovers only" in summary.casefold()


def test_4a_download_list_is_leftovers_not_annotation_repeat(workspace):
    write_upload(workspace, text=JOURNAL_TEXT)
    seq = open_sequence()
    ann = (
        "Smith (2020) argues the corridor is narrow. "
        'The paper says "The Strait handles a large share of flows."'
    )
    row = source()
    row["annotation"] = ann
    confirm_download_words(seq, "Chokepoints crude")
    essay_research_summary(seq, TOPIC, "preview", [row])
    confirmed = essay_research_summary(
        seq, TOPIC, "save", [row], previewFingerprint=card_digest_for(seq, "essay_research_summary")
    )
    assert confirmed["stored"] is True
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    listed = _docx(folder / "download-list.docx")
    assert "Leftovers only" in listed
    assert "Still needs a PDF" in listed
    assert "Chokepoints and crude" in listed
    assert "Annotated bibliography" not in listed
    assert "No failed download is waiting" not in listed
    assert "listed in the annotation" not in listed.casefold()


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
