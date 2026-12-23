"""Regression tests for UK assignment brief, word-count, rubric, and PDF discovery parsing."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from helpers import make_standard_pdf, open_sequence

from essay_writer.brief.assignment_gate import (
    _highest_band,
    _question_of,
    mark_scheme_text,
    read_assignment,
)
from essay_writer.brief.brief_io import brief_path, marking_table_span
from essay_writer.citations.textutil import (
    citations_excluded_from_text,
    word_band_from_brief_text,
)
from essay_writer.diagnostics.vnext_health import vnext_essay_health
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.paths import BRIEF_NAMES, SCHEME_NAMES, essay_dir, write_last_saved


def _plant_md(module: str, brief: str) -> str:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief, encoding="utf-8")
    return open_sequence(module)


class TestCitationsExcludedFromText:
    @pytest.mark.parametrize(
        "text",
        [
            (
                "Word Limit: 2,500 words (+/- 10%, excluding reference list and bibliography; "
                "in-text citations are included)"
            ),
            (
                "The word count excludes the bibliography and appendices. "
                "In-text citations are included in the word count."
            ),
            "References are excluded; in-text citations are included.",
            "Word count: 2,000 words, including in-text citations.",
            "Citations are included in the word count.",
            "In-text citations count towards the word limit.",
        ],
    )
    def test_uk_included_phrasings_return_false(self, text: str) -> None:
        assert citations_excluded_from_text(text) is False

    @pytest.mark.parametrize(
        "text",
        [
            "Word limit: 2,500 words (excluding in-text citations and references).",
            "In-text citations do not count towards the word count.",
            "In-text citations are excluded from the word limit.",
            "In-text citations are not included in the word count.",
            "Word count: 2,000 words, not including in-text citations.",
        ],
    )
    def test_genuine_exclusions_still_return_true(self, text: str) -> None:
        assert citations_excluded_from_text(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            (
                "The word count excludes the bibliography and appendices. "
                "Use Harvard in-text citations throughout your essay."
            ),
            "References are excluded; format in-text citations using Harvard style.",
            "Word count: 2,000 words.",
        ],
    )
    def test_clause_boundaries_do_not_bleed_exclusions(self, text: str) -> None:
        assert citations_excluded_from_text(text) is None

    def test_word_band_and_assignment_propagate_included_flag(self, workspace: Path) -> None:
        brief = (
            "Module code: UKC1001\n"
            "Genre: essay\n"
            "Question: Critically evaluate municipal flood resilience funding.\n"
            "Word Limit: 2,500 words (+/- 10%, excluding reference list and bibliography; "
            "in-text citations are included)\n"
        )
        band = word_band_from_brief_text(brief)
        assert band["exclude_in_text_citations"] is False
        assert band["min"] == 2250
        assert band["max"] == 2750

        seq = _plant_md("UKC1001", brief)
        record = read_assignment(seq)
        assert record["exclude_in_text_citations"] is False
        assert record["word_band"]["exclude_in_text_citations"] is False


class TestStrictMaximumWordLimits:
    @pytest.mark.parametrize(
        ("text", "expected_min", "expected_max"),
        [
            ("Maximum word count: 2000 words", 1800, 2000),
            ("Maximum word limit: 2,500 words.", 2250, 2500),
            ("Word count: 2,000 words (strict maximum).", 1800, 2000),
            ("Word limit: 2,000 words. The +10% leeway does NOT apply.", 1800, 2000),
            ("Word limit: 2,000 words (no +/- 10%).", 1800, 2000),
            ("Your essay must not exceed 2,000 words.", 1800, 2000),
            ("## Maximum word count\n2,000 words\n", 1800, 2000),
            ("Word count: 2,000 words maximum.", 1800, 2000),
        ],
    )
    def test_strict_maximum_caps_upper_bound_at_stated(
        self, text: str, expected_min: int, expected_max: int
    ) -> None:
        band = word_band_from_brief_text(text)
        assert band["min"] == expected_min
        assert band["max"] == expected_max
        assert band["limit"] == expected_max
        assert band["tolerance"] == 0.0

    @pytest.mark.parametrize(
        ("text", "expected_min", "expected_max"),
        [
            ("Word count: 2,000 words.", 1800, 2200),
            ("Word count: 2,000 words (+/- 10%).", 1800, 2200),
            ("The assignment is 1,800 to 2,200 words.", 1800, 2200),
            ("The assignment is 4,000 words.\nNo more than 12 sources.\n", 3600, 4400),
            (
                "Word count: 2,000 words.\nThe abstract is limited to a maximum of 150 words.\n",
                1800,
                2200,
            ),
            ("Word count: 2,000 words (maximum of 10 references).", 1800, 2200),
            (
                "Word count: 2,000 words. The abstract has a strict maximum of 150 words.",
                1800,
                2200,
            ),
            (
                "Word count: 2,000 words. Strict maximum of 12 sources.",
                1800,
                2200,
            ),
            (
                "Word count: 2,000 words. There is no leeway for late submission.",
                1800,
                2200,
            ),
        ],
    )
    def test_standard_word_limits_keep_normal_band(
        self, text: str, expected_min: int, expected_max: int
    ) -> None:
        band = word_band_from_brief_text(text)
        assert band["min"] == expected_min
        assert band["max"] == expected_max
        if "to" not in text:
            assert band["tolerance"] == 0.1


class TestQuestionExtractionAndFaqGuards:
    @pytest.mark.parametrize(
        ("brief", "expected"),
        [
            (
                "Genre: essay\n"
                "Assessment Task: Critically evaluate UK regional transport devolution.\n",
                "Critically evaluate UK regional transport devolution.",
            ),
            (
                "Genre: essay\n\n"
                "## Assessment Task\n"
                "Critically evaluate UK regional transport devolution.\n\n"
                "## Word Count\n2,500 words.\n",
                "Critically evaluate UK regional transport devolution.",
            ),
            (
                "Genre: report\n"
                "Task Description: Assess grid storage bottlenecks in northern regions.\n",
                "Assess grid storage bottlenecks in northern regions.",
            ),
            (
                "Genre: essay\nPrompt: Explore the limits of inflation targeting.\n",
                "Explore the limits of inflation targeting.",
            ),
            (
                "Genre: essay\n"
                "Essay Title: Critically examine municipal housing finance reforms.\n",
                "Critically examine municipal housing finance reforms.",
            ),
            (
                "Genre: report\nAssessment Title: Urban Freight Decarbonisation Strategy.\n",
                "Urban Freight Decarbonisation Strategy.",
            ),
        ],
    )
    def test_uk_question_labels_extract_question(self, brief: str, expected: str) -> None:
        assert _question_of(brief) == expected

    def test_task_labels_beat_title_labels(self) -> None:
        brief = (
            "Assessment Title: Coursework 1 Essay\n"
            "## Assessment Task\n"
            "Critically evaluate how carbon border adjustments affect manufacturing trade.\n"
        )
        assert (
            _question_of(brief)
            == "Critically evaluate how carbon border adjustments affect manufacturing trade."
        )

    @pytest.mark.parametrize(
        "prompt",
        [
            "Critically evaluate how metropolitan rail investment affects regional productivity.",
            "Briefly assess the trade-offs between carbon pricing and clean-tech subsidies.",
            "Critically examine the governance of municipal housing trusts.",
            "Explore the role of independent fiscal councils in sovereign debt stability.",
        ],
    )
    def test_leading_adverbs_and_verbs_open_task_cues(self, prompt: str) -> None:
        brief = f"Genre: essay\nWord count: 2,500 words.\n\n{prompt}\n"
        assert _question_of(brief) == prompt

    def test_faq_and_rubric_bullets_do_not_hijack_question(self) -> None:
        faq_before_task = (
            "Genre: essay\n\n"
            "Frequently Asked Questions\n"
            "What if my module has more than one piece of assessment?\n"
            "Each component is submitted through its own portal.\n\n"
            "Assessment Task: Critically evaluate how green bonds finance urban infrastructure.\n"
        )
        assert (
            _question_of(faq_before_task)
            == "Critically evaluate how green bonds finance urban infrastructure."
        )

        faq_before_unlabelled_prompt = (
            "Genre: essay\n\n"
            "## Frequently Asked Questions\n"
            "What if my module has more than one piece of assessment?\n"
            "Check the assessment schedule in the module handbook.\n\n"
            "## Overview\n"
            "Critically evaluate how urban transit pricing affects commuter equity.\n"
        )
        assert (
            _question_of(faq_before_unlabelled_prompt)
            == "Critically evaluate how urban transit pricing affects commuter equity."
        )

        faq_only = (
            "Genre: essay\n\n"
            "What if my module has more than one piece of assessment?\n"
            "Submit each component separately via Moodle.\n"
        )
        assert _question_of(faq_only) is None

        unbanded_criteria_before_prompt = (
            "Genre: essay\n\n"
            "## Marking Criteria\n"
            "- Evaluate the strength of your argument and critical synthesis.\n"
            "- Does the submission cite peer-reviewed literature accurately?\n\n"
            "## Brief\n"
            "Critically evaluate coastal flood insurance markets.\n"
        )
        assert (
            _question_of(unbanded_criteria_before_prompt)
            == "Critically evaluate coastal flood insurance markets."
        )

        unbanded_criteria_only = (
            "Genre: essay\n\n"
            "## Assessment Criteria\n"
            "- Discuss key concepts clearly.\n"
            "- Does the essay maintain a coherent structure?\n"
        )
        assert _question_of(unbanded_criteria_only) is None

        plain_criteria_with_blank_before_bullets = (
            "Genre: essay\n\n"
            "Marking Criteria\n\n"
            "- Evaluate the depth of literature synthesis.\n"
            "- Discuss the methodology clearly.\n\n"
            "Critically evaluate how green roofs reduce urban heat islands.\n"
        )
        assert (
            _question_of(plain_criteria_with_blank_before_bullets)
            == "Critically evaluate how green roofs reduce urban heat islands."
        )


class TestUkNotchedMarkingCriteria:
    def test_keele_notched_criteria_heading_and_bands_extract_cleanly(
        self, workspace: Path
    ) -> None:
        brief = (
            "Module code: KEE3001\n"
            "Genre: essay\n"
            "Assessment Task: Critically evaluate devolution in UK transport policy.\n"
            "Word Limit: 2,500 words (+/- 10%, excluding reference list and bibliography; "
            "in-text citations are included)\n\n"
            "Keele University \u2013 Generic Assessment Criteria (Levels 3, 4, 5, and 6)\n\n"
            "Classification   Upper 95   Middle 85   Lower 80\n"
            "First            Outstanding original analysis across all learning outcomes.\n"
            "2:1              Upper 68   Middle 65   Lower 62   Strong critical engagement.\n"
            "2:2              Upper 58   Middle 55   Lower 52   Sound understanding.\n"
            "Pass             Upper 48   Middle 45   Lower 42   Meets threshold criteria.\n"
            "Fail             35   25   15   0   Does not meet learning outcomes.\n"
        )
        span = marking_table_span(brief)
        assert "Keele University" in span
        assert "Upper 95" in span

        seq = _plant_md("KEE3001", brief)
        record = read_assignment(seq)
        assert record["mark_scheme"] is True
        assert record["highest_band"] == "Upper 95"
        assert record["question"] == "Critically evaluate devolution in UK transport policy."
        assert "Upper 95" in mark_scheme_text(seq)

    def test_uk_classification_table_without_numeric_ranges_extracts_scheme(
        self, workspace: Path
    ) -> None:
        brief = (
            "Module code: UKM2001\n"
            "Genre: essay\n"
            "Assessment Task: Critically assess urban air quality regulations.\n\n"
            "University of Example - Assessment Criteria\n"
            "| Criterion | First | 2:1 | 2:2 | Pass | Fail |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| Analysis | Original critique | Strong critique | Sound | Basic | Weak |\n"
        )
        seq = _plant_md("UKM2001", brief)
        record = read_assignment(seq)
        assert record["mark_scheme"] is True
        assert record["highest_band"] == "First"

    def test_prose_mentioning_first_or_pass_is_not_a_mark_scheme(self, workspace: Path) -> None:
        brief = (
            "Module code: UKM2002\n"
            "Genre: essay\n"
            "Assessment Task: Critically assess urban air quality regulations.\n\n"
            "Assessment Criteria\n"
            "Students must first check their draft and pass the ethics review or they may fail.\n"
        )
        assert marking_table_span(brief) == ""
        seq = _plant_md("UKM2002", brief)
        record = read_assignment(seq)
        assert record["mark_scheme"] is False
        assert record["highest_band"] is None

    @pytest.mark.parametrize(
        ("module", "prose_line"),
        [
            (
                "UKM2003",
                "First, students should read the reading list and plan their argument.",
            ),
            (
                "UKM2004",
                "Pass the draft to your tutor for formative feedback before Friday.",
            ),
            (
                "UKM2005",
                "Fail to submit on time and a late penalty will apply.",
            ),
        ],
    )
    def test_line_start_prose_first_pass_fail_is_not_a_mark_scheme(
        self, workspace: Path, module: str, prose_line: str
    ) -> None:
        brief = (
            f"Module code: {module}\n"
            "Genre: essay\n"
            "Assessment Task: Critically assess urban air quality regulations.\n\n"
            "Assessment Criteria\n"
            f"{prose_line}\n"
        )
        assert marking_table_span(brief) == ""
        assert _highest_band(f"Assessment Criteria\n{prose_line}\n") is None
        seq = _plant_md(module, brief)
        record = read_assignment(seq)
        assert record["mark_scheme"] is False
        assert record["highest_band"] is None


class TestPdfBriefAndMarkSchemeDiscovery:
    def test_brief_pdf_and_scheme_pdfs_registered_in_paths(self) -> None:
        assert "brief.pdf" in BRIEF_NAMES
        assert "mark-scheme.pdf" in SCHEME_NAMES
        assert "marking-scheme.pdf" in SCHEME_NAMES
        assert "rubric.pdf" in SCHEME_NAMES

    def test_synthetic_brief_pdf_end_to_end_discovery_and_health(self, workspace: Path) -> None:
        module = "PDF1001"
        folder = essay_dir(module)
        folder.mkdir(parents=True, exist_ok=True)
        pdf_bytes = make_standard_pdf(
            [
                [
                    "Module code: PDF1001",
                    "Genre: essay",
                    "Maximum word count: 2000 words",
                    "References are excluded; in-text citations are included.",
                    "Assessment Task: Critically evaluate municipal rail electrification.",
                ],
                [
                    "Keele University - Generic Assessment Criteria (Levels 3, 4, 5, and 6)",
                    "First   Upper 95   Middle 85   Lower 80",
                    "2:1     Upper 68   Middle 65   Lower 62",
                    "2:2     Upper 58   Middle 55   Lower 52",
                    "Pass    Upper 48   Middle 45   Lower 42",
                    "Fail    35   25   15   0",
                ],
            ]
        )
        (folder / "brief.pdf").write_bytes(pdf_bytes)
        seq = open_sequence(module)
        write_last_saved(module, 1)

        found_brief = brief_path(seq)
        assert found_brief is not None
        assert found_brief.name == "brief.pdf"

        record = read_assignment(seq)
        assert record["brief"] is True
        assert record["format"] == "essay"
        assert record["question"] == "Critically evaluate municipal rail electrification."
        assert record["exclude_in_text_citations"] is False
        assert record["word_band"]["min"] == 1800
        assert record["word_band"]["max"] == 2000
        assert record["word_band"]["limit"] == 2000
        assert record["mark_scheme"] is True
        assert record["highest_band"] == "Upper 95"

        health = vnext_essay_health()
        pack = next(
            row for row in health["packs"] if str(row.get("essay_id", "")).startswith(module)
        )
        assert pack["brief"] is True

        listed = essay_originals(seq, action="list")
        assert listed["ok"] is True
        brief_items = listed["brief"]
        assert isinstance(brief_items, list)
        assert any(item["name"] == "brief.pdf" for item in brief_items)

        opened = essay_originals(seq, action="read", kind="brief", name="brief.pdf")
        assert opened["ok"] is True
        assert "Critically evaluate municipal rail electrification." in str(opened["text"])

        refused = essay_originals(seq, action="read", kind="brief", name="other.pdf")
        assert refused["ok"] is False
        assert refused["refused"] == "files"
        assert "brief.pdf" in str(refused["reason"])

    @pytest.mark.parametrize(
        ("module", "scheme_filename"),
        [
            ("PDF2001", "mark-scheme.pdf"),
            ("PDF2002", "marking-scheme.pdf"),
            ("PDF2003", "rubric.pdf"),
        ],
    )
    def test_separate_pdf_mark_scheme_discovery(
        self, workspace: Path, module: str, scheme_filename: str
    ) -> None:
        folder = essay_dir(module)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "brief.md").write_text(
            f"Module code: {module}\n"
            "Genre: essay\n"
            "Question: Critically evaluate municipal rail electrification.\n",
            encoding="utf-8",
        )
        scheme_pdf = make_standard_pdf(
            [
                [
                    "Keele University - Generic Assessment Criteria (Levels 3, 4, 5, and 6)",
                    "First   Upper 95   Middle 85   Lower 80",
                    "2:1     Upper 68   Middle 65   Lower 62",
                    "Pass    Upper 48   Middle 45   Lower 42",
                    "Fail    35   25   15   0",
                ]
            ]
        )
        (folder / scheme_filename).write_bytes(scheme_pdf)
        seq = open_sequence(module)

        record = read_assignment(seq)
        assert record["mark_scheme"] is True
        assert record["highest_band"] == "Upper 95"


class TestBriefRegexRedosSafety:
    def test_adversarial_inputs_complete_in_linear_time(self) -> None:
        spaces_payload = "a" + (" " * 10000) + "x"
        leeway_payload = "Word count: 2,000 words.\n+/-" + (" " * 10000) + "x"
        faqs_payload = "faqs" + (" " * 10000) + "x"
        task_payload = "Assessment Criteria\ntask" + (" " * 10000) + "x\n70+\n"
        exclude_payload = "exclude" * 2000

        cases = [
            ("highest_band_spaces", lambda: _highest_band(spaces_payload)),
            (
                "marking_table_spaces",
                lambda: marking_table_span(f"Assessment Criteria\n{spaces_payload}\n"),
            ),
            ("strict_max_spaces", lambda: word_band_from_brief_text(leeway_payload)),
            ("cue_skip_head_spaces", lambda: _question_of(faqs_payload)),
            ("rubric_stop_spaces", lambda: marking_table_span(task_payload)),
            ("citations_exclude_repeat", lambda: citations_excluded_from_text(exclude_payload)),
        ]
        from essay_writer.brief.brief_checks import stated_word_totals, word_total_clash
        from essay_writer.brief.brief_contract import genre_from_brief_text
        from essay_writer.brief.cover_spec import module_id_from_brief, title_page_spec

        genre_pipe_bomb = "Genre:" + (" " * 5000) + "|"
        title_pipe_bomb = "Title page:" + (" " * 5000) + "|"
        leading_spaces_bomb = (" " * 50_000) + "X"
        comma_digits_bomb = "word count: 1," + ("000," * 50_000) + "X"
        cases.extend(
            [
                ("genre_pipe_spaces", lambda: genre_from_brief_text(genre_pipe_bomb)),
                ("title_pipe_spaces", lambda: title_page_spec(title_pipe_bomb)),
                ("module_code_spaces", lambda: module_id_from_brief(leading_spaces_bomb)),
                ("word_range_commas", lambda: word_total_clash(comma_digits_bomb)),
                ("word_totals_commas", lambda: stated_word_totals(comma_digits_bomb)),
            ]
        )
        for label, fn in cases:
            start = time.process_time()
            fn()
            elapsed = time.process_time() - start
            assert elapsed < 0.5, f"{label} took {elapsed:.3f}s (expected < 0.5s)"


class TestPhase1BriefIntakeHardening:
    def test_docx_table_extraction_preserves_all_cells_and_body_order(self, tmp_path: Path) -> None:
        from docx import Document

        from essay_writer.citations.cite_open import read_gathered_text
        from essay_writer.word.docx_ooxml import iter_table_row_paragraphs

        doc = Document()
        tbl = doc.add_table(rows=10, cols=4)
        for r in range(10):
            for c in range(4):
                tbl.cell(r, c).text = f"R{r}C{c}"
        assert sum(len(row) for row in iter_table_row_paragraphs(tbl._tbl)) == 40

        brief_doc = Document()
        meta_tbl = brief_doc.add_table(rows=3, cols=2)
        for idx, (label, value) in enumerate(
            [
                ("Format:", "Report"),
                ("Word count:", "2,500 words"),
                ("Referencing:", "APA 7th"),
            ]
        ):
            meta_tbl.cell(idx, 0).text = label
            meta_tbl.cell(idx, 1).text = value
        brief_doc.add_paragraph("Marking Criteria")
        rubric_tbl = brief_doc.add_table(rows=2, cols=4)
        for col, text in enumerate(["Criterion", "Weight", "70-100 (First)", "60-69 (2:1)"]):
            rubric_tbl.cell(0, col).text = text
        for col, text in enumerate(["Analysis", "100%", "Original", "Strong"]):
            rubric_tbl.cell(1, col).text = text
        docx_path = tmp_path / "brief.docx"
        brief_doc.save(str(docx_path))

        extracted = read_gathered_text(docx_path)
        assert "Format: | Report" in extracted
        assert extracted.index("Marking Criteria") < extracted.index("Criterion | Weight")
        assert word_band_from_brief_text(extracted)["limit"] == 2500

    def test_word_band_guards_years_grade_bands_tolerances_and_components(
        self, workspace: Path
    ) -> None:
        assert (
            word_band_from_brief_text(
                "Academic Year 2025-2026 | Semester 2\nWord limit: 2,500 words (+/- 10%).\n"
            )["limit"]
            == 2500
        )
        assert (
            word_band_from_brief_text(
                "Word count: 2,500 words (±10%). Grade bands: 70-100 First, 60-69 2:1."
            )["limit"]
            == 2500
        )
        assert (
            word_band_from_brief_text(
                "Keywords: COVID-19 policy (2020-2025). Write a 2,500 words essay."
            )["limit"]
            == 2500
        )
        strict_max = word_band_from_brief_text("Length: not exceeding 2,500 words.")
        assert strict_max["max"] == 2500 and strict_max["limit"] == 2500

        min_only = word_band_from_brief_text("Word count requirement: minimum 2,000 words.")
        assert min_only["min"] >= 2000
        no_fewer = word_band_from_brief_text("Word count: no fewer than 2,000 words.")
        assert no_fewer["min"] == 2000

        tol_five = word_band_from_brief_text("Word count: 2,500 words ±5%, excluding references.")
        assert tol_five["min"] == 2375
        assert tol_five["max"] == 2625
        assert tol_five["tolerance"] == 0.05

        part_and_total = word_band_from_brief_text(
            "Abstract: 200 words.\nPart A: 1,000 words.\nTotal word count: 2,500 words.\n"
        )
        assert part_and_total["limit"] == 2500
        abs_excl = word_band_from_brief_text(
            "Abstract: 200 words, references excluded.\nWord count: 2,500 words.\n"
        )
        assert abs_excl["limit"] == 2500

        abs_strict = word_band_from_brief_text(
            "Essay length: 2,500 words (±10%).\n"
            "The abstract has a strict maximum word limit of 150 words.\n"
        )
        assert abs_strict["min"] == 2250 and abs_strict["max"] == 2750

        # Negative: component-only or penalty-only text produces no whole-piece word band.
        assert word_band_from_brief_text("Abstract: 200 words.") == {}
        assert word_band_from_brief_text("Under 1,200 words or -5% per 100 words over.") == {}

        # Rubric wording / fail threshold must not override brief word band.
        folder = essay_dir("MKT3010")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "brief.md").write_text(
            "Module code: MKT3010\nGenre: report\n"
            "Length: 2,000-2,500 words (excluding references).\n"
            "Question: Evaluate customer retention.\n",
            encoding="utf-8",
        )
        (folder / "rubric.md").write_text(
            "| Criterion | 70-100 | 0-39 |\n| --- | --- | --- |\n"
            "| Scope | Clear wording | Under 1,200 words or -5% per 100 words over |\n",
            encoding="utf-8",
        )
        seq = open_sequence("MKT3010")
        rec = read_assignment(seq)
        assert rec["word_band"]["min"] == 2000 and rec["word_band"]["max"] == 2500

    def test_referencing_detection_styles_negations_choices_and_conflicts(
        self, workspace: Path
    ) -> None:
        from essay_writer.brief.assignment_gate import detect_referencing_styles
        from essay_writer.mcp.tool_intake import handle_intake

        assert detect_referencing_styles("Format your assignment in APA style.")[
            "supported_styles"
        ] == ["apa7"]

        ctr_au = detect_referencing_styles(
            "Referencing: You may use either Cite Them Right Harvard or Australian (UNSW) Harvard."
        )
        assert set(ctr_au["supported_styles"]) == {"harvard_ctr", "harvard_au"}
        assert ctr_au["choice_required"] is True
        assert ctr_au["style_conflict"] is False

        oscola = detect_referencing_styles("Do not use Harvard or APA referencing; use OSCOLA.")
        assert oscola["supported_styles"] == []
        assert oscola["unsupported_styles"] == ["OSCOLA"]

        assert detect_referencing_styles("Use Harvard referencing; do not follow APA 7th.")[
            "supported_styles"
        ] == ["harvard_ctr"]
        assert detect_referencing_styles("Referencing: Harvard. Do not use e.g. APA 7th.")[
            "supported_styles"
        ] == ["harvard_ctr"]
        assert detect_referencing_styles("APA referencing is prohibited. Use Harvard referencing.")[
            "supported_styles"
        ] == ["harvard_ctr"]
        assert detect_referencing_styles(
            "Referencing: Follow 'Cite Them Right' (Pears and Shields, 2022)."
        )["supported_styles"] == ["harvard_ctr"]
        assert detect_referencing_styles("Use Harvard referencing rather than using APA 7th.")[
            "supported_styles"
        ] == ["harvard_ctr"]
        neg_chicago = detect_referencing_styles(
            "Use Harvard referencing instead of following Chicago."
        )
        assert neg_chicago["supported_styles"] == ["harvard_ctr"]
        assert neg_chicago["unsupported_styles"] == []
        assert detect_referencing_styles("Use Harvard referencing at the university.")[
            "supported_styles"
        ] == ["harvard_ctr"]
        assert (
            detect_referencing_styles(
                "Read the Harvard International Law Journal article before the lecture."
            )["supported_styles"]
            == []
        )
        assert detect_referencing_styles(
            'Read "APA 7th Edition" before starting. Use Harvard referencing.'
        )["supported_styles"] == ["harvard_ctr"]
        assert detect_referencing_styles("Read 'Cite Them Right'. Use APA 7th referencing.")[
            "supported_styles"
        ] == ["apa7"]
        assert detect_referencing_styles("Not APA or Harvard.")["supported_styles"] == []

        bullet_choice = detect_referencing_styles(
            "Referencing: You may choose between the following referencing styles:\n"
            "- Harvard\n"
            "- APA 7th\n"
        )
        assert bullet_choice["supported_styles"] == ["harvard_ctr", "apa7"]
        assert bullet_choice["choice_required"] is True
        assert bullet_choice["style_conflict"] is False

        req_reading = (
            "Referencing: Use Harvard referencing.\n\n"
            "Required Reading:\n"
            "- APA 7th Edition Manual (2020).\n"
        )
        assert detect_referencing_styles(req_reading)["supported_styles"] == ["harvard_ctr"]

        # Negative guards: prose topic, reading list, publisher, quoted title.
        assert detect_referencing_styles("Reference the UNSW case study using Harvard.")[
            "supported_styles"
        ] == ["harvard_ctr"]
        assert (
            detect_referencing_styles(
                "Read the article in Harvard Educational Review before seminar 2."
            )["supported_styles"]
            == []
        )
        assert (
            detect_referencing_styles(
                "Read 'Mastering APA 7th Edition' (Smith, 2022) before writing your report."
            )["supported_styles"]
            == []
        )
        core_texts_brief = (
            "Referencing: Follow Cite Them Right Harvard.\n\n"
            "Core Texts:\n"
            "- American Psychological Association (2020) Publication manual (APA 7th ed.).\n"
            "- Sample APA style link: https://example.org/apastyle\n"
        )
        assert detect_referencing_styles(core_texts_brief)["supported_styles"] == ["harvard_ctr"]

        # Conflicting header vs body directives surface conflict wording (not "allows choosing").
        folder = essay_dir("PSYC2020")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "brief.md").write_text(
            "Module code: PSYC2020\nReferencing Style: APA 7th Edition\n"
            "Genre: essay\nQuestion: Evaluate dual-task driving.\n"
            "All citations must follow Harvard referencing.\n",
            encoding="utf-8",
        )
        seq = open_sequence("PSYC2020")
        res = handle_intake({"action": "read_brief", "essay_id": seq})
        assert not res.is_error
        summary = str((res.structured_content or {}).get("summary") or "")
        assert "allows choosing between" not in summary.casefold()
        assert "conflicting" in summary.casefold()

    def test_upload_confinement_versioned_brief_and_robustness(
        self, workspace: Path, tmp_path: Path
    ) -> None:
        from essay_writer.brief.brief_io import brief_path
        from essay_writer.brief.vision import photo_problem, prepare_photo, saved_photo_words
        from essay_writer.citations.textutil import decode_stored_text
        from essay_writer.mcp.tool_intake import handle_intake
        from essay_writer.workspace.paths import work_dir

        payload = tmp_path / "payload.txt"
        payload.write_text(
            "Module code: SEC1005\nGenre: essay\nQuestion: Assess resilience.\n", encoding="utf-8"
        )

        seq = open_sequence("SEC1005")
        for forbidden_name in (
            "state.json",
            "STATE.JSON",
            "brief-meta.json",
            "archived.json",
            "pdf-read-gaps.json",
            "last-saved.json",
            "marking-table.md",
            "versions/1/output/final.docx",
            "sub/output/report.docx",
        ):
            with pytest.raises(ValueError):
                handle_intake(
                    {
                        "action": "upload_file",
                        "essay_id": seq,
                        "source_path": str(payload),
                        "name": forbidden_name,
                    }
                )

        # Bare module upload into archived versions/1/output/final.docx is blocked.
        with pytest.raises(ValueError):
            handle_intake(
                {
                    "action": "upload_file",
                    "essay_id": "SEC1005",
                    "source_path": str(payload),
                    "name": "versions/1/output/final.docx",
                }
            )

        # OS system directory source path is refused (including mixed-case APFS variants).
        from essay_writer.mcp.tool_intake import _refuse_system_source_path

        for sys_path in (
            Path("/private/ETC/hosts"),
            Path("/system/Library/foo"),
            Path("/USR/bin/env"),
        ):
            with pytest.raises(ValueError):
                _refuse_system_source_path(sys_path)
        _refuse_system_source_path(payload)

        etc_hosts = Path("/etc/hosts")
        if etc_hosts.is_file():
            with pytest.raises(ValueError):
                handle_intake(
                    {
                        "action": "upload_file",
                        "essay_id": seq,
                        "source_path": str(etc_hosts),
                        "name": "notes.txt",
                    }
                )

        # Valid upload into versioned work_dir is visible to read_assignment / brief_path.
        ok_res = handle_intake(
            {
                "action": "upload_file",
                "essay_id": seq,
                "source_path": str(payload),
                "name": "brief.md",
            }
        )
        assert not ok_res.is_error
        assert brief_path(seq) == work_dir(seq) / "brief.md"
        rec = read_assignment(seq)
        assert rec["active"] is True and rec["format"] == "essay"

        # Symlinked brief.txt is ignored by brief_path.
        sym_folder = essay_dir("SYM1001")
        sym_folder.mkdir(parents=True, exist_ok=True)
        outside = tmp_path / "outside-brief.txt"
        outside.write_text("Genre: essay\n", encoding="utf-8")
        (sym_folder / "brief.txt").symlink_to(outside)
        assert brief_path("SYM1001") is None

        # Windows-1252 brief.txt still loads instead of silently going inactive.
        win_folder = essay_dir("WIN1001")
        win_folder.mkdir(parents=True, exist_ok=True)
        (win_folder / "brief.txt").write_bytes(
            "Genre: essay\nWord count: 2,500 words \xb110%.\n"
            "Question: Evaluate \x93smart\x94 grid pricing in \xa3.\n".encode("latin-1")
        )
        win_rec = read_assignment("WIN1001")
        assert win_rec["active"] is True and win_rec["word_band"]["limit"] == 2500

        # UTF-32 BOM decoding.
        assert decode_stored_text(b"\xff\xfe\x00\x00" + "Brief".encode("utf-32-le")) == "Brief"
        assert decode_stored_text(b"\x00\x00\xfe\xff" + "Brief".encode("utf-32-be")) == "Brief"

        # Vision ancestor symlink refusal + non-UTF-8 sidecar ValueError + padded JPEG.
        real_dir = tmp_path / "real_photos"
        real_dir.mkdir()
        img = real_dir / "note.jpg"
        padded_jpeg = (
            b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x10\x00\x10\x03\x01\x11\x00\xff\xd9\x00\x00"
        )
        img.write_bytes(padded_jpeg)
        assert photo_problem(img) is None
        bad_sidecar = Path(str(img) + ".txt")
        bad_sidecar.write_bytes(b"\xff\xfe\xfa\xfb")
        with pytest.raises(ValueError):
            saved_photo_words(img)

        link_dir = tmp_path / "link_photos"
        link_dir.symlink_to(real_dir)
        linked_img = link_dir / "note.jpg"
        assert prepare_photo(linked_img)["ok"] is False
        assert photo_problem(linked_img) is not None
        with pytest.raises(ValueError):
            saved_photo_words(linked_img)

        # handle_intake(action="save_contract") normalises reflective diary, null bounds, and tolerance.
        saved = handle_intake(
            {
                "action": "save_contract",
                "essay_id": seq,
                "question": "Reflect on weekly clinical decisions.",
                "genre": "reflective diary",
                "min_words": None,
                "max_words": None,
                "target_words": 2000,
                "tolerance": 0.05,
                "confirm": True,
            }
        )
        assert not saved.is_error
        saved_contract = (saved.structured_content or {})["data"]["contract"]
        assert saved_contract["genre"] == "reflective_diary"
        assert saved_contract["word_band"]["min_words"] == 1900
        assert saved_contract["word_band"]["max_words"] == 2100
        assert saved_contract["word_band"]["tolerance"] == 0.05
