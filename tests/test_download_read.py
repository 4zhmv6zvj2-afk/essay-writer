"""Download and read locks."""

import json
import os
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import pytest
from docx import Document
from helpers import ESSAY, confirm_download_words, open_sequence

from essay_writer.citations import cite_open, pdf_extract, pdf_gaps
from essay_writer.citations.citation_grounding import (
    apply_citation_year,
    citation_year,
    pdf_from_source,
)
from essay_writer.citations.pdf_gaps import (
    PART_LIMIT,
    chop_pdf,
    readable_pdf,
    record_read_gaps,
)
from essay_writer.install.first_run import copy_deliverable_to_mac
from essay_writer.install.quarantine import clear_mac_quarantine
from essay_writer.research import safe_url
from essay_writer.research.downloads import MAX_PAPER_BYTES, fetch_url, run_downloads
from essay_writer.word.essay_draft import (
    HOUSE_MODEL,
    open_critical_markdown,
    ship_4a,
    ship_4b,
)
from essay_writer.workspace.durable import RepoSaveRefused, repo_root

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


def test_cite_open_never_reads_file_mtime(tmp_path: Path) -> None:
    undated = tmp_path / "yearless.pdf"
    undated.write_bytes(_pdf_with("Author, A. Undated report on ports."))
    for year in (2024, 2025):
        stamped = datetime(year, 6, 1, tzinfo=UTC).timestamp()
        os.utime(undated, (stamped, stamped))
        assert citation_year(undated) is None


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


def test_pdf_read_chop_keeps_bytes_on_machine(workspace, monkeypatch):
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
    assert uploads == []
    payload = b"%PDF-1.4\n%%EOF"
    read_sizes: list[int | None] = []
    opened_kwargs: dict[str, object] = {}

    class _StubResponse:
        status = 200
        headers: ClassVar[dict[str, str]] = {"Content-Type": "application/pdf"}

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> bool:
            return False

        def read(self, size: int | None = None) -> bytes:
            read_sizes.append(size)
            return payload

    def _fake_open_url(_url: str, **kwargs: object) -> _StubResponse:
        opened_kwargs.update(kwargs)
        return _StubResponse()

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)
    status, content_type, body = fetch_url("https://example.test/big.pdf")
    assert (status, content_type, body) == (200, "application/pdf", payload)
    assert read_sizes == [None]
    assert opened_kwargs["max_bytes"] == MAX_PAPER_BYTES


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
    result = pdf_gaps.chop_pdf(pdf_path)
    assert result["ok"] is True
    assert len(result["parts"]) == pdf_gaps.MAX_CHOP_PARTS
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
    assert len(opened.text) <= pdf_extract.MAX_DOC_TEXT_CHARS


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
    blank_gaps = pdf_gaps.load_gaps(tmp_path)
    assert len(blank_gaps) == pdf_gaps.MAX_BLANK_PAGE_GAPS + 1
    assert blank_gaps[-1]["part"] == "overflow"

    many_gaps = [
        {"source": f"p-{i}.pdf", "part": i, "reason": "no extractable text"} for i in range(400)
    ]
    gaps_path = pdf_gaps.record_read_gaps(tmp_path, many_gaps)
    assert gaps_path is not None
    stored = json.loads(gaps_path.read_text(encoding="utf-8"))
    assert len(stored["gaps"]) == pdf_gaps.MAX_TOTAL_GAPS


def test_cite_open_linear_scanners_handle_unclosed_tokens_quickly() -> None:
    n = 10_000
    assert pdf_extract.objects(b"1 0 obj " * n) == {}
    assert pdf_extract.streams(b"stream\n" * n) == []
    assert pdf_extract.paren_text(b"(abc\\" * n) == ""
    sample = b"1 0 obj\n<< /Length 20 >>\nstream\nBT (Hello \\(World\\)) Tj ET\nendstream\nendobj\n"
    objs = pdf_extract.objects(sample)
    assert 1 in objs
    streams = pdf_extract.streams(objs[1])
    assert streams == [b"BT (Hello \\(World\\)) Tj ET"]
    assert pdf_extract.paren_text(streams[0]) == "Hello (World)"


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
    assert "past 100 bytes" in res["gaps"][0]["reason"]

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
    (sub / pdf_gaps.GAPS_NAME).symlink_to(real_gaps)
    assert pdf_gaps.load_gaps(sub) == []

    # chop_pdf enforces MAX_PAGE_IMAGE_PDF_BYTES via os.fstat before os.read.
    huge = tmp_path / "overcap.pdf"
    huge.write_bytes(valid_first)
    huge_inode = os.stat(huge).st_ino
    real_fstat = os.fstat
    real_os_read = os.read

    def fake_fstat(fd: int):
        st = real_fstat(fd)
        if st.st_ino == huge_inode:
            return type(
                "FakeStat",
                (),
                {
                    "st_size": pdf_gaps.MAX_PAGE_IMAGE_PDF_BYTES + 1,
                    "st_mtime_ns": st.st_mtime_ns,
                    "st_mode": st.st_mode,
                    "__getattr__": lambda _self, name, _st=st: getattr(_st, name),
                },
            )()
        return st

    def guard_os_read(fd: int, n: int) -> bytes:
        if real_fstat(fd).st_ino == huge_inode:
            raise AssertionError("chop_pdf must not call os.read when over size cap")
        return real_os_read(fd, n)

    monkeypatch.setattr(os, "fstat", fake_fstat)
    monkeypatch.setattr(os, "read", guard_os_read)
    res4 = chop_pdf(huge)
    assert res4["ok"] is False


def test_chop_pdf_gap_reason_reflects_custom_and_default_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    part_a = b"%PDF-1.7\n1 0 obj\n<< /Linearized 1 >>\nendobj\n%%EOF\n"
    part_b = (
        b"2 0 obj\n<< /Length 200 >>\nstream\n" + (b"x" * 200) + b"\nendstream\nendobj\n%%EOF\n"
    )
    linearized = tmp_path / "custom_limit.pdf"
    linearized.write_bytes(part_a + part_b)

    custom_bytes = chop_pdf(linearized, limit=100)
    assert custom_bytes["gaps"][0]["reason"] == "read past 100 bytes is not a separate readable PDF"

    custom_mb = chop_pdf(linearized, limit=2_000_000)
    assert custom_mb["ok"] is True
    assert custom_mb["gaps"] == []

    monkeypatch.setattr(pdf_gaps, "readable_pdf", lambda _data: True)
    big_mb_piece = b"a" * 2_000_005
    big_res = pdf_gaps._write_chop_parts_and_gaps(
        linearized,
        tmp_path / "big-parts",
        big_mb_piece,
        [(0, big_mb_piece)],
        overflowed=False,
        limit=2_000_000,
    )
    assert big_res["gaps"][0]["reason"] == "read past 2MB is not a separate readable PDF"

    big_piece = b"a" * (PART_LIMIT + 5)
    default_res = pdf_gaps._write_chop_parts_and_gaps(
        linearized,
        tmp_path / "default-parts",
        big_piece,
        [(0, big_piece)],
        overflowed=False,
        limit=PART_LIMIT,
    )
    assert default_res["gaps"][0]["reason"] == "read past 20MB is not a separate readable PDF"


def test_chop_pdf_refuses_symlink_parent_and_leaf(tmp_path: Path) -> None:
    real_dir = tmp_path / "real_docs"
    real_dir.mkdir()
    real_pdf = real_dir / "paper.pdf"
    real_pdf.write_bytes(_pdf_with("One") + _pdf_with("Two"))

    linked_parent = tmp_path / "linked_docs"
    linked_parent.symlink_to(real_dir, target_is_directory=True)
    parent_res = chop_pdf(linked_parent / "paper.pdf", limit=80)
    assert parent_res["ok"] is False
    assert parent_res["parts"] == []
    assert list(real_dir.glob("*-read-parts")) == []

    linked_leaf = real_dir / "link.pdf"
    linked_leaf.symlink_to(real_pdf)
    leaf_res = chop_pdf(linked_leaf, limit=80)
    assert leaf_res["ok"] is False
    assert leaf_res["parts"] == []
    assert list(real_dir.glob("link-read-parts")) == []


def test_pdf_extract_streams_accounts_uncompressed_payloads_against_budget() -> None:
    chunk_a = b"A" * 64
    chunk_b = b"B" * 64
    chunk_c = b"C" * 64
    body = (
        b"1 0 obj << /Length 64 >>\nstream\n" + chunk_a + b"\nendstream\nendobj\n"
        b"2 0 obj << /Length 64 >>\nstream\n" + chunk_b + b"\nendstream\nendobj\n"
        b"3 0 obj << /Length 64 >>\nstream\n" + chunk_c + b"\nendstream\nendobj\n"
    )
    budget = [100]
    found = pdf_extract.streams(body, budget=budget)
    assert sum(len(s) for s in found) == 100
    assert budget[0] == 0

    normal_budget = [1024]
    normal = pdf_extract.streams(body, budget=normal_budget)
    assert normal == [chunk_a, chunk_b, chunk_c]
    assert normal_budget[0] == 1024 - 192

    huge_raw = (
        b"1 0 obj << >>\nstream\n"
        + (b"Z" * (pdf_extract.MAX_DOC_STREAM_BYTES + 1000))
        + b"\nendstream\n"
    )
    capped_no_budget = pdf_extract.streams(huge_raw + huge_raw)
    assert sum(len(s) for s in capped_no_budget) == pdf_extract.MAX_DOC_STREAM_BYTES


def test_chop_pdf_refuses_relative_path_under_symlinked_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_dir = tmp_path / "real_cwd"
    real_dir.mkdir()
    pdf_path = real_dir / "pair.pdf"
    pdf_path.write_bytes(_pdf_with("First") + _pdf_with("Second"))

    linked_cwd = tmp_path / "linked_cwd"
    linked_cwd.symlink_to(real_dir, target_is_directory=True)

    monkeypatch.chdir(real_dir)
    real_cwd = Path.cwd
    monkeypatch.setattr(Path, "cwd", lambda: linked_cwd)
    res_linked = chop_pdf(Path("pair.pdf"), limit=80)
    assert res_linked["ok"] is False
    assert res_linked["parts"] == []
    assert list(real_dir.glob("*-read-parts")) == []

    monkeypatch.setattr(Path, "cwd", real_cwd)
    res_real = chop_pdf(Path("pair.pdf"), limit=80)
    assert res_real["ok"] is True


def test_read_regular_pdf_bytes_rejects_fifo_and_concurrent_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from essay_writer.citations import pdf_slice

    if sys.platform != "win32" and hasattr(os, "mkfifo"):
        fifo_pdf = tmp_path / "pipe.pdf"
        os.mkfifo(fifo_pdf)
        with pytest.raises(OSError, match="regular file"):
            pdf_gaps.read_regular_pdf_bytes(fifo_pdf)
        assert pdf_slice.read_confined_pdf_bytes(fifo_pdf, essay_id=None) is None

    small_pdf = tmp_path / "trunc.pdf"
    small_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setattr(os, "read", lambda _fd, _n: b"")
    with pytest.raises(OSError, match="empty"):
        pdf_gaps.read_regular_pdf_bytes(small_pdf, require_nonempty=True)
    assert pdf_slice.read_confined_pdf_bytes(small_pdf, essay_id=None) is None
