"""Regression tests for unified pre-Word/Stage-9 word counts and anonymous cover-page fields."""

from __future__ import annotations

import io
from pathlib import Path

from docx import Document
from helpers import open_sequence

from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.brief.cover_spec import title_page_spec
from essay_writer.word.render import render_word
from essay_writer.workspace.paths import essay_dir

MODULE = "URB7010"
QUESTION = "Critically evaluate transit-oriented development in post-industrial cities."
TITLE = "Transit-Oriented Development in Post-Industrial Cities"
SENTINEL_NAME = "Alex Example"
SENTINEL_ID = "99887766"


def _write_brief(module: str, text: str) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _cover_lines_from_docx(path_or_bytes: Path | bytes) -> list[str]:
    doc = (
        Document(io.BytesIO(path_or_bytes))
        if isinstance(path_or_bytes, bytes)
        else Document(str(path_or_bytes))
    )
    lines: list[str] = []
    for para in doc.paragraphs:
        style = para.style.name if para.style is not None else ""
        if style.startswith("Heading"):
            break
        text = para.text.strip()
        if text:
            lines.append(text)
    return lines


def test_anonymous_cover_page_parses_and_renders_module_code_consistently(
    workspace: Path,
) -> None:
    """Standard URB7010 anonymous cover phrasings render title, module code, and word count without identity."""
    phrasings = (
        "Cover page: Anonymous cover page with title, module code, and word count. "
        "Do not include your name or student ID.",
        "## Cover page\n- Essay title\n- Module code\n- Word count\nDo not include your name or student ID.",
        "The cover page must include the title, module code, and word count. "
        "Submissions are marked anonymously; do not include your name or student number.",
        "Include an anonymous cover page showing title, module code, and word count.",
        "Cover page (anonymous): title, module code, word count.",
        "Use an anonymous cover sheet with title, module code, and word count.",
        "On the anonymous cover page, include the essay title, module code, and word count.",
    )
    for idx, phrasing in enumerate(phrasings):
        mod = f"URB701{idx}"
        brief = (
            f"Module: {mod} Urban Regeneration\n"
            "Genre: essay\n"
            f"Question: {QUESTION}\n"
            "Word count: 2,000 words (1,800 to 2,200).\n"
            f"{phrasing}\n"
        )
        spec = title_page_spec(brief)
        assert "module_code" in spec["fields"], (phrasing, spec)
        assert "assignment_title" in spec["fields"], (phrasing, spec)
        assert "word_count" in spec["fields"], (phrasing, spec)
        assert "registration" not in spec["fields"], (phrasing, spec)
        assert spec["registration"] is False, (phrasing, spec)
        assert spec["name"] == "forbidden", (phrasing, spec)
        assert spec["labels"] == [], (phrasing, spec)

        _write_brief(mod, brief)
        seq = open_sequence(mod)
        req = dict(assignment_requirements(seq))
        assert req.get("module_code") == mod, (phrasing, req)

        draft = {
            "title": TITLE,
            "sections": [
                {
                    "heading": "Introduction",
                    "paragraphs": [
                        "This essay critically evaluates transit-oriented development in post-industrial cities."
                    ],
                }
            ],
        }
        req_with_identity = {
            **req,
            "student_name": SENTINEL_NAME,
            "student_number": SENTINEL_ID,
            "registration_number": SENTINEL_ID,
        }
        render_a = render_word(draft, [], req_with_identity)
        render_b = render_word(draft, [], req_with_identity)
        cover_a = _cover_lines_from_docx(render_a)
        cover_b = _cover_lines_from_docx(render_b)
        assert cover_a == cover_b, (phrasing, cover_a, cover_b)
        assert cover_a == [TITLE, mod, "Word count: 9"], (phrasing, cover_a)
        assert SENTINEL_NAME not in "\n".join(cover_a)
        assert SENTINEL_ID not in "\n".join(cover_a)
