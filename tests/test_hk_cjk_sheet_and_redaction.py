"""Regression tests for CJK email redaction, full-width citations, Writing Sheet parsing, and voice anchoring."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from docx import Document

from decision_model.scrubber import REDACTED as SCRUBBER_REDACTED
from decision_model.scrubber import DefaultTextScrubber
from essay_writer.citations.writer_markers import marker_ids, parse_markers
from essay_writer.diagnostics import redaction as diag_redaction
from essay_writer.domain.ir import SOURCE_ID_RE, CoverSpec, StudentSeedNote
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    replace_citation_markers_with_slots,
    split_sentences,
    strip_citation_markers,
)
from essay_writer.domain.stylometry import (
    compute_stylometric_profile,
    esl_plain_profile,
    standard_profile,
)
from essay_writer.domain.stylometry_cleaning import (
    BULLET_PREFIX_RE,
    classify_student_seed,
    scrub_excerpt,
)
from essay_writer.engine.fsm import apply_micro_writing_sheet
from essay_writer.engine.gates import blocked_cover_field_keys
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.writing_sheet_extract import extract_writing_sheet


def _new_store(tmp_path: Path, name: str, essay_id: str) -> SequenceStore:
    store = SequenceStore(essay_id, db_path=tmp_path / name / "sequence.db")
    store.initialize()
    return store


@pytest.mark.parametrize(
    ("prefix", "local_email", "suffix", "expected_tail"),
    [
        ("聯絡", "student@example.com", "查詢", "查詢"),
        ("", "a@example.com", "香港", "香港"),
        ("聯絡", "alice@example.org", "查詢詳情", "查詢詳情"),
        ("聯絡", "student@example.com", "-查詢", "-查詢"),
        ("", "alice@example.com", "-HK", "-HK"),
        ("", "alice@example.com", "--urgent", "--urgent"),
        ("", "alice@example.com", "-", "-"),
        ("", "alice@example.com", "-foo.bar", ""),
    ],
)
def test_cjk_and_hyphen_adjacent_email_redaction_and_anonymity_gate(
    prefix: str,
    local_email: str,
    suffix: str,
    expected_tail: str,
) -> None:
    text = f"{prefix}{local_email}{suffix}"
    assert scrub_excerpt(text) == f"{prefix}[redacted-email]{expected_tail}"
    assert diag_redaction.scrub(text) == f"{prefix}{diag_redaction.REDACTED}{expected_tail}"
    assert DefaultTextScrubber().scrub(text) == f"{prefix}{SCRUBBER_REDACTED}{expected_tail}"

    cover = CoverSpec(required_fields=(), anonymous_marking=True, field_values=(("Note", text),))
    assert blocked_cover_field_keys(cover) == ["Note"]


@pytest.mark.parametrize(
    ("raw", "expected_sid", "expected_page"),
    [
        ("［@S1，p. 12］", "S1", "12"),
        ("（@S1, p. 12）", "S1", "12"),
        ("【@S1, p. 12】", "S1", "12"),
        ("[@S1，p. 12]", "S1", "12"),
        ("[@S1, pp. 12－15]", "S1", "12-15"),
        ("[@S1, pp. 12～15]", "S1", "12-15"),
        ("[@S1, pp. 12~15]", "S1", "12-15"),
        ("[@S1, pp. 12〜15]", "S1", "12-15"),
        ("[@S1, p. １２]", "S1", "12"),
        ("[@S1, 第12頁]", "S1", "12"),
        ("［@S2，第１２～１５页］", "S2", "12-15"),
        ("（@S3，pp. １２ － １５）", "S3", "12-15"),
    ],
)
def test_fullwidth_citation_brackets_delimiters_dashes_digits_and_cjk_pages(
    raw: str,
    expected_sid: str,
    expected_page: str,
) -> None:
    anchors = extract_citation_anchors(f"研究指出 {raw}。")
    assert len(anchors) == 1
    assert anchors[0].source_id == expected_sid
    assert anchors[0].page == expected_page

    stripped = strip_citation_markers(f"研究指出 {raw}。")
    assert stripped == "研究指出 。"

    slotted = replace_citation_markers_with_slots(
        f"研究指出 {raw}。",
        {expected_sid: "src01"},
    )
    assert slotted == "研究指出 [src01]。"


def test_fullwidth_secondary_and_multi_source_citations_and_prose_parens() -> None:
    text = "政策分析（香港）指出差異［Bloggs，1995，cited in @S1，p. １２；@S2，第15頁］。"
    anchors = extract_citation_anchors(text)
    assert len(anchors) == 2
    assert anchors[0].source_id == "S1"
    assert anchors[0].page == "12"
    assert anchors[0].primary_author == "Bloggs"
    assert anchors[0].primary_year == "1995"
    assert anchors[1].source_id == "S2"
    assert anchors[1].page == "15"

    assert strip_citation_markers(text) == "政策分析（香港）指出差異 。"
    assert (
        replace_citation_markers_with_slots(
            text,
            {"S1": "src01", "S2": "src02"},
            mark_secondary=False,
        )
        == "政策分析（香港）指出差異[src01; src02]。"
    )
    assert (
        replace_citation_markers_with_slots(
            text,
            {"S1": "src01", "S2": "src02"},
            mark_secondary=True,
        )
        == "政策分析（香港）指出差異[secondary via src01; src02]。"
    )

    assert strip_citation_markers("政策分析（香港）維持原樣。") == "政策分析（香港）維持原樣。"
    assert extract_citation_anchors("政策分析（香港）維持原樣。") == ()

    aside = "政策（如 @S1 所述，香港樓價升咗三成）值得關注。"
    aside_anchors = extract_citation_anchors(aside)
    assert len(aside_anchors) == 1
    assert aside_anchors[0].raw_marker == "@S1"
    assert aside_anchors[0].page is None
    assert strip_citation_markers(aside) == "政策（如 所述，香港樓價升咗三成）值得關注。"

    multi_paren = "研究指出（@S1；@S2，第8頁）。"
    multi_anchors = extract_citation_anchors(multi_paren)
    assert [(a.source_id, a.page) for a in multi_anchors] == [("S1", None), ("S2", "8")]
    assert strip_citation_markers(multi_paren) == "研究指出 。"

    bad_cjk_suffix = extract_citation_anchors("研究指出 [@S1, 第12頁foo]。")
    assert len(bad_cjk_suffix) == 1
    assert bad_cjk_suffix[0].source_id == "S1"
    assert bad_cjk_suffix[0].page is None

    assert split_sentences("Research shows rent rose ［@S1, para. 2］ and continues. Next.") == [
        "Research shows rent rose ［@S1, para. 2］ and continues.",
        "Next.",
    ]
    assert split_sentences("Research shows rent rose （@S1, para. 2） and continues. Next.") == [
        "Research shows rent rose （@S1, para. 2） and continues.",
        "Next.",
    ]

    for nested, expected_page, expected_stripped, expected_slotted in (
        ("研究（見 [@S1, p. 12]）指出。", "12", "研究（見 ）指出。", "研究（見 [src01]）指出。"),
        ("研究（見［@S1, p. 12］）指出。", "12", "研究（見 ）指出。", "研究（見[src01]）指出。"),
        ("（如 [@S1] 所述）", None, "（如 所述）", "（如 [src01] 所述）"),
        ("【見 [@S1, p. 12]】", "12", "【見 】", "【見 [src01]】"),
        ("研究【見（@S1, p. 12）】指出。", "12", "研究【見 】指出。", "研究【見[src01]】指出。"),
        ("研究［見（@S1, p. 12）］指出。", "12", "研究［見 ］指出。", "研究［見[src01]］指出。"),
        ("研究【見［@S1, p. 12］】指出。", "12", "研究【見 】指出。", "研究【見[src01]】指出。"),
        ("研究［見【@S1, p. 12】］指出。", "12", "研究［見 ］指出。", "研究［見[src01]］指出。"),
    ):
        nested_anchors = extract_citation_anchors(nested)
        assert len(nested_anchors) == 1
        assert nested_anchors[0].source_id == "S1"
        assert nested_anchors[0].page == expected_page
        assert strip_citation_markers(nested) == expected_stripped
        assert (
            replace_citation_markers_with_slots(nested, {"S1": "src01"}, mark_secondary=True)
            == expected_slotted
        )
        assert split_sentences(nested) == [nested]

    nested_secondary = "【見 ［Bloggs, 1995, cited in @S1, p. 12］】"
    sec_anchors = extract_citation_anchors(nested_secondary)
    assert len(sec_anchors) == 1
    assert sec_anchors[0].source_id == "S1"
    assert sec_anchors[0].page == "12"
    assert sec_anchors[0].primary_author == "Bloggs"
    assert sec_anchors[0].primary_year == "1995"
    assert strip_citation_markers(nested_secondary) == "【見 】"
    sec_slotted = replace_citation_markers_with_slots(
        nested_secondary, {"S1": "src01"}, mark_secondary=True
    )
    assert sec_slotted == "【見 [secondary via src01]】"
    assert "Bloggs" not in sec_slotted
    assert "1995" not in sec_slotted
    assert "12" not in sec_slotted
    assert split_sentences(nested_secondary) == [nested_secondary]

    assert split_sentences("（See note. Ready?） Next sentence.") == [
        "（See note.",
        "Ready?） Next sentence.",
    ]
    assert split_sentences("（見圖一。詳情如下？）下一句。") == ["（見圖一。詳情如下？）下一句。"]

    for open_b, close_b in (("（", "）"), ("［", "］"), ("【", "】")):
        invalid_range = f"研究指出{open_b}@S1, p. 12-15{close_b}。"
        inv_anchors = extract_citation_anchors(invalid_range)
        assert len(inv_anchors) == 1
        assert inv_anchors[0].source_id == "S1"
        assert inv_anchors[0].page is None
        assert strip_citation_markers(invalid_range) == f"研究指出{open_b} , p. 12-15{close_b}。"
        assert (
            replace_citation_markers_with_slots(invalid_range, {"S1": "src01"})
            == f"研究指出{open_b}[src01], p. 12-15{close_b}。"
        )

    for claim_wrap, expected_stripped, expected_slotted in (
        (
            "【fabricated claim 99% @S1】",
            "【fabricated claim 99% 】",
            "【fabricated claim 99% [src01]】",
        ),
        (
            "［fabricated claim 99% @S1］",
            "［fabricated claim 99% ］",
            "［fabricated claim 99% [src01]］",
        ),
    ):
        claim_anchors = extract_citation_anchors(claim_wrap)
        assert len(claim_anchors) == 1
        assert claim_anchors[0].source_id == "S1"
        assert claim_anchors[0].page is None
        assert claim_anchors[0].raw_marker == "@S1"
        assert strip_citation_markers(claim_wrap) == expected_stripped
        assert replace_citation_markers_with_slots(claim_wrap, {"S1": "src01"}) == expected_slotted

    assert extract_citation_anchors("Claim @S1１.") == ()
    assert strip_citation_markers("Claim @S1１.") == "Claim @S1１."
    assert extract_citation_anchors("Claim ［@S1１］.") == ()
    assert strip_citation_markers("Claim ［@S1１］.") == "Claim ［@S1１］."
    assert "S1１" not in parse_markers("Claim @S1１.").ids
    assert "S1１" not in marker_ids("x @S1１")
    assert SOURCE_ID_RE.match("S1１") is None


@pytest.mark.parametrize(
    "draft_line",
    [
        "Your draft：香港樓價太高",
        "Your draft：\n香港樓價太高",
        "Your draft﹕香港樓價太高",
    ],
)
def test_writing_sheet_extract_accepts_unicode_colons(draft_line: str) -> None:
    doc = Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph("[Section guide]")
    doc.add_paragraph("Background： this is normal guide prose.")
    doc.add_paragraph("Note﹕ not a draft label.")
    doc.add_paragraph(draft_line)
    doc.add_paragraph("Summary： additional student prose.")
    buf = io.BytesIO()
    doc.save(buf)

    extracted = extract_writing_sheet(buf.getvalue())
    assert extracted["sections"][0]["paragraphs"] == [
        "香港樓價太高",
        "Summary： additional student prose.",
    ]


@pytest.mark.parametrize(
    "bullet",
    [
        "•香港樓價太高",
        "· 香港樓價太高",
        "・香港樓價太高",
        "▪香港樓價太高",
        "▫香港樓價太高",
        "‣香港樓價太高",
        "◦香港樓價太高",
        "⁃香港樓價太高",
        "1、香港樓價太高",
        "一、香港樓價太高",
        "二、交通配套不足",
        "1．香港樓價太高",
        "１．香港樓價太高",
        "1）香港樓價太高",
        "(1) high rent",
        "（1）香港樓價太高",
        "（一）香港樓價太高",
        "（二）commuting costs",
        "①香港樓價太高",
        "⑳ policy summary",
    ],
)
def test_cjk_and_unicode_bullets_matched(bullet: str) -> None:
    assert BULLET_PREFIX_RE.match(bullet) is not None
    assert classify_student_seed(bullet) == "bullet"


@pytest.mark.parametrize(
    "non_bullet",
    [
        "-5 degrees",
        "1.5 percent growth",
        "１．５％的增長",
        "1．5 percent",
        "（香港）樓價",
        "一個學生嘅意見",
        "(2020) Smith argues that fares rose.",
    ],
)
def test_non_bullets_not_misclassified_by_bullet_regex(non_bullet: str) -> None:
    doc = Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph(f"{non_bullet}\n{non_bullet}")
    buf = io.BytesIO()
    doc.save(buf)
    extracted = extract_writing_sheet(buf.getvalue())
    assert extracted["sections"][0]["paragraphs"] == [f"{non_bullet} {non_bullet}"]


def test_fullwidth_decimals_do_not_force_bullet_classification() -> None:
    assert classify_student_seed("1．5 percent growth helps workers.") != "bullet"
    assert classify_student_seed("１．５ percent growth helps workers.") != "bullet"
    assert classify_student_seed("１．５％的增長") == "bullet"


def test_apply_micro_writing_sheet_all_cjk_preserves_sample_excerpts_and_hashes(
    tmp_path: Path,
) -> None:
    store = _new_store(tmp_path, "samples", "URB9001-1")
    sample_profile = compute_stylometric_profile(
        [
            "Public buses help workers reach morning shifts when councils keep fares simple. "
            "Reliable timetables matter more than short pilot apps."
        ],
        mode="student_samples",
        sample_hashes=("sample-hash-1",),
    )
    store.save_profile(sample_profile, actor="student")

    cjk_notes = (
        StudentSeedNote("n1", "sec-1", "bullet", "香港公屋輪候時間太長 [@S1, p. 4]", ("S1",)),
        StudentSeedNote("n2", "sec-1", "bullet", "交通費對基層影響好大 [@S2, p. 9]", ("S2",)),
    )
    updated, _ms = apply_micro_writing_sheet(store, cjk_notes)

    assert updated.scrubbed_excerpts == sample_profile.scrubbed_excerpts
    assert updated.sample_hashes[0] == "sample-hash-1"
    assert len(updated.sample_hashes) == 3
    assert updated.mode == "student_samples"


def test_apply_micro_writing_sheet_bullets_only_anchors_to_active_baseline(
    tmp_path: Path,
) -> None:
    notes = (
        StudentSeedNote("n1", "sec-1", classify_student_seed("high rent"), "high rent", ()),
        StudentSeedNote(
            "n2",
            "sec-1",
            classify_student_seed("香港公屋輪候好耐"),
            "香港公屋輪候好耐",
            (),
        ),
    )

    esl_store = _new_store(tmp_path, "esl", "URB9002-1")
    esl = esl_plain_profile()
    esl_store.save_profile(esl, actor="student")
    esl_updated, _ = apply_micro_writing_sheet(esl_store, notes)

    assert esl_updated.sentence_len_mean == esl.sentence_len_mean
    assert esl_updated.sentence_len_std == esl.sentence_len_std
    assert esl_updated.clause_depth_mean == esl.clause_depth_mean
    assert esl_updated.nominalization_rate == esl.nominalization_rate
    assert esl_updated.discourse_marker_rate == esl.discourse_marker_rate
    assert esl_updated.passive_voice_ratio == esl.passive_voice_ratio
    assert esl_updated.integral_citation_ratio == esl.integral_citation_ratio
    assert esl_updated.long_word_rate == esl.long_word_rate

    fresh_store = _new_store(tmp_path, "fresh", "URB9003-1")
    std = standard_profile()
    fresh_updated, _ = apply_micro_writing_sheet(fresh_store, notes)

    assert fresh_updated.sentence_len_mean == std.sentence_len_mean
    assert fresh_updated.sentence_len_std == std.sentence_len_std
    assert fresh_updated.clause_depth_mean == std.clause_depth_mean
    assert fresh_updated.nominalization_rate == std.nominalization_rate
    assert fresh_updated.discourse_marker_rate == std.discourse_marker_rate
    assert fresh_updated.passive_voice_ratio == std.passive_voice_ratio
    assert fresh_updated.integral_citation_ratio == std.integral_citation_ratio
    assert fresh_updated.long_word_rate == std.long_word_rate
