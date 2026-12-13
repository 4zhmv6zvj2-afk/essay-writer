"""Download and read locks."""

import json
import os
import zipfile
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from docx import Document
from helpers import ESSAY, confirm_download_words, open_sequence, picked

from essay_writer.citations import cite_open
from essay_writer.citations.cite_open import (
    PART_LIMIT,
    apply_citation_year,
    chop_pdf,
    citation_year,
    pdf_from_source,
    readable_pdf,
    record_read_gaps,
)
from essay_writer.install.first_run import copy_deliverable_to_mac
from essay_writer.install.quarantine import clear_mac_quarantine
from essay_writer.research.downloads import run_downloads
from essay_writer.server import INSTRUCTIONS
from essay_writer.stages.stage_llm import HOUSE_MODEL, stage_settings
from essay_writer.stages.stage_run import essay_stage
from essay_writer.word.essay_draft import (
    open_critical_markdown,
    reconcile_before_4b,
    ship_4a,
    ship_4b,
)
from essay_writer.workspace.known_paths import RepoSaveRefused, repo_root

REPO = Path(__file__).resolve().parents[1]
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _docx(path: Path) -> str:
    return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)


def _output(workspace: Path) -> Path:
    return workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"


def _pdf_with(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    return (
        b"%PDF-1.4\n1 0 obj<</Length "
        + str(len(stream)).encode()
        + b">>stream\n"
        + stream
        + b"\nendstream\nendobj\ntrailer<<>>\n%%EOF\n"
    )


def _empty_download_state(failures: list[dict]) -> dict:
    return {
        "attempts": {},
        "seen_urls": [],
        "failures": failures,
        "papers": [],
        "started_at": None,
        "last_useful_at": None,
        "stopped": False,
        "stop_reason": None,
    }


def test_overlays_name_the_download_locks():
    overlay_4a = stage_settings("annotated-bibliography")["prompt_overlay"]
    overlay_4b = stage_settings("critical-review")["prompt_overlay"]
    assert "file's modified time" in overlay_4a
    assert "abstract-only" in overlay_4a
    assert "20MB" in overlay_4a
    assert "quarantine mark" in overlay_4a
    assert "on disk and in Documents" in overlay_4b
    assert "papers zip as the only copy" in overlay_4b
    assert "option C: Download leftovers first" in overlay_4b
    assert "does not name a model" in overlay_4b
    assert "markdown file on disk" in overlay_4b
    assert "page title or header" in INSTRUCTIONS
    year_source = (REPO / "src" / "essay_writer" / "citations" / "cite_open.py").read_text(
        encoding="utf-8"
    )
    assert "st_mtime" not in year_source
    stage_llm = (REPO / "src" / "essay_writer" / "stages" / "stage_llm.py").read_text(
        encoding="utf-8"
    )
    assert 'HOUSE_MODEL = "grok-4.7"' in stage_llm


def test_citation_year_comes_from_the_page_header_not_mtime(workspace, tmp_path):
    stamped = datetime(2024, 6, 1, tzinfo=UTC).timestamp()
    dated = workspace / "uploads" / ESSAY / "smith-2018.pdf"
    dated.parent.mkdir(parents=True, exist_ok=True)
    dated.write_bytes(_pdf_with("Smith, J. (2018) Chokepoints and crude"))
    os.utime(dated, (stamped, stamped))
    assert citation_year(dated) == "2018"
    cited = apply_citation_year(
        {
            "author": "Smith, J.",
            "year": "2024",
            "title": "Chokepoints and crude",
            "locator": f"uploads/{ESSAY}/smith-2018.pdf",
        },
        dated,
    )
    assert cited["year"] == "2018"
    undated = tmp_path / "undated.pdf"
    undated.write_bytes(_pdf_with("Smith, J. Chokepoints and crude"))
    os.utime(undated, (stamped, stamped))
    assert citation_year(undated) is None
    dropped = apply_citation_year(
        {"author": "Smith, J.", "year": "2024", "title": "Chokepoints and crude"}, undated
    )
    assert "year" not in dropped
    seq = open_sequence()
    ship_4a(
        seq,
        [
            {
                "id": "src-1",
                "author": "Smith, J.",
                "year": "2024",
                "title": "Chokepoints and crude",
                "locator": f"uploads/{ESSAY}/smith-2018.pdf",
            }
        ],
        {},
    )
    text = _docx(_output(workspace) / "annotation.docx")
    assert "(2018)" in text
    assert "(2024)" not in text


def test_abstract_only_stays_on_the_download_list(workspace):
    seq = open_sequence()
    state = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "download-run.json"
    state.write_text(
        json.dumps(
            _empty_download_state(
                [
                    {
                        "url": "https://example.test/karaosman",
                        "bucket": "html-abstract",
                        "title": "Behind the runway",
                        "doi": "10.1016/j.jbusres.2018.09.017",
                    }
                ]
            )
        ),
        encoding="utf-8",
    )
    confirm_download_words(seq, "Chokepoints crude Behind runway")
    ship_4a(
        seq,
        [
            {
                "id": "src-1",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints and crude",
            },
            {
                "id": "karaosman",
                "author": "Karaosman, H.",
                "year": "2018",
                "title": "Behind the runway",
                "doi": "10.1016/j.jbusres.2018.09.017",
            },
        ],
        {"src-1": "Smith argues the corridor is narrow."},
    )
    folder = _output(workspace)
    bibliography = _docx(folder / "annotation.docx")
    listed = _docx(folder / "download-list.docx")
    assert "Chokepoints and crude" in bibliography
    assert "Behind the runway" not in bibliography
    assert "10.1016/j.jbusres.2018.09.017" in listed
    assert "HTML abstract page" in listed


def test_reconcile_checks_disk_and_documents_not_the_zip(workspace, tmp_path):
    seq = open_sequence()
    sequence = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    sequence.mkdir(parents=True, exist_ok=True)
    documents = tmp_path / "Documents"
    documents.mkdir()
    named = documents / "behind-the-runway.pdf"
    named.write_bytes(PDF)
    (documents / "other-runway-paper.pdf").write_bytes(PDF)
    (sequence / "download-run.json").write_text(
        json.dumps(
            _empty_download_state(
                [
                    {
                        "url": "https://example.test/runway",
                        "bucket": "html-abstract",
                        "title": "Behind the runway",
                        "path": str(documents / "behind-the-runway.pdf"),
                    },
                    {
                        "url": "https://example.test/other",
                        "bucket": "html-abstract",
                        "title": "Other runway paper",
                    },
                    {
                        "url": "https://example.test/zip-only",
                        "bucket": "leftover",
                        "title": "Only In Zip Paper",
                    },
                ]
            )
        ),
        encoding="utf-8",
    )
    zipped = sequence / "output"
    zipped.mkdir(parents=True)
    archive_path = zipped / "papers.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("only-in-zip-paper.pdf", PDF)
    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    state["research"] = {
        "summary": {
            "sources": [
                {
                    "id": "behind",
                    "title": "Behind the runway",
                    "url": "https://example.test/runway",
                },
                {
                    "id": "other",
                    "title": "Other runway paper",
                    "url": "https://example.test/other",
                },
                {
                    "id": "zip",
                    "title": "Only In Zip Paper",
                    "url": "https://example.test/zip-only",
                },
            ]
        },
        "full": None,
    }
    save_state(seq, state)
    confirm_download_words(seq, "Behind runway Other paper Only")
    report = reconcile_before_4b(seq, documents=documents)
    assert report["zip_only"] is False
    assert report["checked"] == "disk-and-documents"
    assert report["option_c"] == "Download leftovers first"
    assert {item["name"] for item in report["matched"]} == {"behind-the-runway.pdf"}
    assert report["matched"][0]["where"] == "Documents"
    assert "Only In Zip Paper" in report["still_listed"]
    assert "Other runway paper" in report["still_listed"]
    assert "Behind the runway" not in report["still_listed"]
    assert (workspace / "uploads" / ESSAY / "behind-the-runway.pdf").is_file()
    refreshed = zipfile.ZipFile(_output(workspace) / "papers.zip")
    assert "behind-the-runway.pdf" in refreshed.namelist()
    assert "only-in-zip-paper.pdf" not in refreshed.namelist()
    assert "Behind the runway" in _docx(_output(workspace) / "annotation.docx")
    for stage in ("1", "2", "3", "annotated-bibliography"):
        drafted = essay_stage(seq, stage, "preview", f"The student's sentence for stage {stage}.")
        assert drafted["ok"] is True
        assert essay_stage(seq, stage, "save", **picked(drafted))["ok"] is True
    draft = essay_stage(seq, "critical-review", "preview", "The read can start.")
    assert draft["download_check"]["zip_only"] is False
    assert "Option C: Download leftovers first." in draft["confirm_line"]
    assert draft["download_check"]["checked"] == "disk-and-documents"


def test_quarantine_clears_on_handoff_and_is_a_noop_when_absent(tmp_path, monkeypatch):
    mac = tmp_path / "mac"
    source = tmp_path / "essay.docx"
    source.write_bytes(b"word-bytes")
    copied = copy_deliverable_to_mac(source, mac_dir=mac)
    assert copied["copied"] is True
    assert copied["quarantine"]["ok"] is True
    assert copied["quarantine"]["noop"] is True
    target = mac / "essay.docx"

    def _raise(*_args, **_kwargs):
        raise OSError("xattr absent")

    monkeypatch.setattr(os, "removexattr", _raise, raising=False)
    absent = clear_mac_quarantine(target)
    assert absent["ok"] is True
    assert absent["noop"] is True
    assert absent["cleared"] == []
    if hasattr(os, "setxattr") and hasattr(os, "removexattr"):
        monkeypatch.undo()
        try:
            os.setxattr(target, "com.apple.quarantine", b"0083;00000000;essay-writer")
        except OSError:
            return
        cleared = clear_mac_quarantine(target)
        assert cleared["ok"] is True
        assert "com.apple.quarantine" in cleared["cleared"]
        try:
            os.getxattr(target, "com.apple.quarantine")
        except OSError:
            gone = True
        else:
            gone = False
        assert gone is True


def test_pdf_read_chop_keeps_bytes_on_machine(workspace):
    assert PART_LIMIT == 20_000_000
    folder = workspace / "reads"
    folder.mkdir()
    one = _pdf_with("Part one (2019) Alpha")
    two = _pdf_with("Part two (2020) Beta")
    combined = folder / "combined.pdf"
    combined.write_bytes(one + two)
    chopped = chop_pdf(combined, limit=max(len(one), len(two)))
    assert chopped["bytes_leave_machine"] is False
    assert chopped["gaps"] == []
    assert len(chopped["parts"]) == 2
    for part in chopped["parts"]:
        data = Path(part["path"]).read_bytes()
        assert part["readable"] is True
        assert readable_pdf(data)
    huge = folder / "huge.pdf"
    payload = _pdf_with("Huge (2017) Gamma")
    payload = payload.replace(b"%%EOF\n", b"% " + (b"a" * 200) + b"\n%%EOF\n")
    huge.write_bytes(payload)
    over = chop_pdf(huge, limit=80)
    assert over["bytes_leave_machine"] is False
    assert over["parts"] == []
    assert over["gaps"]
    assert over["gaps"][0]["bytes_on_machine"] is True
    assert huge.read_bytes() == payload
    assert not any(
        "part-" in path.name and path.suffix == ".pdf"
        for path in huge.parent.rglob("part-*.pdf")
        if "huge" in str(path.parent)
    )
    truncated = folder / "cut.pdf"
    truncated.write_bytes(b"%PDF-1.4\ntruncated-without-end")
    missing = chop_pdf(truncated, limit=PART_LIMIT)
    assert missing["parts"] == []
    assert missing["gaps"][0]["reason"] == "unreadable"
    assert truncated.read_bytes().startswith(b"%PDF-")
    gaps = json.loads((folder / "pdf-read-gaps.json").read_text(encoding="utf-8"))
    assert gaps["bytes_leave_machine"] is False
    assert gaps["gaps"]
    seq = open_sequence()

    def fake_fetch(_url: str):
        return 200, "application/pdf", b"%PDF-1.4\nno-eof"

    saved = run_downloads(
        seq, [{"url": "https://example.test/big", "title": "Cut paper"}], fetch=fake_fetch
    )
    assert saved["papers"] == []
    assert saved["failures"][0]["bucket"] == "read-gap"
    uploads = list((workspace / "uploads" / ESSAY).glob("*.pdf"))
    assert uploads
    assert uploads[0].read_bytes().startswith(b"%PDF-")
    fetch_source = (REPO / "src" / "essay_writer" / "research" / "downloads.py").read_text(
        encoding="utf-8"
    )
    assert "response.read()" in fetch_source
    assert "read(_MAX_BYTES)" not in fetch_source


def test_a_source_review_note_opens_from_the_saved_file(workspace):
    seq = open_sequence()
    delivered = ship_4b(
        seq,
        [{"id": "src-1", "author": "Smith, J.", "year": "2020", "title": "Chokepoints and crude"}],
        {"src-1": "Smith argues the corridor is narrow."},
    )
    review = delivered["reviews"][0]
    assert review["opened"] is True
    assert review["model"] == HOUSE_MODEL
    path = workspace / review["markdown_path"]
    opened = open_critical_markdown(path)
    assert opened == path.read_text(encoding="utf-8")
    assert HOUSE_MODEL not in opened
    assert "Critical note:" not in opened
    assert "Chokepoints and crude" in opened


def test_cite_open_fails_closed_without_valid_essay_and_refuses_repo_mkdir() -> None:
    assert pdf_from_source({"path": "/etc/passwd.pdf"}) is None
    assert pdf_from_source({"locator": "uploads/../secret.pdf"}) is None
    repo_bad = repo_root() / "src" / "essay_writer" / "nonexistent_dir_x"
    with pytest.raises(RepoSaveRefused):
        record_read_gaps(repo_bad, [{"source": "x.pdf", "part": 1, "reason": "unreadable"}])
    assert not repo_bad.exists()


def test_chop_pdf_caps_split_parts_and_records_overflow(tmp_path: Path) -> None:
    pdf_path = tmp_path / "many.pdf"
    segment = b"%PDF-1.4\n(hello)\n%%EOF\n"
    pdf_path.write_bytes(segment * 200)
    result = cite_open.chop_pdf(pdf_path)
    assert result["ok"] is True
    assert len(result["parts"]) == cite_open.MAX_CHOP_PARTS
    assert any("too many PDF parts" in str(g.get("reason", "")) for g in result["gaps"])


def test_pdf_flate_bomb_and_repeated_contents_are_bounded(tmp_path: Path) -> None:
    # A 10 MiB compressed stream of '(' 'A'*N ')' expands fast under zlib but must stay bounded.
    payload_stream = b"(" + (b"A" * 6_000_000) + b") Tj"
    compressed = zlib.compress(payload_stream, level=9)
    page_objs = "\n".join(
        f"{i} 0 obj\n<< /Type /Page /Contents 2 0 R >>\nendobj" for i in range(3, 43)
    ).encode("ascii")
    pdf_bytes = (
        b"%PDF-1.4\n"
        b"2 0 obj\n<< /Filter /FlateDecode >>\nstream\n"
        + compressed
        + b"\nendstream\nendobj\n"
        + page_objs
        + b"\n%%EOF\n"
    )
    pdf_path = tmp_path / "bomb.pdf"
    pdf_path.write_bytes(pdf_bytes)
    opened = cite_open.open_for_citation(pdf_path)
    assert len(opened.text) <= cite_open.MAX_DOC_TEXT_CHARS


def test_blank_page_gaps_and_total_gaps_are_capped(tmp_path: Path) -> None:
    pdf_path = tmp_path / "blank.pdf"
    page_objs = "\n".join(
        f"{i} 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj" for i in range(3, 303)
    ).encode("ascii")
    kids = " ".join(f"{i} 0 R" for i in range(3, 303)).encode("ascii")
    pdf_path.write_bytes(
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids ["
        + kids
        + b"] /Count 300 >>\nendobj\n"
        + page_objs
        + b"\n%%EOF\n"
    )
    opened = cite_open.open_for_citation(pdf_path)
    assert opened.unquoted is True
    blank_gaps = cite_open.load_gaps(tmp_path)
    assert len(blank_gaps) == cite_open.MAX_BLANK_PAGE_GAPS + 1
    assert blank_gaps[-1]["part"] == "overflow"

    many_gaps = [
        {"source": f"p-{i}.pdf", "part": i, "reason": "no extractable text"} for i in range(400)
    ]
    gaps_path = cite_open.record_read_gaps(tmp_path, many_gaps)
    assert gaps_path is not None
    stored = json.loads(gaps_path.read_text(encoding="utf-8"))
    assert len(stored["gaps"]) == cite_open.MAX_TOTAL_GAPS


def test_cite_open_linear_scanners_handle_unclosed_tokens_quickly() -> None:
    n = 10_000
    assert cite_open._objects(b"1 0 obj " * n) == {}
    assert cite_open._streams(b"stream\n" * n) == []
    assert cite_open._paren_text(b"(abc\\" * n) == ""
    sample = b"1 0 obj\n<< /Length 20 >>\nstream\nBT (Hello \\(World\\)) Tj ET\nendstream\nendobj\n"
    objs = cite_open._objects(sample)
    assert 1 in objs
    streams = cite_open._streams(objs[1])
    assert streams == [b"BT (Hello \\(World\\)) Tj ET"]
    assert cite_open._paren_text(streams[0]) == "Hello (World)"


def test_chop_pdf_linearized_over_limit_true_offsets_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A linearized PDF has an internal %%EOF followed by incremental objects (not %PDF-).
    part_a = b"%PDF-1.7\n1 0 obj\n<< /Linearized 1 >>\nendobj\n%%EOF\n"
    part_b = (
        b"2 0 obj\n<< /Length 200 >>\nstream\n" + (b"x" * 200) + b"\nendstream\nendobj\n%%EOF\n"
    )
    linearized = tmp_path / "linearized.pdf"
    linearized.write_bytes(part_a + part_b)

    res = chop_pdf(linearized, limit=100)
    assert res["ok"] is True
    assert res["parts"] == []
    assert len(res["gaps"]) == 1
    assert res["gaps"][0]["offset"] == 100
    assert res["gaps"][0]["length"] == len(part_a + part_b) - 100
    assert "past 20MB" in res["gaps"][0]["reason"]

    # Concatenated PDF where the second %PDF- chunk is truncated records its true non-zero offset.
    valid_first = _pdf_with("First document")
    bad_second = b"%PDF-1.4\ntruncated-second-part"
    concat = tmp_path / "concat.pdf"
    concat.write_bytes(valid_first + bad_second)
    res2 = chop_pdf(concat, limit=PART_LIMIT)
    assert res2["ok"] is True
    assert len(res2["parts"]) == 1
    assert len(res2["gaps"]) == 1
    assert res2["gaps"][0]["offset"] == len(valid_first)
    assert res2["gaps"][0]["length"] == len(bad_second)

    # Symlinked *-read-parts/ dir is refused by chop_pdf.
    outside = tmp_path / "outside-parts"
    outside.mkdir()
    sym_pdf = tmp_path / "symtest.pdf"
    sym_pdf.write_bytes(valid_first + valid_first)
    (tmp_path / "symtest-read-parts").symlink_to(outside, target_is_directory=True)
    res3 = chop_pdf(sym_pdf, limit=len(valid_first))
    assert res3["ok"] is False
    assert list(outside.iterdir()) == []

    # Symlinked pdf-read-gaps.json is ignored by _load_gaps.
    real_gaps = tmp_path / "secret.json"
    real_gaps.write_text(
        json.dumps({"gaps": [{"source": "x.pdf", "part": 1, "reason": "unreadable"}]}),
        encoding="utf-8",
    )
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / cite_open.GAPS_NAME).symlink_to(real_gaps)
    assert cite_open.load_gaps(sub) == []

    # chop_pdf enforces MAX_PAGE_IMAGE_PDF_BYTES before read_bytes().
    huge = tmp_path / "overcap.pdf"
    huge.write_bytes(valid_first)
    real_stat = Path.stat
    real_read_bytes = Path.read_bytes

    def fake_stat(self: Path, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self == huge:
            return type(
                "FakeStat",
                (),
                {
                    "st_size": cite_open.MAX_PAGE_IMAGE_PDF_BYTES + 1,
                    "st_mtime_ns": st.st_mtime_ns,
                    "st_mode": st.st_mode,
                    "__getattr__": lambda _self, name, _st=st: getattr(_st, name),
                },
            )()
        return st

    def guard_read_bytes(self: Path):
        if self == huge:
            raise AssertionError("chop_pdf must not call read_bytes when over size cap")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "stat", fake_stat)
    monkeypatch.setattr(Path, "read_bytes", guard_read_bytes)
    res4 = chop_pdf(huge)
    assert res4["ok"] is False
