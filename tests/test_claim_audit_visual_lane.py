"""Visual-lane multimodal grounding, PDF slicing, cite_open security, and routing tests."""

from __future__ import annotations

import json
import stat
import sys
import urllib.parse
from pathlib import Path
from typing import Any, ClassVar

import pytest

from essay_writer.decisions import audit_cache, claim_audit
from essay_writer.research import safe_url
from tests._decision_audit_helpers import (
    _build_four_criteria_contract,
    _build_manuscript,
    _fake_gem_key,
    _fake_or_key,
    _no_floats_anywhere,
    _resp,
    _stub_openrouter_decision_url,
)


def _make_rich_visual_pdf(
    *,
    include_secret_metadata: bool = True,
    annotate_page2: bool = False,
) -> bytes:
    """Build a 3-page PDF: p.10 text-only, p.11 large raster image (>0.25 area), p.12 vector chart (+optional annot)."""
    objs: list[bytes] = []
    if include_secret_metadata:
        objs.append(b"<< /Type /Catalog /Pages 2 0 R /Metadata 12 0 R >>")
    else:
        objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3 >>")
    objs.append(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 6 0 R >> >> /Contents 7 0 R >>"
    )
    objs.append(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 6 0 R >> /XObject << /Im0 10 0 R >> >> /Contents 8 0 R >>"
    )
    annot_clause = b" /Annots [13 0 R]" if annotate_page2 else b""
    objs.append(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 6 0 R >> >> /Contents 9 0 R" + annot_clause + b" >>"
    )
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    p0_stream = (
        b"BT /F1 12 Tf 72 720 Td (10) Tj 0 -20 Td "
        b"(Congestion pricing across central bus corridors produced statistically robust ) Tj 0 -16 Td "
        b"(improvements in peak headway reliability across twelve metropolitan routes over five years.) Tj ET"
    )
    objs.append(
        f"<< /Length {len(p0_stream)} >>\nstream\n".encode("ascii") + p0_stream + b"\nendstream"
    )
    p1_stream = (
        b"BT /F1 12 Tf 72 720 Td (11) Tj 0 -20 Td "
        b"(This page has dense prose exceeding one hundred and fifty characters discussing ) Tj 0 -16 Td "
        b"(bus reliability trends and transit headway variance alongside a large embedded plot.) Tj ET\n"
        b"q 350 0 0 420 72 100 cm /Im0 Do Q"
    )
    objs.append(
        f"<< /Length {len(p1_stream)} >>\nstream\n".encode("ascii") + p1_stream + b"\nendstream"
    )
    p2_stream = (
        b"BT /F1 12 Tf 72 720 Td (12) Tj 0 -20 Td "
        b"(Figure 3 summarizes vector route speed comparisons across every metropolitan zone ) Tj 0 -16 Td "
        b"(with dense accompanying methodology commentary exceeding one hundred and sixty chars.) Tj ET\n"
        b"0.2 0.4 0.8 rg 72 200 200 160 re f"
    )
    objs.append(
        f"<< /Length {len(p2_stream)} >>\nstream\n".encode("ascii") + p2_stream + b"\nendstream"
    )
    img_raw = b"\xff\x00\x00\x00\xff\x00\x00\x00\xff\xff\xff\x00"
    objs.append(
        b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 "
        b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Length 12 >>\nstream\n"
        + img_raw
        + b"\nendstream"
    )
    objs.append(
        b"<< /Author (SecretPdfAuthorName) /Title (SecretPdfDocTitle) /Subject (PrivateReviewNotes) >>"
    )
    xmp = b"<x:xmpmeta>SecretXmpPayloadToken</x:xmpmeta>"
    objs.append(
        f"<< /Type /Metadata /Subtype /XML /Length {len(xmp)} >>\nstream\n".encode("ascii")
        + xmp
        + b"\nendstream"
    )
    objs.append(
        b"<< /Type /Annot /Subtype /Text /Rect [100 600 120 620] "
        b"/Contents (HIDDEN-REVIEW-COMMENT-DO-NOT-LEAK) >>"
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    info_ref = b" /Info 11 0 R" if include_secret_metadata else b""
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R".encode("ascii")
        + info_ref
        + f" >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _make_single_page_pdf_variant(
    *,
    with_freetext_ap: bool = False,
    with_page_metadata: bool = False,
    with_image_xobject_metadata: bool = False,
    with_piece_info: bool = False,
    with_page_aa_js: bool = False,
    with_obj_stm: bool = False,
    incompressible_image_bytes: int = 0,
    raw_image_stream_payload: bytes | None = None,
) -> bytes:
    """Build a minimal valid 1-page PDF with configurable security test features."""
    import random
    import zlib

    objs: list[bytes] = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")

    extra_page_entries: list[bytes] = []
    extra_resource_entries: list[bytes] = []
    xobj_entries: list[bytes] = []
    content_extra = b""

    objs.append(b"")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objs.append(b"")

    def _add(obj_bytes: bytes) -> int:
        objs.append(obj_bytes)
        return len(objs)

    if with_freetext_ap:
        ap_id = _add(
            b"<< /Type /XObject /Subtype /Form /BBox [0 0 200 50] /Length 26 >>\n"
            b"stream\n1 0 0 rg 0 0 200 50 re f\nendstream"
        )
        annot_id = _add(
            f"<< /Type /Annot /Subtype /FreeText /Rect [100 500 300 550] "
            f"/Contents (VISIBLE-FREE-TEXT-SECRET) /AP << /N {ap_id} 0 R >> >>".encode("ascii")
        )
        extra_page_entries.append(f"/Annots [{annot_id} 0 R]".encode("ascii"))

    if with_page_metadata:
        meta_stream = b"<x:xmpmeta>PAGE-LEVEL-SECRET-XMP</x:xmpmeta>"
        meta_id = _add(
            f"<< /Type /Metadata /Subtype /XML /Length {len(meta_stream)} >>\nstream\n".encode(
                "ascii"
            )
            + meta_stream
            + b"\nendstream"
        )
        extra_page_entries.append(f"/Metadata {meta_id} 0 R".encode("ascii"))

    if (
        with_image_xobject_metadata
        or incompressible_image_bytes > 0
        or raw_image_stream_payload is not None
    ):
        img_meta_clause = b""
        if with_image_xobject_metadata:
            imeta = b"<x:xmpmeta>IMAGE-XOBJ-SECRET-XMP</x:xmpmeta>"
            imeta_id = _add(
                f"<< /Type /Metadata /Subtype /XML /Length {len(imeta)} >>\nstream\n".encode(
                    "ascii"
                )
                + imeta
                + b"\nendstream"
            )
            img_meta_clause = f" /Metadata {imeta_id} 0 R".encode("ascii")
        filter_clause = ""
        if raw_image_stream_payload is not None:
            pad = (-len(raw_image_stream_payload)) % 3
            padded_rgb = raw_image_stream_payload + (b"\x00" * pad)
            w, h = max(1, len(padded_rgb) // 3), 1
            # Stored (level=0) FlateDecode keeps raw payload bytes verbatim after PDFium save.
            img_raw = zlib.compress(padded_rgb, level=0)
            filter_clause = " /Filter /FlateDecode"
        elif incompressible_image_bytes > 0:
            w, h = 200, max(1, incompressible_image_bytes // 600)
            img_raw = random.Random(0).randbytes(w * h * 3)  # noqa: S311 - deterministic test fixture
        else:
            w, h = 2, 2
            img_raw = b"\xff\x00\x00\x00\xff\x00\x00\x00\xff\xff\xff\x00"
        img_id = _add(
            f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8{filter_clause}"
            f"{img_meta_clause.decode('ascii')} "
            f"/Length {len(img_raw)} >>\nstream\n".encode("ascii")
            + img_raw
            + b"\nendstream"
        )
        xobj_entries.append(f"/Im0 {img_id} 0 R".encode("ascii"))
        content_extra = b"\nq 200 0 0 200 72 200 cm /Im0 Do Q"

    if with_piece_info:
        extra_page_entries.append(b"/PieceInfo << /Illustrator << /Private (SECRET-APP-DATA) >> >>")

    if with_page_aa_js:
        extra_page_entries.append(b"/AA << /O << /S /JavaScript /JS (app.alert('secret')) >> >>")

    if with_obj_stm:
        objstm_body = b"99 0 <</S /JavaScript /JS (app.alert('hidden'))>>"
        objstm_id = _add(
            f"<< /Type /ObjStm /N 1 /First 5 /Length {len(objstm_body)} >>\nstream\n".encode(
                "ascii"
            )
            + objstm_body
            + b"\nendstream"
        )
        extra_resource_entries.append(f"/CustomObj {objstm_id} 0 R".encode("ascii"))

    res_xobj = (b" /XObject << " + b" ".join(xobj_entries) + b" >>") if xobj_entries else b""
    res_extra = (b" " + b" ".join(extra_resource_entries)) if extra_resource_entries else b""
    extra_clause = (b" " + b" ".join(extra_page_entries)) if extra_page_entries else b""
    objs[2] = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >>"
        + res_xobj
        + res_extra
        + b" >> /Contents 5 0 R"
        + extra_clause
        + b" >>"
    )
    stream_body = (
        b"BT /F1 12 Tf 72 720 Td (10) Tj 0 -20 Td (Figure 1 summary) Tj ET" + content_extra
    )
    objs[4] = (
        f"<< /Length {len(stream_body)} >>\nstream\n".encode("ascii") + stream_body + b"\nendstream"
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def test_cite_open_page_index_map_and_in_memory_png_render_zero_disk_writes(
    workspace: Path,
    tmp_path: Path,
) -> None:
    from helpers import make_standard_pdf

    from essay_writer.citations import cite_open, pdf_visual
    from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord
    from essay_writer.engine.evidence_verify import load_verified_pdf_page_index_maps
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9601-1"
    seq_folder = work_dir(seq_id)
    seq_folder.mkdir(parents=True, exist_ok=True)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    pdf_bytes = make_standard_pdf(
        [
            [
                "10",
                "Congestion pricing across central bus corridors produced statistically robust "
                "improvements in peak headway reliability across twelve metropolitan routes.",
            ],
            [
                "11",
                "Figure 2: Bus speed chart",
            ],
        ]
    )
    pdf_path = sources_dir / "scanned-chart.pdf"
    pdf_path.write_bytes(pdf_bytes)
    txt_path = sources_dir / "notes.txt"
    txt_path.write_text("Plain text source notes.", encoding="utf-8")

    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(pdf_bytes)
    symlink_pdf = sources_dir / "escape.pdf"
    symlink_pdf.symlink_to(outside_pdf)

    tampered_pdf = sources_dir / "tampered.pdf"
    tampered_pdf.write_bytes(pdf_bytes)

    before_entries = {p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")}

    idx_map, _total_pages = cite_open.extract_printed_page_index_map_and_total(
        pdf_path, essay_id=seq_id
    )
    assert "10" in idx_map and "11" in idx_map
    p10_idx, p10_chars = idx_map["10"]
    p11_idx, p11_chars = idx_map["11"]
    assert p10_idx == 0 and p10_chars >= 100
    assert p11_idx == 1 and p11_chars < 100

    assert cite_open.extract_printed_page_index_map_and_total(symlink_pdf, essay_id=seq_id) == (
        {},
        0,
    )
    assert cite_open.extract_printed_page_index_map_and_total(txt_path, essay_id=seq_id) == (
        {},
        0,
    )
    assert cite_open.extract_printed_page_index_map_and_total(outside_pdf, essay_id=seq_id) == (
        {},
        0,
    )

    png_bytes = pdf_visual.render_pdf_page_png_bytes(pdf_path, 1, essay_id=seq_id)
    assert png_bytes is not None
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png_bytes and b"IDAT" in png_bytes and b"IEND" in png_bytes
    assert b"%PDF-" not in png_bytes
    assert len(png_bytes) <= 1_200_000

    assert (
        pdf_visual.render_pdf_page_png_bytes(pdf_path, 1, essay_id=seq_id, max_png_bytes=32) is None
    )
    assert pdf_visual.render_pdf_page_png_bytes(pdf_path, -1, essay_id=seq_id) is None
    assert pdf_visual.render_pdf_page_png_bytes(pdf_path, 99, essay_id=seq_id) is None
    assert pdf_visual.render_pdf_page_png_bytes(pdf_path, True, essay_id=seq_id) is None  # type: ignore[arg-type]
    assert pdf_visual.render_pdf_page_png_bytes(symlink_pdf, 0, essay_id=seq_id) is None
    assert pdf_visual.render_pdf_page_png_bytes(txt_path, 0, essay_id=seq_id) is None
    assert pdf_visual.render_pdf_page_png_bytes(outside_pdf, 0, essay_id=seq_id) is None

    good_sha = file_sha256(pdf_path)
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Verified Scanned Chart Paper",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/scanned-chart.pdf",
                file_sha256=good_sha,
                printed_pages=("10", "11"),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Retracted Paper",
                authors=("Jones, A.",),
                year="2023",
                locator="sources/scanned-chart.pdf",
                file_sha256=good_sha,
                printed_pages=("10", "11"),
                retracted=True,
            ),
            EvidenceRecord(
                source_id="S3",
                title="Missing Paper",
                authors=("Lee, K.",),
                year="2022",
                locator="sources/missing.pdf",
                file_sha256=good_sha,
            ),
            EvidenceRecord(
                source_id="S4",
                title="Symlinked Paper",
                authors=("Patel, R.",),
                year="2022",
                locator="sources/escape.pdf",
                file_sha256=good_sha,
            ),
            EvidenceRecord(
                source_id="S5",
                title="Non-PDF Source",
                authors=("Kim, D.",),
                year="2021",
                locator="sources/notes.txt",
                file_sha256=file_sha256(txt_path),
            ),
            EvidenceRecord(
                source_id="S6",
                title="SHA Tampered Paper",
                authors=("Brown, M.",),
                year="2024",
                locator="sources/tampered.pdf",
                file_sha256="0" * 64,
            ),
        )
    )
    pdf_paths, page_index_maps = load_verified_pdf_page_index_maps(
        seq_id, catalog, base_dir=seq_folder
    )
    assert set(pdf_paths.keys()) == {"S1"}
    assert set(page_index_maps.keys()) == {"S1"}
    assert page_index_maps["S1"]["11"][0] == 1
    assert page_index_maps["S1"]["11"][1] < 100

    after_entries = {p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")}
    assert after_entries == before_entries
    assert not (seq_folder / "page-images").exists()
    assert not (seq_folder / "extracted-text").exists()


def test_audit_draft_claims_multimodal_single_post_privacy_cache_and_short_circuits(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from helpers import make_standard_pdf

    from essay_writer.citations import pdf_visual
    from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.engine.evidence_verify import load_verified_pdf_page_index_maps
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9602-1"
    seq_folder = work_dir(seq_id)
    seq_folder.mkdir(parents=True, exist_ok=True)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    pdf_bytes = make_standard_pdf(
        [
            [
                "10",
                "Congestion pricing reduced average bus journey times across",
                "twelve metropolitan transit corridors during weekday peak",
                "periods with consistent statistical precision and reliability.",
            ],
            ["11", "Figure 1: Peak delay"],
            ["12", "Table 2: Route speeds"],
            ["13", "Figure 3: Fare revenue"],
            ["14", "Figure 4: Fleet reliability"],
        ]
    )
    pdf_path = sources_dir / "secret-student-upload-name.pdf"
    pdf_path.write_bytes(pdf_bytes)
    sha1 = file_sha256(pdf_path)

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Charts Study",
                authors=("SecretAuthorSurname, Jane",),
                year="2024",
                locator="sources/secret-student-upload-name.pdf",
                file_sha256=sha1,
                printed_pages=("10", "11", "12", "13", "14"),
            ),
        )
    )
    pdf_paths, idx_maps = load_verified_pdf_page_index_maps(seq_id, catalog, base_dir=seq_folder)
    assert set(idx_maps["S1"].keys()) == {"10", "11", "12", "13", "14"}
    assert idx_maps["S1"]["10"][1] >= 100
    for ptok in ("11", "12", "13", "14"):
        assert idx_maps["S1"][ptok][1] < 100

    high_sec = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown="Bus journeys shortened in peak hours [@S1, p. 10].",
    )
    high_ms = _build_manuscript(seq_id, (high_sec,), title="SECRET MANUSCRIPT TITLE")

    low_sec = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown=(
            "Figure 1 proves delays fell 40 percent for student@example.com in /Users/alice/private [@S1, p. 11]. "
            "A second sentence also cites the same chart [@S1, p. 11]. "
            "Table 2 shows route speeds doubled [@S1, p. 12]. "
            "Figure 3 shows fare revenue tripled [@S1, p. 13]. "
            "Figure 4 shows reliability quadrupled [@S1, p. 14]. "
            '"Figure 1: Peak delay" [@S1, p. 11].'
        ),
    )
    low_ms = _build_manuscript(seq_id, (low_sec,), title="SECRET MANUSCRIPT TITLE")

    render_calls: list[tuple[str, int]] = []
    real_extract = pdf_visual.extract_pdf_page_visual_attachment

    def spy_extract(
        path: Path, page_index: int, *, essay_id: str | None = None, max_bytes: int = 1_200_000
    ) -> tuple[str, bytes] | None:
        render_calls.append((path.name, page_index))
        return real_extract(path, page_index, essay_id=essay_id, max_bytes=max_bytes)

    monkeypatch.setattr(claim_audit, "extract_pdf_page_visual_attachment", spy_extract)

    posted_bodies: list[dict[str, Any]] = []
    post_mode = {"status": 200}

    def fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        assert urllib.parse.urlparse(url).hostname in {
            "generativelanguage.googleapis.com",
            "aiplatform.googleapis.com",
            "oauth2.googleapis.com",
        }
        if urllib.parse.urlparse(url).hostname == "oauth2.googleapis.com":
            return _resp({"access_token": "tok-mm-cache-test", "expires_in": 3600})
        if post_mode["status"] == 429:
            return _resp({"error": "rate_limited"}, status=429)
        body = json.loads(kwargs["data"].decode("utf-8"))
        posted_bodies.append(body)
        qids = list(body["questions"].keys())
        answers: dict[str, Any] = {}
        for qid in qids:
            if qid == "prompt_injection_detected":
                answers[qid] = {"probability": 0.01}
            elif qid.endswith("_rev"):
                answers[qid] = {"probability": 0.88 if qid == "c02_rev" else 0.05}
            elif qid == "c01":
                answers[qid] = {
                    "choice": "contradicted",
                    "confidence": 0.92,
                    "probabilities": {
                        "contradicted": 0.92,
                        "extrapolatory": 0.05,
                        "supported": 0.03,
                    },
                }
            elif qid == "c03":
                answers[qid] = {
                    "choice": "extrapolatory",
                    "confidence": 0.81,
                    "probabilities": {
                        "extrapolatory": 0.81,
                        "supported": 0.14,
                        "contradicted": 0.05,
                    },
                }
            else:
                answers[qid] = {
                    "choice": "supported",
                    "confidence": 0.90,
                    "probabilities": {
                        "supported": 0.90,
                        "extrapolatory": 0.07,
                        "contradicted": 0.03,
                    },
                }
        return _resp({"answers": answers})

    _stub_openrouter_decision_url(monkeypatch, fake_open_url)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("mm-openrouter"))
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("MmAuditKey"))

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    assert (
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=seq_folder,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
        == {}
    )
    assert render_calls == [] and posted_bodies == []

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")
    assert (
        claim_audit.audit_draft_grounding(
            seq_id,
            high_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=seq_folder,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
        == {}
    )
    assert render_calls == [] and posted_bodies == []

    post_mode["status"] = 429
    outcomes_429: list[str] = []
    assert (
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=seq_folder,
            outcomes_out=outcomes_429,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
        == {}
    )
    assert "rate_limited" in outcomes_429
    assert not (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).exists()

    post_mode["status"] = 200
    render_calls.clear()
    posted_bodies.clear()
    verdicts = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=seq_folder,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    assert verdicts
    assert len(posted_bodies) == 1
    assert len(render_calls) == 3

    sent = posted_bodies[0]
    assert isinstance(sent["input"], list)
    assert sent["input"][0]["type"] == "text"
    doc_items = [part for part in sent["input"][1:] if part.get("type") == "document"]
    assert len(doc_items) == 3
    assert all(
        part["mime_type"] == "application/pdf" and part.get("resolution") == "high"
        for part in doc_items
    )

    text_blob = sent["input"][0]["text"]
    env = json.loads(text_blob)
    assert [img["image_id"] for img in env["images"]] == ["img01", "img02", "img03"]
    assert all(img["authors"] == ["SecretAuthorSurname"] for img in env["images"])
    assert "secret-student-upload-name" not in text_blob
    assert "Jane" not in text_blob
    assert "SecretAuthorSurname" not in json.dumps(env["claims"])
    assert "SECRET MANUSCRIPT TITLE" not in text_blob
    assert "student@example.com" not in text_blob
    assert "/Users/alice/private" not in text_blob
    assert len(env["claims"]) == 4

    sents_in_order = [u.sentence_id for p in low_sec.paragraphs for u in p]
    assert verdicts[sents_in_order[0]] == "contradicted"
    assert verdicts[sents_in_order[1]] == "contradicted"
    assert verdicts[sents_in_order[2]] == "overclaims"
    assert verdicts[sents_in_order[3]] == "supported"
    assert sents_in_order[4] not in verdicts
    assert sents_in_order[5] not in verdicts

    cache_path = seq_folder / audit_cache.AUDIT_CACHE_FILENAME
    assert cache_path.is_file()
    if sys.platform != "win32":
        assert stat.S_IMODE(cache_path.stat().st_mode) == 0o600
    raw_cache = cache_path.read_text(encoding="utf-8")
    parsed_cache = json.loads(raw_cache)
    _no_floats_anywhere(parsed_cache)
    assert "iVBOR" not in raw_cache
    assert "Figure 1 proves" not in raw_cache
    assert not (seq_folder / "page-images").exists()

    render_calls.clear()
    posted_bodies.clear()
    verdicts_cached = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=seq_folder,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    assert verdicts_cached == verdicts
    assert render_calls == []
    assert posted_bodies == []

    updated_catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Charts Study",
                authors=("SecretAuthorSurname, Jane",),
                year="2024",
                locator="sources/secret-student-upload-name.pdf",
                file_sha256="f" * 64,
                printed_pages=("10", "11", "12", "13", "14"),
            ),
        )
    )
    verdicts_rehashed = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=updated_catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=seq_folder,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    assert verdicts_rehashed == verdicts
    assert len(posted_bodies) == 1
    assert len(render_calls) == 3

    gcloud_dir = tmp_path / "gcloud_mm_iso"
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    (gcloud_dir / "application_default_credentials.json").write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid.apps.googleusercontent.com",
                "client_secret": "csecret-iso",
                "refresh_token": "1//refresh-iso",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(gcloud_dir))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "essay-mm-iso-2026")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "google_cloud")
    render_calls.clear()
    posted_bodies.clear()
    verdicts_gcp = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=seq_folder,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    assert verdicts_gcp == verdicts
    assert len(posted_bodies) == 1
    assert len(render_calls) == 3
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")

    sym_dir = tmp_path / "mm_sym_cache"
    sym_dir.mkdir()
    victim = tmp_path / "mm_victim.json"
    victim.write_text('{"untouched": true}\n', encoding="utf-8")
    (sym_dir / audit_cache.AUDIT_CACHE_FILENAME).symlink_to(victim)
    audit_cache.reset_audit_cache_for_tests()
    render_calls.clear()
    posted_bodies.clear()
    s1 = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=sym_dir,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    s2 = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=sym_dir,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    assert s1 == s2 == verdicts
    assert len(posted_bodies) == 1
    assert victim.read_text(encoding="utf-8") == '{"untouched": true}\n'

    monkeypatch.setattr(claim_audit, "extract_pdf_page_visual_attachment", lambda *_a, **_kw: None)
    audit_cache.reset_audit_cache_for_tests()
    posted_bodies.clear()
    assert (
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=tmp_path / "mm_oversized",
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
        == {}
    )
    assert posted_bodies == []
    monkeypatch.setattr(claim_audit, "extract_pdf_page_visual_attachment", spy_extract)

    arch_dir = tmp_path / "mm_archived"
    arch_dir.mkdir()
    audit_cache.reset_audit_cache_for_tests()
    render_calls.clear()
    posted_bodies.clear()
    a1 = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=arch_dir,
            is_archived=True,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    a2 = dict(
        claim_audit.audit_draft_grounding(
            seq_id,
            low_ms,
            evidence=catalog,
            verified_pdf_paths=pdf_paths,
            page_visual_metrics=idx_maps,
            cache_dir=arch_dir,
            is_archived=True,
            enable_visual_lane=True,
            enable_text_lane=False,
        ).verdicts
    )
    assert a1 == a2 == verdicts
    assert len(posted_bodies) == 1
    assert len(render_calls) == 3
    assert not (arch_dir / audit_cache.AUDIT_CACHE_FILENAME).exists()


def test_review_inspect_multimodal_merge_burst_short_circuit_and_zero_calls_on_verdict_or_gate1(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from helpers import make_standard_pdf

    from essay_writer.domain.ir import (
        ClaimGraph,
        ClaimNode,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
    )
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.engine.sequence_eval import evaluate_sequence
    from essay_writer.mcp.server_vnext import dispatch_reviewer_tool
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9603-1"
    seq_folder = work_dir(seq_id)
    seq_folder.mkdir(parents=True, exist_ok=True)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    pdf_bytes = make_standard_pdf(
        [
            [
                "10",
                "Peak traffic dropped 18 percent and bus speeds increased in",
                "central lanes across twelve metropolitan routes during the",
                "five-year evaluation period with weekday reliability gains.",
            ],
            ["11", "Figure 1: Speed chart"],
            ["12", "Table 1: Delay totals"],
        ]
    )
    pdf_path = sources_dir / "smith2024.pdf"
    pdf_path.write_bytes(pdf_bytes)
    pdf_sha = file_sha256(pdf_path)

    contract = _build_four_criteria_contract()
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Metropolitan Bus Pricing Evaluation",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/smith2024.pdf",
                file_sha256=pdf_sha,
                printed_pages=("10", "11", "12"),
            ),
        )
    )
    graph = ClaimGraph(
        thesis_or_purpose="Congestion pricing improves bus reliability.",
        nodes=(
            ClaimNode(
                claim_id="cl-1",
                section_id="sec-1",
                rhetorical_move="argument",
                claim_text="Peak traffic fell and bus speeds rose.",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="10"),),
            ),
        ),
    )
    sec = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown=(
            "Peak traffic dropped 18 percent across central lanes [@S1, p. 10]. "
            "Figure 1 shows bus speeds dropped by half [@S1, p. 11]. "
            "Table 1 shows delays were completely eliminated [@S1, p. 12]. "
            "Figure 1 also suggests minor morning gains [@S1, p. 11]."
        ),
    )
    manuscript = _build_manuscript(
        seq_id,
        (sec,),
        contract_sha256=contract.brief_sha256,
        evidence_sha256=catalog.catalog_sha256,
    )
    store = SequenceStore(seq_id, db_path=seq_folder / "sequence.db")
    store.save_contract(contract, actor="student")
    store.save_evidence(catalog, actor="assistant")
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    store.save_manuscript(manuscript, actor="assistant")

    sids = [u.sentence_id for p in sec.paragraphs for u in p]
    assert len(sids) == 4

    post_log: list[str] = []
    fail_stage = {"stage": ""}

    def fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        assert urllib.parse.urlparse(url).hostname in {
            "generativelanguage.googleapis.com",
            "openrouter.ai",
        }
        body = json.loads(kwargs["data"].decode("utf-8"))
        inp = body.get("input", body.get("state"))
        if isinstance(inp, list):
            post_log.append("multimodal")
            if fail_stage["stage"] == "multimodal":
                return _resp({"error": "rate_limited"}, status=429)
            return _resp(
                {
                    "answers": {
                        "c01": {
                            "choice": "contradicted",
                            "probabilities": {"contradicted": 0.90, "supported": 0.10},
                        },
                        "c01_rev": {"probability": 0.90},
                        "c02": {
                            "choice": "contradicted",
                            "probabilities": {"contradicted": 0.85, "supported": 0.15},
                        },
                        "c02_rev": {"probability": 0.85},
                        "c03": {
                            "choice": "extrapolatory",
                            "probabilities": {"extrapolatory": 0.82, "supported": 0.18},
                        },
                        "c03_rev": {"probability": 0.08},
                        "prompt_injection_detected": {"probability": 0.01},
                    }
                }
            )
        env = json.loads(inp)
        if "claims" in env:
            post_log.append("claim")
            if fail_stage["stage"] == "claim":
                return _resp({"error": "rate_limited"}, status=429)
            ans: dict[str, Any] = {}
            for qid, spec in body["questions"].items():
                ans[qid] = (
                    {
                        "choice": "supported",
                        "probabilities": {
                            "supported": 0.88,
                            "overclaims": 0.08,
                            "contradicted": 0.04,
                        },
                    }
                    if spec["type"] == "choice"
                    else {"probability": 0.05}
                )
            return _resp({"answers": ans})
        post_log.append("rubric")
        return _resp(
            {
                "answers": {
                    "r01": {"type": "score", "score": 2.1},
                    "r02": {"type": "score", "score": 1.2},
                    "r03": {"type": "score", "score": 2.9},
                    "r04": {"type": "score", "score": 0.3},
                }
            }
        )

    _stub_openrouter_decision_url(monkeypatch, fake_open_url)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("InspectMmKey"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")

    fail_stage["stage"] = "multimodal"
    post_log.clear()
    r_mm_429 = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    ).structured_content
    assert isinstance(r_mm_429, dict) and r_mm_429["ok"] is True
    assert post_log == ["multimodal"]

    (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).unlink(missing_ok=True)
    audit_cache.reset_audit_cache_for_tests()
    fail_stage["stage"] = "claim"
    post_log.clear()
    r_claim_429 = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    ).structured_content
    assert isinstance(r_claim_429, dict) and r_claim_429["ok"] is True
    assert post_log == ["multimodal", "claim"]

    (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).unlink(missing_ok=True)
    audit_cache.reset_audit_cache_for_tests()
    fail_stage["stage"] = ""
    post_log.clear()
    r_ok = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    ).structured_content
    assert isinstance(r_ok, dict) and r_ok["ok"] is True
    assert post_log == ["multimodal", "claim"]
    rctx = r_ok["data"]["review_context"]
    assert rctx["priority_rubric_criteria"] == []
    assert all("coverage_signal" not in row for row in rctx["rubric_audit_checklist"])
    flags_by_sid = {
        item["sentence_id"]: item["semantic_audit_flag"] for item in rctx["claim_audit_items"]
    }
    assert flags_by_sid[sids[0]] is None
    assert flags_by_sid[sids[1]] == "contradicted"
    assert flags_by_sid[sids[2]] == "contradicted"
    assert flags_by_sid[sids[3]] == "overclaims"
    prio = rctx["priority_audit_sentence_ids"]
    assert prio[:2] == [sids[1], sids[2]]
    assert sids[3] in prio
    assert not (seq_folder / "page-images").exists()

    post_log.clear()
    r_ok2 = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    ).structured_content
    assert isinstance(r_ok2, dict) and r_ok2["ok"] is True
    assert post_log == []

    (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).unlink(missing_ok=True)
    audit_cache.reset_audit_cache_for_tests()
    post_log.clear()
    verdict_res = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": r_ok2["data"]["ir_sha256"],
            "passed": False,
            "examiner_summary": "Chart claims need correction against Figure 1 and Table 1.",
        },
    ).structured_content
    assert isinstance(verdict_res, dict) and verdict_res["ok"] is True
    assert post_log == []

    ro_store = SequenceStore.open_readonly(seq_id, db_path=seq_folder / "sequence.db")
    ev = evaluate_sequence(ro_store)
    assert ev.gate_report is not None
    assert post_log == []

    (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).unlink(missing_ok=True)
    audit_cache.reset_audit_cache_for_tests()
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("inspect-or-only"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    post_log.clear()
    r_or = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    ).structured_content
    assert isinstance(r_or, dict) and r_or["ok"] is True
    assert post_log == ["claim"]


def test_visual_page_metrics_pdf_slicing_annotation_rejection_and_sub_filtered_png(
    workspace: Path,
    tmp_path: Path,
) -> None:
    import struct
    import zlib

    import pypdfium2 as pdfium

    from essay_writer.citations import pdf_slice, pdf_visual
    from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord
    from essay_writer.engine.evidence_verify import load_verified_pdf_page_visual_metrics
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9610-1"
    seq_folder = work_dir(seq_id)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    pdf_path = sources_dir / "rich-visual.pdf"
    pdf_path.write_bytes(_make_rich_visual_pdf(include_secret_metadata=True, annotate_page2=True))
    outside_pdf = tmp_path / "outside-rich.pdf"
    outside_pdf.write_bytes(pdf_path.read_bytes())
    symlink_pdf = sources_dir / "escape-rich.pdf"
    symlink_pdf.symlink_to(outside_pdf)

    metrics = pdf_visual.extract_printed_page_visual_metrics(pdf_path, essay_id=seq_id)
    assert set(metrics.keys()) == {"10", "11", "12"}
    p10_idx, p10_chars, p10_ratio, p10_vis = metrics["10"]
    p11_idx, p11_chars, p11_ratio, p11_vis = metrics["11"]
    p12_idx, p12_chars, p12_ratio, p12_vis = metrics["12"]
    assert p10_idx == 0 and p10_chars >= 150 and p10_ratio == 0.0 and p10_vis is False
    assert p11_idx == 1 and p11_chars >= 150 and p11_ratio > 0.25 and p11_vis is True
    assert p12_idx == 2 and p12_chars >= 150 and p12_ratio == 0.0 and p12_vis is True
    assert pdf_visual.extract_printed_page_visual_metrics(symlink_pdf, essay_id=seq_id) == {}
    assert pdf_visual.extract_printed_page_visual_metrics(outside_pdf, essay_id=seq_id) == {}

    cat = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Rich Visual Paper",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/rich-visual.pdf",
                file_sha256=file_sha256(pdf_path),
                printed_pages=("10", "11", "12"),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Symlinked Paper",
                authors=("Jones, A.",),
                year="2024",
                locator="sources/escape-rich.pdf",
                file_sha256=file_sha256(pdf_path),
                printed_pages=("10",),
            ),
        )
    )
    paths_v, metrics_v = load_verified_pdf_page_visual_metrics(seq_id, cat, base_dir=seq_folder)
    assert set(paths_v.keys()) == {"S1"}
    assert set(metrics_v["S1"].keys()) == {"10", "11", "12"}

    sliced = pdf_slice.slice_pdf_page_bytes(pdf_path, 1, essay_id=seq_id)
    assert sliced is not None
    assert sliced.startswith(b"%PDF-")
    assert len(sliced) <= 1_200_000
    assert b"SecretPdfAuthorName" not in sliced
    assert b"SecretPdfDocTitle" not in sliced
    assert b"PrivateReviewNotes" not in sliced
    assert b"SecretXmpPayloadToken" not in sliced
    chk = pdfium.PdfDocument(sliced)
    try:
        assert len(chk) == 1
        meta = chk.get_metadata_dict()
        assert meta.get("Author", "") == ""
        assert meta.get("Title", "") == ""
        assert meta.get("Subject", "") == ""
    finally:
        chk.close()

    assert pdf_slice.slice_pdf_page_bytes(pdf_path, 1, essay_id=seq_id, max_pdf_bytes=32) is None
    assert pdf_slice.slice_pdf_page_bytes(symlink_pdf, 1, essay_id=seq_id) is None
    assert pdf_slice.slice_pdf_page_bytes(outside_pdf, 1, essay_id=seq_id) is None
    assert pdf_slice.slice_pdf_page_bytes(pdf_path, -1, essay_id=seq_id) is None

    assert pdf_slice.slice_pdf_page_bytes(pdf_path, 2, essay_id=seq_id) is None
    att_clean = pdf_visual.extract_pdf_page_visual_attachment(pdf_path, 1, essay_id=seq_id)
    assert att_clean is not None and att_clean[0] == "application/pdf"
    att_annot = pdf_visual.extract_pdf_page_visual_attachment(pdf_path, 2, essay_id=seq_id)
    assert att_annot is not None and att_annot[0] == "image/png"
    png_bytes = att_annot[1]
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"HIDDEN-REVIEW-COMMENT-DO-NOT-LEAK" not in png_bytes

    assert png_bytes[12:16] == b"IHDR"
    width, height, bit_depth, color_type, _comp, _filt, _inter = struct.unpack(
        ">IIBBBBB", png_bytes[16:29]
    )
    assert bit_depth == 8
    assert color_type == 2
    pos = 8
    idat_chunks: list[bytes] = []
    while pos < len(png_bytes):
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        ctype = png_bytes[pos + 4 : pos + 8]
        cdata = png_bytes[pos + 8 : pos + 8 + length]
        if ctype == b"IDAT":
            idat_chunks.append(cdata)
        pos += 12 + length
    raw_scanlines = zlib.decompress(b"".join(idat_chunks))
    stride = 1 + width * 3
    assert len(raw_scanlines) == height * stride
    assert all(raw_scanlines[row * stride] == 1 for row in range(height))

    assert pdf_visual.MULTIMODAL_RENDER_DPIS == (140, 110)
    assert min(pdf_visual.MULTIMODAL_RENDER_DPIS) >= 110
    png_110 = pdf_visual.render_pdf_page_png_bytes(pdf_path, 2, essay_id=seq_id)
    assert png_110 is not None
    assert (
        pdf_visual.render_pdf_page_png_bytes(
            pdf_path, 2, essay_id=seq_id, max_png_bytes=max(1, len(png_110) // 4)
        )
        is None
    )


def test_two_lane_claim_grounding_mixed_routing_triggers_failed_page_cache_and_no_merge_helper(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.ir import (
        ClaimGraph,
        ClaimNode,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
        ManuscriptIR,
        SectionIR,
        SentenceUnit,
    )
    from essay_writer.engine import reviewer
    from essay_writer.engine.evidence_verify import load_verified_pdf_page_visual_metrics
    from essay_writer.mcp.server_vnext import dispatch_reviewer_tool
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    assert not hasattr(reviewer, "_merge_semantic_claim_flags")
    assert audit_cache.CLAIM_AUDIT_PROMPT_VERSION == "claim_audit_v5"
    assert audit_cache.MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION == "claim_multimodal_audit_v4"
    assert claim_audit.LOW_TEXT_PAGE_CHAR_THRESHOLD == 150

    seq_id = "URB9620-1"
    seq_folder = work_dir(seq_id)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    s1_pdf = sources_dir / "visual-study.pdf"
    s1_pdf.write_bytes(_make_rich_visual_pdf(include_secret_metadata=True, annotate_page2=True))
    s2_txt = sources_dir / "sibling-prose.txt"
    s2_txt.write_text(
        "[p. 4]\nSibling study confirmed municipal subsidies rose by 15 percent during the trial.\n",
        encoding="utf-8",
    )

    contract = _build_four_criteria_contract()
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Rich Visual Study",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/visual-study.pdf",
                file_sha256=file_sha256(s1_pdf),
                printed_pages=("10", "11", "12"),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Sibling Subsidy Report",
                authors=("Jones, A.",),
                year="2023",
                locator="sources/sibling-prose.txt",
                file_sha256=file_sha256(s2_txt),
                printed_pages=("4",),
            ),
        )
    )
    graph = ClaimGraph(
        thesis_or_purpose="Transit pricing and subsidies affect reliability.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                rhetorical_move="argument",
                claim_text="Headway reliability improved.",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="10"),),
            ),
        ),
    )

    sec = SectionIR(
        section_id="sec-1",
        heading="Analysis",
        heading_locked_by_outline=False,
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="sec-1.p1.s1",
                    text="Peak headway reliability improved across twelve routes [@S1, p. 10].",
                    origin="assistant",
                ),
                SentenceUnit(
                    sentence_id="sec-1.p1.s2",
                    text="Transit variance narrowed [@S1, p. 11] while subsidies rose [@S2, p. 4].",
                    origin="assistant",
                ),
                SentenceUnit(
                    sentence_id="sec-1.p1.s3",
                    text="Figure 3 shows route speeds rose in every zone [@S1, p. 12].",
                    origin="assistant",
                ),
                SentenceUnit(
                    sentence_id="sec-1.p1.s4",
                    text='These findings prove subsidies worked because "municipal subsidies rose by 15 percent" [@S2, p. 4].',
                    origin="quote",
                ),
                SentenceUnit(
                    sentence_id="sec-1.p1.s5",
                    text='"Municipal subsidies rose by 15 percent" [@S2, p. 4].',
                    origin="quote",
                ),
            ),
        ),
    )
    manuscript = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract.brief_sha256,
        evidence_sha256=catalog.catalog_sha256,
        title="Two Lane Transit Review",
        sections=(sec,),
    )
    store = SequenceStore(seq_id, db_path=seq_folder / "sequence.db")
    store.save_contract(contract, actor="student")
    store.save_evidence(catalog, actor="assistant")
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    store.save_manuscript(manuscript, actor="assistant")

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("TwoLaneGemKey"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")

    posted: list[tuple[str, dict[str, Any]]] = []

    def fake_two_lane_post(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        inp = body.get("input")
        if isinstance(inp, list):
            posted.append(("visual", body))
            return _resp(
                {
                    "answers": {
                        "c01": {
                            "choice": "supported",
                            "probabilities": {
                                "supported": 0.40,
                                "contradicted": 0.35,
                                "extrapolatory": 0.25,
                            },
                        },
                        "c01_rev": {"probability": 0.68},
                        "c02": {
                            "choice": "contradicted",
                            "probabilities": {"contradicted": 0.56, "supported": 0.44},
                        },
                        "c02_rev": {"probability": 0.36},
                    }
                }
            )
        posted.append(("text", body))
        return _resp(
            {
                "answers": {
                    "c01": {
                        "choice": "supported",
                        "probabilities": {
                            "supported": 0.85,
                            "contradicted": 0.05,
                            "overclaims": 0.10,
                        },
                    },
                    "c01_rev": {"probability": 0.10},
                    "c02": {
                        "choice": "overclaims",
                        "probabilities": {
                            "overclaims": 0.72,
                            "supported": 0.20,
                            "contradicted": 0.08,
                        },
                    },
                    "c02_rev": {"probability": 0.05},
                }
            }
        )

    monkeypatch.setattr(safe_url, "open_url", fake_two_lane_post)
    r = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    ).structured_content
    assert isinstance(r, dict) and r["ok"] is True

    assert [lane for lane, _b in posted] == ["visual", "text"]

    vis_body = posted[0][1]
    assert vis_body["input"][1]["type"] == "document"
    assert vis_body["input"][1]["mime_type"] == "application/pdf"
    assert vis_body["input"][1]["resolution"] == "high"
    assert vis_body["input"][2]["type"] == "image"
    assert vis_body["input"][2]["mime_type"] == "image/png"
    vis_env = json.loads(vis_body["input"][0]["text"])
    assert len(vis_env["claims"]) == 2
    s2_claim = vis_env["claims"][0]
    assert "[src01]" in s2_claim["sentence"] and "[src02]" in s2_claim["sentence"]
    assert "preceding_sentence" in s2_claim and len(s2_claim["preceding_sentence"]) <= 250
    assert s2_claim["cited_refs"] and "sources" in vis_env
    assert any("subsidies rose" in json.dumps(v) for v in vis_env["sources"].values())

    txt_body = posted[1][1]
    txt_env = json.loads(txt_body["input"])
    assert len(txt_env["claims"]) == 2
    assert "preceding_sentence" not in txt_env["claims"][0]
    assert "preceding_sentence" in txt_env["claims"][1]
    assert "[src01]" in txt_env["claims"][0]["sentence"]
    assert "municipal subsidies" in txt_env["claims"][1]["sentence"]

    rctx = r["data"]["review_context"]
    _no_floats_anywhere(rctx["claim_audit_items"])
    _no_floats_anywhere(rctx["priority_audit_sentence_ids"])
    _no_floats_anywhere(rctx["priority_rubric_criteria"])
    _no_floats_anywhere(rctx["semantic_audit_coverage"])
    statuses = {it["sentence_id"]: it["semantic_audit_status"] for it in rctx["claim_audit_items"]}
    flags = {it["sentence_id"]: it["semantic_audit_flag"] for it in rctx["claim_audit_items"]}
    assert statuses["sec-1.p1.s1"] == "supported" and flags["sec-1.p1.s1"] is None
    assert statuses["sec-1.p1.s2"] == "uncertain" and flags["sec-1.p1.s2"] is None
    assert statuses["sec-1.p1.s3"] == "contradicted" and flags["sec-1.p1.s3"] == "contradicted"
    assert statuses["sec-1.p1.s4"] == "overclaims" and flags["sec-1.p1.s4"] == "overclaims"
    assert statuses["sec-1.p1.s5"] == "skipped_unopted" and flags["sec-1.p1.s5"] is None
    assert rctx["semantic_audit_coverage"] == {"audited": 4, "eligible": 4}
    assert "skipped_by_reason" not in rctx["semantic_audit_coverage"]

    (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).unlink(missing_ok=True)
    audit_cache.reset_audit_cache_for_tests()
    pdf_paths, visual_metrics = load_verified_pdf_page_visual_metrics(
        seq_id, catalog, base_dir=seq_folder
    )
    real_extract = claim_audit.extract_pdf_page_visual_attachment
    extract_calls: list[int] = []

    def fail_page2(
        path: Path, page_index: int, *, essay_id: str | None = None, max_bytes: int = 1_200_000
    ) -> tuple[str, bytes] | None:
        extract_calls.append(page_index)
        if page_index == 2:
            return None
        return real_extract(path, page_index, essay_id=essay_id, max_bytes=max_bytes)

    monkeypatch.setattr(claim_audit, "extract_pdf_page_visual_attachment", fail_page2)
    posted.clear()

    def fake_partial_render_post(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        inp = body.get("input")
        if isinstance(inp, list):
            posted.append(("visual", body))
            return _resp(
                {
                    "answers": {
                        "c01": {
                            "choice": "supported",
                            "probabilities": {
                                "supported": 0.88,
                                "extrapolatory": 0.08,
                                "contradicted": 0.04,
                            },
                        },
                        "c01_rev": {"probability": 0.05},
                        "prompt_injection_detected": {"probability": 0.01},
                    }
                }
            )
        posted.append(("text", body))
        ans: dict[str, Any] = {}
        for qid, spec in body["questions"].items():
            ans[qid] = (
                {"choice": "supported"} if spec["type"] == "choice" else {"probability": 0.05}
            )
        return _resp({"answers": ans})

    monkeypatch.setattr(safe_url, "open_url", fake_partial_render_post)
    page_maps = {
        "S1": {
            "10": "Congestion pricing text.",
            "11": "Plot text.",
            "12": "Figure 3 vector speed text.",
        },
        "S2": {"4": "Sibling subsidies rose by 15 percent."},
    }
    res1 = claim_audit.audit_draft_grounding(
        seq_id,
        manuscript,
        contract=contract,
        evidence=catalog,
        source_texts_by_id={"S1": "Congestion pricing.", "S2": "Municipal subsidies rose."},
        page_maps_by_source_id=page_maps,
        verified_pdf_paths=pdf_paths,
        page_visual_metrics=visual_metrics,
        cache_dir=seq_folder,
    )
    assert res1.render_failed_pages == ("S1:2",)
    assert "sec-1.p1.s2" in res1.visual_sentence_ids
    assert "sec-1.p1.s3" in res1.text_sentence_ids
    assert len(posted) == 2
    assert len(extract_calls) == 2
    cache_doc = json.loads(
        (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).read_text(encoding="utf-8")
    )
    _no_floats_anywhere(cache_doc)
    assert cache_doc["schema_version"] == 2
    mm_entries = list(cache_doc["namespaces"]["claim_multimodal"]["entries"].values())
    assert any(e.get("render_failed_pages") == ["S1:2"] for e in mm_entries)

    extract_calls.clear()
    posted.clear()
    res2 = claim_audit.audit_draft_grounding(
        seq_id,
        manuscript,
        contract=contract,
        evidence=catalog,
        source_texts_by_id={"S1": "Congestion pricing.", "S2": "Municipal subsidies rose."},
        page_maps_by_source_id=page_maps,
        verified_pdf_paths=pdf_paths,
        page_visual_metrics=visual_metrics,
        cache_dir=seq_folder,
    )
    assert extract_calls == []
    assert posted == []
    assert res2.verdicts == res1.verdicts
    assert res2.render_failed_pages == ("S1:2",)


def test_cite_open_security_hardening_annots_hidden_tokens_dag_bound_and_bounded_save(
    workspace: Path,
) -> None:
    from essay_writer.citations import pdf_slice, pdf_visual
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9630-1"
    seq_folder = work_dir(seq_id)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    clean_pdf = sources_dir / "clean.pdf"
    clean_pdf.write_bytes(_make_single_page_pdf_variant())
    freetext_pdf = sources_dir / "freetext.pdf"
    freetext_pdf.write_bytes(_make_single_page_pdf_variant(with_freetext_ap=True))

    clean_png = pdf_visual.render_pdf_page_png_bytes(clean_pdf, 0, essay_id=seq_id)
    assert clean_png is not None
    att_freetext = pdf_visual.extract_pdf_page_visual_attachment(freetext_pdf, 0, essay_id=seq_id)
    assert att_freetext is not None
    assert att_freetext[0] == "image/png"
    assert att_freetext[1] == clean_png

    for label, kwargs in (
        ("page_meta", {"with_page_metadata": True}),
        ("img_xobj_meta", {"with_image_xobject_metadata": True}),
        ("piece_info", {"with_piece_info": True}),
        ("page_aa_js", {"with_page_aa_js": True}),
    ):
        variant_pdf = sources_dir / f"{label}.pdf"
        variant_pdf.write_bytes(_make_single_page_pdf_variant(**kwargs))
        assert pdf_slice.slice_pdf_page_bytes(variant_pdf, 0, essay_id=seq_id) is None, label
        att = pdf_visual.extract_pdf_page_visual_attachment(variant_pdf, 0, essay_id=seq_id)
        assert att is not None and att[0] == "image/png", label

    assert pdf_visual.MAX_VISUAL_FORM_DEPTH <= 4
    assert pdf_visual.MAX_VISUAL_TRAVERSAL_OBJECTS <= 16_384
    dag_objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> /XObject << /F0 6 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length 46 >>\nstream\nBT /F1 12 Tf 72 720 Td (10) Tj ET\n/F0 Do\nendstream",
    ]
    for lvl in range(6):
        if lvl < 5:
            next_id = 7 + lvl
            body = f"/F{lvl + 1} Do /F{lvl + 1} Do".encode("ascii")
            dag_objs.append(
                f"<< /Type /XObject /Subtype /Form /BBox [0 0 100 100] "
                f"/Resources << /XObject << /F{lvl + 1} {next_id} 0 R >> >> "
                f"/Length {len(body)} >>\nstream\n".encode("ascii")
                + body
                + b"\nendstream"
            )
        else:
            leaf = b"10 10 40 40 re f"
            dag_objs.append(
                f"<< /Type /XObject /Subtype /Form /BBox [0 0 100 100] "
                f"/Length {len(leaf)} >>\nstream\n".encode("ascii")
                + leaf
                + b"\nendstream"
            )
    dag_out = bytearray(b"%PDF-1.4\n")
    dag_offs: list[int] = [0]
    for i, ob in enumerate(dag_objs, start=1):
        dag_offs.append(len(dag_out))
        dag_out.extend(f"{i} 0 obj\n".encode("ascii") + ob + b"\nendobj\n")
    dag_xref = len(dag_out)
    dag_out.extend(f"xref\n0 {len(dag_objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in dag_offs[1:]:
        dag_out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    dag_out.extend(
        f"trailer\n<< /Size {len(dag_objs) + 1} /Root 1 0 R >>\nstartxref\n{dag_xref}\n%%EOF\n".encode(
            "ascii"
        )
    )
    dag_pdf = sources_dir / "form-dag.pdf"
    dag_pdf.write_bytes(bytes(dag_out))
    dag_metrics = pdf_visual.extract_printed_page_visual_metrics(dag_pdf, essay_id=seq_id)
    assert "10" in dag_metrics and dag_metrics["10"][0] == 0

    writer = pdf_slice.BoundedBytesWriter(max_bytes=64)
    assert writer.write(b"a" * 32) == 32
    assert writer.getvalue() == b"a" * 32
    with pytest.raises(pdf_slice.ByteLimitExceeded):
        writer.write(b"b" * 33)
    assert writer.exceeded is True
    assert writer.getvalue() == b""

    big_pdf = sources_dir / "big-incompressible.pdf"
    big_pdf.write_bytes(_make_single_page_pdf_variant(incompressible_image_bytes=180_000))
    assert pdf_slice.slice_pdf_page_bytes(big_pdf, 0, essay_id=seq_id, max_pdf_bytes=40_000) is None
    att_big = pdf_visual.extract_pdf_page_visual_attachment(
        big_pdf, 0, essay_id=seq_id, max_bytes=1_200_000
    )
    assert att_big is not None and att_big[0] == "application/pdf"


def test_slice_pdf_page_bytes_ignores_verified_image_stream_tokens_and_fails_closed_on_structure(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ctypes

    from essay_writer.citations import pdf_slice, pdf_visual
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9631-1"
    seq_folder = work_dir(seq_id)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    token_pixels = b"/AA /JS /EF /Metadata /PieceInfo "
    clean_img_pdf = sources_dir / "clean-image-tokens.pdf"
    clean_img_pdf.write_bytes(_make_single_page_pdf_variant(raw_image_stream_payload=token_pixels))
    sliced = pdf_slice.slice_pdf_page_bytes(clean_img_pdf, 0, essay_id=seq_id)
    assert sliced is not None
    assert token_pixels in sliced
    att_clean = pdf_visual.extract_pdf_page_visual_attachment(clean_img_pdf, 0, essay_id=seq_id)
    assert att_clean is not None and att_clean[0] == "application/pdf"

    for label, kwargs in (
        ("page_meta", {"with_page_metadata": True}),
        ("piece_info", {"with_piece_info": True}),
        ("page_aa_js", {"with_page_aa_js": True}),
        ("obj_stm", {"with_obj_stm": True}),
    ):
        variant_pdf = sources_dir / f"struct-{label}.pdf"
        variant_pdf.write_bytes(_make_single_page_pdf_variant(**kwargs))
        assert pdf_slice.slice_pdf_page_bytes(variant_pdf, 0, essay_id=seq_id) is None, label
        att = pdf_visual.extract_pdf_page_visual_attachment(variant_pdf, 0, essay_id=seq_id)
        assert att is not None and att[0] == "image/png", label

    tail_after_fake_stream = (
        b"endstream\nendobj\n2 0 obj\n<< /AA << /O << /S /JS /JS (evil) >> >> >>\nendobj\n"
    )
    fake_inner_obj = (
        f"99 0 obj\n<< /Length {len(tail_after_fake_stream)} >>\nstream\n".encode("ascii")
        + tail_after_fake_stream
        + b"\nendstream\n"
    )
    bypass_samples: tuple[tuple[str, bytes], ...] = (
        (
            "spoofed_endstream_mismatched_length",
            b"%PDF-1.7\n1 0 obj\n<< /Length 4 >>\nstream\nabcd\n/AA << /O << /S /JS /JS (x) >> >>\nendstream\nendobj\n",
        ),
        (
            "spoofed_endstream_trailing_dict",
            b"%PDF-1.7\n1 0 obj\n<< /Length 4 >>\nstream\nabcd\nendstream\n<< /AA << /O << /S /JS /JS (x) >> >> >>\nendstream\nendobj\n",
        ),
        (
            "indirect_length",
            b"%PDF-1.7\n1 0 obj\n<< /Length 2 0 R >>\nstream\n/AA /JS\nendstream\nendobj\n2 0 obj\n7\nendobj\n",
        ),
        (
            "comment_split_indirect_length",
            b"%PDF-1.7\n1 0 obj\n<< /Length 7 % sneaky\n0 R >>\nstream\n/AA /JS\nendstream\nendobj\n",
        ),
        (
            "comment_between_gen_and_r_indirect_length",
            b"%PDF-1.7\n1 0 obj\n<< /Length 100 0 % sneaky\n R >>\nstream\n"
            + b"/AA /JS "
            + (b"x" * 92)
            + b"\nendstream\nendobj\n",
        ),
        (
            "huge_5000_digit_length_no_value_error",
            b"%PDF-1.7\n1 0 obj\n<< /Length "
            + (b"9" * 5000)
            + b" >>\nstream\n/AA /JS\nendstream\nendobj\n",
        ),
        (
            "value_position_length",
            b"%PDF-1.7\n1 0 obj\n<< /Title /Length 3 >>\nstream\n/AA\nendstream\nendobj\n",
        ),
        (
            "hex_escaped_duplicate_length_key",
            b"%PDF-1.7\n1 0 obj\n<< /Length 90 /Lengt#68 4 >>\nstream\n"
            + b"/AA "
            + (b"x" * 86)
            + b"\nendstream\nendobj\n",
        ),
        (
            "comment_between_dict_and_stream_desync",
            b"%PDF-1.7\n1 0 obj\n<< /Length 42 >> % sneaky\nstream\n" + fake_inner_obj,
        ),
        (
            "bare_cr_stream_desync",
            b"%PDF-1.7\n1 0 obj\n<< /Length 42 >>\nstream\r" + fake_inner_obj,
        ),
        (
            "comment_inside_obj_header_desync",
            b"%PDF-1.7\n1 % sneaky\n 0 obj\n<< /Length 42 >>\nstream\n" + fake_inner_obj,
        ),
        (
            "negative_length",
            b"%PDF-1.7\n1 0 obj\n<< /Length -5 >>\nstream\n/Metadata\nendstream\nendobj\n",
        ),
        (
            "missing_length",
            b"%PDF-1.7\n1 0 obj\n<< /Filter /FlateDecode >>\nstream\n/PieceInfo\nendstream\nendobj\n",
        ),
        (
            "oob_length",
            b"%PDF-1.7\n1 0 obj\n<< /Length 999999 >>\nstream\n/EF\nendstream\nendobj\n",
        ),
        (
            "obj_stm_dict",
            b"%PDF-1.7\n1 0 obj\n<< /Type /ObjStm /N 1 /First 4 /Length 12 >>\nstream\n2 0 <</A 1>>\nendstream\nendobj\n",
        ),
        (
            "duplicate_length",
            b"%PDF-1.7\n1 0 obj\n<< /Length 7 /Length 7 >>\nstream\n/AA /JS\nendstream\nendobj\n",
        ),
        (
            "fake_stream_in_literal_string",
            b"%PDF-1.7\n1 0 obj\n<< /Title (99 0 obj\n<< /Length 45 >>\nstream\n) /AA << /O << /S /JS /JS (evil) >> >> /End (endstream) >>\nendobj\n",
        ),
    )
    for label, raw_pdf in bypass_samples:
        stripped = pdf_slice.strip_verified_pdf_stream_bodies(raw_pdf)
        assert pdf_slice.FORBIDDEN_SLICE_PDF_TOKENS_RE.search(stripped) is not None, label

    font_stream_pdf = (
        b"%PDF-1.7\n1 0 obj\n<< /Length1 9000 /Length 7 >>\nstream\n/AA /JS\rendstream\nendobj\n"
    )
    stripped_font = pdf_slice.strip_verified_pdf_stream_bodies(font_stream_pdf)
    assert pdf_slice.FORBIDDEN_SLICE_PDF_TOKENS_RE.search(stripped_font) is None

    bypass_by_label = dict(bypass_samples)
    base_clean = sources_dir / "clean-fallback-target.pdf"
    base_clean.write_bytes(_make_single_page_pdf_variant())
    for label in (
        "spoofed_endstream_mismatched_length",
        "indirect_length",
        "huge_5000_digit_length_no_value_error",
        "comment_between_dict_and_stream_desync",
        "obj_stm_dict",
    ):
        poisoned_slice = bypass_by_label[label]
        with monkeypatch.context() as mp:
            mp.setattr(
                pdf_slice,
                "save_pdf_bounded",
                lambda _doc, *, max_bytes, _payload=poisoned_slice: _payload,
            )
            assert pdf_slice.slice_pdf_page_bytes(base_clean, 0, essay_id=seq_id) is None, label
            att = pdf_visual.extract_pdf_page_visual_attachment(base_clean, 0, essay_id=seq_id)
            assert att is not None and att[0] == "image/png", label

    big_pdf = sources_dir / "big-precheck.pdf"
    big_pdf.write_bytes(_make_single_page_pdf_variant(incompressible_image_bytes=180_000))
    copied_sizes: list[int] = []
    real_string_at = ctypes.string_at

    def tracking_string_at(ptr: Any, size: int = -1) -> bytes:
        copied_sizes.append(int(size))
        return real_string_at(ptr, size)

    with monkeypatch.context() as mp:
        mp.setattr(ctypes, "string_at", tracking_string_at)
        assert (
            pdf_slice.slice_pdf_page_bytes(big_pdf, 0, essay_id=seq_id, max_pdf_bytes=40_000)
            is None
        )
    assert sum(copied_sizes) <= 40_000

    null_string_at_calls = 0

    def forbid_string_at(ptr: Any, size: int = -1) -> bytes:
        nonlocal null_string_at_calls
        null_string_at_calls += 1
        return real_string_at(ptr, size)

    def fake_save_null_ptr(_raw: Any, file_write_ref: Any, _flags: int) -> int:
        fw = file_write_ref._obj
        return int(fw.WriteBlock(ctypes.byref(fw), None, 16))

    from types import SimpleNamespace

    with monkeypatch.context() as mp:
        mp.setattr(ctypes, "string_at", forbid_string_at)
        mp.setattr(pdf_slice.pdfium.raw, "FPDF_SaveAsCopy", fake_save_null_ptr)
        assert pdf_slice.save_pdf_bounded(SimpleNamespace(raw=None), max_bytes=128) is None
    assert null_string_at_calls == 0

    class _FakeFileWrite:
        _fields_: ClassVar[list[tuple[str, Any]]] = [("WriteBlock", lambda fn: fn)]
        version: int = 0
        WriteBlock: Any = None

    neg_rc: list[int] = []

    def fake_save_neg_len(_raw: Any, file_write_ref: Any, _flags: int) -> int:
        neg_rc.append(int(file_write_ref.WriteBlock(file_write_ref, 1, -1)))
        return 1

    with monkeypatch.context() as mp:
        mp.setattr(ctypes, "string_at", forbid_string_at)
        mp.setattr(ctypes, "byref", lambda obj: obj)
        mp.setattr(pdf_slice.pdfium.raw, "FPDF_FILEWRITE", _FakeFileWrite)
        mp.setattr(pdf_slice.pdfium.raw, "FPDF_SaveAsCopy", fake_save_neg_len)
        assert pdf_slice.save_pdf_bounded(SimpleNamespace(raw=None), max_bytes=128) is None
    assert neg_rc == [0]
    assert null_string_at_calls == 0


def test_read_confined_pdf_bytes_refuses_symlink_ancestor_without_essay_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from helpers import make_standard_pdf

    from essay_writer.citations import pdf_slice

    real_dir = tmp_path / "real_docs"
    real_dir.mkdir()
    real_pdf = real_dir / "clean.pdf"
    real_pdf.write_bytes(make_standard_pdf([["Readable content."]]))

    direct = pdf_slice.read_confined_pdf_bytes(real_pdf, essay_id=None)
    assert direct is not None and direct.startswith(b"%PDF-")

    linked_dir = tmp_path / "linked_docs"
    linked_dir.symlink_to(real_dir, target_is_directory=True)
    assert pdf_slice.read_confined_pdf_bytes(linked_dir / "clean.pdf", essay_id=None) is None

    monkeypatch.chdir(tmp_path)
    assert pdf_slice.read_confined_pdf_bytes(Path("linked_docs/clean.pdf"), essay_id=None) is None
    assert pdf_slice.read_confined_pdf_bytes(Path("real_docs/clean.pdf"), essay_id=None) is not None


def test_slice_and_render_refuse_encrypt_marker_before_pdfium(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.citations import pdf_slice, pdf_visual

    pdfium_calls = 0

    def forbid_pdfium(_data: bytes) -> Any:
        nonlocal pdfium_calls
        pdfium_calls += 1
        raise AssertionError("PDFium must not be invoked for encrypted PDFs")

    monkeypatch.setattr(pdf_slice.pdfium, "PdfDocument", forbid_pdfium)
    monkeypatch.setattr(pdf_visual.pdfium, "PdfDocument", forbid_pdfium)

    for idx, marker in enumerate((b"/Encrypt", b"/#45ncrypt")):
        enc_pdf = tmp_path / f"enc_{idx}.pdf"
        enc_pdf.write_bytes(b"%PDF-1.6\n1 0 obj << " + marker + b" 2 0 R >> endobj\n%%EOF\n")
        assert pdf_slice.slice_pdf_page_bytes(enc_pdf, 0, essay_id=None) is None
        assert pdf_visual.render_pdf_page_png_bytes(enc_pdf, 0, essay_id=None) is None

    assert pdfium_calls == 0


def test_encrypt_precheck_allows_encrypted_word_and_verified_stream_body(
    tmp_path: Path,
) -> None:
    from helpers import make_standard_pdf

    from essay_writer.citations import pdf_slice, pdf_visual
    from essay_writer.citations.pdf_grounding_helpers import has_pdf_encrypt_name

    assert has_pdf_encrypt_name(b"<< /Encrypted true /EncryptionInfo 1 >>") is False
    assert has_pdf_encrypt_name(b"<< /Encrypt 2 0 R >>") is True
    assert has_pdf_encrypt_name(b"<< /#45ncrypt 2 0 R >>") is True

    encrypted_word_pdf = tmp_path / "word_encrypted.pdf"
    encrypted_word_pdf.write_bytes(make_standard_pdf([["Overview of Encrypted Systems."]]))
    assert pdf_slice.slice_pdf_page_bytes(encrypted_word_pdf, 0, essay_id=None) is not None
    assert pdf_visual.render_pdf_page_png_bytes(encrypted_word_pdf, 0, essay_id=None) is not None

    stream_payload = b"BT /F1 12 Tf 72 720 Td (Literal /Encrypt inside stream) Tj ET"
    stream_len = len(stream_payload)
    obj1 = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    obj2 = b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    obj3 = (
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
    )
    obj4 = b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    obj5 = (
        f"5 0 obj\n<< /Length {stream_len} >>\nstream\n".encode("ascii")
        + stream_payload
        + b"\nendstream\nendobj\n"
    )
    header = b"%PDF-1.4\n"
    offsets: list[int] = []
    body = bytearray(header)
    for obj in (obj1, obj2, obj3, obj4, obj5):
        offsets.append(len(body))
        body.extend(obj)
    xref_pos = len(body)
    body.extend(f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        body.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    body.extend(
        f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    stream_pdf = tmp_path / "stream_encrypt_literal.pdf"
    stream_pdf.write_bytes(bytes(body))
    assert has_pdf_encrypt_name(stream_pdf.read_bytes()) is True
    assert pdf_slice.slice_pdf_page_bytes(stream_pdf, 0, essay_id=None) is not None
    assert pdf_visual.render_pdf_page_png_bytes(stream_pdf, 0, essay_id=None) is not None
    assert pdf_visual.extract_printed_page_visual_metrics(stream_pdf, essay_id=None) is not None


def test_v0152_visual_lane_piggybacks_shrink_integrity_and_diag_question_count(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from helpers import make_standard_pdf

    from essay_writer.diagnostics.redaction import ml_events_path
    from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.engine.evidence_verify import load_verified_pdf_page_index_maps
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9951-1"
    seq_folder = work_dir(seq_id)
    (seq_folder / "sources").mkdir(parents=True, exist_ok=True)
    pdf_path = seq_folder / "sources" / "chart.pdf"
    pdf_path.write_bytes(make_standard_pdf([["11", "Figure 1: Speed"], ["12", "Table 2: Delay"]]))
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Visual Transit Data",
                authors=("SecretVisualAuthor, K.",),
                year="2024",
                locator="sources/chart.pdf",
                file_sha256=file_sha256(pdf_path),
                printed_pages=("11", "12"),
            ),
        )
    )
    pdf_paths, idx_maps = load_verified_pdf_page_index_maps(seq_id, catalog, base_dir=seq_folder)
    sec = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown=(
            "Figure 1 shows urban commuter bus speeds increased substantially across twelve corridors [@S1, p. 11]. "
            "Delay fell [Miller, 2018, cited in @S1, p. 12]."
        ),
    )
    ms = _build_manuscript(seq_id, (sec,))

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("V0152Vis"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")

    seen_qids: list[set[str]] = []

    def fake_mm_post(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        seen_qids.append(set(body["questions"].keys()))
        ans: dict[str, Any] = {}
        for qid, spec in body["questions"].items():
            if qid == "prompt_injection_detected":
                ans[qid] = {"probability": 0.05}
            elif qid == "c01_secondary":
                ans[qid] = {"probability": 0.88}
            elif spec["type"] == "choice":
                ans[qid] = {"choice": "supported"}
            else:
                ans[qid] = {"probability": 0.05}
        return _resp({"answers": ans})

    monkeypatch.setattr(safe_url, "open_url", fake_mm_post)
    mm_res = claim_audit.audit_draft_grounding(
        seq_id,
        ms,
        evidence=catalog,
        verified_pdf_paths=pdf_paths,
        page_visual_metrics=idx_maps,
        cache_dir=seq_folder,
        enable_text_lane=False,
    )
    assert len(seen_qids) == 1
    assert seen_qids[0] == {
        "c01",
        "c01_rev",
        "c01_secondary",
        "c02",
        "c02_rev",
        "prompt_injection_detected",
    }
    assert mm_res.advisory_flags == {sec.paragraphs[0][0].sentence_id: ("secondary_citation_risk",)}

    sib_cat = EvidenceCatalog(
        records=(
            catalog.records[0],
            EvidenceRecord(
                source_id="S2",
                title="Sibling Prose Study",
                authors=("SiblingAuthor, M.",),
                year="2024",
                printed_pages=("4",),
            ),
        )
    )
    sib_texts = {"S2": "[p. 4]\n" + ("Sibling transit buses recorded steady peak headways. " * 55)}
    sec_mm_shrink = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown="Figure 1 shows urban bus speeds increased while sibling buses held steady [@S1, p. 11; @S2, p. 4].",
    )
    ms_mm_shrink = _build_manuscript(seq_id, (sec_mm_shrink,))
    mm_shrink_dir = tmp_path / "mm_shrink"
    mm_shrink_dir.mkdir()
    from essay_writer.citations.pdf_visual import extract_pdf_page_visual_attachment
    from essay_writer.decisions import adapter as _dc_mm

    _att_mm = extract_pdf_page_visual_attachment(pdf_path, 0, essay_id=seq_id, max_bytes=1_200_000)
    assert _att_mm is not None
    _cand_mm = claim_audit._GroundingCandidate(
        order_idx=0,
        section_id="sec-1",
        unit=sec_mm_shrink.paragraphs[0][0],
        preceding_text=None,
        text_anchors=(
            claim_audit._GroundingTextAnchor(
                source_id="S1", raw_page="11", selected_tokens=("11",)
            ),
            claim_audit._GroundingTextAnchor(source_id="S2", raw_page="4", selected_tokens=("4",)),
        ),
        visual_refs=(
            claim_audit._GroundingVisualRef(source_id="S1", token="11", pdf_page_idx=0),  # noqa: S106
        ),
        priority_tier=3,
    )
    _mm_full_t, _mm_full_q, _, _ = claim_audit._build_multimodal_claim_envelope(
        [("S1", 0)],
        [_cand_mm],
        sib_cat,
        {("S1", 0): {"11"}},
        source_texts_by_id=sib_texts,
        page_maps_by_source_id=None,
        page_visual_metrics=idx_maps,
        sentence_limit=600,
        sibling_page_limit=3000,
    )
    _mm_small_t, _mm_small_q, _, _ = claim_audit._build_multimodal_claim_envelope(
        [("S1", 0)],
        [_cand_mm],
        sib_cat,
        {("S1", 0): {"11"}},
        source_texts_by_id=sib_texts,
        page_maps_by_source_id=None,
        page_visual_metrics=idx_maps,
        sentence_limit=140,
        sibling_page_limit=120,
    )
    _mm_full_b = _dc_mm.build_multimodal_decision_request_body(
        _dc_mm.MAX_MODEL_PLACEHOLDER, _mm_full_t, [_att_mm], _mm_full_q
    )
    _mm_small_b = _dc_mm.build_multimodal_decision_request_body(
        _dc_mm.MAX_MODEL_PLACEHOLDER, _mm_small_t, [_att_mm], _mm_small_q
    )
    assert _mm_full_b is not None and _mm_small_b is not None and len(_mm_small_b) < len(_mm_full_b)
    monkeypatch.setattr(safe_url, "MAX_MULTIMODAL_POST_BODY_BYTES", len(_mm_small_b) + 10)
    res_mm_shrink = claim_audit.audit_draft_grounding(
        seq_id,
        ms_mm_shrink,
        evidence=sib_cat,
        source_texts_by_id=sib_texts,
        verified_pdf_paths=pdf_paths,
        page_visual_metrics=idx_maps,
        cache_dir=mm_shrink_dir,
        enable_text_lane=False,
    )
    assert len(res_mm_shrink.verdicts) == 1
    assert res_mm_shrink.advisory_flags == {
        sec_mm_shrink.paragraphs[0][0].sentence_id: ("secondary_citation_risk",)
    }
    mm_shrink_file = mm_shrink_dir / audit_cache.AUDIT_CACHE_FILENAME
    if mm_shrink_file.exists():
        mm_doc = json.loads(mm_shrink_file.read_text(encoding="utf-8"))
        assert mm_doc["namespaces"]["claim_multimodal"]["entries"] == {}
    monkeypatch.undo()
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("V0152Vis"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")
    monkeypatch.setattr(safe_url, "open_url", fake_mm_post)

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    monkeypatch.setattr(safe_url, "MAX_MULTIMODAL_POST_BODY_BYTES", 100)
    audit_cache.reset_audit_cache_for_tests()
    too_big_dir = tmp_path / "mm_too_big"
    too_big_dir.mkdir()
    claim_audit.audit_draft_grounding(
        seq_id,
        ms,
        evidence=catalog,
        verified_pdf_paths=pdf_paths,
        page_visual_metrics=idx_maps,
        cache_dir=too_big_dir,
        enable_text_lane=False,
    )
    ev_rows = [
        json.loads(line)
        for line in ml_events_path().read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        r.get("error") == "payload_too_large" and "questions=6" in r.get("reason", "")
        for r in ev_rows
    )


def test_visual_lane_records_provenance_run_and_fallback_hops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.parse

    from helpers import make_standard_pdf

    from essay_writer.decisions import adapter as decision_client
    from essay_writer.decisions import provenance_summary
    from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.engine.evidence_verify import load_verified_pdf_page_index_maps
    from essay_writer.workspace.fingerprint import file_sha256
    from tests._decision_audit_helpers import _write_authorized_user_adc

    seq_id = "URB9699-1"
    seq_folder = tmp_path / "vis_prov"
    seq_folder.mkdir(mode=0o700)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir()
    pdf_path = sources_dir / "chart.pdf"
    pdf_path.write_bytes(make_standard_pdf([["11", "Figure 1: Peak delay"]]))

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Charts Study",
                authors=("Doe, Jane",),
                year="2024",
                locator="sources/chart.pdf",
                file_sha256=file_sha256(pdf_path),
                printed_pages=("11",),
            ),
        )
    )
    pdf_paths, idx_maps = load_verified_pdf_page_index_maps(seq_id, catalog, base_dir=seq_folder)
    sec = parse_section_markdown(
        section_id="sec-1",
        heading="Results",
        body_markdown="Figure 1 shows peak delay fell sharply [@S1, p. 11].",
    )
    ms = _build_manuscript(seq_id, (sec,))

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("VisProv"))
    gcloud_dir = tmp_path / "gcloud_vis_prov"
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    _write_authorized_user_adc(gcloud_dir)
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(gcloud_dir))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-proj-1")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "auto")

    def _fake_vis_open(url: str, **_kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        if host == "generativelanguage.googleapis.com":
            return _resp({"error": "rate_limited"}, status=429)
        if host == "oauth2.googleapis.com":
            return _resp({"access_token": "ya29." + "fakeVisTok", "expires_in": 3600})
        return _resp(
            {
                "answers": {
                    "c01": {"choice": "supported"},
                    "c01_rev": {"probability": 0.05},
                    "c01_secondary": {"probability": 0.05},
                    "prompt_injection_detected": {"probability": 0.01},
                }
            }
        )

    monkeypatch.setattr(safe_url, "open_url", _fake_vis_open)
    res = claim_audit.audit_draft_grounding(
        seq_id,
        ms,
        evidence=catalog,
        verified_pdf_paths=pdf_paths,
        page_visual_metrics=idx_maps,
        cache_dir=seq_folder,
        is_archived=False,
        is_live=lambda: True,
        enable_visual_lane=True,
        enable_text_lane=False,
    )
    assert len(res.verdicts) == 1
    summary = provenance_summary.summarize_decision_audit_provenance(seq_folder)
    assert summary is not None
    assert summary["lanes"]["claim_audit_visual"] == [
        {
            "provider": "google_cloud",
            "model": decision_client.DEFAULT_GOOGLE_MODEL,
            "prompt_version": audit_cache.MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
        }
    ]
    assert summary["fallback_hops"] == [
        {
            "stage": "claim_audit_visual",
            "failed_provider": "gemini",
            "outcome": "rate_limited",
            "backup_used": "google_cloud",
            "fallback_to_local": False,
        }
    ]
    details = provenance_summary.summarize_decision_check_details(
        seq_folder, ir_sha256=ms.ir_sha256
    )
    assert details is not None
    assert len(details["draft_items"]) == 1
    assert details["draft_items"][0]["lane"] == "visual"
    assert details["draft_items"][0]["source_ids"] == ["S1"]
