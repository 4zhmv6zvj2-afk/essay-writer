"""Tests for `essay_writer.word.render.render_word` against contract rules and recorded runs."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt
from helpers import (
    harvard_cite,
    harvard_reference_entries,
    recorded_marker_draft,
)

from camp_cite.styles.harvard_ctr import style_reference_line
from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.citations.writer_markers import parse_markers
from essay_writer.word.render import footer_has_page, render_word


def in_text(markers: list[dict], sources: list[dict], cited_ids: list[str] | None = None) -> str:
    return harvard_cite(sources, markers, cited_ids=cited_ids)


def reference_list(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [entry.text for entry in harvard_reference_entries(sources, cited_ids=cited_ids)]


def styled_reference_runs(line: str, sources: list[dict]) -> list[tuple[str, bool]]:
    return [(run.text, run.italic) for run in style_reference_line(line, sources).runs]


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"
FIELD_DOC = ROOT / "tests" / "fixtures" / "citation-forms" / "citation-field.docx"

_SPEC = importlib.util.spec_from_file_location("rw_report", ROOT / "tools" / "citation_report.py")
assert _SPEC is not None and _SPEC.loader is not None
citation_report = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(citation_report)

_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_CITATION_ARG = re.compile(r'"((?:[^"\\]|\\.)*)"')
_OK_REF = re.compile(r"^(.+) \((\d{4})\) '([^']+)'(.*)$")


def _module_name(brief: str) -> str:
    base = RUNS / brief / "Essay-writer"
    names = sorted(p.name for p in base.iterdir() if (p / "brief.md").is_file())
    assert len(names) == 1
    return names[0]


def _doc_xml(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return zf.read("word/document.xml").decode("utf-8")


def _extract_fields(doc: Document) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for para in doc.paragraphs:
        instr, vis, state = [], [], 0
        for r in para._p.findall(qn("w:r")):
            if (fc := r.find(qn("w:fldChar"))) is not None:
                kind = fc.get(qn("w:fldCharType"))
                if kind == "begin":
                    instr, vis, state = [], [], 1
                elif kind == "separate" and state == 1:
                    state = 2
                elif kind == "end" and state:
                    if "CITATION" in (txt := "".join(instr)):
                        args = [m.group(1).replace('\\"', '"') for m in _CITATION_ARG.finditer(txt)]
                        items = [(args[k], args[k + 1]) for k in range(0, len(args), 2)]
                        out.append({"instruction": txt, "items": items, "visible": "".join(vis)})
                    state = 0
            elif state == 1 and (el := r.find(qn("w:instrText"))) is not None and el.text:
                instr.append(el.text)
            elif state == 2:
                vis.extend(t.text for t in r.findall(qn("w:t")) if t.text)
    return out


def _split_refs(doc: Document) -> tuple[list[Any], list[Any]]:
    paras = list(doc.paragraphs)
    idx = next(i for i, p in enumerate(paras) if p.text.strip().casefold() == "references")
    return paras[:idx], paras[idx + 1 :]


def _parse_ok_sources() -> list[dict[str, Any]]:
    path = RUNS / "okavango-brief-v1/Essay-writer/PHIL5001HK/versions/1/tracking/9.md"
    ref_text = (
        path.read_text("utf-8").rsplit("## Final look\n\n", 1)[1].split("\nReferences\n", 1)[1]
    )
    sources: list[dict[str, Any]] = []
    for idx, raw in enumerate(ln.strip() for ln in ref_text.splitlines() if ln.strip()):
        m = _OK_REF.match(raw)
        assert m is not None, raw
        author, year, title, tail = m.groups()
        row: Any = {
            "short_id": f"S{idx + 1}",
            "author": author.strip(),
            "year": year,
            "title": title,
        }
        if doi := re.search(r"Available at:\s*doi:(\S+?)\.?\s*$", tail):
            row["doi"] = doi.group(1).rstrip(".")
        row["source_id"] = f"doi:{row['doi']}" if row.get("doi") else title
        pre = tail.split("Available at:", 1)[0].strip().strip(",. ")
        if italic := re.search(r"\*([^*]+)\*", pre):
            row["container"] = italic.group(1).strip()
            tail_str = pre[italic.end() :].strip(",. ")
            if vol := re.match(r"^(\d+)(?:\(([^)]+)\))?(?:,\s*(.*))?$", tail_str):
                row["volume"] = vol.group(1)
                if vol.group(2):
                    row["issue"] = vol.group(2)
                rest = (vol.group(3) or "").strip()
                if rest.startswith(("pp.", "p.")):
                    row["pages"] = re.sub(r"^pp?\.\s*", "", rest)
                elif rest:
                    row["article_number"] = rest
        sources.append(row)
    return sources


def _synth_sources() -> list[dict[str, Any]]:
    path = RUNS / "synth-mark-brief-v1/Essay-writer/SYN6004AA/versions/1/citation-list.json"
    return [dict(e) for e in json.loads(path.read_text("utf-8"))["entries"]]


def _recorded_inputs(
    workspace: Path, brief: str
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    for name in ("Essay-writer", "uploads"):
        shutil.copytree(RUNS / brief / name, workspace / name, dirs_exist_ok=True)
    mod = _module_name(brief)
    req = dict(assignment_requirements(f"{mod}-1"))
    lines = (RUNS / brief / "Essay-writer" / mod / "brief.md").read_text("utf-8").splitlines()
    mod_line = next((ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("Module:")), mod)
    req["module"] = mod_line
    draft = dict(recorded_marker_draft(brief))
    if brief == "okavango-brief-v1":
        return draft, _parse_ok_sources(), req
    draft["title"] = str(req.get("question") or mod)
    return draft, _synth_sources(), req


def test_render_word_single_narrative_matches_citation_field_fixture(tmp_path: Path) -> None:
    draft = {
        "title": "Sample Draft",
        "sections": [{"heading": "Intro", "paragraphs": ["See @S1."]}],
    }
    data = render_word(draft, _synth_sources(), {"module": "SYN6004AA", "question": "Sample Draft"})
    out = tmp_path / "out.docx"
    out.write_bytes(data)
    assert footer_has_page(Document(str(out))) is True
    assert "<w:sdt" not in _doc_xml(data)
    assert _extract_fields(Document(io.BytesIO(data))) == _extract_fields(Document(FIELD_DOC))


def test_render_word_page_and_multi_source_fields_and_optional_visuals() -> None:
    sources = _synth_sources()
    paras = ["Drivers [@S1, p. 23].", "Both [@S1, p. 5; @S2, pp. 10-12]."]
    draft = {
        "title": "Supply Chain Analysis",
        "sections": [{"heading": "## Drivers", "paragraphs": paras}],
        "figures": [{"label": "Figure 1: Driver share", "source_line": "Source: Saeed (2019)."}],
        "tables": [{"label": "Table 1: Summary"}],
    }
    req = {
        "module": "SYN6004AA",
        "question": "Supply Chain Analysis",
        "student_name": "Alex Example",
        "title_page": {"name": "required"},
        "page_layout": {"body_pt": 12, "heading_pt": 14, "justify": True},
    }
    data = render_word(draft, sources, req)
    xml = _doc_xml(data)
    assert "<w:sdt" not in xml and "Alex Example" not in xml
    doc = Document(io.BytesIO(data))
    assert doc.core_properties.author == doc.core_properties.last_modified_by == ""
    assert doc.core_properties.comments == doc.core_properties.category == ""
    assert "Alex Example" not in "\n".join(p.text for p in doc.paragraphs)

    cited = ["doi:10.3390/su11041137", "doi:10.1007/s11573-022-01117-5"]
    fields = _extract_fields(doc)
    assert fields[0]["items"] == [(cited[0], "23")]
    m0 = [{"source_id": cited[0], "form": "parenthetical", "page": "23"}]
    assert fields[0]["visible"] == in_text(m0, sources, cited)
    assert fields[1]["items"] == [(cited[0], "5"), (cited[1], "10-12")]
    m1 = [
        {"source_id": cited[0], "form": "parenthetical", "page": "5"},
        {"source_id": cited[1], "form": "parenthetical", "page": "10-12"},
    ]
    assert fields[1]["visible"] == in_text(m1, sources, cited)
    body_paras, ref_paras = _split_refs(doc)
    visuals = {"Figure 1: Driver share", "Source: Saeed (2019).", "Table 1: Summary"}
    assert visuals <= {p.text for p in body_paras}
    assert next(p for p in body_paras if p.text == "Drivers").style.name == "Heading 2"
    assert [p.text for p in ref_paras] == reference_list(cited, sources)


def test_render_word_refuses_unknown_sources_and_unreadable_markers() -> None:
    sources = _synth_sources()
    bad_inputs = (
        "Unknown [@S99].|Unknown @S99.|Mixed [@S1; @S99].|Unclosed [@S1|Trailing @S1a.|"
        "Prefix [see @S1].|Missing [@S1, p.].|Wrong label [@S1, pp. 12].|"
        "Bad locator [@S1, chap. 1].|Dangling [@S1;]."
    ).split("|")
    req = {"module": "SYN6004AA"}
    for bad in bad_inputs:
        with pytest.raises(ValueError):
            bad_draft = {"title": "R", "sections": [{"heading": "B", "paragraphs": [bad]}]}
            render_word(bad_draft, sources, req)
    with pytest.raises(ValueError):
        dup_draft = {"title": "D", "sections": [{"heading": "B", "paragraphs": ["[@S1]."]}]}
        render_word(dup_draft, [sources[0], dict(sources[0])], req)
    with pytest.raises(ValueError):
        bad_head = {"title": "B", "sections": [{"heading": "Sec [@S99]", "paragraphs": ["Ok."]}]}
        render_word(bad_head, sources, req)


def test_render_word_refuses_two_rows_sharing_one_canonical_source_id() -> None:
    sources = _synth_sources()
    req = {"module": "SYN6004AA"}
    both = {"title": "D", "sections": [{"heading": "B", "paragraphs": ["[@S1] and [@S2]."]}]}
    shared = [sources[0], {**sources[1], "source_id": sources[0]["source_id"]}]
    with pytest.raises(ValueError):
        render_word(both, shared, req)
    one = {"title": "D", "sections": [{"heading": "B", "paragraphs": ["[@S1]."]}]}
    with pytest.raises(ValueError):
        render_word(one, shared, req)  # refused even when only one of the pair is cited
    same_short = [sources[0], {**sources[1], "short_id": "S1"}]
    with pytest.raises(ValueError):
        render_word(one, same_short, req)  # existing same-short_id refusal still holds
    self_named = [{**sources[0], "short_id": "S1", "source_id": "S1"}, sources[1]]
    assert render_word(one, self_named, req)[:2] == b"PK"


@pytest.mark.parametrize("brief", ("okavango-brief-v1", "synth-mark-brief-v1"))
def test_render_word_on_recorded_briefs_and_step1_comparison(
    tmp_path: Path, workspace: Path, brief: str
) -> None:
    draft, sources, req = _recorded_inputs(workspace, brief)
    sentinel = "Sentinel Student Name"
    tp = {**(req.get("title_page") or {}), "name": "required"}
    data = render_word(draft, sources, {**req, "student_name": sentinel, "title_page": tp})
    out = tmp_path / f"{brief}.docx"
    out.write_bytes(data)
    assert footer_has_page(Document(str(out))) is True
    assert "<w:sdt" not in _doc_xml(data) and sentinel not in _doc_xml(data)
    doc = Document(io.BytesIO(data))
    assert doc.core_properties.author == doc.core_properties.last_modified_by == ""
    assert sentinel not in doc.core_properties.title
    assert sentinel not in "\n".join(p.text for p in doc.paragraphs)

    by_short = {s["short_id"]: s for s in sources}
    expected_spans, cited_ids = [], []
    for sec in draft["sections"]:
        for para in sec["paragraphs"]:
            scan = parse_markers(para)
            assert scan.broken == ()
            for span in scan.spans:
                expected_spans.append(span)
                for item in span.items:
                    if (sid := by_short[item.source_id]["source_id"]) not in cited_ids:
                        cited_ids.append(sid)

    fields = _extract_fields(doc)
    assert len(fields) == len(expected_spans)
    for field, span in zip(fields, expected_spans, strict=True):
        items = [(by_short[i.source_id]["source_id"], i.page) for i in span.items]
        assert field["items"] == items
        mk = [{"source_id": s, "form": span.form, "page": p} for s, p in items]
        assert field["visible"] == in_text(mk, sources, cited_ids)

    body_paras, ref_paras = _split_refs(doc)
    expected_refs = reference_list(cited_ids, sources)
    actual_refs = [p for p in ref_paras if p.text.strip()]
    assert [p.text for p in actual_refs] == expected_refs

    def _merge_styled_tuples(
        items: list[tuple[str, bool, bool, bool, bool]],
    ) -> list[tuple[str, bool, bool, bool, bool]]:
        merged: list[tuple[str, bool, bool, bool, bool]] = []
        for text_part, it, bd, sup, sc in items:
            if not text_part:
                continue
            if merged and merged[-1][1:] == (it, bd, sup, sc):
                merged[-1] = (merged[-1][0] + text_part, it, bd, sup, sc)
            else:
                merged.append((text_part, it, bd, sup, sc))
        return merged

    for para, line in zip(actual_refs, expected_refs, strict=True):
        assert para.paragraph_format.left_indent.inches == pytest.approx(0.5)
        assert para.paragraph_format.first_line_indent.inches == pytest.approx(-0.5)
        actual_merged = _merge_styled_tuples(
            [
                (
                    r.text,
                    bool(r.italic),
                    bool(r.bold),
                    bool(r.font.superscript),
                    bool(r.font.small_caps),
                )
                for r in para.runs
                if r.text
            ]
        )
        expected_merged = _merge_styled_tuples(
            [(t, bool(it), False, False, False) for t, it in styled_reference_runs(line, sources)]
        )
        assert actual_merged == expected_merged

    rev_secs = [
        {**s, "paragraphs": list(reversed(s["paragraphs"]))} for s in reversed(draft["sections"])
    ]
    _sb, swapped_refs = _split_refs(
        Document(io.BytesIO(render_word({**draft, "sections": rev_secs}, sources, req)))
    )
    assert [p.text for p in swapped_refs if p.text.strip()] == expected_refs

    m = re.search(r"Word count:\s*(\d+)", "\n".join(p.text for p in body_paras))
    assert m is not None
    counted = int(m.group(1))
    assert req["word_band"]["min"] <= counted <= req["word_band"]["max"]
    skip = {"", str(draft["title"]), str(req.get("module")), "Name:"}
    keep = [p.text for p in body_paras if p.style.name == "Normal" and p.text.strip() not in skip]
    body_words = sum(len(_WORD_RE.findall(t)) for t in keep if not t.startswith("Word count:"))
    assert body_words == counted

    report = citation_report.render(out)
    assert "opened\tyes" in report and not any(
        ln.startswith("misses\t") for ln in report.splitlines()
    )
    keys = (
        "references-alphabetical\tyes|same-author-same-year-lacks-letter\tno|"
        "citation-without-entry\tnone|entry-without-citation\tnone"
    ).split("|")
    for key in keys:
        assert key in report, report

    step1 = Document(
        RUNS / brief / "Essay-writer" / _module_name(brief) / "versions/1/output/annotation.docx"
    )
    assert doc.styles["Normal"].font.name == step1.styles["Normal"].font.name == "Arial"
    assert doc.styles["Normal"].font.size == step1.styles["Normal"].font.size == Pt(12)
    assert round(doc.sections[0].page_width.mm, 1) == 210.0
    assert round(doc.sections[0].page_height.mm, 1) == 297.0
    for attr in ("left_margin", "right_margin"):
        assert getattr(doc.sections[0], attr) == getattr(step1.sections[0], attr)
    assert "PAGE" in doc.sections[0].footer._element.xml
    assert step1.core_properties.author == step1.core_properties.last_modified_by == ""
    s1_heads = [p for p in step1.paragraphs if p.style.name.startswith("Heading")]
    rw_heads = [p for p in doc.paragraphs if p.style.name.startswith("Heading")]
    assert s1_heads[0].style.name == rw_heads[0].style.name == "Heading 1"
    h1_style = doc.styles["Heading 1"]
    assert s1_heads[0].runs[0].font.name == h1_style.font.name == "Arial"
    assert s1_heads[0].runs[0].font.size == h1_style.font.size == Pt(14)
    assert bool(s1_heads[0].runs[0].bold) and bool(h1_style.font.bold)
    assert rw_heads[0].runs[0].font.name is None
    assert rw_heads[0].runs[0].font.size is None
    accepted = {
        "core_title": (step1.core_properties.title, doc.core_properties.title),
        "cover_page": "Step 1 annotation.docx has no cover page; rendered essay adds cover + page break.",
        "heading_titles": ([p.text for p in s1_heads], [p.text for p in rw_heads]),
        "citation_fields": "Step 1 annotation.docx has no Word CITATION fields; rendered essay carries them.",
        "reference_list_hanging_indent": "Step 1 uses left-aligned Normal references; rendered essay uses hanging indent.",
    }
    s1_t, rw_t = accepted["core_title"]
    s1_h, rw_h = accepted["heading_titles"]
    assert s1_t == "Annotated bibliography" and rw_t != "Annotated bibliography"
    assert len(_extract_fields(step1)) == 0 and len(fields) > 0
    assert s1_h == ["Annotated bibliography"] and rw_h[-1] == "References"


def test_render_word_skips_omit_reference_in_reference_list_only() -> None:
    sources = _synth_sources()
    flagged = [{**sources[0], "omit_reference": True}, dict(sources[1]), *sources[2:]]
    draft = {
        "title": "Sample Draft",
        "sections": [{"heading": "Intro", "paragraphs": ["See [@S1, p. 4] and [@S2]."]}],
    }
    req = {"module": "SYN6004AA", "question": "Sample Draft"}
    doc = Document(io.BytesIO(render_word(draft, flagged, req)))
    fields = _extract_fields(doc)
    assert [f["items"] for f in fields] == [
        [(sources[0]["source_id"], "4")],
        [(sources[1]["source_id"], "")],
    ]
    assert [f["visible"] for f in fields] == [
        in_text(
            [{"source_id": sources[0]["source_id"], "form": "parenthetical", "page": "4"}], flagged
        ),
        in_text(
            [{"source_id": sources[1]["source_id"], "form": "parenthetical", "page": ""}], flagged
        ),
    ]
    _body, refs = _split_refs(doc)
    assert [p.text for p in refs if p.text.strip()] == reference_list(
        [sources[1]["source_id"]], flagged
    )

    only_omitted = Document(
        io.BytesIO(
            render_word(
                {
                    "title": "Sample Draft",
                    "sections": [{"heading": "Intro", "paragraphs": ["See @S1."]}],
                },
                flagged,
                req,
            )
        )
    )
    assert len(_extract_fields(only_omitted)) == 1
    assert not any(p.text.strip().casefold() == "references" for p in only_omitted.paragraphs)


def test_style_explicit_reference_lines_plans_harvard_ctr_only_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_style_explicit_reference_lines invokes HarvardCtrPlugin.plan_document once (zero double planning)."""
    from camp_cite.styles.harvard_ctr import HarvardCtrPlugin
    from essay_writer.word import render as word_render

    sources = [
        {
            "source_id": "src-1",
            "short_id": "S1",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Port governance",
            "container": "Maritime Policy",
            "volume": "10",
            "issue": "2",
            "pages": "10-20",
        }
    ]
    sections = [{"heading": "Intro", "paragraphs": ["Evidence holds [@S1]."]}]
    prepared = word_render._prepare_render_draft(
        sections,
        sources=sources,
        visuals=(),
        exclude_citations=False,
        referencing_style="harvard_ctr",
    )

    # Compute exact reference before attaching the spy so we measure only _style_explicit_reference_lines.
    exact_line = reference_list(["src-1"], sources)[0]
    fallback_line = "Jones, K. (2021) 'Terminal delays', Port Economics, 9(1), pp. 5-15."

    plan_calls = 0
    real_plan = HarvardCtrPlugin.plan_document

    def _counting_plan(self: HarvardCtrPlugin, *args: Any, **kwargs: Any) -> Any:
        nonlocal plan_calls
        plan_calls += 1
        return real_plan(self, *args, **kwargs)

    monkeypatch.setattr(HarvardCtrPlugin, "plan_document", _counting_plan)

    rows = word_render._style_explicit_reference_lines([exact_line, fallback_line], prepared)

    assert plan_calls == 1
    assert len(rows) == 2
    assert "".join(run.text for run in rows[0]) == exact_line
    assert any(run.italic and "Maritime Policy" in run.text for run in rows[0])
    assert "".join(run.text for run in rows[1]) == fallback_line
    assert any(run.italic and "Port Economics" in run.text for run in rows[1])


def test_format_reference_for_style_routes_all_styles_uniformly_through_plugins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """format_reference_for_style routes harvard_ctr through HarvardCtrPlugin.plan_document with byte-for-byte parity."""
    from camp_cite.styles.harvard_ctr import HarvardCtrPlugin, format_reference_styled
    from essay_writer.citations.camp_cite_adapter import format_reference_for_style

    source = {
        "source_id": "src-1",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Port governance",
        "container": "Maritime Policy",
        "volume": "10",
        "issue": "2",
        "pages": "10-20",
        "doi": "10.1000/port",
    }
    direct = format_reference_styled(source)
    direct_runs = tuple((r.text, bool(r.italic)) for r in direct.runs if r.text)

    plan_calls = 0
    real_plan = HarvardCtrPlugin.plan_document

    def _counting_plan(self: HarvardCtrPlugin, *args: Any, **kwargs: Any) -> Any:
        nonlocal plan_calls
        plan_calls += 1
        return real_plan(self, *args, **kwargs)

    monkeypatch.setattr(HarvardCtrPlugin, "plan_document", _counting_plan)

    def _merge_runs_with_style(
        items: tuple[tuple[str, bool], ...],
    ) -> list[tuple[str, bool]]:
        merged: list[tuple[str, bool]] = []
        for seg, it in items:
            if not seg:
                continue
            if merged and merged[-1][1] == it:
                merged[-1] = (merged[-1][0] + seg, it)
            else:
                merged.append((seg, it))
        return merged

    text, runs = format_reference_for_style(source, referencing_style="harvard_ctr")
    assert plan_calls == 1
    assert text == direct.text
    assert _merge_runs_with_style(runs) == _merge_runs_with_style(direct_runs)

    # Uniform plugin routing aligns harvard_ctr single-source formatting with word/render.py,
    # harvard_au, and apa7: undated works emit "(no date)", published_date/conference_date
    # supply the year, and the "journal" alias maps to the italicized container field.
    undated_text, undated_runs = format_reference_for_style(
        {"source_id": "u1", "author": "John Smith", "title": "Undated guide", "publisher": "OUP"},
        referencing_style="harvard_ctr",
    )
    assert undated_text == "Smith, J. (no date) Undated guide. OUP."
    assert [seg for seg, it in undated_runs if it] == ["Undated guide"]

    pub_date_text, pub_date_runs = format_reference_for_style(
        {
            "source_id": "p1",
            "author": "Jane Doe",
            "published_date": "2023-05-14",
            "title": "Spring review",
            "publisher": "Press",
        },
        referencing_style="harvard_ctr",
    )
    assert pub_date_text == "Doe, J. (2023) Spring review. Press."
    assert [seg for seg, it in pub_date_runs if it] == ["Spring review"]

    conf_date_text, conf_date_runs = format_reference_for_style(
        {
            "source_id": "c1",
            "author": "Alan Brown",
            "source_type": "conference_paper",
            "conference_date": "2022-06-12",
            "conference_name": "Maritime Summit",
            "title": "Port models",
        },
        referencing_style="harvard_ctr",
    )
    assert conf_date_text == "Brown, A. (2022) 'Port models', Maritime Summit. 12 June."
    assert [seg for seg, it in conf_date_runs if it] == ["Maritime Summit"]

    journal_alias_text, journal_alias_runs = format_reference_for_style(
        {
            "source_id": "j1",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Port governance",
            "journal": "Maritime Policy",
            "volume": "10",
            "pages": "1-12",
        },
        referencing_style="harvard_ctr",
    )
    assert (
        journal_alias_text
        == "Smith, J. (2020) 'Port governance', Maritime Policy, 10, pp. 1\u201312."
    )
    assert [seg for seg, it in journal_alias_runs if it] == ["Maritime Policy"]

    # annotation_prose._formatted_author_lead strips control/bidi/newline characters consistently.
    from essay_writer.citations.annotation_prose import _formatted_author_lead

    assert _formatted_author_lead({"author": "Smith,\x00\u202e J."}) == "Smith, J"
    assert _formatted_author_lead({"author": "John\r\n\tSmith"}) == "Smith, J"
    assert (
        _formatted_author_lead({"author": "World Health\u202e\nOrganization", "organisation": True})
        == "World Health Organization"
    )
    assert _formatted_author_lead({"author": "\x00\u202e\n"}) == ""


@pytest.mark.parametrize(
    ("style", "expected_after_twips", "expected_line_twips", "expected_align"),
    [
        ("harvard_ctr", "120", "360", "left"),
        ("apa7", "0", "480", "center"),
        ("harvard_au", "120", "360", "left"),
    ],
)
def test_render_word_ooxml_roundtrip_all_styles_verbatim_and_spacing(
    tmp_path: Path,
    style: str,
    expected_after_twips: str,
    expected_line_twips: str,
    expected_align: str,
) -> None:
    from lxml import etree
    from openxml_audit import OpenXmlValidator

    sources = [
        {
            "source_id": "s1",
            "short_id": "S1",
            "author": "Smith, A.",
            "year": "2024",
            "title": "How to dig and Confirm field evidence",
            "container": "Journal of Testing",
            "volume": "12",
            "issue": "1",
            "pages": "1-10",
            "doi": "10.1000/private/dig/Confirm/42",
            "url": "https://example.org/private/dig/Confirm/report.pdf",
        }
    ]
    draft = {
        "title": "Fidelity Check",
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": ["Claim\u202e\x00 [@S1, p. 4]."],
            }
        ],
    }
    raw = render_word(
        draft,
        sources,
        {"module": "TST101", "referencing_style": style},
    )
    out = tmp_path / f"essay-{style}.docx"
    out.write_bytes(raw)
    validation = OpenXmlValidator().validate(str(out))
    assert validation.is_valid, [str(err) for err in validation.errors]

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        doc_xml = zf.read("word/document.xml")
        rels_xml = zf.read("word/_rels/document.xml.rels").decode("utf-8")
    root = etree.fromstring(doc_xml)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    xml_space = "{http://www.w3.org/XML/1998/namespace}space"

    assert root.findall(".//w:hyperlink", ns) == []
    assert "relationships/hyperlink" not in rels_xml
    doc_text = doc_xml.decode("utf-8")
    for ch in ("\x00", "\u202e", "\u2066", "\u2069", "\U000e0001"):
        assert ch not in doc_text

    empty_runs = [
        r
        for r in root.findall(".//w:r", ns)
        if any((t.text or "") == "" for t in r.findall("w:t", ns))
    ]
    assert empty_runs == []

    for t_el in root.findall(".//w:t", ns):
        txt = t_el.text or ""
        if txt and (txt[0].isspace() or txt[-1].isspace()):
            assert t_el.get(xml_space) == "preserve", f"Missing xml:space on {txt!r}"

    body_p = next(
        p
        for p in root.findall(".//w:p", ns)
        if "Claim" in "".join(t.text or "" for t in p.findall(".//w:t", ns))
    )
    assert body_p.find(".//w:fldChar[@w:fldCharType='begin']", ns) is not None
    assert body_p.find(".//w:instrText", ns) is not None
    assert "Claim " in "".join(t.text or "" for t in body_p.findall(".//w:t", ns))
    assert "(Smith" in "".join(t.text or "" for t in body_p.findall(".//w:t", ns))

    ref_h = next(
        p
        for p in root.findall(".//w:p", ns)
        if "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip() == "References"
    )
    assert ref_h.find("w:pPr/w:jc", ns).get(qn("w:val")) == expected_align

    ref_p = next(
        p
        for p in root.findall(".//w:p", ns)
        if "Journal of Testing" in "".join(t.text or "" for t in p.findall(".//w:t", ns))
    )
    spacing = ref_p.find("w:pPr/w:spacing", ns)
    assert spacing is not None
    assert spacing.get(qn("w:after")) == expected_after_twips
    assert spacing.get(qn("w:line")) == expected_line_twips

    ind = ref_p.find("w:pPr/w:ind", ns)
    assert ind is not None
    assert ind.get(qn("w:left")) == "720"
    assert ind.get(qn("w:hanging")) == "720"

    ref_text = "".join(t.text or "" for t in ref_p.findall(".//w:t", ns))
    assert "dig" in ref_text
    assert "Confirm" in ref_text
    assert "look-up" not in ref_text
    assert "approve" not in ref_text
    assert "10.1000/private/dig/Confirm/42" in ref_text

    italic_texts = [
        "".join(t.text or "" for t in r.findall("w:t", ns))
        for r in ref_p.findall("w:r", ns)
        if (i_el := r.find("w:rPr/w:i", ns)) is not None
        and (i_el.get(qn("w:val")) is None or i_el.get(qn("w:val")) not in {"0", "false"})
    ]
    assert "Journal of Testing" in "".join(italic_texts)

    override_raw = render_word(
        draft,
        sources,
        {
            "module": "TST101",
            "referencing_style": style,
            "references_layout": {"space_after_pt": 18.0},
        },
    )
    with zipfile.ZipFile(io.BytesIO(override_raw)) as zf:
        ov_root = etree.fromstring(zf.read("word/document.xml"))
    ov_ref = next(
        p
        for p in ov_root.findall(".//w:p", ns)
        if "Journal of Testing" in "".join(t.text or "" for t in p.findall(".//w:t", ns))
    )
    assert ov_ref.find("w:pPr/w:spacing", ns).get(qn("w:after")) == "360"

    zero_override_raw = render_word(
        draft,
        sources,
        {
            "module": "TST101",
            "referencing_style": "harvard_ctr",
            "references_layout": {"space_after_pt": 0.0},
        },
    )
    with zipfile.ZipFile(io.BytesIO(zero_override_raw)) as zf:
        zero_root = etree.fromstring(zf.read("word/document.xml"))
    zero_ref = next(
        p
        for p in zero_root.findall(".//w:p", ns)
        if "Journal of Testing" in "".join(t.text or "" for t in p.findall(".//w:t", ns))
    )
    assert zero_ref.find("w:pPr/w:spacing", ns).get(qn("w:after")) == "0"


def test_render_word_explicit_lean_match_verbatim_while_fallback_keeps_strip_word_labels() -> None:
    from camp_cite.model import TextRun
    from essay_writer.word import render as word_render

    sources = [
        {
            "source_id": "s1",
            "short_id": "S1",
            "author": "Smith, A.",
            "year": "2024",
            "title": "How to dig and Confirm evidence",
            "container": "Journal of Testing",
            "volume": "12",
            "issue": "1",
            "pages": "1-10",
            "url": "https://example.org/private/dig/Confirm/report.pdf",
        }
    ]
    exact_line = reference_list(["s1"], sources)[0]
    assert "dig" in exact_line and "Confirm" in exact_line
    fallback_line = (
        "Jones, K. (2022) 'Essay Bot dig notes', Available at: /Users/alice/Private/notes.pdf."
    )
    draft = {
        "title": "Explicit Refs",
        "sections": [{"heading": "Intro", "paragraphs": ["Claim [@S1]."]}],
        "references_markdown": f"{exact_line}\n{fallback_line}",
    }
    raw = render_word(draft, sources, {"module": "TST101", "referencing_style": "harvard_ctr"})
    doc = Document(io.BytesIO(raw))
    _body, refs = _split_refs(doc)
    ref_texts = [p.text for p in refs if p.text.strip()]
    assert ref_texts[0] == exact_line
    assert "dig" in ref_texts[0] and "Confirm" in ref_texts[0]
    assert "look-up" not in ref_texts[0] and "approve" not in ref_texts[0]
    assert "alice" not in ref_texts[1]
    assert "Essay Bot" not in ref_texts[1]
    assert "look-up" in ref_texts[1]

    prepared = word_render._prepare_render_draft(
        [{"heading": "Intro", "paragraphs": ["Claim [@S1]."]}],
        sources=sources,
        visuals=(),
        exclude_citations=False,
        referencing_style="harvard_ctr",
    )
    styled = word_render._style_explicit_reference_lines([exact_line, fallback_line], prepared)
    assert "".join(r.text for r in styled[0]) == exact_line

    from camp_cite.model import ReferenceEntry, RenderedCitation

    doc_ctrl = Document()
    para_ctrl = doc_ctrl.add_paragraph()

    class _CtrlPlugin:
        metadata = prepared.plugin.metadata

        def plan_document(self, *args: Any, **kwargs: Any) -> Any:
            return prepared.plugin.plan_document(*args, **kwargs)

        def render_cluster(self, *args: Any, **kwargs: Any) -> RenderedCitation:
            del args, kwargs
            return RenderedCitation(
                inline_runs=(
                    TextRun("\u202e\x00"),
                    TextRun("(Smith\u202e, 2024)"),
                    TextRun("\x07\u2066"),
                )
            )

        def render_bibliography(self, *args: Any, **kwargs: Any) -> Any:
            entries = prepared.plugin.render_bibliography(*args, **kwargs)
            return (
                ReferenceEntry(
                    source_id="ctrl-only", text="\u202e\x00", runs=(TextRun("\u202e\x00"),)
                ),
                *(
                    ReferenceEntry(
                        source_id=e.source_id,
                        text=e.text,
                        runs=(TextRun("\u202e\x00"), *e.runs, TextRun("\x07\u2066")),
                    )
                    for e in entries
                ),
            )

    from dataclasses import replace as dc_replace

    from essay_writer.word.document_layout import CoverBreakLatch, resolve_document_layout

    ctrl_prepared = dc_replace(prepared, plugin=_CtrlPlugin())
    word_render._render_span_text(para_ctrl, "A\x00 [@S1] \u202e\x00 [@S1].", ctrl_prepared)
    p_xml = para_ctrl._p.xml
    assert "\x00" not in p_xml and "\u202e" not in p_xml and "\u2066" not in p_xml
    assert all(
        (t.text or "") != "" for r in para_ctrl._p.findall(qn("w:r")) for t in r.findall(qn("w:t"))
    )

    resolved_harvard = resolve_document_layout(ctrl_prepared.plugin.metadata.document_layout)
    bib_doc = Document()
    word_render._render_references_section(
        bib_doc,
        ctrl_prepared,
        {
            "references_markdown": exact_line,
            "sections": [],
        },
        {"referencing_style": "harvard_ctr"},
        resolved_layout=resolved_harvard,
        cover_break=CoverBreakLatch(False),
    )
    from lxml import etree

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    assert len(bib_doc.paragraphs) == 2
    bib_xml = bib_doc.paragraphs[-1]._p
    assert bib_xml.find("w:pPr/w:spacing", ns).get(qn("w:after")) == "120"
    assert "\x00" not in etree.tostring(bib_xml, encoding="unicode")
    assert "\u202e" not in etree.tostring(bib_xml, encoding="unicode")
    assert "\u2066" not in etree.tostring(bib_xml, encoding="unicode")
    assert all(
        (t.text or "") != "" for r in bib_xml.findall("w:r", ns) for t in r.findall("w:t", ns)
    )
    assert "".join(t.text or "" for t in bib_xml.findall(".//w:t", ns)) == exact_line

    auto_bib_doc = Document()
    word_render._render_references_section(
        auto_bib_doc,
        ctrl_prepared,
        {"sections": []},
        {"referencing_style": "harvard_ctr"},
        resolved_layout=resolved_harvard,
        cover_break=CoverBreakLatch(False),
    )
    assert len(auto_bib_doc.paragraphs) == 2
    auto_bib_xml = auto_bib_doc.paragraphs[-1]._p
    assert auto_bib_xml.find("w:pPr/w:spacing", ns).get(qn("w:after")) == "120"
    assert "".join(t.text or "" for t in auto_bib_xml.findall(".//w:t", ns)) == exact_line
    assert all(
        (t.text or "") != "" for r in auto_bib_xml.findall("w:r", ns) for t in r.findall("w:t", ns)
    )


def test_render_word_redacts_local_paths_preserving_urls_dois_and_words() -> None:
    from lxml import etree

    sources = [
        {
            "source_id": "s1",
            "short_id": "S1",
            "author": "Smith, A.",
            "year": "2024",
            "title": "How to dig and Confirm /Users/alice/Private/notes.pdf",
            "publisher": (
                r"Press C:\Users\alice\notes.pdf /home/bob/doc.pdf "
                r"/Volumes/ResearchDrive/x.pdf ~/p.pdf \\example\share\notes.pdf"
            ),
            "source_type": "book",
            "doi": "10.1000/private/dig/Confirm/42",
        },
        {
            "source_id": "s2",
            "short_id": "S2",
            "author": "Jones, B.",
            "year": "2023",
            "title": "Online Confirm and dig guide",
            "source_type": "webpage",
            "accessed": "10 May 2024",
            "url": "https://example.org/Users/alice/private/dig/Confirm/report.pdf",
        },
        {
            "source_id": "s3",
            "short_id": "S3",
            "author": "Clark, C.",
            "year": "2022",
            "title": "DOI user segment check",
            "container": "Journal of Checks",
            "volume": "3",
            "pages": "1-4",
            "doi": "10.1000/Users/alice/42",
        },
    ]
    draft = {
        "title": "Path Redaction",
        "sections": [{"heading": "Intro", "paragraphs": ["Claim [@S1, p. 4; @S2; @S3]."]}],
    }
    raw = render_word(draft, sources, {"module": "TST101", "referencing_style": "harvard_ctr"})
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    all_ref_texts = [
        "".join(t.text or "" for t in p.findall(".//w:t", ns))
        for p in root.findall(".//w:p", ns)
        if any(
            tok in "".join(t.text or "" for t in p.findall(".//w:t", ns))
            for tok in ("Smith, A.", "Jones, B.", "Clark, C.")
        )
    ]
    assert len(all_ref_texts) == 3
    joined_refs = "\n".join(all_ref_texts)
    for leaked in (
        "/Users/alice/Private/notes.pdf",
        r"C:\Users\alice\notes.pdf",
        "/home/bob/doc.pdf",
        "/Volumes/ResearchDrive/x.pdf",
        "~/p.pdf",
        r"\\example\share\notes.pdf",
    ):
        assert leaked not in joined_refs, f"Local path leaked: {leaked!r} in {joined_refs!r}"
    assert "dig" in joined_refs and "Confirm" in joined_refs
    assert "look-up" not in joined_refs and "approve" not in joined_refs
    assert "10.1000/private/dig/Confirm/42" in joined_refs
    assert "10.1000/Users/alice/42" in joined_refs
    assert "https://example.org/Users/alice/private/dig/Confirm/report.pdf" in joined_refs


def test_render_word_instr_text_strips_controls_and_skips_control_only_bib_rows() -> None:
    from camp_cite.model import TextRun
    from essay_writer.word import render as word_render

    sources = [
        {
            "source_id": "s1",
            "short_id": "S1",
            "author": "Smith, A.",
            "year": "2024",
            "title": "Control guard",
            "publisher": "OUP",
            "source_type": "book",
        }
    ]
    prepared = word_render._prepare_render_draft(
        [{"heading": "Intro", "paragraphs": ["Claim [@S1, p. 4]."]}],
        sources=sources,
        visuals=(),
        exclude_citations=False,
        referencing_style="harvard_ctr",
    )

    class _DirtyInstrPrepared:
        def __init__(self, base: Any) -> None:
            self._base = base
            self.plugin = base.plugin
            self.sources = base.sources
            self.referencing_style = base.referencing_style
            self.plan = base.plan
            self.cited_ids = base.cited_ids

        def render_span(self, *args: Any, **kwargs: Any) -> Any:
            del args, kwargs
            return word_render._RenderedCitation(
                visible="(Smith, 2024, p. 4)",
                inline_runs=(TextRun("(Smith, 2024, p. 4)"),),
                field_items=(("s1\u202e\x00", "4\u2066\x07"), ("s2\u202e", "9\x00")),
            )

        def listed_reference_ids(self) -> tuple[str, ...]:
            return ("s1",)

        def render_bibliography_rows(self) -> list[tuple[TextRun, ...]]:
            return [
                (TextRun("\u202e\x00"), TextRun("\x07\u2066")),
                (TextRun("Smith, A. (2024) Ok."),),
            ]

    from essay_writer.word.document_layout import CoverBreakLatch, resolve_document_layout

    dirty = _DirtyInstrPrepared(prepared)
    doc = Document()
    para = doc.add_paragraph()
    word_render._render_span_text(para, "See [@S1, p. 4].", dirty)  # type: ignore[arg-type]
    instr_nodes = para._p.findall(qn("w:r"))
    instr_texts = [
        el.text or "" for r in instr_nodes if (el := r.find(qn("w:instrText"))) is not None
    ]
    assert instr_texts == [' CITATION "s1" \\p "4" \\m "s2" \\p "9" ']
    for bad in ("\x00", "\x07", "\u202e", "\u2066"):
        assert bad not in instr_texts[0]

    bib_doc = Document()
    word_render._render_references_section(
        bib_doc,
        dirty,  # type: ignore[arg-type]
        {"sections": []},
        {"referencing_style": "harvard_ctr"},
        resolved_layout=resolve_document_layout(dirty.plugin.metadata.document_layout),
        cover_break=CoverBreakLatch(False),
    )
    assert [p.text for p in bib_doc.paragraphs] == ["References", "Smith, A. (2024) Ok."]
