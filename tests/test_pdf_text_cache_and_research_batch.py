"""Regression tests for PDF text caching, author reconciliation, and batched 4b research."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from helpers import (
    CLARIFY_OPEN,
    TOPIC,
    open_sequence,
    store_confirmed_question,
    unquoted_exact,
    write_upload,
)

from essay_writer.citations import cite_open, pdf_cache, pdf_extract, pdf_gaps
from essay_writer.citations.cite_open import read_gathered_text
from essay_writer.citations.not_in_sources import gather_source
from essay_writer.citations.pdf_cache import cached_pdf_text_path
from essay_writer.research.research import essay_research_full
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.paths import essay_dir, work_dir


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_pages(pages: list[str]) -> bytes:
    """Build a minimal multi-page PDF with one content stream per page."""
    chunks = [b"%PDF-1.4\n", b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"]
    page_ids: list[int] = []
    next_id = 3
    body_objs: list[bytes] = []
    for page_text in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        lines = [line for line in page_text.splitlines() if line]
        ops = " ".join(f"({_escape(line)}) Tj" for line in lines)
        stream = f"BT /F1 12 Tf 72 720 Td {ops} ET".encode("latin-1", errors="ignore")
        content = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        body_objs.append(f"{content_id} 0 obj\n".encode() + content + b"\nendobj\n")
        body_objs.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R >>\nendobj\n".encode()
        )
    kids = " ".join(f"{pid} 0 R" for pid in page_ids).encode()
    chunks.append(
        b"2 0 obj\n<< /Type /Pages /Kids ["
        + kids
        + b"] /Count "
        + str(len(page_ids)).encode()
        + b" >>\nendobj\n"
    )
    chunks.extend(body_objs)
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


def _write_pdf(workspace: Path, module: str, name: str, pages: list[str]) -> Path:
    folder = workspace / "uploads" / module
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(_pdf_pages(pages))
    return path


def _plant_search_results(seq: str, payload: dict) -> None:
    path = work_dir(seq) / "search-results.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 1. PDF cache


def test_pdf_text_cache_writes_outside_uploads_refreshes_and_matches_read(workspace, monkeypatch):
    module = "CAC1001AA"
    seq = open_sequence(module)
    first_sentence = "The Strait handles a large share of seaborne crude flows."
    pdf_path = _write_pdf(
        workspace,
        module,
        "corridor.pdf",
        [
            f"{first_sentence}\nSmith, J. (2020) Chokepoints and crude\n32",
            "Regional rerouting raises freight costs.\n33",
        ],
    )
    write_upload(workspace, essay_id=module, name="notes.md", text="Plain markdown note.\n")

    calls = 0
    real_extract_pages = pdf_extract.extract_pdf_pages

    def counting_extract_pages(data: bytes) -> list[str]:
        nonlocal calls
        calls += 1
        return real_extract_pages(data)

    monkeypatch.setattr(pdf_extract, "extract_pdf_pages", counting_extract_pages)

    cached = cached_pdf_text_path(seq, pdf_path)
    assert cached is not None
    expected_path = work_dir(seq) / "extracted-text" / "corridor.txt"
    assert cached == expected_path
    assert cached.is_file()
    assert calls == 1

    # Cache must NEVER live inside uploads/.
    upload_names = sorted(p.name for p in (workspace / "uploads" / module).iterdir())
    assert upload_names == ["corridor.pdf", "notes.md"]

    cached_text = cached.read_text(encoding="utf-8")
    assert "--- Page 1 ---" in cached_text
    assert "--- Page 2 ---" in cached_text
    assert first_sentence in cached_text
    assert "Regional rerouting raises freight costs." in cached_text

    # Unchanged PDF must not be re-parsed, and read_gathered_text strips synthetic
    # page markers so sentence/quote/anti-copying checks match the opened PDF 1:1.
    plain_text = read_gathered_text(pdf_path, seq)
    assert "--- Page 1 ---" not in plain_text
    assert "--- Page 2 ---" not in plain_text
    assert plain_text.startswith(first_sentence)
    assert essay_originals(seq, "read", name="corridor.pdf", kind="upload")["text"] == plain_text
    assert cached_pdf_text_path(seq, pdf_path) == expected_path
    assert calls == 1
    assert first_sentence in unquoted_exact(first_sentence, [plain_text])
    opened = cite_open.open_for_citation(pdf_path, seq)
    assert plain_text == opened.text
    assert opened.printed_pages == ("32", "33")
    assert opened.year == "2020"
    assert opened.unquoted is False
    assert calls == 1

    # essay_files surfaces a safe relative extracted_text path for PDFs on sequences only.
    listed = essay_originals(seq, "list")
    assert listed["ok"] is True
    uploads_by_name = {item["name"]: item for item in listed["uploads"]}
    assert set(uploads_by_name) == {"corridor.pdf", "notes.md"}
    pdf_item = uploads_by_name["corridor.pdf"]
    assert (
        pdf_item["extracted_text"]
        == f"Essay-writer/{module}/versions/1/extracted-text/corridor.txt"
    )
    assert not pdf_item["extracted_text"].startswith("/")
    assert "/Users/" not in pdf_item["extracted_text"]
    assert "/Volumes/" not in pdf_item["extracted_text"]
    assert "extracted_text" not in uploads_by_name["notes.md"]
    assert calls == 1

    # Bare module listing does not write work-dir caches or leak host paths.
    module_list = essay_originals(module, "list")
    assert module_list["ok"] is True
    module_pdf = next(item for item in module_list["uploads"] if item["name"] == "corridor.pdf")
    assert "extracted_text" not in module_pdf

    # Updating the PDF invalidates and refreshes the cache.
    pdf_path.write_bytes(
        _pdf_pages(
            [
                "Smith, J. (2020) Chokepoints and crude\nUpdated throughput measurement.\n32",
            ]
        )
    )
    refreshed = cached_pdf_text_path(seq, pdf_path)
    assert refreshed == expected_path
    assert calls == 2
    refreshed_text = refreshed.read_text(encoding="utf-8")
    assert "--- Page 1 ---" in refreshed_text
    assert "Updated throughput measurement." in refreshed_text
    assert "Regional rerouting raises freight costs." not in refreshed_text
    refreshed_plain = read_gathered_text(pdf_path, seq)
    assert "--- Page 1 ---" not in refreshed_plain
    assert "Updated throughput measurement." in refreshed_plain
    assert "Regional rerouting raises freight costs." not in refreshed_plain
    assert cite_open.open_for_citation(pdf_path, seq).text == refreshed_plain
    assert calls == 2


def test_open_for_citation_reuses_cache_and_invalidates_on_gaps_or_pdf_change(
    workspace, monkeypatch
):
    module = "CAC1002AA"
    seq = open_sequence(module)
    marker = "MASKED-TAIL-SEGMENT"
    pdf_path = _write_pdf(
        workspace,
        module,
        "masked.pdf",
        [
            f"Smith, J. (2023) Corridor throughput\nVisible body line.\n{marker}\n12",
            "Second page body.\n13",
        ],
    )
    trailing_blank_path = _write_pdf(
        workspace,
        module,
        "trailing-blank.pdf",
        [
            "Jones, K. (2021) Trailing scan\nReadable first page.\n4",
            "",
        ],
    )
    leading_blank_path = _write_pdf(
        workspace,
        module,
        "leading-blank.pdf",
        [
            "",
            "Lee, C. (2019) Second page cite\nReadable second page.\n9",
        ],
    )

    calls = 0
    real_extract_pages = pdf_extract.extract_pdf_pages

    def counting_extract_pages(data: bytes) -> list[str]:
        nonlocal calls
        calls += 1
        return real_extract_pages(data)

    monkeypatch.setattr(pdf_extract, "extract_pdf_pages", counting_extract_pages)

    # First open populates extracted-text/ cache; second open and read_gathered_text hit cache.
    first = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 1
    assert marker in first.text
    assert first.unquoted is False
    assert first.year == "2023"
    assert first.printed_pages == ("12", "13")
    assert (work_dir(seq) / "extracted-text" / "masked.txt").is_file()

    second = cite_open.open_for_citation(pdf_path, seq)
    assert second == first
    assert read_gathered_text(pdf_path, seq) == first.text
    assert calls == 1

    # Adding a byte-mask gap in pdf-read-gaps.json invalidates the cache automatically.
    raw_bytes = pdf_path.read_bytes()
    offset = raw_bytes.find(marker.encode("ascii"))
    assert offset > 0
    gaps_path = pdf_gaps.record_read_gaps(
        pdf_path.parent,
        [
            {
                "source": "masked.pdf",
                "part": 2,
                "reason": "read past 20MB is not a separate readable PDF",
                "bytes_on_machine": True,
                "offset": offset,
                "length": len(marker),
            }
        ],
    )
    assert gaps_path is not None

    masked = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 2
    assert "Visible body line." in masked.text
    assert marker not in masked.text
    assert masked.unquoted is True
    assert cite_open.open_for_citation(pdf_path, seq) == masked
    assert read_gathered_text(pdf_path, seq) == masked.text
    assert calls == 2

    # Removing pdf-read-gaps.json invalidates the cache again and restores full text.
    gaps_path.unlink()
    restored = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 3
    assert restored == first
    assert calls == 3

    # Updating PDF bytes invalidates the cache for open_for_citation.
    pdf_path.write_bytes(
        _pdf_pages(
            [
                "Smith, J. (2024) Corridor throughput\nRevised measurement.\n22",
            ]
        )
    )
    updated = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 4
    assert "Revised measurement." in updated.text
    assert updated.year == "2024"
    assert updated.printed_pages == ("22",)
    assert cite_open.open_for_citation(pdf_path, seq) == updated
    assert calls == 4

    # Blank pages (trailing or leading) preserve unquoted=True and first_page year on cache hits.
    t_first = cite_open.open_for_citation(trailing_blank_path, seq)
    assert calls == 5
    assert t_first.unquoted is True
    assert t_first.year == "2021"
    assert t_first.printed_pages == ("4",)
    t_second = cite_open.open_for_citation(trailing_blank_path, seq)
    assert t_second == t_first
    assert calls == 5

    l_first = cite_open.open_for_citation(leading_blank_path, seq)
    assert calls == 6
    assert l_first.unquoted is True
    assert l_first.year is None
    assert l_first.printed_pages == ("9",)
    l_second = cite_open.open_for_citation(leading_blank_path, seq)
    assert l_second == l_first
    assert calls == 6


# ---------------------------------------------------------------- 2. Author reconciliation


def test_verified_lookup_author_reconciles_initials_and_middle_names(workspace):
    module = "AUT2001AA"
    seq = open_sequence(module)

    pdf_mcdonald = _write_pdf(
        workspace,
        module,
        "mcdonald.pdf",
        ["Robert I. McDonald and Jane Doe (2020) Urban water risks.\ndoi:10.1000/urban-water\n12"],
    )
    pdf_smith = _write_pdf(
        workspace,
        module,
        "smith.pdf",
        ["J. Smith (2021) Port scheduling.\ndoi:10.1000/port-sched\n4"],
    )
    pdf_singh = _write_pdf(
        workspace,
        module,
        "singh.pdf",
        ["A. K. Singh (2022) Freight resilience.\ndoi:10.1000/freight-res\n8"],
    )
    pdf_accent = _write_pdf(
        workspace,
        module,
        "muller.pdf",
        ["J. M\u00fcller (2021) Alpine rail corridors.\ndoi:10.1000/alpine-rail\n5"],
    )
    pdf_doi_only = _write_pdf(
        workspace,
        module,
        "manual-upload.pdf",
        [
            "Robert I. McDonald and Jane Doe (2020) Urban water risks.\ndoi:10.1000/doi-only-match\n9"
        ],
    )
    del pdf_mcdonald, pdf_smith, pdf_singh, pdf_accent, pdf_doi_only

    _plant_search_results(
        seq,
        {
            "pdf_files": [
                {
                    "locator": f"uploads/{module}/mcdonald.pdf",
                    "author": "Robert Ian McDonald and Jane Doe",
                    "year": "2020",
                    "title": "Urban water risks",
                    "doi": "10.1000/urban-water",
                },
                {
                    "locator": f"uploads/{module}/smith.pdf",
                    "author": "John Smith",
                    "year": "2021",
                    "title": "Port scheduling",
                    "doi": "10.1000/port-sched",
                },
                {
                    "locator": f"uploads/{module}/singh.pdf",
                    "author": "Amit Kumar Singh",
                    "year": "2022",
                    "title": "Freight resilience",
                    "doi": "10.1000/freight-res",
                },
                {
                    "locator": f"uploads/{module}/muller.pdf",
                    "author": "Johann M\u00fcller",
                    "year": "2021",
                    "title": "Alpine rail corridors",
                    "doi": "10.1000/alpine-rail",
                },
            ],
            "abstract_files": [
                {
                    "locator": f"uploads/{module}/other-file.md",
                    "author": "Robert Ian McDonald and Jane Doe",
                    "year": "2020",
                    "title": "Urban water risks",
                    "doi": "10.1000/doi-only-match",
                }
            ],
        },
    )

    cases = [
        (
            "mcdonald.pdf",
            "Robert I. McDonald and Jane Doe",
            "10.1000/urban-water",
            "Robert Ian McDonald and Jane Doe",
        ),
        ("smith.pdf", "J. Smith", "10.1000/port-sched", "John Smith"),
        ("singh.pdf", "A. K. Singh", "10.1000/freight-res", "Amit Kumar Singh"),
        ("singh.pdf", "A.K. Singh", "10.1000/freight-res", "Amit Kumar Singh"),
        ("muller.pdf", "J. Mu\u0308ller", "10.1000/alpine-rail", "Johann M\u00fcller"),
        (
            "manual-upload.pdf",
            "Robert I. McDonald and Jane Doe",
            "10.1000/doi-only-match",
            "Robert Ian McDonald and Jane Doe",
        ),
    ]
    for filename, claimed_author, doi, expected_author in cases:
        kept, issues = gather_source(
            seq,
            {
                "id": f"src-{filename}",
                "origin": "upload",
                "locator": f"uploads/{module}/{filename}",
                "author": claimed_author,
                "doi": doi,
            },
            0,
        )
        assert issues == [], (filename, claimed_author, issues)
        assert kept is not None
        assert kept["author"] == expected_author
        assert kept["field_sources"]["author"] == "lookup"


def test_verified_lookup_author_strictly_refuses_mismatches_and_unmatched_works(workspace):
    module = "AUT2002AA"
    seq = open_sequence(module)
    _write_pdf(
        workspace,
        module,
        "mcdonald.pdf",
        ["Robert I. McDonald and Jane Doe (2020) Urban water risks.\ndoi:10.1000/urban-water\n12"],
    )
    _write_pdf(
        workspace,
        module,
        "smith.pdf",
        ["J. Smith (2021) Port scheduling.\ndoi:10.1000/port-sched\n4"],
    )
    _write_pdf(
        workspace,
        module,
        "unmatched.pdf",
        ["J. Smith (2021) Unlisted working paper.\n4"],
    )
    _plant_search_results(
        seq,
        {
            "pdf_files": [
                {
                    "locator": f"uploads/{module}/mcdonald.pdf",
                    "author": "Robert Ian McDonald and Jane Doe",
                    "year": "2020",
                    "title": "Urban water risks",
                    "doi": "10.1000/urban-water",
                },
                {
                    "locator": f"uploads/{module}/smith.pdf",
                    "author": "John Smith",
                    "year": "2021",
                    "title": "Port scheduling",
                    "doi": "10.1000/port-sched",
                },
            ]
        },
    )

    refusals = [
        # Wrong surname
        ("smith.pdf", "J. Jones", "10.1000/port-sched"),
        # Wrong initial
        ("smith.pdf", "M. Smith", "10.1000/port-sched"),
        # Different full first name with same initial
        ("smith.pdf", "James Smith", "10.1000/port-sched"),
        # Wrong middle initial
        ("mcdonald.pdf", "Robert X. McDonald and Jane Doe", "10.1000/urban-water"),
        # Different author count (missing co-author)
        ("mcdonald.pdf", "Robert I. McDonald", "10.1000/urban-water"),
        # Different author count (extra co-author)
        ("smith.pdf", "J. Smith and K. Lee", "10.1000/port-sched"),
        # Reordered authors
        ("mcdonald.pdf", "Jane Doe and Robert I. McDonald", "10.1000/urban-water"),
        # Unmatched work with unprinted expanded name
        ("unmatched.pdf", "John Smith", None),
        # Unmatched work trying to hijack another work's DOI not printed in file
        ("unmatched.pdf", "John Smith", "10.1000/port-sched"),
    ]
    for filename, claimed_author, doi in refusals:
        raw: dict[str, object] = {
            "id": "src-bad",
            "origin": "upload",
            "locator": f"uploads/{module}/{filename}",
            "author": claimed_author,
        }
        if doi is not None:
            raw["doi"] = doi
        kept, issues = gather_source(seq, raw, 0)
        assert kept is None, (filename, claimed_author, doi)
        assert issues, (filename, claimed_author, doi)
        assert any(item["code"] == "not-in-sources" for item in issues)


# ---------------------------------------------------------------- 3. Batched Stage 4b validation


def test_research_full_batches_all_validation_issue_classes_in_one_refusal(workspace):
    module = "BAT3001AA"
    brief_folder = essay_dir(module)
    brief_folder.mkdir(parents=True, exist_ok=True)
    (brief_folder / "brief.md").write_text(
        "Genre: essay\nQuestion: How do maritime chokepoints constrain tanker flows?\n",
        encoding="utf-8",
    )
    seq = open_sequence(module)

    _write_pdf(
        workspace,
        module,
        "tied.pdf",
        ["Smith, J. (2020) Maritime chokepoints.\nChokepoints constrain tanker flows.\n14"],
    )
    _write_pdf(
        workspace,
        module,
        "untied.pdf",
        ["Adey, P. (2021) Enrolment forms.\nThe office counted enrolment forms.\n7"],
    )
    _plant_search_results(
        seq,
        {
            "pdf_files": [
                {
                    "locator": f"uploads/{module}/tied.pdf",
                    "author": "John Smith",
                    "year": "2020",
                    "title": "Maritime chokepoints",
                    "doi": "10.1000/chokepoints",
                }
            ]
        },
    )

    # Case A: gathered-set ask-tie failure + review unverified quote + review unprinted page.
    rows_clean_meta = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/tied.pdf",
            "author": "John Smith",
            "year": "2020",
            "title": "Maritime chokepoints",
            "doi": "10.1000/chokepoints",
        },
        {
            "id": "src-2",
            "origin": "upload",
            "locator": f"uploads/{module}/untied.pdf",
            "author": "Adey, P.",
            "year": "2021",
            "title": "Enrolment forms",
        },
    ]
    bad_reviews = [
        {
            "paper_id": "src-1",
            "markdown": (
                'Smith argues this point: "Fabricated quote not in PDF." See p. 99 for details.'
            ),
        },
        {
            "paper_id": "src-2",
            "markdown": 'Adey states "The office counted enrolment forms." (p. 7).',
        },
    ]
    refused = essay_research_full(
        seq,
        TOPIC,
        "preview",
        rows_clean_meta,
        clarify_context=CLARIFY_OPEN,
        reviews=bad_reviews,
    )
    assert refused["ok"] is False
    assert refused["wrote"] is False
    codes = {item["code"] for item in refused["issues"]}
    reasons = [item["reason"] for item in refused["issues"]]
    assert "gathered-set" in codes
    assert "not-in-sources" in codes
    assert any("assignment ask" in reason for reason in reasons)
    assert any("not an exact span" in reason for reason in reasons)
    assert any("page 99 is not printed" in reason for reason in reasons)
    assert refused["reason"] == refused["issues"][0]["reason"]
    assert refused["refused"] == refused["issues"][0]["code"]

    # Case B: lookup author mismatch + ask-tie failure + review quote/page failure all together.
    rows_with_lookup_mismatch = [
        {
            **rows_clean_meta[0],
            "author": "M. Smith",
        },
        rows_clean_meta[1],
    ]
    refused_all = essay_research_full(
        seq,
        TOPIC,
        "preview",
        rows_with_lookup_mismatch,
        clarify_context=CLARIFY_OPEN,
        reviews=bad_reviews,
    )
    assert refused_all["ok"] is False
    all_reasons = [item["reason"] for item in refused_all["issues"]]
    assert any("does not match the looked-up value" in reason for reason in all_reasons)
    assert any("assignment ask" in reason for reason in all_reasons)
    assert any("not an exact span" in reason for reason in all_reasons)
    assert any("page 99 is not printed" in reason for reason in all_reasons)
    assert refused_all["reason"] == refused_all["issues"][0]["reason"]


# ---------------------------------------------------------------- 4. Preview-payload reuse on save


def test_research_full_save_reuses_preview_payload_and_guards_fingerprint(workspace):
    module = "SAV4001AA"
    seq = open_sequence(module)
    store_confirmed_question(seq, "How do chokepoints constrain flows?")
    pdf_path = _write_pdf(
        workspace,
        module,
        "smith.pdf",
        ["Smith, J. (2020) Chokepoints and crude.\nThe Strait handles a large share of flows.\n14"],
    )
    rows = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "quote": "The Strait handles a large share of flows.",
        }
    ]
    claims = [
        {
            "source_id": "src-1",
            "quote": "The Strait handles a large share of flows.",
            "page": "14",
        }
    ]
    reviews = [
        {
            "paper_id": "src-1",
            "markdown": (
                'Smith (2020) reports "The Strait handles a large share of flows." (p. 14).'
            ),
        }
    ]

    preview = essay_research_full(
        seq,
        TOPIC,
        "preview",
        rows,
        claims=claims,
        clarify_context=CLARIFY_OPEN,
        reviews=reviews,
    )
    assert preview["ok"] is True, preview
    fp = preview["previewFingerprint"]
    assert isinstance(fp, str) and len(fp) == 64

    # Mismatched previewFingerprint must be refused.
    wrong_fp = essay_research_full(seq, TOPIC, "save", previewFingerprint="0" * 64)
    assert wrong_fp["ok"] is False
    assert wrong_fp["refused"] == "preview"
    assert wrong_fp["stored"] is False

    # Different topic with the valid previewFingerprint must be refused.
    wrong_topic = essay_research_full(seq, "Different topic", "save", previewFingerprint=fp)
    assert wrong_topic["ok"] is False
    assert wrong_topic["refused"] == "preview"
    assert wrong_topic["stored"] is False

    # Valid previewFingerprint with omitted sources/claims/reviews/clarify_context succeeds.
    saved = essay_research_full(seq, TOPIC, "save", previewFingerprint=fp)
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    with zipfile.ZipFile(work_dir(seq) / "output" / "critical-reviews.zip") as archive:
        assert archive.namelist() == ["src-1.docx"]

    # Replaying the already-consumed previewFingerprint must be refused.
    replay = essay_research_full(seq, TOPIC, "save", previewFingerprint=fp)
    assert replay["ok"] is False
    assert replay["refused"] == "preview"
    assert replay["stored"] is False

    # A new preview invalidated by a changed PDF on disk must be refused on save.
    preview2 = essay_research_full(
        seq,
        TOPIC,
        "preview",
        rows,
        claims=claims,
        clarify_context=CLARIFY_OPEN,
        reviews=reviews,
    )
    assert preview2["ok"] is True, preview2
    pdf_path.write_bytes(
        _pdf_pages(
            [
                "Smith, J. (2020) Chokepoints and crude.\n"
                "The Strait handles a large share of flows.\n"
                "Edited after preview.\n14"
            ]
        )
    )
    stale = essay_research_full(
        seq,
        TOPIC,
        "save",
        previewFingerprint=preview2["previewFingerprint"],
    )
    assert stale["ok"] is False
    assert stale["refused"] == "preview"
    assert stale["stored"] is False
    assert "changed" in stale["reason"].casefold()

    # Passing full arguments on save remains backward compatible.
    pdf_path.write_bytes(
        _pdf_pages(
            [
                "Smith, J. (2020) Chokepoints and crude.\n"
                "The Strait handles a large share of flows.\n14"
            ]
        )
    )
    preview3 = essay_research_full(
        seq,
        TOPIC,
        "preview",
        rows,
        claims=claims,
        clarify_context=CLARIFY_OPEN,
        reviews=reviews,
    )
    assert preview3["ok"] is True, preview3
    saved_full_args = essay_research_full(
        seq,
        TOPIC,
        "save",
        rows,
        claims=claims,
        clarify_context=CLARIFY_OPEN,
        reviews=reviews,
        previewFingerprint=preview3["previewFingerprint"],
    )
    assert saved_full_args["ok"] is True, saved_full_args
    assert saved_full_args["stored"] is True


def test_pdf_cache_handles_embedded_huge_page_marker_without_oom(workspace, monkeypatch):
    module = "OOM1001AA"
    seq = open_sequence(module)
    pdf_path = _write_pdf(
        workspace,
        module,
        "marker-bomb.pdf",
        [
            "Smith, J. (2023) Marker resilience\n--- Page 1000000000 ---\n--- Page 2 ---\nPage one body.",
            "Real second page body.\n14",
        ],
    )

    calls = 0
    real_extract = pdf_extract.extract_pdf_pages

    def counting_extract(data: bytes) -> list[str]:
        nonlocal calls
        calls += 1
        return real_extract(data)

    monkeypatch.setattr(pdf_extract, "extract_pdf_pages", counting_extract)

    first = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 1
    assert "--- Page 1000000000 ---" in first.text
    assert "Real second page body." in first.text

    meta_path = work_dir(seq) / "extracted-text" / ".marker-bomb.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["page_count"] == 2
    assert isinstance(meta.get("page_lengths"), list)
    assert len(meta["page_lengths"]) == 2

    # Second open hits deterministic page_lengths slice without OOM or corrupting pages.
    second = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 1
    assert second == first

    # Legacy parser rejects out-of-range markers and caps total at MAX_PDF_PAGES.
    legacy = pdf_cache.parse_cached_pdf_pages(
        "--- Page 1 ---\nHello\n--- Page 1000000000 ---\nWorld\n--- Page 0 ---\nTail",
        page_count=999_999,
    )
    assert len(legacy) == pdf_extract.MAX_PDF_PAGES
    assert "--- Page 1000000000 ---" in legacy[0]

    # Meta with out-of-bounds page_count forces cache miss (re-extraction), not OOM.
    meta["page_count"] = pdf_extract.MAX_PDF_PAGES + 5
    meta_path.write_text(json.dumps(meta) + "\n", encoding="utf-8")
    third = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 2
    assert third == first

    # Oversized cache file is rejected before read_text.
    cache_path = work_dir(seq) / "extracted-text" / "marker-bomb.txt"
    real_stat = Path.stat
    real_read_text = Path.read_text

    def fake_stat(self: Path, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self == cache_path:
            return type(
                "FakeStat",
                (),
                {
                    "st_size": pdf_extract.MAX_DOC_TEXT_CHARS * 4 + 65_537,
                    "st_mtime_ns": st.st_mtime_ns,
                    "st_mode": st.st_mode,
                },
            )()
        return st

    def guard_read_text(self: Path, *args, **kwargs):
        if self == cache_path:
            raise AssertionError("cache_path.read_text must not be called when over size cap")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fake_stat)
    monkeypatch.setattr(Path, "read_text", guard_read_text)
    fourth = cite_open.open_for_citation(pdf_path, seq)
    assert calls == 3
    assert fourth == first


def test_pdf_cache_rejects_symlinked_extracted_text_dir(workspace):
    module = "SYM1001AA"
    seq = open_sequence(module)
    pdf_path = _write_pdf(workspace, module, "linked.pdf", ["Smith, J. (2022) Title\nBody.\n5"])
    outside = workspace / "outside-cache"
    outside.mkdir()
    extracted_dir = work_dir(seq) / "extracted-text"
    extracted_dir.parent.mkdir(parents=True, exist_ok=True)
    extracted_dir.symlink_to(outside, target_is_directory=True)

    assert cached_pdf_text_path(seq, pdf_path) is None
    assert list(outside.iterdir()) == []
    opened = cite_open.open_for_citation(pdf_path, seq)
    assert "Body." in opened.text
    assert list(outside.iterdir()) == []


def test_pdf_cache_extract_refuses_symlink_pdf_target(workspace):
    import pytest

    from essay_writer.citations import pdf_cache

    module = "SYM1002AA"
    seq = open_sequence(module)
    real_pdf = _write_pdf(workspace, module, "real.pdf", ["Smith, J. (2022) Title\nReal body.\n5"])
    sym_pdf = real_pdf.with_name("sym_target.pdf")
    sym_pdf.symlink_to(real_pdf)

    with pytest.raises(OSError, match="symlink"):
        pdf_cache._extract_and_record_pdf_pages(
            sym_pdf,
            seq,
            [],
            stamp=None,
            record_gaps=False,
        )
