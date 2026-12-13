"""Regression tests for version-clone Stage 6 deadlock, frozen source repair, year preservation, cover programme, and band dashes."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from docx import Document
from helpers import write_upload

from essay_writer.brief.assignment_gate import assignment_gate, cover_field_rows
from essay_writer.brief.cover_spec import print_cover_row
from essay_writer.citations.cite_open import OpenedPaper, apply_opened_citation
from essay_writer.research.saved_sources import receive_sources
from essay_writer.stages.stage_state import advance_pointer, blank_pointer, commit_pointer
from essay_writer.word.review import essay_review
from essay_writer.word.validate import inspect_pack
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.projects import essay_sequence_new
from essay_writer.workspace.state import load_state, save_state

MODULE = "MOD7010"

BRIEF_WITH_PROGRAMME = """# MOD7010 — Sustainable Urban Systems: Assignment Brief

Module: MOD7010 — Sustainable Urban Systems
Programme: MSc Urban Sustainability and Resilience
Assessment: Essay (Weighting: 50% of module mark)
Word limit: 2,000 words (+/- 10%, excluding cover page and reference list)
Referencing style: Harvard referencing

## Essay Question
Critically evaluate urban nature-based solutions in mitigating urban heat island effects.

## Formatting Requirements
- Cover page must include the title, programme, module code, and word count.
- Do not include your name or student number (anonymous marking).

## Marking Rubric
| Criterion | Fail (<50%) | Pass (50–59%) | Merit (60–69%) | Distinction (70–100%) |
|---|---|---|---|---|
| Argument & Criticality (35%) | Descriptive | Clear thesis | Sustained argument | Original synthesis |
"""


def _plant_brief(module: str, text: str) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    for para in paragraphs:
        doc.add_paragraph(para)
    doc.save(str(path))


def _new_version(module: str, *, start_stage: str | None = None) -> str:
    kwargs = {"start_stage": start_stage} if start_stage is not None else {}
    prev = essay_sequence_new(module, "preview", **kwargs)
    assert prev["ok"] is True, prev
    saved = essay_sequence_new(
        module,
        "save",
        previewFingerprint=prev["previewFingerprint"],
        **kwargs,
    )
    assert saved["ok"] is True, saved
    return str(saved["essay_id"])


# ---------------------------------------------------------------------------
# Bug 1: Stage 6 deadlock on cloned sequence when start_stage < "6"
# ---------------------------------------------------------------------------


def test_clone_before_stage6_avoids_stage6_deadlock_on_stale_parent_docx(
    workspace: Path,
) -> None:
    """start_stage='1' clears state['word'] and first-draft.md so Stage 6 reviews the fresh Stage 5 draft."""
    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    parent = _new_version(MODULE)
    parent_dir = work_dir(parent)
    # Parent had a finished Word file with stale/invalid references and recorded state['word'].
    _write_docx(
        parent_dir / "output" / f"{parent}.docx",
        [
            "Stale parent draft body.",
            "References",
            "BrokenStaleAuthor (1999) Non-existent parent citation.",
        ],
    )
    _write_docx(
        parent_dir / "output" / f"{MODULE}-10" / f"{MODULE}-final.docx",
        ["Parent final essay"],
    )
    (parent_dir / "first-draft.md").write_text("Parent first draft", encoding="utf-8")
    pstate = load_state(parent)
    pstate["word"] = {
        "old-digest": {"path": f"Essay-writer/{MODULE}/versions/1/output/{parent}.docx"}
    }
    save_state(parent, pstate)

    child = _new_version(MODULE, start_stage="1")
    child_dir = work_dir(child)

    # Inherited parent output/<child>.docx is parked under reference/<child>-earlier.docx,
    # first-draft.md resets, and inherited parent state['word'] entries are tagged so Stage 6
    # writes a fresh .docx without hitting already-saved or leaking parent prose into Stage 7.
    assert not (child_dir / "output" / f"{child}.docx").exists()
    assert (child_dir / "reference" / f"{child}-earlier.docx").is_file()
    assert not (child_dir / "first-draft.md").exists()
    word_entries = load_state(child).get("word") or {}
    assert all(entry.get("inherited") is True for entry in word_entries.values())
    assert (child_dir / "reference" / f"{MODULE}-final.docx").is_file()

    # Now simulate completing Stage 5 cleanly with a fresh in-band saved draft (1,900 words).
    (child_dir / "tracking").mkdir(parents=True, exist_ok=True)
    body_sentence = (
        "This essay critically evaluates urban nature-based solutions in mitigating "
        "urban heat island effects across high-density cities [@S1]. "
    )
    in_band_body = (
        "## Green Infrastructure Cooling\n\n"
        + (body_sentence * 60)
        + "\n\n## Municipal Equity Outcomes\n\n"
        + (body_sentence * 60)
    )
    (child_dir / "tracking" / "5.md").write_text(
        f"# Stage 5\nStatus: final\n\n## Final look\n\n{in_band_body}\n",
        encoding="utf-8",
    )
    child_base = blank_pointer()
    child_ptr = advance_pointer(child_base, "5", "6", "tracking/5.md", card_save=False)
    commit_pointer(child, child_base, child_ptr)
    (child_dir / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        "short_id": "S1",
                        "source_id": "src-fresh",
                        "author": "Fresh, A.",
                        "year": "2024",
                        "title": "Fresh urban cooling study",
                        "doi": "10.1000/fresh.2024",
                        "reference": "Fresh, A. (2024) Fresh urban cooling study. Available at: https://doi.org/10.1000/fresh.2024.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    constitution = (
        "The draft answers the assignment question by evaluating urban nature-based "
        "solutions in mitigating urban heat island effects."
    )
    review_preview = essay_review(
        child,
        "6",
        "PASS",
        "preview",
        seat="reviewer",
        constitution=constitution,
    )
    assert review_preview.get("ok") is True, review_preview
    assert review_preview.get("refused") != "harvard-references"
    review_save = essay_review(
        child,
        "6",
        "PASS",
        "save",
        seat="reviewer",
        constitution=constitution,
    )
    assert review_save.get("ok") is True, review_save
    assert review_save.get("stored") is True, review_save
    assert (child_dir / "output" / f"{child}.docx").is_file()

    # Stage 7 questions_for must read the child's fresh .docx, never the parent's stale prose.
    from essay_writer.stages.stage7 import questions_for

    questions = questions_for(child)
    assert questions
    joined_q = " ".join(questions)
    assert "Stale parent draft" not in joined_q
    assert "Green Infrastructure Cooling" in joined_q or "Municipal Equity Outcomes" in joined_q


def test_clone_at_stage5_through_child_stage6_pass_save_and_stage7_questions(
    workspace: Path,
) -> None:
    """E2E seam: cloning at start_stage='5' parks parent .docx, clears Stage 6 PASS save, and feeds child .docx to Stage 7."""
    from essay_writer.stages.stage7 import questions_for
    from essay_writer.stages.writing_basics import STAGE_ORDER

    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    parent = _new_version(MODULE)
    parent_dir = work_dir(parent)
    base_pointer = blank_pointer()
    pointer = base_pointer
    carried = STAGE_ORDER[: STAGE_ORDER.index("5")]
    for idx, st in enumerate(carried):
        nxt = carried[idx + 1] if idx + 1 < len(carried) else "5"
        (parent_dir / "tracking").mkdir(parents=True, exist_ok=True)
        (parent_dir / "tracking" / f"{st}.md").write_text(
            f"# Stage {st}\nStatus: final\n\n## Final look\n\nParent stage {st} note.\n",
            encoding="utf-8",
        )
        pointer = advance_pointer(pointer, st, nxt, f"tracking/{st}.md", card_save=False)
    commit_pointer(parent, base_pointer, pointer)
    pstate = load_state(parent)
    pstate["research"]["summary"] = {"topic": "urban cooling", "sources": []}
    pstate["research"]["full"] = {"topic": "urban cooling", "sources": []}
    pstate["word"] = {
        "old-digest": {"path": f"Essay-writer/{MODULE}/versions/1/output/{parent}.docx"}
    }
    save_state(parent, pstate)
    _write_docx(
        parent_dir / "output" / f"{parent}.docx",
        ["Obsolete parent-only manuscript about medieval bridges."],
    )
    (parent_dir / "draft.json").write_text(json.dumps({"title": "Old Parent"}), encoding="utf-8")
    (parent_dir / "first-draft.md").write_text("Old parent first draft", encoding="utf-8")
    (parent_dir / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        "short_id": "S1",
                        "source_id": "src-fresh",
                        "author": "Fresh, A.",
                        "year": "2024",
                        "title": "Fresh urban cooling study",
                        "doi": "10.1000/fresh.2024",
                        "reference": "Fresh, A. (2024) Fresh urban cooling study. Available at: https://doi.org/10.1000/fresh.2024.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    child = _new_version(MODULE, start_stage="5")
    child_dir = work_dir(child)
    assert not (child_dir / "output" / f"{child}.docx").exists()
    assert (child_dir / "reference" / f"{child}-earlier.docx").is_file()
    assert not (child_dir / "draft.json").exists()
    assert not (child_dir / "first-draft.md").exists()

    # Child writes its own Stage 5 draft and passes Stage 6 review save.
    body_sentence = (
        "Urban wetland corridors as nature-based solutions mitigate urban heat island effects "
        "across dense districts [@S1]. "
    )
    fresh_draft = (
        "## Wetland Corridor Cooling\n\n"
        + (body_sentence * 64)
        + "\n\n## Neighbourhood Resilience\n\n"
        + (body_sentence * 64)
    )
    (child_dir / "tracking" / "5.md").write_text(
        f"# Stage 5\nStatus: final\n\n## Final look\n\n{fresh_draft}\n",
        encoding="utf-8",
    )
    from essay_writer.stages.stage_state import load_pointer

    c_base = load_pointer(child)
    c_ptr = advance_pointer(c_base, "5", "6", "tracking/5.md", card_save=False)
    commit_pointer(child, c_base, c_ptr)

    constitution = (
        "The draft answers the assignment question by evaluating urban nature-based "
        "solutions in mitigating urban heat island effects."
    )
    prev = essay_review(
        child,
        "6",
        "PASS",
        "preview",
        seat="reviewer",
        constitution=constitution,
    )
    assert prev.get("ok") is True, prev
    saved = essay_review(
        child,
        "6",
        "PASS",
        "save",
        seat="reviewer",
        constitution=constitution,
    )
    assert saved.get("ok") is True, saved
    assert saved.get("stored") is True, saved
    assert (child_dir / "output" / f"{child}.docx").is_file()

    questions = questions_for(child)
    assert questions
    joined_q = " ".join(questions)
    assert "medieval bridges" not in joined_q
    assert "Wetland Corridor Cooling" in joined_q or "Neighbourhood Resilience" in joined_q


def test_clone_at_stage7_keeps_working_docx_while_parking_old_final(
    workspace: Path,
) -> None:
    """Joint-state guard: start_stage='7' preserves carried working .docx and draft.json."""
    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    parent = _new_version(MODULE)
    parent_dir = work_dir(parent)
    base_pointer = blank_pointer()
    pointer = base_pointer
    stages = ("1", "2", "3", "annotated-bibliography", "critical-review", "5", "6")
    next_map = {
        stages[i]: (stages[i + 1] if i + 1 < len(stages) else "7") for i in range(len(stages))
    }
    for st in stages:
        (parent_dir / "tracking").mkdir(parents=True, exist_ok=True)
        (parent_dir / "tracking" / f"{st}.md").write_text(f"# Stage {st}\nSaved.", encoding="utf-8")
        pointer = advance_pointer(pointer, st, next_map[st], f"tracking/{st}.md", card_save=False)
    commit_pointer(parent, base_pointer, pointer)
    state = load_state(parent)
    state["eqr"] = {"6": {"verdict": "PASS", "seat": "reviewer", "stage": "6"}}
    save_state(parent, state)
    (parent_dir / "draft.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    _write_docx(parent_dir / "output" / f"{parent}.docx", ["Carried working draft"])
    _write_docx(
        parent_dir / "output" / f"{MODULE}-10" / f"{MODULE}-final.docx",
        ["Old final"],
    )

    child = _new_version(MODULE, start_stage="7")
    child_dir = work_dir(child)

    assert (child_dir / "output" / f"{child}.docx").is_file()
    assert (child_dir / "draft.json").is_file()
    assert (child_dir / "reference" / f"{MODULE}-final.docx").is_file()
    assert not (child_dir / "output" / f"{MODULE}-10" / f"{MODULE}-final.docx").exists()


# ---------------------------------------------------------------------------
# Bug 2: receive_sources repairs degraded et al., newline titles, and -3.pdf locator
# ---------------------------------------------------------------------------


def test_receive_sources_repairs_degraded_fields_while_protecting_clean_sibling(
    workspace: Path,
) -> None:
    """Degraded et al./newline/-3.pdf fields repair from verified supply; clean sibling stays frozen."""
    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    seq = _new_version(MODULE)
    write_upload(workspace, MODULE, "10.3390_su17031303.pdf", "%PDF-1.4\n%%EOF\n")
    write_upload(workspace, MODULE, "clean.md", "Clean sibling paper\n2023\n")
    (work_dir(seq) / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        "short_id": "S1",
                        "source_id": "src-degraded",
                        "author": "R. Segura et al.",
                        "year": "2022",
                        "title": "Urban cooling\nacross dense cities",
                        "doi": "10.3390/su17031303",
                        "locator": f"uploads/{MODULE}/10.3390_su17031303-3.pdf",
                    },
                    {
                        "short_id": "S2",
                        "source_id": "src-clean",
                        "author": "Ng, K. and Lee, P.",
                        "year": "2023",
                        "title": "Clean sibling paper",
                        "doi": "10.1000/clean.2023",
                        "locator": f"uploads/{MODULE}/clean.md",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    presented = receive_sources(
        seq,
        [
            {
                "id": "src-degraded",
                "author": "Segura, R., Gomez, L. and Perez, M.",
                "year": "2022",
                "title": "Urban cooling across dense cities",
                "doi": "10.3390/su17031303",
                "locator": f"uploads/{MODULE}/10.3390_su17031303.pdf",
                "field_sources": {"author": "lookup", "title": "lookup", "locator": "file"},
            },
            {
                "id": "src-clean",
                "author": "Conflicting, X.",
                "year": "1999",
                "title": "Conflicting sibling title",
                "doi": "10.1000/clean.2023",
                "locator": f"uploads/{MODULE}/clean.md",
                "field_sources": {"author": "model", "year": "model", "title": "model"},
            },
        ],
        {},
    )
    by_sid = {item["short_id"]: item for item in presented["entries"]}
    repaired = by_sid["S1"]
    assert "et al." not in repaired["author"]
    assert "Gomez" in repaired["author"]
    assert "\n" not in repaired["title"]
    assert repaired["title"] == "Urban cooling across dense cities"
    assert repaired["locator"] == f"uploads/{MODULE}/10.3390_su17031303.pdf"
    assert len(repaired["authors"]) == 3

    # Sibling clean entry stayed immutable.
    clean = by_sid["S2"]
    assert clean["author"] == "Ng, K. and Lee, P."
    assert clean["year"] == "2023"
    assert clean["title"] == "Clean sibling paper"


# ---------------------------------------------------------------------------
# Bug 3: apply_opened_citation & validate preview preserve verified year
# ---------------------------------------------------------------------------


def test_apply_opened_citation_keeps_lookup_year_when_pdf_year_blank(
    workspace: Path,
) -> None:
    """Verified lookup year survives empty opened.year; unverified year still drops."""
    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    seq = _new_version(MODULE)
    write_upload(workspace, MODULE, "paper.pdf", "%PDF-1.4\n%%EOF\n")
    blank_opened = OpenedPaper(
        text="body without cite year",
        printed_pages=("1", "2"),
        article_number=None,
        author="Li, Y.",
        unquoted=False,
        year=None,
    )
    with patch("essay_writer.citations.cite_open.open_for_citation", return_value=blank_opened):
        verified = apply_opened_citation(
            {
                "id": "src-1",
                "author": "Li, Y.",
                "year": "2024",
                "title": "Cooling performance",
                "locator": f"uploads/{MODULE}/paper.pdf",
                "field_sources": {"year": "lookup"},
            },
            seq,
        )
        unverified = apply_opened_citation(
            {
                "id": "src-2",
                "author": "Li, Y.",
                "year": "2024",
                "title": "Cooling performance",
                "locator": f"uploads/{MODULE}/paper.pdf",
            },
            seq,
        )
    assert verified.get("year") == "2024"
    assert "year" not in unverified


def _minimal_pdf(lines: list[str]) -> bytes:
    commands = " ".join(
        f"({line.replace('\\\\', '\\\\\\\\').replace('(', '\\\\(').replace(')', '\\\\)')}) Tj"
        for line in lines
    )
    stream = f"BT /F1 12 Tf 72 720 Td {commands} ET".encode()
    return (
        b"%PDF-1.4\n1 0 obj<</Length "
        + str(len(stream)).encode()
        + b">>stream\n"
        + stream
        + b"\nendstream\nendobj\ntrailer<<>>\n%%EOF\n"
    )


def test_inspect_pack_preview_references_preserve_source_year_when_pdf_year_blank(
    workspace: Path,
) -> None:
    """essay_draft_validate preview references keep verified year when opened.year is blank."""
    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    seq = _new_version(MODULE)
    pdf_path = workspace / "uploads" / MODULE / "cooling.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(
        _minimal_pdf(
            [
                "Please cite this article as: Li, Y. Cooling performance.",
                "2024",
                "Cooling performance in dense cities reduces heat.",
            ]
        )
    )
    src = {
        "id": "src-1",
        "short_id": "S1",
        "origin": "upload",
        "author": "Li, Y.",
        "year": "2024",
        "title": "Cooling performance",
        "locator": f"uploads/{MODULE}/cooling.pdf",
    }
    state = load_state(seq)
    state["research"] = {
        "summary": {"sources": [src], "confirmed": True},
        "full": {"sources": [src], "confirmed": True},
    }
    save_state(seq, state)
    receive_sources(seq, [src], {})
    blank_opened = OpenedPaper(
        text="Li, Y. 2024 Cooling performance in dense cities reduces heat.",
        printed_pages=("1", "2"),
        article_number=None,
        author="Li, Y.",
        unquoted=False,
        year=None,
    )
    with patch("essay_writer.citations.cite_open.open_for_citation", return_value=blank_opened):
        report = inspect_pack(
            seq,
            {
                "title": "Urban NBS",
                "referencing": "harvard",
                "sections": [{"heading": "Intro", "body": "Cooling helps [@S1]."}],
                "sources": [src],
                "excerpts": [
                    {
                        "source_id": "src-1",
                        "quote": "Cooling performance in dense cities reduces heat.",
                    }
                ],
            },
        )
    refs = report.get("references") or []
    assert len(refs) == 1, report
    assert "(2024)" in refs[0], refs


# ---------------------------------------------------------------------------
# Bug 4: Cover page prints brief Programme instead of house defaults
# ---------------------------------------------------------------------------


def test_cover_field_rows_uses_brief_programme_and_ignores_unrelated_prose(
    workspace: Path,
) -> None:
    """Explicit Programme: line prints on cover; unrelated 'programme' prose does not."""
    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    seq = _new_version(MODULE)
    rows = cover_field_rows(
        seq,
        {"title": "Urban NBS and Heat Islands", "word_count": 2029},
        {"word_count": {"counted": 2029}},
        essay=True,
    )
    lines = [print_cover_row(r) for r in rows]
    assert any("MSc Urban Sustainability and Resilience" in line for line in lines), lines
    for placeholder in (
        "Teaching partner",
        "Awarding university",
        "Undergraduate programme",
        "PROG01",
    ):
        assert all(placeholder not in line for line in lines), lines

    # Negative-context prose guard: brief without Programme: metadata line still uses house fallback
    # and never copies body prose mentioning 'programme'.
    other_mod = "MOD7011"
    _plant_brief(
        other_mod,
        """# MOD7011 Brief
Assessment: Essay
Question: Evaluate urban heat islands.
Cover page must include programme and module code.
This programme of research examines cooling strategies.
""",
    )
    seq2 = _new_version(other_mod)
    rows2 = cover_field_rows(
        seq2,
        {"title": "Heat Islands"},
        {"word_count": {"counted": 1900}},
        essay=True,
    )
    lines2 = [print_cover_row(r) for r in rows2]
    assert all("research examines cooling" not in line for line in lines2), lines2
    assert any("Undergraduate programme" in line for line in lines2), lines2


# ---------------------------------------------------------------------------
# Bug 6: target_band ASCII hyphen '70-100' matches en-dash '70–100'
# ---------------------------------------------------------------------------


def test_assignment_gate_accepts_ascii_hyphen_for_endash_highest_band(
    workspace: Path,
) -> None:
    """ASCII '70-100' matches rubric '70–100' while lower bands stay refused."""
    _plant_brief(MODULE, BRIEF_WITH_PROGRAMME)
    seq = _new_version(MODULE)
    base = (
        "Essay. Critically evaluate urban nature-based solutions in mitigating "
        "urban heat island effects. Target band: "
    )
    ok_ascii = assignment_gate(seq, base + "70-100", seat="writer")
    ok_endash = assignment_gate(seq, base + "70–100", seat="writer")
    ok_spaced = assignment_gate(seq, base + "70 - 100", seat="writer")
    refused_lower = assignment_gate(seq, base + "60-69", seat="writer")

    assert ok_ascii["ok"] is True, ok_ascii
    assert ok_endash["ok"] is True, ok_endash
    assert ok_spaced["ok"] is True, ok_spaced
    assert refused_lower["ok"] is False
    assert "highest_band" in refused_lower["missing"]
