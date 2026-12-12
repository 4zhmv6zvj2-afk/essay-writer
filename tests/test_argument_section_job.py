"""Every section in a short pack keeps its submitted sentences untouched in Word."""

from helpers import open_sequence, plant_gathered_source, write_upload

import essay_writer.specialists.writer as writer
from essay_writer.word.word import word_manifest
from essay_writer.workspace.paths import essay_dir, module_code

ESSAY = [
    {"heading": "Introduction", "body": "One."},
    {"heading": "Africa in Roman writing", "body": "Two."},
    {"heading": "Conclusion", "body": "Three."},
]
REPORT_WITH_FINDINGS = [
    {"heading": "1. Introduction", "body": "One."},
    {"heading": "2. Methodology", "body": "Two."},
    {"heading": "3. Findings", "body": "Three."},
    {"heading": "4. Recommendations", "body": "Four."},
    {"heading": "5. Conclusion", "body": "Five."},
]
FIXED_ONLY = [
    {"heading": "Introduction", "body": "One."},
    {"heading": "Method", "body": "Two."},
    {"heading": "Recommendations", "body": "Three."},
    {"heading": "Conclusion", "body": "Four."},
]
INTRO_ONLY = [
    {"heading": "Introduction", "body": "One."},
    {"heading": "Conclusion", "body": "Two."},
]


def _setup_band(workspace) -> str:
    seq = open_sequence()
    module = module_code(seq)
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: report\nQuestion: Trade flows.\nWord count: 800 words (720 to 880).\n",
        encoding="utf-8",
    )
    plant_gathered_source(seq)
    write_upload(
        workspace,
        essay_id=module,
        name="smith.md",
        text=(
            "Smith, J. (2020). Trade.\n"
            "This article presents a long empirical finding on maritime trade volumes.\n"
        ),
    )
    return seq


def _pack(seq: str, sections: list[dict[str, str]]) -> dict:
    return {
        "essay_id": seq,
        "title": "Trade",
        "referencing": "harvard",
        "conclusion": "open",
        "sections": sections,
    }


def test_essay_sections_keep_submitted_bodies(workspace):
    """AC1. Essay sections keep their exact submitted bodies."""
    seq = _setup_band(workspace)
    prepared, _report = word_manifest(seq, _pack(seq, ESSAY))
    assert [section["body"] for section in prepared["sections"]] == [s["body"] for s in ESSAY]


def test_report_sections_keep_submitted_bodies(workspace):
    """AC2. Report findings and methodology both stay exact."""
    seq = _setup_band(workspace)
    prepared, _report = word_manifest(seq, _pack(seq, REPORT_WITH_FINDINGS))
    assert [section["body"] for section in prepared["sections"]] == [
        s["body"] for s in REPORT_WITH_FINDINGS
    ]


def test_ac3_a_pack_with_only_fixed_job_sections_is_left_alone(workspace):
    """AC3. Fixed-job and intro-only packs keep submitted sentences and stretch helpers are gone."""
    seq = _setup_band(workspace)
    for sections in (FIXED_ONLY, INTRO_ONLY):
        prepared, _report = word_manifest(seq, _pack(seq, sections))
        assert [section["body"] for section in prepared["sections"]] == [
            s["body"] for s in sections
        ]
    assert not hasattr(writer, "_append_target")
    assert not hasattr(writer, "recover_short_word_band")


METHODOLOGICAL = [
    {"heading": "Introduction", "body": "One."},
    {"heading": "Methodological analysis of trade", "body": "Two."},
    {"heading": "Conclusion", "body": "Three."},
]
METHODS_AND_DATA = [
    {"heading": "Introduction", "body": "One."},
    {"heading": "Methods and data", "body": "Two."},
    {"heading": "Executive summary", "body": "Three."},
    {"heading": "Conclusion", "body": "Four."},
]


def test_ac4_analysis_and_methods_sections_keep_submitted_bodies(workspace):
    """AC4. Analysis and methods packs both keep submitted sentences untouched."""
    seq = _setup_band(workspace)
    for sections in (
        METHODOLOGICAL,
        METHODS_AND_DATA,
        [{"heading": "Methodology", "body": "x"}],
        [{"heading": "Recommendations", "body": "x"}],
    ):
        prepared, _report = word_manifest(seq, _pack(seq, sections))
        assert [section["body"] for section in prepared["sections"]] == [
            s["body"] for s in sections
        ]
