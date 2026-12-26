"""Regression tests for full-width email redaction, CJK IME citations/bullets, and child AI-use declarations."""

from __future__ import annotations

import time

import pytest

from essay_writer.citations.writer_markers import parse_markers
from essay_writer.diagnostics import redaction as diag_redaction
from essay_writer.domain.ai_declaration import build_ai_use_declaration
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    ManuscriptIR,
    SectionIR,
    SentenceUnit,
    WordBand,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    replace_citation_markers_with_slots,
    split_sentences,
    strip_citation_markers,
)
from essay_writer.domain.stylometry import (
    _measure_citation_ratio,
    compute_stylometric_profile,
)
from essay_writer.domain.stylometry_cleaning import (
    BULLET_PREFIX_RE,
    classify_student_seed,
    scrub_excerpt,
)
from essay_writer.engine.gates import blocked_cover_field_keys, run_unified_gates
from essay_writer.word.writing_sheet import _format_source_tags
from essay_writer.word.writing_sheet_extract import extract_student_seed_notes
from essay_writer.workspace import voice_profile

# ---------------------------------------------------------------------------
# L12: Full-width email detection & redaction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_email", "prefix", "suffix"),
    [
        ("alice＠example.com", "聯絡", "查詢"),
        ("ａｌｉｃｅ@example.com", "聯絡", "查詢"),
        ("ａｌｉｃｅ＠ｅｘａｍｐｌｅ．ｃｏｍ", "聯絡", "查詢"),
        ("ＡＬＩＣＥ＠ＥＸＡＭＰＬＥ．ＯＲＧ", "", ""),
        ("alice＠example.invalid", "（", "）"),
        ("alice﹫example﹒com", "聯繫 ", "。"),
        ("user１＠sub－domain．example．com", "ｅｍａｉｌ：", "，謝謝"),
        ("alice＠example.com", "聯絡", "²"),
        ("alice＠example.com", "聯絡", "-查詢"),
    ],
)
def test_fullwidth_emails_redacted_across_all_surfaces(
    raw_email: str,
    prefix: str,
    suffix: str,
) -> None:
    text = f"{prefix}{raw_email}{suffix}"

    assert diag_redaction.redact_text(text) == f"{prefix}{diag_redaction.REDACTED}{suffix}"
    assert diag_redaction.scrub(text) == f"{prefix}{diag_redaction.REDACTED}{suffix}"
    assert (
        diag_redaction.scrub_preserving_paths(text) == f"{prefix}{diag_redaction.REDACTED}{suffix}"
    )
    assert (
        diag_redaction.redact_bytes(text.encode("utf-8"))
        == f"{prefix}{diag_redaction.REDACTED}{suffix}".encode()
    )

    expected_excerpt = " ".join(f"{prefix}[redacted-email]{suffix}".split())
    assert scrub_excerpt(text) == expected_excerpt

    cleaned_voice = voice_profile._strip_inline_sensitive_tokens(text)
    assert raw_email not in cleaned_voice
    assert "example" not in cleaned_voice.casefold()
    assert "ｅｘａｍｐｌｅ" not in cleaned_voice

    cover = CoverSpec(required_fields=(), anonymous_marking=True, field_values=(("Note", text),))
    assert blocked_cover_field_keys(cover) == ["Note"]


def test_fullwidth_email_redaction_preserves_non_email_unicode_and_paths() -> None:
    raw = (
        "聯絡方式：ﬁle ² ﬂow /Users/student/notes/ﬁle²-香港.pdf ａｌｉｃｅ＠ｅｘａｍｐｌｅ．ｃｏｍ"
    )
    assert (
        diag_redaction.scrub_preserving_paths(raw)
        == "聯絡方式：ﬁle ² ﬂow /Users/student/notes/ﬁle²-香港.pdf [redacted]"
    )
    assert (
        diag_redaction.redact_text(raw)
        == "聯絡方式：ﬁle ² ﬂow <home>/notes/ﬁle²-香港.pdf [redacted]"
    )
    path_with_email = "/Users/student/alice＠example.com/draft.md"
    assert (
        diag_redaction.scrub_preserving_paths(path_with_email)
        == "/Users/student/[redacted]/draft.md"
    )
    untouched = "聯絡方式：香港 123 m² ﬁle ﬂow /Users/student/notes/report.pdf"
    assert diag_redaction.scrub_preserving_paths(untouched) == untouched
    assert scrub_excerpt("香港 123 m² ﬁle ﬂow") == "香港 123 m² ﬁle ﬂow"


def test_fullwidth_email_negative_and_boundary_cases() -> None:
    overlong_local = "ａ" * 65 + "@example.com"
    assert diag_redaction.redact_text(overlong_local) == overlong_local
    assert scrub_excerpt(overlong_local) == overlong_local

    # Standalone full-width email line is treated as a header line and dropped in voice profile.
    assert voice_profile._is_header_line("ａｌｉｃｅ＠ｅｘａｍｐｌｅ．ｃｏｍ") is True
    sample = (
        "ａｌｉｃｅ＠ｅｘａｍｐｌｅ．ｃｏｍ\n\n"
        "Public transit subsidies help commuters reach work on time across the metropolitan network "
        "when agencies coordinate fares and publish reliable schedules for residents."
    )
    excerpts = voice_profile.extract_sample_excerpts(sample, allow_file=False)
    assert len(excerpts) == 1
    assert "ｅｘａｍｐｌｅ" not in excerpts[0]

    # CJK/small-form punctuation variants and zero-width characters inside emails.
    zw_cases = [
        ("alice\u200b@example.com", "聯絡", "查詢"),
        ("alice@ex\u200bample.com", "聯絡", "查詢"),
        ("alice\u200c＠\u200dexample\ufeff。\u2060com", "聯絡", "查詢"),
        ("alice＠example。com", "聯絡", "查詢"),
        ("alice@example。com", "聯絡", "查詢"),
        ("alice＠example｡com", "聯絡", "查詢"),
        ("alice﹫example﹒com", "聯絡", "查詢"),
        ("alice﹢tag﹪bob﹣1＠example。com", "聯絡", "查詢"),
        ("alice@example.com", "Contact ", "。Next"),
        ("alice@example.com", "聯絡 ", "。下一句"),
        ("alice@example.com", "Contact ", "。next"),
    ]
    for raw_email, prefix, suffix in zw_cases:
        text = f"{prefix}{raw_email}{suffix}"
        assert diag_redaction.redact_text(text) == f"{prefix}{diag_redaction.REDACTED}{suffix}", (
            text
        )
        assert diag_redaction.scrub(text) == f"{prefix}{diag_redaction.REDACTED}{suffix}", text
        assert (
            diag_redaction.scrub_preserving_paths(text)
            == f"{prefix}{diag_redaction.REDACTED}{suffix}"
        ), text
        expected_excerpt = " ".join(f"{prefix}[redacted-email]{suffix}".split())
        assert scrub_excerpt(text) == expected_excerpt, text
        cleaned_voice = voice_profile._strip_inline_sensitive_tokens(text)
        assert "example" not in cleaned_voice.casefold(), text
        assert "ｅｘａｍｐｌｅ" not in cleaned_voice, text
        cover = CoverSpec(
            required_fields=(), anonymous_marking=True, field_values=(("Note", text),)
        )
        assert blocked_cover_field_keys(cover) == ["Note"], text
        if suffix in ("。Next", "。下一句", "。next"):
            assert suffix in diag_redaction.redact_text(text)
            assert suffix in scrub_excerpt(text)

    # Multi-label domain with CJK full stop and ccTLD.
    sub_cjk = "alice@" + "sub" + "。example。com"
    assert diag_redaction.redact_text(f"Contact {sub_cjk} today") == "Contact [redacted] today"
    cc_cjk = "alice@" + "example.co" + "。uk"
    assert diag_redaction.redact_text(f"Contact {cc_cjk} today") == "Contact [redacted] today"
    info_cjk = "alice@" + "sub.example" + "。info"
    assert diag_redaction.redact_text(f"Contact {info_cjk} today") == "Contact [redacted] today"
    assert scrub_excerpt(f"Contact {info_cjk} today") == "Contact [redacted-email] today"
    site_cjk = "alice@" + "example.co" + "。site"
    assert diag_redaction.redact_text(f"Contact {site_cjk} today") == "Contact [redacted] today"
    assert scrub_excerpt(f"Contact {site_cjk} today") == "Contact [redacted-email] today"

    # Two emails separated by CJK full stop must both be fully redacted.
    pair_cases = [
        (
            "alice@example.com。bobby@example.org",
            "[redacted]。[redacted]",
            "[redacted-email]。[redacted-email]",
        ),
        (
            "Contact alice@example.com。Alice@example.org",
            "Contact [redacted]。[redacted]",
            "Contact [redacted-email]。[redacted-email]",
        ),
        (
            "alice@example.com。bob@example.org",
            "[redacted]。[redacted]",
            "[redacted-email]。[redacted-email]",
        ),
        (
            "alice@example.com。bob.smith@example.org",
            "[redacted]。[redacted]",
            "[redacted-email]。[redacted-email]",
        ),
        (
            "alice\u200b@example.com。bobby@example.org",
            "[redacted]。[redacted]",
            "[redacted-email]。[redacted-email]",
        ),
    ]
    for raw_pair, expected_diag, expected_scrub in pair_cases:
        assert diag_redaction.redact_text(raw_pair) == expected_diag, raw_pair
        assert diag_redaction.scrub(raw_pair) == expected_diag, raw_pair
        assert scrub_excerpt(raw_pair) == expected_scrub, raw_pair
        cleaned_voice = voice_profile._strip_inline_sensitive_tokens(raw_pair)
        assert "example" not in cleaned_voice.casefold(), raw_pair

    # Zero-width chars outside the email are preserved alongside compatibility glyphs.
    mixed = "a\u200bb ﬁle ² /Users/student/doc.pdf alice\u200b@example.com"
    assert (
        diag_redaction.scrub_preserving_paths(mixed)
        == "a\u200bb ﬁle ² /Users/student/doc.pdf [redacted]"
    )

    # Adversarial long input stays linear-time.
    adversarial = "ａ．" * 4000 + "＠" + "ｂ．" * 4000 + "１"
    start = time.process_time()
    assert diag_redaction.redact_text(adversarial) == adversarial
    assert scrub_excerpt(adversarial, max_chars=20000) == adversarial
    assert voice_profile._strip_inline_sensitive_tokens(adversarial) == adversarial
    assert time.process_time() - start < 2.0

    # Long CJK-full-stop-chained email stream must stay strictly linear-time.
    chained = "a@example.com。" * 5000
    expected_diag = "[redacted]。" * 5000
    expected_excerpt = "[redacted-email]。" * 5000
    start = time.process_time()
    assert diag_redaction.redact_text(chained) == expected_diag
    assert scrub_excerpt(chained, max_chars=len(expected_excerpt) + 10) == expected_excerpt
    assert time.process_time() - start < 2.0


def test_anonymous_marking_front_text_blocks_fullwidth_email() -> None:
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="How does housing policy affect equity?",
        word_band=WordBand(min_words=1, max_words=2000, target_words=500),
        cover_spec=CoverSpec(required_fields=(), anonymous_marking=True),
        required_headings=(),
        rubric_criteria=(),
        gather_floor=1,
    )
    manuscript = ManuscriptIR(
        sequence_id="URB9901-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Housing Policy Review",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s1",
                            origin="assistant",
                            text="Contact ａｌｉｃｅ＠ｅｘａｍｐｌｅ．ｃｏｍ for supplementary data.",
                        ),
                    ),
                ),
            ),
        ),
    )
    report = run_unified_gates(manuscript, contract=contract)
    codes = {f.code for f in report.blockers}
    assert "contract-anonymous-marking-violation" in codes


# ---------------------------------------------------------------------------
# L13: Chinese page forms, full-width p./pp. dots, and ideographic comma
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("marker", "expected_anchors"),
    [
        ("（@S1，第5至8頁）", [("S1", "5-8")]),
        ("（@S1，第5到8页）", [("S1", "5-8")]),
        ("［@S1，第５至８頁］", [("S1", "5-8")]),
        ("[@S1, 第 5 到 8 页]", [("S1", "5-8")]),
        ("（@S1，頁5）", [("S1", "5")]),
        ("（@S1，页5）", [("S1", "5")]),
        ("（@S1，頁5-8）", [("S1", "5-8")]),
        ("（@S1，页5-8）", [("S1", "5-8")]),
        ("（@S1，頁5至8）", [("S1", "5-8")]),
        ("（@S1，頁５－８）", [("S1", "5-8")]),
        ("（@S1，p．５）", [("S1", "5")]),
        ("（@S1，p． ５）", [("S1", "5")]),
        ("（@S1，pp．５－８）", [("S1", "5-8")]),
        ("（@S1，pp． ５－８）", [("S1", "5-8")]),
        ("（@S1、@S2）", [("S1", None), ("S2", None)]),
        ("（@S1、@S2，第5至8頁）", [("S1", None), ("S2", "5-8")]),
        ("（@S1，頁5、@S2，頁8）", [("S1", "5"), ("S2", "8")]),
        ("[@S1、@S2]", [("S1", None), ("S2", None)]),
    ],
)
def test_chinese_page_forms_and_ideographic_comma(
    marker: str,
    expected_anchors: list[tuple[str, str | None]],
) -> None:
    sentence = f"研究指出{marker}。"
    anchors = extract_citation_anchors(sentence)
    assert [(a.source_id, a.page) for a in anchors] == expected_anchors

    stripped = strip_citation_markers(sentence)
    assert stripped == "研究指出 。"

    slots = {"S1": "src01", "S2": "src02"}
    expected_slot_str = "; ".join(dict.fromkeys(slots[sid] for sid, _ in expected_anchors))
    assert (
        replace_citation_markers_with_slots(sentence, slots) == f"研究指出[{expected_slot_str}]。"
    )
    assert split_sentences(sentence) == [sentence]


@pytest.mark.parametrize(
    ("marker", "expected_page"),
    [
        ("［Bloggs，1995，cited in @S1，p．５］", "5"),
        ("［Bloggs，1995，cited in @S1，pp．５－８］", "5-8"),
        ("（Bloggs，1995，cited in @S1，第5至8頁）", "5-8"),
        ("（Bloggs，1995，cited in @S1，頁5）", "5"),
    ],
)
def test_secondary_citations_with_chinese_and_fullwidth_pages(
    marker: str,
    expected_page: str,
) -> None:
    text = f"早期研究{marker}。"
    anchors = extract_citation_anchors(text)
    assert len(anchors) == 1
    assert anchors[0].source_id == "S1"
    assert anchors[0].page == expected_page
    assert anchors[0].primary_author == "Bloggs"
    assert anchors[0].primary_year == "1995"
    assert strip_citation_markers(text) == "早期研究 。"


def test_fullwidth_brackets_validated_and_secondary_no_space_aligned() -> None:
    # Secondary citations without space after ASCII or full-width dot must preserve metadata.
    for marker in (
        "[Smith, 2020, cited in @S1, p.12]",
        "（Smith, 2020, cited in @S1, p.12）",
        "（Smith, 2020, cited in @S1, p．12）",
    ):
        anchors = extract_citation_anchors(f"研究指出{marker}。")
        assert len(anchors) == 1
        assert anchors[0].source_id == "S1"
        assert anchors[0].page == "12"
        assert anchors[0].primary_author == "Smith"
        assert anchors[0].primary_year == "2020"
        scan = parse_markers(f"研究指出{marker}。")
        assert scan.broken == (), marker
        assert len(scan.spans) == 1
        assert scan.spans[0].items[0].page == "12"
        assert scan.spans[0].items[0].primary_author == "Smith"
        assert scan.spans[0].items[0].primary_year == "2020"

    # Malformed @S-containing full-width brackets must be flagged broken instead of falling back.
    for bad in (
        "（@S1, p. 999; note）",
        "［@S1, 第999頁; extra］",
        "（@S1, p. 12-15）",
        "（Smith, 2020, cited in @S1, bad）",
        "【@S1, 第999頁；extra】",
        "（@S12３）",
        "［@S1, p. 999; （note）］",
        "【@S1, p. 999; ［note］】",
        "［@S1, 第999頁; （extra）］",
        "（Smith, 2020, cited in @S1, p. 999 ［x］）",
        "（@S1, p. 999 []）",
        "（Smith, 2020, cited  in @S1, Chapter 99; extra）",
        "（Smith, 2020, cited\u3000in @S1; extra）",
        "（Smith, 2020, cited\tin @S1; extra）",
        "（Smith, 2020, cited  in @S1, Chapter 99",
        "［（note） @S1, p. 999］",
        "【[] @S1, p. 999】",
        "（Smith, 2020, （a）, cited in @S1, p. 999）",
        "［［note］ @S1, p. 999］",
    ):
        scan = parse_markers(f"研究指出{bad}。")
        assert scan.broken, f"Expected broken marker for {bad}"

    # Repeated unclosed / deeply nested full-width brackets must stay linear-time.
    for adversarial in (
        "（" * 5000 + "@S1",
        "【" * 5000 + "@S1",
        "［" * 5000 + "@S1",
        "【" + "（" * 5000 + "@S1",
        "［" + "（" * 5000 + "@S1" + "］",
        "（" * 5000 + "［" + "a" * 5000 + "@S1" + "）" * 5000,
        "【" * 5000 + "（" + "a" * 50000 + "@S1" + "）" + "】" * 5000,
    ):
        start = time.process_time()
        scan = parse_markers(adversarial)
        assert scan.broken
        assert time.process_time() - start < 2.0

    for adversarial, expected_ids in (
        ("（" * 5000 + "［］" + "a" * 5000 + "@S1", ()),
        ("（" * 5000 + "［］" * 5000 + "@S1" + "）" * 5000, ("S1",)),
        ("（x @S1 " * 5000, ("S1",)),
        ("".join(f"（x @S{i} " for i in range(1, 5001)), tuple(f"S{i}" for i in range(1, 5001))),
    ):
        start = time.process_time()
        scan = parse_markers(adversarial)
        assert scan.broken == ()
        assert scan.ids == expected_ids
        assert time.process_time() - start < 2.0

    start = time.process_time()
    ws_scan = parse_markers("（" * 5000 + " " * 50000 + "@S1")
    assert ws_scan.broken
    assert time.process_time() - start < 2.0

    # Span-index boundary checks for `cited in` and locator regexes inside （...）.
    assert parse_markers("（a cited in @S1").broken
    assert parse_markers("（a @S1, p. 12").broken
    # Matches strictly inside `（...）` cause outer hard brackets to descend into the paren.
    assert parse_markers("【見（a cited in @S1）】").broken == ("（a cited in @S1）",)
    assert parse_markers("【見（a @S1, p. 12）】").broken == ("（a @S1, p. 12）",)
    # Matches crossing the closing `）` boundary do not trigger descent into the paren.
    assert parse_markers("【見（a cited ） in @S1】").broken == ("【見（a cited ） in @S1】",)
    assert parse_markers("【見（a @S1, ）p. 12】").broken == ("【見（a @S1, ）p. 12】",)

    # Unclosed hard brackets wrapping full-width parentheses must fail closed as broken (F2).
    for unclosed_hard in (
        "［（note @S1",
        "【（note @S1",
        "［（note @S1, Chapter 999",
        "［（note @S1）",
    ):
        scan = parse_markers(unclosed_hard)
        assert scan.broken, f"Expected broken marker for {unclosed_hard}"
        assert scan.spans == (), f"Expected no spans for {unclosed_hard}"

    # Closed hard brackets wrapping non-citation parentheticals must fail closed as broken (F3).
    for bad_nested_paren in (
        "［（note @S1）］",
        "【（如 @S1 所述）】",
        "［（note @S1） garbage］",
        "［（note @S1, Chapter 999）］",
    ):
        scan = parse_markers(bad_nested_paren)
        assert scan.broken, f"Expected broken marker for {bad_nested_paren}"
        assert scan.spans == (), f"Expected no spans for {bad_nested_paren}"

    # Closed hard brackets wrapping genuine citation parentheticals still parse cleanly.
    for valid_nested_paren in (
        "【見（@S1, p. 12）】",
        "［見（@S1, p. 12）］",
    ):
        scan = parse_markers(valid_nested_paren)
        assert scan.broken == (), valid_nested_paren
        assert scan.spans[0].items[0].source_id == "S1"
        assert scan.spans[0].items[0].page == "12"

    start = time.process_time()
    deep_nested = "（" * 5000 + "@S1" + "）" * 5000
    assert parse_markers(deep_nested).ids == ("S1",)
    assert time.process_time() - start < 2.0

    # Legitimate prose asides inside full-width parentheses remain narrative citations.
    aside = "政策（如 @S1 所述，香港樓價升咗三成）值得關注。"
    aside_scan = parse_markers(aside)
    assert aside_scan.broken == ()
    assert len(aside_scan.spans) == 1
    assert aside_scan.spans[0].form == "narrative"
    assert aside_scan.ids == ("S1",)

    # Valid nested full-width brackets still parse cleanly.
    nested = "【見 ［@S1, p. 12］】"
    nested_scan = parse_markers(nested)
    assert nested_scan.broken == ()
    assert nested_scan.spans[0].items[0].source_id == "S1"
    assert nested_scan.spans[0].items[0].page == "12"


def test_invalid_chinese_page_ranges_and_suffixes_rejected() -> None:
    for invalid in (
        "（@S1，第8至5頁）",
        "（@S1，頁5foo）",
        "（@S1，第5至8頁bar）",
    ):
        anchors = extract_citation_anchors(f"研究指出{invalid}。")
        assert [(a.source_id, a.page) for a in anchors] == [("S1", None)]


# ---------------------------------------------------------------------------
# L14: Full-width source markers in Writing Sheet notes
# ---------------------------------------------------------------------------


def test_writing_sheet_extract_normalizes_fullwidth_source_markers() -> None:
    extracted = {
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": [
                    "香港樓價太高 ＠S1",
                    "交通費貴 @S１",
                    "租金負擔重（＠Ｓ１，第５至８頁）",
                    "多源佐證 ＠ｓ１２",
                    (
                        "Email note "
                        + "alice"
                        + "＠"
                        + "s1.example.com"
                        + " and "
                        + "bob"
                        + "@"
                        + "s2.example.org"
                    ),
                    "Non-ASCII email " + "山田" + "＠" + "s12.example.com",
                    "Accented email " + "café" + "＠" + "S1.example.com",
                    "Hyphen domain " + "山田" + "＠" + "s12-sub.example.com",
                    "Small-dot domain " + "山田" + "＠" + "s12﹒example﹒com",
                    "Digit-label domain " + "山田" + "＠" + "s12.123.example.com",
                ],
            }
        ]
    }
    notes = extract_student_seed_notes(extracted)
    assert [n.citation_ids for n in notes] == [
        ("S1",),
        ("S1",),
        ("S1",),
        ("S12",),
        (),
        (),
        (),
        (),
        (),
        (),
    ]
    assert notes[0].raw_text == "香港樓價太高 ＠S1"
    assert notes[2].raw_text == "租金負擔重（＠Ｓ１，第５至８頁）"


def test_writing_sheet_format_source_tags_normalizes_and_dedups() -> None:
    assert _format_source_tags(["＠S1", "＠s1", "@S１", "＠Ｓ１", "Ｓ１", "S1", "Smith 2024"]) == [
        "@S1",
        "@Smith 2024",
    ]


# ---------------------------------------------------------------------------
# L15: Full-width trailing digit guard on citation anchors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Claim [@S12３].",
        "Claim （@S12３）.",
        "Claim ［@S12３］.",
        "Claim 【@S12３】.",
        "Claim @S12３.",
        "Claim [Bloggs, 1995, cited in @S12３].",
    ],
)
def test_fullwidth_trailing_digit_prevents_prefix_misattribution(text: str) -> None:
    assert extract_citation_anchors(text) == ()
    assert strip_citation_markers(text) == text
    assert replace_citation_markers_with_slots(text, {"S12": "src12", "S1": "src01"}) == text


def test_mixed_invalid_fullwidth_digit_and_valid_anchor_does_not_misattribute_prefix() -> None:
    text = "Claim [@S12３; @S1]."
    anchors = extract_citation_anchors(text)
    assert [a.source_id for a in anchors] == ["S1"]
    assert all(a.source_id != "S12" for a in anchors)


# ---------------------------------------------------------------------------
# L18: CJK bullets and full-width parenthetical citation counting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bullet",
    [
        "●香港樓價太高",
        "■香港樓價太高",
        "◆香港樓價太高",
        "● 交通問題",
        "-香港樓價太高",
        "*香港樓價太高",
        "–香港樓價太高",
        "—香港樓價太高",
    ],
)
def test_new_cjk_bullets_matched(bullet: str) -> None:
    assert BULLET_PREFIX_RE.match(bullet) is not None
    assert classify_student_seed(bullet) == "bullet"


@pytest.mark.parametrize(
    "non_bullet",
    [
        "-foo",
        "-5 degrees",
        "--urgent",
        "●foo",
    ],
)
def test_non_cjk_unspaced_markers_remain_non_bullets(non_bullet: str) -> None:
    assert BULLET_PREFIX_RE.match(non_bullet) is None


def test_stylometry_counts_fullwidth_citation_brackets_as_parenthetical() -> None:
    assert _measure_citation_ratio("研究指出（@S1）。") == 0.0
    assert _measure_citation_ratio("研究指出［@S1］。") == 0.0
    assert _measure_citation_ratio("研究指出【@S1，第5至8頁】。") == 0.0
    assert _measure_citation_ratio("研究指出（@S1、@S2）。") == 0.0
    assert _measure_citation_ratio("政策（如 @S1 所述）值得關注。") == 1.0
    assert _measure_citation_ratio("研究指出（@S1），而 @S2 提出相反意見。") == 0.5
    assert _measure_citation_ratio("Claim （@S12３）.") == 0.0

    profile = compute_stylometric_profile(
        ["Transit fares matter for commuting families across urban districts（@S1，第5至8頁）."]
    )
    assert profile.integral_citation_ratio == 0.0


# ---------------------------------------------------------------------------
# L4: Child AI-use declaration provenance slicing after roll-forward
# ---------------------------------------------------------------------------


def test_ai_declaration_slices_provenance_after_last_rolled_forward() -> None:
    events = [
        {"event_type": "contract_saved"},
        {"event_type": "plan_approved"},
        {"event_type": "writing_sheet_imported"},
        {"event_type": "evidence_saved"},
        {"event_type": "manuscript_saved"},
        {"event_type": "review_verdict_saved"},
        {"event_type": "compiled"},
        None,
        "non-mapping-entry",
        {"event_type": " rolled_forward "},
        {"event_type": "writing_sheet_skipped"},
        {"event_type": "manuscript_saved"},
    ]
    decl = build_ai_use_declaration(
        essay_id="URB9901-2",
        question="Does congestion pricing improve bus reliability?",
        genre="essay",
        body_words=650,
        verified_source_count=3,
        cited_source_count=2,
        student_seed_count=0,
        provenance_events=events,  # type: ignore[arg-type]
        review_passed=False,
        student_approved=False,
    )
    assert "writing_sheet_imported" not in decl["checkpoints_approved"]
    assert "writing_sheet_skipped" in decl["checkpoints_approved"]
    assert "plan_approved" not in decl["checkpoints_approved"]
    assert "voice_anchoring" not in decl["stages_assisted"]
    assert "formatting_and_compilation" not in decl["stages_assisted"]
    assert "drafting_assistance" in decl["stages_assisted"]


def test_ai_declaration_multiple_rolled_forward_and_no_rolled_forward() -> None:
    multi_events = [
        {"event_type": "writing_sheet_imported"},
        {"event_type": "rolled_forward"},
        {"event_type": "plan_approved"},
        {"event_type": "rolled_forward"},
        {"event_type": "writing_sheet_skipped"},
        42,
    ]
    child = build_ai_use_declaration(
        essay_id="URB9901-3",
        question="Question?",
        genre="essay",
        body_words=0,
        verified_source_count=0,
        cited_source_count=0,
        student_seed_count=0,
        provenance_events=multi_events,  # type: ignore[arg-type]
        review_passed=False,
        student_approved=False,
    )
    assert child["checkpoints_approved"] == ["writing_sheet_skipped"]
    assert child["stages_assisted"] == []

    # Without rolled_forward, all events remain visible.
    v1 = build_ai_use_declaration(
        essay_id="URB9901-1",
        question="Question?",
        genre="essay",
        body_words=0,
        verified_source_count=0,
        cited_source_count=0,
        student_seed_count=0,
        provenance_events=[{"event_type": "writing_sheet_imported"}],
        review_passed=False,
        student_approved=False,
    )
    assert "writing_sheet_imported" in v1["checkpoints_approved"]
    assert "voice_anchoring" in v1["stages_assisted"]

    # rolled_forward as the very last event yields empty scoped event_types.
    fresh = build_ai_use_declaration(
        essay_id="URB9901-4",
        question="Question?",
        genre="essay",
        body_words=0,
        verified_source_count=0,
        cited_source_count=0,
        student_seed_count=0,
        provenance_events=[
            {"event_type": "writing_sheet_imported"},
            {"event_type": "rolled_forward"},
        ],
        review_passed=False,
        student_approved=False,
    )
    assert fresh["checkpoints_approved"] == []
    assert fresh["stages_assisted"] == []

    # Stale draft_approved_for_compile must not claim final_draft_approved when student_approved=False.
    unapproved = build_ai_use_declaration(
        essay_id="URB9901-5",
        question="Question?",
        genre="essay",
        body_words=500,
        verified_source_count=2,
        cited_source_count=2,
        student_seed_count=0,
        provenance_events=[{"event_type": "draft_approved_for_compile"}],
        review_passed=True,
        student_approved=False,
    )
    assert unapproved["student_approved"] is False
    assert "final_draft_approved" not in unapproved["checkpoints_approved"]
    assert "Final student review and approval remain required" in unapproved["statement"]
