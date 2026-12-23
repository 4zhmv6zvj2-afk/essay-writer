"""Tests for PDFium thread safety, soft-hyphen normalization, publication year, and stale gap clearing."""

from __future__ import annotations

import json
import os
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pypdfium2 as pdfium
from helpers import open_sequence, unquoted_exact

from essay_writer.citations import (
    citation_grounding,
    cite_open,
    pdf_extract,
    pdf_gaps,
    pdf_metadata,
)
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.paths import uploads_dir, work_dir


def _assemble_pdf(objects: dict[int, bytes], *, root_id: int = 1) -> bytes:
    """Assemble a valid PDF 1.6 document with an accurate xref table."""
    max_id = max(objects)
    out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {max_id + 1} /Root {root_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _standard_pages_pdf(pages: list[list[str]]) -> bytes:
    """Build a valid multi-page PDF with WinAnsi Helvetica text."""
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids: list[int] = []
    next_id = 4
    for page_lines in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        if page_lines:
            ops = ["BT", "/F1 12 Tf", "72 720 Td"]
            for idx, line in enumerate(page_lines):
                if idx > 0:
                    ops.append("0 -18 Td")
                escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"({escaped}) Tj")
            ops.append("ET")
            stream = "\n".join(ops).encode("latin-1")
        else:
            stream = b""
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    return _assemble_pdf(objects)


def test_pdfium_lock_is_held_around_text_extraction_and_page_image(
    workspace: Path, monkeypatch
) -> None:
    """A single shared PDFIUM_LOCK serializes both text extraction and page_image rendering."""
    lock = pdf_extract.PDFIUM_LOCK
    assert hasattr(lock, "acquire") and hasattr(lock, "release") and hasattr(lock, "locked")

    module = "LCK1001AA"
    seq = open_sequence(module)
    folder = uploads_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)
    pdf_path = folder / "serialized.pdf"
    pdf_path.write_bytes(
        _standard_pages_pdf(
            [
                ["Smith, J. (2022) Serialized PDF", "Page one content."],
                ["Page two content."],
            ]
        )
    )

    real_pdf_doc = pdfium.PdfDocument
    observed_locked: list[bool] = []

    def _checking_pdf_doc(*args, **kwargs):
        observed_locked.append(lock.locked())
        return real_pdf_doc(*args, **kwargs)

    monkeypatch.setattr(pdfium, "PdfDocument", _checking_pdf_doc)

    opened = cite_open.open_for_citation(pdf_path, seq)
    assert "Page one content." in opened.text

    rendered = essay_originals(
        seq,
        action="page_image",
        locator=f"uploads/{module}/serialized.pdf",
        page=2,
        dpi=120,
    )
    assert rendered["ok"] is True, rendered
    assert observed_locked == [True, True]
    assert lock.locked() is False

    # Out-of-range page refusal must still release PDFIUM_LOCK.
    out_of_range = essay_originals(
        seq,
        action="page_image",
        locator=f"uploads/{module}/serialized.pdf",
        page=99,
        dpi=120,
    )
    assert out_of_range["ok"] is False
    assert lock.locked() is False


def _read_bytes_retry(path: Path, timeout: float = 0.5) -> bytes:
    """Retry brief Windows PermissionError while a concurrent replace_bytes updates the file."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return path.read_bytes()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def test_concurrent_pdf_text_extraction_and_page_image_stress(workspace: Path) -> None:
    """Concurrent multi-thread text extraction and page_image rendering succeed without PDFium errors."""
    module = "THR1001AA"
    seq = open_sequence(module)
    folder = uploads_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)

    pdf_paths: list[Path] = []
    authors = ("Alpha", "Bravo", "Charlie", "Delta")
    for idx, author in enumerate(authors):
        path = folder / f"paper-{idx}.pdf"
        path.write_bytes(
            _standard_pages_pdf(
                [
                    [f"{author}, A. (2022) Paper {idx}", f"Unique text for paper {idx} page 1."],
                    [f"Unique text for paper {idx} page 2."],
                    [f"Unique text for paper {idx} page 3."],
                ]
            )
        )
        pdf_paths.append(path)

    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def _worker(worker_id: int) -> None:
        try:
            barrier.wait(timeout=10)
            for step in range(4):
                pdf_idx = (worker_id + step) % len(pdf_paths)
                path = pdf_paths[pdf_idx]
                if (worker_id + step) % 2 == 0:
                    opened = cite_open.open_for_citation(path, seq)
                    assert f"Unique text for paper {pdf_idx} page 1." in opened.text
                    assert f"Unique text for paper {pdf_idx} page 3." in opened.text
                    assert opened.year == "2022"
                else:
                    page_num = (step % 3) + 1
                    dpi = 100 + (worker_id * 10)
                    res = essay_originals(
                        seq,
                        action="page_image",
                        locator=f"uploads/{module}/{path.name}",
                        page=page_num,
                        dpi=dpi,
                    )
                    assert res["ok"] is True, res
                    assert res["page"] == page_num
                    assert res["page_count"] == 3
                    png = work_dir(seq) / "page-images" / f"paper-{pdf_idx}-p{page_num}.png"
                    raw = _read_bytes_retry(png)
                    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
                    w, h = struct.unpack(">II", raw[16:24])
                    assert w > 0 and h > 0
        except BaseException as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_worker, wid) for wid in range(8)]
        for fut in futures:
            fut.result()

    assert errors == []


def test_concurrent_page_image_different_dpis_never_tear_png_and_meta(workspace: Path) -> None:
    """Concurrent page_image calls at different DPIs serialize cache IO without tearing png/meta."""
    module = "THR1002AA"
    seq = open_sequence(module)
    folder = uploads_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / "shared.pdf"
    pdf.write_bytes(_standard_pages_pdf([["Shared page 1 content."]]))

    dpis = (90, 120, 150, 180, 210, 240)
    barrier = threading.Barrier(len(dpis))
    errors: list[BaseException] = []

    def _worker(dpi: int) -> None:
        try:
            barrier.wait(timeout=10)
            for _ in range(4):
                res = essay_originals(
                    seq,
                    action="page_image",
                    locator=f"uploads/{module}/{pdf.name}",
                    page=1,
                    dpi=dpi,
                )
                assert res["ok"] is True, res
                assert res["dpi"] == dpi
        except BaseException as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=len(dpis)) as pool:
        futures = [pool.submit(_worker, dpi) for dpi in dpis]
        for fut in futures:
            fut.result()

    assert errors == []
    out_dir = work_dir(seq) / "page-images"
    png_path = out_dir / "shared-p1.png"
    meta_path = out_dir / ".shared-p1.meta.json"
    raw = _read_bytes_retry(png_path)
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    png_w, png_h = struct.unpack(">II", raw[16:24])
    meta = json.loads(_read_bytes_retry(meta_path).decode("utf-8"))
    assert meta["width"] == png_w
    assert meta["height"] == png_h
    assert meta["dpi"] in dpis


def test_normalize_page_text_removes_pdfium_soft_hyphen_bytes(tmp_path: Path) -> None:
    """PDFium's \\x02 soft-hyphen bytes normalize cleanly without altering punctuation or quote checks."""
    raw = "The improve\x02ments are Fur\x02thermore \u201cexact\u201d \u2014 it's 2\u00b2."
    cleaned = pdf_extract.normalize_page_text(raw)
    assert cleaned == "The improvements are Furthermore \u201cexact\u201d \u2014 it's 2\u00b2."
    assert "\x02" not in cleaned

    # End-to-end verification with a real PDF whose lines break words with hyphens.
    pdf_path = tmp_path / "wrapped-hyphens.pdf"
    pdf_path.write_bytes(
        _standard_pages_pdf(
            [
                [
                    "Smith, J. (2023) Wrapped hyphens.",
                    "The improve-",
                    "ments are Fur-",
                    "thermore clear across regional maritime corridors.",
                ]
            ]
        )
    )
    opened = cite_open.open_for_citation(pdf_path)
    assert "\x02" not in opened.text
    sentence = "The improvements are Furthermore clear across regional maritime corridors."
    assert sentence in opened.text
    assert sentence in unquoted_exact(sentence, [opened.text])


def test_publication_year_ignores_body_citations_and_reads_copyright_lines(
    workspace: Path,
) -> None:
    """Body-text citation years never overwrite copyright/verified years, and copyright lines work."""
    # Copyright lines with various publisher/author formats alongside a page-1 body citation.
    springer_page = "\n".join(
        [
            "Original Paper",
            "Predictive Processing and Action",
            "Anna Mueller",
            "Abstract",
            "As noted by Clark (2016, p. 2f), perception operates through active inference.",
            "\u00a9 The Author(s) 2022",
        ]
    )
    assert pdf_metadata.publication_year(springer_page) == "2022"

    authors_first = "\n".join(
        [
            "Coastal Governance",
            "Lukas Weber",
            "Abstract",
            "Building on Clark (2016, p. 2f), this study evaluates port policy.",
            "\u00a9 2022 The Authors. Published by Elsevier B.V.",
        ]
    )
    assert pdf_metadata.publication_year(authors_first) == "2022"

    springer_corp = "\n".join(
        [
            "Maritime Corridors",
            "Lukas Weber",
            "Abstract",
            "Clark (2016, p. 2f) outlines the baseline model.",
            "\u00a9 Springer Nature Switzerland AG 2022",
        ]
    )
    assert pdf_metadata.publication_year(springer_corp) == "2022"

    # Without a copyright line, lone body-text citations must NOT become the paper's year.
    no_copyright_page_ref = "\n".join(
        [
            "Original Paper",
            "Predictive Processing and Action",
            "Anna Mueller",
            "Abstract",
            "As noted by Clark (2016, p. 2f), perception operates through active inference.",
        ]
    )
    assert pdf_metadata.publication_year(no_copyright_page_ref) is None

    no_copyright_bare_cite = "\n".join(
        [
            "Predictive Processing and Action",
            "Anna Mueller",
            "Abstract",
            "Perception operates through active inference, as argued by Clark (2016).",
        ]
    )
    assert pdf_metadata.publication_year(no_copyright_bare_cite) is None

    no_copyright_mismatched_byline = "\n".join(
        [
            "Predictive Processing and Action",
            "Anna Mueller",
            "Clark (2016)",
        ]
    )
    assert pdf_metadata.publication_year(no_copyright_mismatched_byline) is None

    wrapped_body_cite = "\n".join(
        [
            "Predictive Processing and Action",
            "Anna Mueller and Lukas Weber",
            "Perception operates through active inference, as noted by",
            "Clark (2016). The framework predicts sensory input.",
        ]
    )
    assert pdf_metadata.publication_year(wrapped_body_cite) is None
    assert pdf_metadata.publication_year("Clark (2016, p. 2f)") is None

    # Own byline citation and header volume year still work alongside body citations.
    own_byline_cite = "\n".join(
        [
            "Anna Mueller and Lukas Weber",
            "Mueller (2022) Predictive Processing and Action",
            "Abstract",
            "Clark (2016, p. 2f) outlines the baseline model.",
        ]
    )
    assert pdf_metadata.publication_year(own_byline_cite) == "2022"

    header_vol_with_body_cite = "\n".join(
        [
            "Journal of Transport Geography 76 (2019) 102-115",
            "Anna Mueller",
            "Abstract",
            "As noted by Clark (2016, p. 2f), perception operates through active inference.",
        ]
    )
    assert pdf_metadata.publication_year(header_vol_with_body_cite) == "2019"

    # Non-copyright prose mentioning the word copyright must not fabricate a year.
    assert (
        pdf_metadata.publication_year(
            "Under the Copyright Act of 1976, original works are protected."
        )
        is None
    )

    # Download notice with copyright symbol must still be ignored.
    assert pdf_metadata.publication_year("Downloaded from JSTOR \u00a9 2024") is None

    # End-to-end apply_citation_year and apply_opened_citation on a real PDF.
    module = "PUB1001AA"
    seq = open_sequence(module)
    folder = uploads_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)
    pdf_path = folder / "mueller-2022.pdf"
    pdf_path.write_bytes(_standard_pages_pdf([springer_page.splitlines()]))

    opened = cite_open.open_for_citation(pdf_path, seq)
    assert opened.year == "2022"

    source = {
        "id": "src-mueller",
        "origin": "upload",
        "locator": f"uploads/{module}/mueller-2022.pdf",
        "author": "Mueller, A.",
        "year": "2016",
        "title": "Predictive Processing and Action",
    }
    assert citation_grounding.apply_citation_year(source, pdf_path)["year"] == "2022"
    assert citation_grounding.apply_opened_citation(source, seq)["year"] == "2022"


def test_stale_pdf_read_gaps_cleared_when_pdf_reads_cleanly(tmp_path: Path) -> None:
    """Cleanly read PDFs clear their own stale gap entries while leaving other entries untouched."""
    clean_pdf = tmp_path / "recovered.pdf"
    clean_pdf.write_bytes(
        _standard_pages_pdf(
            [
                ["Smith, J. (2023) Recovered paper", "Page one text is readable."],
                ["Page two text is readable."],
            ]
        )
    )
    other_pdf = tmp_path / "untouched.pdf"
    other_pdf.write_bytes(
        _standard_pages_pdf(
            [
                ["Jones, K. (2021) Clean second paper", "Readable content."],
            ]
        )
    )
    gaps_path = tmp_path / pdf_gaps.GAPS_NAME
    gaps_path.write_text(
        json.dumps(
            {
                "bytes_leave_machine": False,
                "gaps": [
                    {
                        "source": "recovered.pdf",
                        "part": 1,
                        "reason": "no extractable text",
                        "bytes_on_machine": True,
                        "quoted": False,
                    },
                    {
                        "source": "recovered.pdf",
                        "part": 2,
                        "reason": "unreadable",
                        "bytes_on_machine": False,
                        "quoted": False,
                    },
                    {
                        "source": "other-still-broken.pdf",
                        "part": 1,
                        "reason": "no extractable text",
                        "bytes_on_machine": True,
                        "quoted": False,
                    },
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    opened = cite_open.open_for_citation(clean_pdf)
    assert opened.unquoted is False
    saved = json.loads(gaps_path.read_text(encoding="utf-8"))
    assert [g["source"] for g in saved["gaps"]] == ["other-still-broken.pdf"]

    # Opening a clean PDF with NO stale entry must leave pdf-read-gaps.json untouched.
    past = 1_700_000_000
    os.utime(gaps_path, (past, past))
    before_mtime = gaps_path.stat().st_mtime_ns
    before_text = gaps_path.read_text(encoding="utf-8")

    opened_other = cite_open.open_for_citation(other_pdf)
    assert opened_other.unquoted is False
    assert gaps_path.stat().st_mtime_ns == before_mtime
    assert gaps_path.read_text(encoding="utf-8") == before_text

    # Opening a clean PDF in a directory without pdf-read-gaps.json must not create one.
    fresh_dir = tmp_path / "fresh"
    fresh_dir.mkdir()
    fresh_pdf = fresh_dir / "clean.pdf"
    fresh_pdf.write_bytes(_standard_pages_pdf([["Lee, C. (2022) Clean"]]))
    assert cite_open.open_for_citation(fresh_pdf).unquoted is False
    assert not (fresh_dir / pdf_gaps.GAPS_NAME).exists()

    # A PDF that still has a blank page must keep its gap entry.
    still_blank = tmp_path / "still-blank.pdf"
    still_blank.write_bytes(
        _standard_pages_pdf(
            [
                ["Smith, J. (2022) Partial scan", "Readable first page."],
                [],
            ]
        )
    )
    opened_blank = cite_open.open_for_citation(still_blank)
    assert opened_blank.unquoted is True
    saved_after_blank = json.loads(gaps_path.read_text(encoding="utf-8"))
    assert any(g["source"] == "still-blank.pdf" for g in saved_after_blank["gaps"])
    assert any(g["source"] == "other-still-broken.pdf" for g in saved_after_blank["gaps"])


def test_stale_gap_cleared_while_preserving_active_byte_mask_gap_on_same_pdf(
    tmp_path: Path,
) -> None:
    """A clean read removes stale page gaps for a PDF while preserving its active byte-mask gap."""
    marker = b"MASKED-TAIL-SEGMENT"
    pdf_bytes = _standard_pages_pdf(
        [
            [
                "Smith, J. (2023) Joint gap test",
                "Visible text on page one.",
                marker.decode("ascii"),
            ]
        ]
    )
    offset = pdf_bytes.find(marker)
    assert offset > 0

    paper = tmp_path / "paper.pdf"
    paper.write_bytes(pdf_bytes)
    gaps_path = tmp_path / pdf_gaps.GAPS_NAME
    mask_gap = {
        "source": "paper.pdf",
        "part": 2,
        "reason": "read past 20MB is not a separate readable PDF",
        "bytes_on_machine": True,
        "offset": offset,
        "length": len(marker),
    }
    other_gap = {
        "source": "other.pdf",
        "part": 1,
        "reason": "no extractable text",
        "bytes_on_machine": True,
        "quoted": False,
    }
    gaps_path.write_text(
        json.dumps(
            {
                "bytes_leave_machine": False,
                "gaps": [
                    {
                        "source": "paper.pdf",
                        "part": 1,
                        "reason": "no extractable text",
                        "bytes_on_machine": True,
                        "quoted": False,
                    },
                    mask_gap,
                    other_gap,
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    opened = cite_open.open_for_citation(paper)
    assert "Visible text on page one." in opened.text
    assert marker.decode("ascii") not in opened.text
    assert opened.unquoted is True

    saved = json.loads(gaps_path.read_text(encoding="utf-8"))["gaps"]
    assert saved == [mask_gap, other_gap]

    # A subsequent clean read with only the active byte-mask gap must leave the file untouched.
    past = 1_700_000_000
    os.utime(gaps_path, (past, past))
    before_mtime = gaps_path.stat().st_mtime_ns
    before_text = gaps_path.read_text(encoding="utf-8")

    opened_again = cite_open.open_for_citation(paper)
    assert opened_again.unquoted is True
    assert gaps_path.stat().st_mtime_ns == before_mtime
    assert gaps_path.read_text(encoding="utf-8") == before_text


def test_pdfium_count_chars_budget_and_stacked_objects_islice() -> None:
    """Over-budget textpage uses get_text_range(0, remaining) and stacked scan stops at 257."""

    class _HugeTextPage:
        def __init__(self) -> None:
            self.bounded_called = False
            self.range_args: tuple[int, int] | None = None

        def count_chars(self) -> int:
            return 500_000

        def get_text_bounded(self) -> str:
            self.bounded_called = True
            return "X" * 500_000

        def get_text_range(self, index: int = 0, count: int = -1) -> str:
            self.range_args = (index, count)
            return "A" * count

    tp = _HugeTextPage()
    out = pdf_extract.extract_page_text_pypdfium2(None, tp, max_chars=100)
    assert out == "A" * 100
    assert tp.bounded_called is False
    assert tp.range_args == (0, 100)

    yielded = 0

    class _ManyObjectsPage:
        def get_objects(self, *, filter=None, textpage=None):
            nonlocal yielded
            del filter, textpage
            for _ in range(10_000):
                yielded += 1
                yield object()

    assert pdf_extract.stacked_text_object_lines(_ManyObjectsPage(), None) is None
    assert yielded == 257


def test_cite_open_size_cap_regex_linearity_and_spacing_diacritics(
    workspace: Path, monkeypatch
) -> None:
    """_load_pdf_pages enforces size cap before read_bytes, regexes stay linear, and diacritics compose."""
    import time

    module = "DOS1001AA"
    seq = open_sequence(module)
    folder = uploads_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)
    huge_pdf = folder / "huge.pdf"
    huge_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    import os

    import pytest

    from essay_writer.citations import pdf_cache

    real_fstat = os.fstat
    real_os_read = os.read
    huge_inode = os.stat(huge_pdf).st_ino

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
            raise AssertionError("os.read must not be called for over-cap PDF")
        return real_os_read(fd, n)

    monkeypatch.setattr(os, "fstat", fake_fstat)
    monkeypatch.setattr(os, "read", guard_os_read)
    with pytest.raises(OSError, match="exceeds the maximum readable PDF size"):
        pdf_cache._extract_and_record_pdf_pages(
            huge_pdf,
            seq,
            [],
            stamp=None,
            record_gaps=False,
        )
    opened = cite_open.open_for_citation(huge_pdf, seq)
    assert opened.text == ""
    assert opened.unquoted is True

    # Symlinked page-images directory is refused.
    monkeypatch.undo()
    small_pdf = folder / "small.pdf"
    small_pdf.write_bytes(_standard_pages_pdf([["Smith, J. (2022) Title", "Body."]]))
    outside = workspace / "outside-img"
    outside.mkdir()
    page_images_dir = work_dir(seq) / "page-images"
    page_images_dir.parent.mkdir(parents=True, exist_ok=True)
    page_images_dir.symlink_to(outside, target_is_directory=True)
    refused = essay_originals(
        seq, action="page_image", locator=f"uploads/{module}/small.pdf", page=1
    )
    assert refused["ok"] is False
    assert refused["refused"] == "files"
    assert list(outside.iterdir()) == []

    # Adversarial multi-hundred-KB payloads stay linear for _CITE, _NARRATIVE_PAGE, _BRACKET_WITH_YEAR.
    cap_words = "Aa " * 80_000
    bracket_payload = "(" + "2020 " * 80_000
    started = time.perf_counter()
    assert list(pdf_metadata.CITE_RE.finditer(cap_words)) == []
    assert list(citation_grounding.NARRATIVE_PAGE_RE.finditer(cap_words)) == []
    assert list(citation_grounding.BRACKET_WITH_YEAR_RE.finditer(bracket_payload)) == []
    assert time.perf_counter() - started < 0.5

    # Expanded spacing diacritics compose acute, cedilla, caron, and grave.
    assert pdf_extract.normalize_page_text("R\u00b4obert") == "R\u00f3bert"
    assert pdf_extract.normalize_page_text("Fran\u00b8cois") == "Fran\u00e7ois"
    assert pdf_extract.normalize_page_text("Dvo\u02c7r\u00b4ak") == "Dvo\u0159\u00e1k"
    assert pdf_extract.normalize_page_text("d\u0060ej\u0060a") == "d\u00e8j\u00e0"
