import essay_writer.install.setup as setup
from essay_writer.install.setup import unified_grok_2


def office_version_line(shell: str) -> str | None:
    """The version line the stage command reads for this shell."""
    if shell == "grok":
        binary = setup.grokbuild_binary()
        return setup.grokbuild_version(binary) if binary else None
    raise ValueError(shell)


def stage_command(base: list[str], shell: str) -> list[str]:
    """Today's command, with --no-memory when this host is the unified 2.x build."""
    command = list(base)
    if unified_grok_2(office_version_line(shell)):
        command.append("--no-memory")
    return command


def store_confirmed_question(seq: str, question: str) -> None:
    """Store a labelled question on the module brief so a gather can search it.

    An existing labelled question is left as it is. A caller query is not a
    question until this line is stored.
    """
    import re

    from essay_writer.workspace.paths import essay_dir

    words = " ".join(question.split())
    if not words:
        return
    folder = essay_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)
    brief = folder / "brief.md"
    prior = brief.read_text(encoding="utf-8") if brief.is_file() else ""
    labelled = re.search(
        r"(?im)^\s*(?:assignment\s+question|question|task|assignment\s+ask|ask|title)\s*:",
        prior,
    )
    if labelled is None:
        brief.write_text(f"Question: {words}\n{prior}", encoding="utf-8")


def confirm_download_words(seq: str, text: str) -> None:
    """Store an essay question and a plan so a matching title can be downloaded.

    The question and the plan use the same words. A title that shares one of
    those words stays on the download set. An existing question or plan is
    left as it is.
    """
    from essay_writer.stages.stage_notes import render_tracking
    from essay_writer.stages.stage_state import note_path

    store_confirmed_question(seq, text)
    words = " ".join(text.split())
    if not words:
        return
    path = note_path(seq, "3")
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            render_tracking("3", status="final", look=words, essay_id=seq),
            encoding="utf-8",
        )


def plant_gathered_source(seq: str) -> None:
    """Store one gathered source so stage 4a confirm has a bibliography."""
    from essay_writer.workspace.paths import module_code
    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    research = state.get("research")
    if not isinstance(research, dict):
        research = {"summary": None, "full": None}
        state["research"] = research
    summary = research.get("summary")
    if isinstance(summary, dict) and summary.get("sources"):
        return
    module = module_code(seq)
    research["summary"] = {
        "sources": [
            {
                "id": "src-1",
                "short_id": "S1",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints and crude",
                "locator": f"uploads/{module}/smith.md",
            }
        ]
    }
    save_state(seq, state)


def picked(draft: dict) -> dict:
    """Arguments that pick the Confirm card on this stage draft."""
    return {"cardAction": "save", "previewFingerprint": draft.get("digest")}


SAMPLE_REFERENCE_LINE = (
    "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(3), pp. 4-9. "
    "Available at: doi:10.1000/strait."
)


def card_digest_for(seq: str, tool: str) -> str | None:
    """The previewFingerprint the last preview for this tool returned. None when none waits."""
    from essay_writer.workspace.confirm import latest_draft

    record = latest_draft(seq, tool)
    if not isinstance(record, dict):
        return None
    value = record.get("previewFingerprint")
    return value if isinstance(value, str) else None


def with_word_references(pack: dict) -> dict:
    """Ensure stage 10 and Word writes have at least one reference line."""
    body = dict(pack)
    if body.get("sources"):
        return body
    if isinstance(body.get("references_markdown"), str) and body["references_markdown"].strip():
        return body
    body["references_markdown"] = SAMPLE_REFERENCE_LINE
    return body


def add_citation_field(paragraph, instruction: str, shown: str) -> None:
    """Append a Word CITATION complex field run sequence to a test paragraph."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for kind, text in (("begin", None), (None, instruction), ("separate", None)):
        el = OxmlElement("w:fldChar" if kind else "w:instrText")
        el.set(qn("w:fldCharType" if kind else "xml:space"), kind or "preserve")
        if text is not None:
            el.text = text
        paragraph.add_run()._r.append(el)
    paragraph.add_run(shown)
    end_el = OxmlElement("w:fldChar")
    end_el.set(qn("w:fldCharType"), "end")
    paragraph.add_run()._r.append(end_el)


def append_sample_references(document, sources=None) -> None:
    """Append a Harvard References heading and italicised lines for any listed sources."""
    from essay_writer.citations.harvard import format_reference
    from essay_writer.research.saved_sources import reviewer_sources
    from essay_writer.word.word_log import pack_sources
    from essay_writer.workspace.state import load_state

    if isinstance(sources, str):
        listed = reviewer_sources(sources)
        if listed is not None:
            rows = [row for row in listed if isinstance(row, dict)]
        else:
            pack = load_state(sources).get("saved_pack")
            rows = [
                row
                for row in pack_sources(sources, pack if isinstance(pack, dict) else {})
                if isinstance(row, dict)
            ]
    elif sources is None:
        rows = [source()]
    else:
        rows = list(sources)
    if not rows:
        rows = [source()]
    document.add_heading("References", level=1)
    for row in rows:
        if not isinstance(row, dict):
            continue
        para = document.add_paragraph()
        for part_text, italic in format_reference(row).runs:
            if part_text:
                run = para.add_run(part_text)
                if italic:
                    run.italic = True


def ensure_word_refs(seq: str) -> None:
    """Saved pack carries reference lines so stage 10 Word is not heading-only."""
    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    pack = state.get("saved_pack")
    if not isinstance(pack, dict):
        pack = {
            "essay_id": seq,
            "referencing": "harvard",
            "conclusion": "noted",
            "sections": [{"heading": "Draft", "body": "Draft text for Word."}],
        }
    state["saved_pack"] = with_word_references(pack)
    save_state(seq, state)
    plant_reviewed_word(seq, state["saved_pack"])


def plant_renderable_pack(seq: str) -> None:
    """A small saved pack so stage 10 can deliver the reviewed sequence Word file."""
    from essay_writer.workspace.state import load_state, save_state

    plant_gathered_source(seq)
    state = load_state(seq)
    state["saved_pack"] = with_word_references(
        {
            "essay_id": seq,
            "title": "Kept draft",
            "referencing": "harvard",
            "conclusion": "noted",
            "sections": [
                {"heading": "Draft", "body": "A short draft stays on this sequence [@S1]."}
            ],
        }
    )
    save_state(seq, state)
    plant_reviewed_word(seq, state["saved_pack"])
    plant_stage9_pass(seq)


def add_page_number_footer(document) -> None:
    """Attach a lower-right PAGE field footer to a python-docx Document."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    from essay_writer.word.docx_primitives import page_number

    footer = document.sections[0].footer
    paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    page_number(paragraph)


def plant_reviewed_word(
    seq: str,
    pack: dict | None = None,
    *,
    report: dict | None = None,
    overwrite: bool = True,
):
    """Write output/<seq>.docx with footer and references, then store its review hash."""
    from essay_writer.word.word import word_manifest, write_docx
    from essay_writer.workspace.paths import work_dir
    from essay_writer.workspace.state import load_state

    path = work_dir(seq) / "output" / f"{seq}.docx"
    if overwrite or not path.is_file():
        body = pack if pack is not None else load_state(seq).get("saved_pack")
        if not isinstance(body, dict):
            body = with_word_references(
                {
                    "essay_id": seq,
                    "title": "Kept draft",
                    "referencing": "harvard",
                    "conclusion": "noted",
                    "sections": [
                        {"heading": "Draft", "body": "A short draft stays on this sequence."}
                    ],
                }
            )
        if report is None:
            prepared, built_report = word_manifest(seq, dict(body), product_log=False)
        else:
            prepared, built_report = dict(body), report
        write_docx(seq, prepared, built_report, path)
    plant_review_word_hash(seq, path)
    return path


def plant_review_word_hash(seq: str, source_path=None) -> str:
    """Store a reviewer draft fingerprint for the existing sequence Word file."""
    from pathlib import Path

    from essay_writer.word.review import TOOL as REVIEW_TOOL
    from essay_writer.workspace.confirm import save_draft
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    path = (
        Path(source_path) if source_path is not None else (work_dir(seq) / "output" / f"{seq}.docx")
    )
    digest = file_sha256(path)
    payload = {"essay_id": seq, "stage": "9", "verdict": "PASS", "seat": "reviewer"}
    fingerprint = {
        "stage": "9",
        "verdict": "PASS",
        "seat": "reviewer",
        "word": digest,
        "places": [str(path)],
    }
    save_draft(seq, REVIEW_TOOL, payload, fingerprint)
    return digest


def plant_stage9_pass(seq: str, source_path=None) -> str:
    """Record a passing stage 9 review matching the existing sequence Word file."""
    from pathlib import Path

    from essay_writer.brief.basics_opening import standard_opening
    from essay_writer.word.review import CLAIM_CHECKS, NORTH_STAR
    from essay_writer.workspace.paths import work_dir
    from essay_writer.workspace.state import load_state, save_state

    path = (
        Path(source_path) if source_path is not None else (work_dir(seq) / "output" / f"{seq}.docx")
    )
    digest = plant_review_word_hash(seq, path)
    findings = "\n".join(
        [
            NORTH_STAR,
            standard_opening(seq),
            "Format: essay.",
            "The assignment question is answered.",
            CLAIM_CHECKS,
            "Checks pass.",
        ]
    )
    state = load_state(seq)
    eqr = state.get("eqr")
    if not isinstance(eqr, dict):
        eqr = {}
    eqr["9"] = {
        "verdict": "PASS",
        "seat": "reviewer",
        "stage": "9",
        "word_opened": True,
        "submit_sha256": digest,
        "findings": findings,
        "findings_place": "",
        "opened_places": [str(path)],
    }
    state["eqr"] = eqr
    save_state(seq, state)
    return digest


def plant_saved_draft(seq: str, look: str) -> None:
    """Store a final stage 5 look so a stage 6 pass has a saved draft."""
    import json

    from essay_writer.stages.stage_notes import render_tracking
    from essay_writer.stages.stage_state import load_pointer, note_path
    from essay_writer.workspace.paths import work_dir

    pointer = load_pointer(seq)
    pointer["saved"] = list(dict.fromkeys([*(pointer.get("saved") or []), "5"]))
    saved = work_dir(seq) / "tracking" / "stage.json"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")
    note = note_path(seq, "5")
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        render_tracking("5", status="final", look=look, essay_id=seq),
        encoding="utf-8",
    )


def plant_stage6_pass(
    seq: str,
    look: str = "This is a report. How do chokepoints constrain the corridor?",
) -> None:
    """Record a stage 6 independent review pass on a saved draft."""
    from essay_writer.word.review import essay_review

    plant_saved_draft(seq, look)
    draft = essay_review(seq, "6", "PASS", "preview", constitution=look)
    if draft.get("ok") is not True:
        raise AssertionError(draft)
    stored = essay_review(seq, "6", "PASS", "save", constitution=look)
    if stored.get("stored") is not True:
        raise AssertionError(stored)


def plant_stage6_pass_record(seq: str, look: str | None = None) -> None:
    """Record a valid stage 6 PASS tied to a saved stage 5 draft without creating output .docx."""
    from essay_writer.brief.basics_opening import standard_opening
    from essay_writer.word.review import CLAIM_CHECKS, NORTH_STAR
    from essay_writer.word.saved_draft import saved_first_draft_text
    from essay_writer.workspace.state import load_state, save_state

    saved = saved_first_draft_text(seq)
    if not isinstance(saved, str) or not saved.strip():
        plant_saved_draft(
            seq, look or "This is a report. How do chokepoints constrain the corridor?"
        )
        saved = saved_first_draft_text(seq)
    findings = "\n".join(
        [
            NORTH_STAR,
            standard_opening(seq),
            "Format: report.",
            "The assignment question is answered.",
            CLAIM_CHECKS,
            "Checks pass.",
        ]
    )
    state = load_state(seq)
    eqr = state.get("eqr")
    if not isinstance(eqr, dict):
        eqr = {}
    eqr["6"] = {
        "verdict": "PASS",
        "seat": "reviewer",
        "stage": "6",
        "word_opened": False,
        "submit_sha256": "",
        "draft_text": saved,
        "findings": findings,
        "findings_place": "",
        "opened_places": [],
    }
    state["eqr"] = eqr
    save_state(seq, state)


def mark_stage7_edited(seq: str, *, stage6_pass: bool = True) -> None:
    """Record a stage 7 ask-and-edit pass through the stage 7 functions."""
    from essay_writer.stages.stage7 import note_edits, note_questions
    from essay_writer.word.review import eqr_verdict

    if stage6_pass and eqr_verdict(seq, "6") != "PASS":
        plant_stage6_pass_record(seq)
    note_questions(seq)
    result = note_edits(
        seq,
        answers="Clarified the corridor claim and kept the single-corridor limit.",
        edited="Tightened the corridor claim so the limit stays explicit.",
        web_check={"currency": True, "tone": True},
    )
    if result.get("ok") is not True:
        raise AssertionError(result)


def open_sequence(module=None) -> str:
    """Preview and save sequence 1 (or the next id) and return its sequence id."""
    from essay_writer.workspace.projects import essay_sequence_new

    module = ESSAY if module is None else module
    draft = essay_sequence_new(module, "preview")
    if draft.get("ok") is not True:
        raise AssertionError(draft)
    opened = essay_sequence_new(module, "save", previewFingerprint=draft["previewFingerprint"])
    if opened.get("ok") is not True:
        raise AssertionError(opened)
    return opened["version_id"]


def mac_handoff_sequence_dir(handoff_root, seq: str):
    """Per-sequence folder under a remembered Mac handoff root (Essay Bot or ESSAY_WRITER_MAC_DIR)."""
    from pathlib import Path

    from essay_writer.workspace.paths import module_code

    return Path(handoff_root) / module_code(seq) / seq


ESSAY = "MOD1004AA"
OTHER = "MOD1011AA"
TOPIC = "How do chokepoints constrain the corridor?"
TEXT = "Smith, J. (2020) Chokepoints and crude.\nThe Strait handles a large share of flows.\n"

REPORT_HEADINGS = (
    "Introduction",
    "Supply chain context",
    "Analysis and findings",
    "Conclusion",
)


def report_sections(
    intro: str,
    context: str,
    analysis: str,
    conclusion: str,
) -> list[dict[str, str]]:
    return [
        {"heading": "Introduction", "body": intro},
        {"heading": "Supply chain context", "body": context},
        {"heading": "Analysis and findings", "body": analysis},
        {"heading": "Conclusion", "body": conclusion},
    ]


def write_upload(root, essay_id=ESSAY, name="smith.md", text=TEXT):
    folder = root / "uploads" / essay_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder / name


def source(essay_id=ESSAY, name="smith.md"):
    return {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{essay_id}/{name}",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
        "quote": "The Strait handles a large share of flows.",
    }


def marker_source(essay_id=ESSAY, name="smith.md", short_id="S1"):
    row = source(essay_id=essay_id, name=name)
    row["short_id"] = short_id
    return row


def marker_pack(essay_id=ESSAY, **overrides):
    body = pack(essay_id=essay_id)
    body["sources"] = [marker_source(essay_id)]
    body["sections"] = [
        {
            "heading": section["heading"],
            "body": section["body"].replace("(Smith, 2020)", "[@S1]"),
        }
        for section in body["sections"]
    ]
    body.update(overrides)
    return body


def pack(essay_id=ESSAY, **overrides):
    cite = "(Smith, 2020)"
    body = {
        "essay_id": essay_id,
        "title": "Chokepoints on the corridor",
        "referencing": "harvard",
        "assessment": "Individual report",
        "conclusion": "noted",
        "sections": report_sections(
            f"The corridor depends on a narrow strait {cite}.",
            f"One named supply chain on the corridor is in scope for this report {cite}.",
            f"The Strait handles a large share of flows through that chain {cite}.",
            f"The Strait handles a large share of flows {cite}.",
        ),
        "sources": [source(essay_id)],
    }
    if essay_id == OTHER:
        body["assessment"] = "Individual essay"
        body["sections"] = [
            {
                "heading": "Introduction",
                "body": f"The corridor depends on a narrow strait {cite}.",
            },
            {
                "heading": "Conclusion",
                "body": f"The Strait handles a large share of flows {cite}.",
            },
        ]
    body.update(overrides)
    return body


CLARIFY_OPEN = {
    "objective": {"leave_open": True},
    "background": {"leave_open": True},
    "issues": {"leave_open": True},
    "guidance": {"leave_open": True},
}


def write_proof(name: str, payload: str | bytes, directory=None) -> None:
    """Write one evidence file when a directory is chosen.

    ESSAY_WRITER_VERIFY_EVIDENCE names that directory when it is set.
    Otherwise the caller may pass a temp directory. With neither, this
    writes nothing. A test does not read the file.
    """
    import os
    from pathlib import Path

    chosen = directory
    raw = os.environ.get("ESSAY_WRITER_VERIFY_EVIDENCE", "").strip()
    if raw:
        chosen = Path(raw)
    if chosen is None:
        return
    folder = Path(chosen)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    if isinstance(payload, bytes):
        target.write_bytes(payload)
        return
    target.write_text(payload, encoding="utf-8")


def recorded_marker_draft(brief: str) -> dict[str, object]:
    """Build a marker draft record strictly from the recorded draft fixture."""
    import re
    from pathlib import Path

    runs = Path(__file__).resolve().parent / "fixtures" / "runs"

    def swap(text: str, pairs: list[tuple[str, str]]) -> str:
        for old, new in pairs:
            text = text.replace(old, new)
        return text

    if brief == "okavango-brief-v1":
        ok_items = (
            ("Schmidt, Yackulic and Kuhn, 2023", "S1"),
            ("Grigg, 2023", "S2"),
            ("Lawless, Garcia and White, 2024", "S3"),
            ("Debaere et al., 2024", "S4"),
            ("Colby, Hansen and Sorensen, 2025", "S5"),
            ("Truong, 2019", "S6"),
            ("Sullivan, 2009", "S7"),
            ("Rodogno, 2010", "S8"),
            ("Edirisinghe and Suchet-Pearson, 2024", "S9"),
        )
        long = "(Truong, 2019; Grigg, 2023; Lawless, Garcia and White, 2024; "
        long += "Debaere et al., 2024; Colby, Hansen and Sorensen, 2025)"
        ok_pairs = [
            (long, "[@S6; @S2; @S3; @S4; @S5]"),
            *[(f"({c})", f"[@{s}]") for c, s in ok_items],
        ]
        path = runs / brief / "Essay-writer/PHIL5001HK/versions/1/tracking/9.md"
        body = (
            path.read_text("utf-8").rsplit("## Final look\n\n", 1)[1].split("\nReferences\n", 1)[0]
        )
        blocks = [b.strip() for b in re.split(r"\n\s*\n", body.strip()) if b.strip()]
        return {
            "title": blocks[6],
            "sections": [
                {"heading": blocks[6], "paragraphs": [swap(p, ok_pairs) for p in blocks[7:]]}
            ],
        }

    sy_heads = {
        "Introduction",
        "Drivers of sustainability-centric SCM",
        "Benefits of integrating sustainability",
        "Integration to competitive advantage",
        "Recession relevance",
        "Conclusion",
    }
    sy_items = (
        ("Saeed and Kersten", "2019", "S1"),
        ("Siems, Seuring and Schilling", "2022", "S2"),
        ("Türkay, Saraçoğlu and Arslan", "2016", "S3"),
        ("Mukhsin and Suryanto", "2022", "S4"),
        ("Karcıoğlu and Öztürk", "2022", "S5"),
        ("Ivanov", "2020", "S6"),
        ("Ruiz-Benítez and López", "2026", "S7"),
    )
    sy_pairs = [("(Dmitry Ivanov, 2020)", "[@S6]")]
    for n, y, s in sy_items:
        sy_pairs.extend([(f"({n}, {y})", f"[@{s}]"), (f"{n} ({y})", f"@{s}")])
    path = runs / brief / "Essay-writer/SYN6004AA/versions/1/tracking/5.md"
    body = path.read_text("utf-8").rsplit("## Final look\n\n", 1)[1].split("\nReferences\n", 1)[0]
    blocks = [b.strip() for b in re.split(r"\n\s*\n", body.strip()) if b.strip()]
    sections, heading, paragraphs = [], "", []
    for block in blocks[3:]:
        if block in sy_heads:
            if heading or paragraphs:
                sections.append({"heading": heading, "paragraphs": paragraphs})
            heading, paragraphs = block, []
        else:
            paragraphs.append(swap(block, sy_pairs))
    if heading or paragraphs:
        sections.append({"heading": heading, "paragraphs": paragraphs})
    return {"title": "Recorded draft", "sections": sections}


def docx_citation_fields(path) -> list[dict]:
    """Extract Word CITATION fields (items and visible text) from a .docx file."""
    import re

    from docx import Document
    from docx.oxml.ns import qn

    arg_re = re.compile(r'"((?:[^"\\]|\\.)*)"')
    out: list[dict] = []
    for para in Document(str(path)).paragraphs:
        instr: list[str] = []
        vis: list[str] = []
        state = 0
        for run in para._p.findall(qn("w:r")):
            fc = run.find(qn("w:fldChar"))
            if fc is not None:
                kind = fc.get(qn("w:fldCharType"))
                if kind == "begin":
                    instr, vis, state = [], [], 1
                elif kind == "separate" and state == 1:
                    state = 2
                elif kind == "end" and state:
                    txt = "".join(instr)
                    if "CITATION" in txt:
                        args = [m.group(1).replace('\\"', '"') for m in arg_re.finditer(txt)]
                        items = [(args[k], args[k + 1]) for k in range(0, len(args), 2)]
                        out.append({"instruction": txt, "items": items, "visible": "".join(vis)})
                    state = 0
            elif state == 1:
                el = run.find(qn("w:instrText"))
                if el is not None and el.text:
                    instr.append(el.text)
            elif state == 2:
                vis.extend(t.text for t in run.findall(qn("w:t")) if t.text)
    return out


def make_standard_pdf(pages: list[list[str]]) -> bytes:
    """Build a valid multi-page PDF 1.6 document with Helvetica text and xref offsets."""
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids: list[int] = []
    next_id = 4
    for page_lines in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        if page_lines:
            ops = ["BT", "/F1 12 Tf", "72 720 Td"]
            for idx, line in enumerate(page_lines):
                if idx > 0:
                    ops.append("0 -18 Td")
                escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"({escaped}) Tj")
            ops.append("ET")
            stream = "\n".join(ops).encode("latin-1")
        else:
            stream = b""
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    max_id = max(objects)
    out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (f"trailer\n<< /Size {max_id + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n").encode(
            "ascii"
        )
    )
    return bytes(out)
