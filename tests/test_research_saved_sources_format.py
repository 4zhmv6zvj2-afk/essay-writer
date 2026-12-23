"""Direct unit tests for pure formatting helpers in research/saved_sources_format.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from essay_writer.research import saved_sources
from essay_writer.research import saved_sources_format as fmt
from essay_writer.workspace.durable import write_json


def test_reexport_identity_on_saved_sources() -> None:
    assert saved_sources.short_in_text is fmt.short_in_text
    assert saved_sources.full_reference is fmt.full_reference
    assert saved_sources.same_lookup_value is fmt.same_lookup_value


def test_text_and_short_in_text_and_full_reference() -> None:
    assert fmt.text(None) == ""
    assert fmt.text(True) == ""
    assert fmt.text(2024) == "2024"
    assert fmt.text("  hello  ") == "hello"
    assert fmt.text(["bad"]) == ""

    assert fmt.short_in_text("Smith, J.", "2020") == "(Smith, 2020)"
    assert fmt.short_in_text("", "", referencing_style="apa7") == ""
    apa_short = fmt.short_in_text(
        "Smith, J.",
        "2020",
        referencing_style="apa7",
        source={
            "source_id": "src-1",
            "title": "Policy",
            "authors": [{"family": "Smith", "given": "J."}],
        },
    )
    assert "Smith" in apa_short and "2020" in apa_short

    ref_src = {
        "source_id": "src-1",
        "author": "Jane Smith",
        "authors": [{"family": "Smith", "given": "Jane"}],
        "year": "2020",
        "title": "Water Policy",
    }
    assert "Smith" in fmt.full_reference(ref_src)
    assert "2020" in fmt.full_reference(ref_src, referencing_style="apa7")


def test_entry_authors_and_writer_label_and_count() -> None:
    assert fmt.entry_authors({"authors": [{"family": "Smith", "given": "J."}, {"": ""}]}) == [
        {"family": "Smith", "given": "J."}
    ]
    from_str = fmt.entry_authors({"author": "Alice Brown"})
    assert from_str and from_str[0]["family"] == "Brown"
    assert fmt.entry_authors({}) == []

    one = [{"family": "Smith"}]
    two = [{"family": "Smith"}, {"family": "Jones"}]
    three = [{"family": "Smith"}, {"family": "Jones"}, {"family": "Lee"}]
    four = [*three, {"family": "Patel"}]
    org = [{"organisation": "WHO"}]

    assert fmt.writer_label({"year": "2021"}, one) == "Smith (2021)"
    assert fmt.writer_label({"year": "2021"}, two) == "Smith and Jones (2021)"
    assert fmt.writer_label({"year": "2021"}, three) == "Smith, Jones and Lee (2021)"
    assert fmt.writer_label({"year": "2021"}, four) == "Smith et al. (2021)"
    assert fmt.writer_label({}, one) == "Smith (no date)"
    assert fmt.writer_label({}, one, referencing_style="apa7") == "Smith (n.d.)"
    assert fmt.writer_label({}, one, referencing_style="harvard_au") == "Smith (n.d.)"
    assert fmt.writer_label({"title": "Annual Report"}, []) == "Annual Report (no date)"
    assert fmt.writer_label({}, []) == "untitled source (no date)"

    assert fmt.author_count_label([]) == "0 authors"
    assert fmt.author_count_label(org) == "1 organisation"
    assert fmt.author_count_label(one) == "1 author"
    assert fmt.author_count_label(three) == "3 authors"


def test_note_support_from_body_and_support_label_short_circuit() -> None:
    body = "# Heading\nAuthor: Smith\nFit: Shows drought risk · clearly.\nAim: Secondary aim."
    assert fmt.note_support_from_body(body) == "Shows drought risk - clearly."
    assert fmt.note_support_from_body("Aim: First sentence. Second sentence.") == "First sentence."
    assert (
        fmt.note_support_from_body(
            "Smith, J. (2020). Available at: https://example.org\nReal note. More."
        )
        == "Real note."
    )
    assert fmt.note_support_from_body("") == ""

    calls: list[str] = []

    def fail_note(_raw: str) -> str:
        calls.append("note")
        return "from note"

    def fail_gathered() -> list[dict[str, str]]:
        calls.append("gathered")
        return []

    assert (
        fmt.support_label(
            {"supports": "direct · claim", "note": "n.md"},
            [],
            None,
            note_support=fail_note,
            load_gathered=fail_gathered,
        )
        == "direct - claim"
    )
    assert calls == []

    assert (
        fmt.support_label(
            {"note": "n.md"},
            [],
            None,
            note_support=fail_note,
            load_gathered=fail_gathered,
        )
        == "from note"
    )
    assert calls == ["note"]

    gathered = [{"id": "src-1", "annotation": "Key finding. Extra detail."}]
    assert fmt.support_label({"source_id": "src-1"}, [], gathered) == "Key finding."
    assert (
        fmt.support_label({"title": "Fallback Title"}, [{"family": "Smith"}], [])
        == "Fallback Title"
    )
    assert fmt.support_label({}, [], []) == "support not noted"


def test_format_printed_pages_and_writer_source_line() -> None:
    assert fmt.format_printed_pages([]) == "no printed pages"
    assert fmt.format_printed_pages(["7"]) == "p. 7"
    assert fmt.format_printed_pages(["3", "1", "2", "5", "7", "6", "2"]) == "pp. 1-3, 5-7"
    assert fmt.format_printed_pages(["iv", "12", "iv"]) == "pp. iv, 12"

    line = fmt.format_writer_source_line(
        {
            "short_id": "S1",
            "author": "Jane Smith",
            "year": "2022",
            "supports": "Direct support",
            "printed_pages": ["4", "5", "8"],
        }
    )
    assert line == "S1 · Smith (2022) · 1 author · Direct support · pp. 4-5, 8"


def test_format_student_list_empty_and_populated() -> None:
    assert (
        fmt.format_student_list({"entries": [], "gap": "Missing"}, empty_gap="Empty")
        == "Citation list\nMissing"
    )
    rendered = fmt.format_student_list(
        {
            "entries": [
                {
                    "source_id": "src-1",
                    "in_text": "(Smith, 2020)",
                    "reference": "Smith, J. (2020) Title.",
                    "note": "reviews/smith.md",
                    "gap": "Gap detail",
                    "conflict": "Conflict detail",
                }
            ]
        },
        empty_gap="Empty",
    )
    assert "(Smith, 2020)" in rendered
    assert "Smith, J. (2020) Title." in rendered
    assert "Research note: smith.md" in rendered
    assert "Gap detail" in rendered
    assert "Conflict detail" in rendered


def test_lookup_helpers_and_locator_matching() -> None:
    assert fmt.norm_lookup_text("  a   b \n c ") == "a b c"
    assert fmt.same_lookup_value("doi", "10.1000/ABC", "https://doi.org/10.1000/abc") is True
    assert fmt.same_lookup_value("author", "Jan  H. Kwakkel", "Jan H. Kwakkel") is True

    card = {
        "abstract_files": [
            {"locator": "a/b.txt", "journal": "Nature", "volume": "1", "empty": "  "}
        ],
        "pdf_files": [{"locator": "c/d.pdf", "container": "Science", "journal": "Old"}],
    }
    assert fmt.lookup_fields_from_card(card, "a\\b.txt") == {
        "journal": "Nature",
        "container": "Nature",
        "volume": "1",
    }
    assert fmt.lookup_fields_from_card(card, "c/d.pdf") == {
        "container": "Old",
        "journal": "Old",
    }
    assert fmt.lookup_fields_from_card(card, "   ") == {}
    assert fmt.lookup_fields_from_card(None, "a/b.txt") == {}

    assert (
        fmt.source_id_for_locator([{"locator": "a\\b.pdf", "source_id": "src-9"}], "a/b.pdf")
        == "src-9"
    )
    assert (
        fmt.source_id_for_locator([{"locator": "other.pdf", "source_id": "src-9"}], "a/b.pdf") == ""
    )


def test_saved_sources_wrappers_delegate_io(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seq = "SEQ1"
    root = tmp_path / "Essay-writer" / seq
    monkeypatch.setattr(saved_sources, "workspace_root", lambda: tmp_path)
    monkeypatch.setattr(saved_sources, "work_dir", lambda _eid: root)
    monkeypatch.setattr(saved_sources, "all_gathered", lambda _eid: [])

    write_json(
        root / "sources.json",
        {
            "written": True,
            "entries": [
                {
                    "source_id": "src-1",
                    "short_id": "S1",
                    "locator": "pdfs/paper.pdf",
                    "author": "Jane Smith",
                    "year": "2023",
                    "supports": "Baseline",
                    "printed_pages": ["10", "11"],
                }
            ],
        },
        mkdir=True,
    )
    assert saved_sources.saved_source_id(seq, "pdfs\\paper.pdf") == "src-1"
    assert saved_sources.saved_source_id(seq, "missing.pdf") == ""

    lines = saved_sources.writer_sources_lines(seq)
    assert lines == ["S1 · Smith (2023) · 1 author · Baseline · pp. 10-11"]

    monkeypatch.setattr(
        saved_sources,
        "load_search_card",
        lambda _eid: {"pdf_files": [{"locator": "pdfs/paper.pdf", "journal": "Hydrology"}]},
    )
    assert saved_sources.abstract_lookup_fields(seq, "pdfs/paper.pdf") == {
        "journal": "Hydrology",
        "container": "Hydrology",
    }


@pytest.mark.parametrize("bad_locator", ["", "   ", None])
def test_abstract_lookup_fields_short_circuits_before_load(
    monkeypatch: pytest.MonkeyPatch, bad_locator: object
) -> None:
    def fail_load(_eid: str) -> dict[str, object]:
        raise AssertionError("load_search_card must not be called for blank or non-str locator")

    monkeypatch.setattr(saved_sources, "load_search_card", fail_load)
    assert saved_sources.abstract_lookup_fields("SEQ1", bad_locator) == {}  # type: ignore[arg-type]


def test_writer_source_line_preserves_lazy_io_call_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_note_support(note_raw: str, essay_id: str | None = None) -> str:
        calls.append("note")
        return ""

    def fake_all_gathered(_eid: str) -> list[dict[str, str]]:
        calls.append("gathered")
        return []

    def fake_printed_pages(_source: dict[str, object], _eid: str | None = None) -> tuple[str, ...]:
        calls.append("printed_pages")
        return ("12",)

    monkeypatch.setattr(saved_sources, "_note_support", fake_note_support)
    monkeypatch.setattr(saved_sources, "all_gathered", fake_all_gathered)
    monkeypatch.setattr(saved_sources, "printed_pages_for", fake_printed_pages)

    line = saved_sources.writer_source_line(
        "SEQ1",
        {
            "short_id": "S1",
            "source_id": "src-1",
            "author": "Jane Smith",
            "year": "2023",
            "note": "n.md",
        },
    )
    assert calls == ["note", "gathered", "printed_pages"]
    assert line.endswith("· p. 12")
