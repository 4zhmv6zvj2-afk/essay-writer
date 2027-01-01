from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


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
    from essay_writer.workspace.paths import work_dir

    store_confirmed_question(seq, text)
    words = " ".join(text.split())
    if not words:
        return
    path = work_dir(seq) / "tracking" / "3.md"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"# Stage 3\n\nEssay: {seq}\nStatus: final\n\n## Final look\n\n{words}\n",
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


def card_digest_for(seq: str, tool: str) -> str | None:
    """The previewFingerprint the last preview for this tool returned. None when none waits."""
    import json

    from essay_writer.workspace.paths import work_dir

    folder = work_dir(seq) / ".drafts" / tool
    if not folder.is_dir():
        return None
    best: dict | None = None
    best_key: tuple[str, float, int] | None = None
    for path in folder.glob("*.json"):
        if not path.is_file() or path.name.endswith(".tmp"):
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or record.get("consumed") is True:
            continue
        if record.get("digest") != path.stem:
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("essay_id") not in (None, seq):
            continue
        created = str(record.get("created_at") or "")
        try:
            modified = path.stat().st_mtime
        except OSError:
            modified = 0.0
        order = record.get("written_ns")
        if not isinstance(order, int):
            order = 0
        key = (created, modified, order)
        if best_key is None or key >= best_key:
            best = record
            best_key = key
    if not isinstance(best, dict):
        return None
    value = best.get("previewFingerprint")
    return value if isinstance(value, str) else None


def _harvard_canonical_id(record: Mapping[str, Any]) -> str:
    from camp_cite.styles.harvard_ctr import clean_text

    for key in ("source_id", "id", "short_id"):
        ident = clean_text(record.get(key))
        if ident:
            return ident
    return ""


def harvard_plan(
    sources: Sequence[Mapping[str, Any]],
    *,
    cited_ids: Sequence[str] | None = None,
    style: Mapping[str, Any] | None = None,
):
    """Build ``(plugin, plan, alias_to_canon)`` for dict sources via ``camp_cite.styles.harvard_ctr``."""
    from camp_cite.styles.harvard_ctr import (
        HarvardCtrPlugin,
        clean_text,
        load_style,
        mapping_to_source_card,
    )

    resolved_style = dict(style) if style is not None else load_style()
    clean_sources = [src for src in sources if isinstance(src, Mapping)]
    alias_to_canon: dict[str, str] = {}
    keyed: list[tuple[str, Mapping[str, Any]]] = []
    seen_canon: set[str] = set()
    for idx, src in enumerate(clean_sources):
        canon = _harvard_canonical_id(src)
        internal_key = canon or f"__anon_{idx}"
        if canon:
            if canon in seen_canon:
                continue
            seen_canon.add(canon)
        keyed.append((internal_key, src))
        for key in ("source_id", "id", "short_id"):
            alias = clean_text(src.get(key))
            if alias and alias not in alias_to_canon:
                alias_to_canon[alias] = internal_key

    cards = tuple(mapping_to_source_card(src, source_id=cid) for cid, src in keyed)
    plugin = HarvardCtrPlugin(style=resolved_style)
    if cited_ids is None:
        plan = plugin.plan_document(cards)
    else:
        card_by_id = {card.source_id: card for card in cards}
        chosen_cards = []
        seen_chosen: set[str] = set()
        for ident in cited_ids:
            if not ident:
                continue
            canon = alias_to_canon.get(ident)
            if canon is None:
                raise ValueError(f"{ident} is not in the list.")
            if canon in seen_chosen:
                continue
            seen_chosen.add(canon)
            chosen_cards.append(card_by_id[canon])
        plan = plugin.plan_document(tuple(chosen_cards))
    return plugin, plan, alias_to_canon


def harvard_cite(
    sources: Sequence[Mapping[str, Any]],
    markers: Any,
    *,
    cited_ids: Sequence[str] | None = None,
    style: Mapping[str, Any] | None = None,
) -> str:
    """Render one Harvard CTR in-text citation directly via ``HarvardCtrPlugin``."""
    from camp_cite import CitationCluster, CitationItem, SecondaryRef, parse_locator
    from camp_cite.styles.harvard_ctr import clean_text, validate_citation_form

    plugin, plan, alias_to_canon = harvard_plan(sources, cited_ids=cited_ids, style=style)

    def _lookup(ident: str) -> str:
        canon = alias_to_canon.get(ident)
        if canon is None:
            raise ValueError(f"{ident} is not in the list.")
        return canon

    def _build_item(canon: str, raw_page: object, p_author: object, p_year: object) -> CitationItem:
        locator = parse_locator(raw_page) if raw_page not in (None, "") else None
        pa = clean_text(p_author)
        py = clean_text(p_year)
        sec = SecondaryRef(author=pa, year=py) if (pa and py) else None
        return CitationItem(source_id=canon, locator=locator, secondary_of=sec)

    if isinstance(markers, Mapping):
        canon = _lookup(_harvard_canonical_id(markers))
        form = validate_citation_form(markers.get("form"))
        item = _build_item(
            canon,
            markers.get("page"),
            markers.get("primary_author"),
            markers.get("primary_year"),
        )
        return plugin.render_cluster(CitationCluster("cite", form, (item,)), plan).inline_text

    if isinstance(markers, Sequence) and not isinstance(markers, (str, bytes)):
        if not markers:
            return ""
        items: list[CitationItem] = []
        first_form = "parenthetical"
        for idx, marker in enumerate(markers):
            if not isinstance(marker, Mapping):
                raise TypeError("markers must be a CitationSpan, mapping, or sequence of mappings.")
            canon = _lookup(_harvard_canonical_id(marker))
            item_form = validate_citation_form(marker.get("form"))
            if idx == 0:
                first_form = item_form
            items.append(
                _build_item(
                    canon,
                    marker.get("page"),
                    marker.get("primary_author"),
                    marker.get("primary_year"),
                )
            )
        cluster_form = first_form if len(items) == 1 else "parenthetical"
        return plugin.render_cluster(
            CitationCluster("cite", cluster_form, tuple(items)), plan
        ).inline_text

    if hasattr(markers, "form") and hasattr(markers, "items"):
        span_items = markers.items
        if not span_items:
            return ""
        span_form = validate_citation_form(markers.form)
        items = [
            _build_item(
                _lookup(clean_text(it.source_id) or ""),
                it.page,
                getattr(it, "primary_author", None),
                getattr(it, "primary_year", None),
            )
            for it in span_items
        ]
        return plugin.render_cluster(
            CitationCluster("cite", span_form, tuple(items)), plan
        ).inline_text

    raise TypeError("markers must be a CitationSpan, mapping, or sequence of mappings.")


def harvard_reference_entries(
    sources: Sequence[Mapping[str, Any]],
    *,
    cited_ids: Sequence[str] | None = None,
    ids: Sequence[str] | None = None,
    style: Mapping[str, Any] | None = None,
):
    """Render sorted Harvard CTR ``ReferenceEntry`` tuples directly via ``HarvardCtrPlugin``."""
    plugin, plan, alias_to_canon = harvard_plan(sources, cited_ids=cited_ids, style=style)
    if ids is not None:
        chosen_ids = []
        for ident in ids:
            if not ident:
                continue
            canon = alias_to_canon.get(ident)
            if canon is None:
                raise ValueError(f"{ident} is not in the list.")
            chosen_ids.append(canon)
        plan = plugin.plan_subset(plan, chosen_ids)
    return plugin.render_bibliography(plan)


def extract_docx_citation_field_ids(doc_or_path) -> set[str]:
    """Extract all Word CITATION field source IDs from paragraphs and tables via python-docx XML."""
    import re

    from docx.oxml.ns import qn

    from essay_writer.word.docx_primitives import open_docx_safe

    doc = (
        open_docx_safe(doc_or_path) if isinstance(doc_or_path, (Path, str, bytes)) else doc_or_path
    )
    instr_re = re.compile(r'"((?:[^"\\]|\\.)*)"')

    def _collect_para_ids(para) -> list[str]:
        found: list[str] = []
        instr_parts: list[str] = []
        in_field = False
        in_result = False
        for run in para._p.findall(".//" + qn("w:r")):
            fc = run.find(qn("w:fldChar"))
            if fc is not None:
                kind = fc.get(qn("w:fldCharType"))
                if kind == "begin":
                    instr_parts = []
                    in_field = True
                    in_result = False
                elif kind == "separate" and in_field:
                    in_result = True
                elif kind == "end" and in_field:
                    raw = "".join(instr_parts)
                    if "CITATION" in raw.upper():
                        args = [re.sub(r"\\(.)", r"\1", m.group(1)) for m in instr_re.finditer(raw)]
                        for idx in range(0, len(args), 2):
                            if args[idx].strip():
                                found.append(args[idx].strip())
                    in_field = False
                    in_result = False
            elif in_field and not in_result:
                for it in run.findall(qn("w:instrText")):
                    if it.text:
                        instr_parts.append(it.text)
        return found

    ids: set[str] = set()
    for para in doc.paragraphs:
        ids.update(_collect_para_ids(para))
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for para in cell.paragraphs:
                    ids.update(_collect_para_ids(para))
    return ids


def open_sequence(module=None) -> str:
    """Create the next numbered sequence folder for ``module`` and return its sequence id."""
    from essay_writer.workspace.paths import sequence_dir, sequence_numbers

    module = ESSAY if module is None else module
    existing = sequence_numbers(module)
    number = (max(existing) + 1) if existing else 1
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    return f"{module}-{number}"


def mac_handoff_sequence_dir(handoff_root, seq: str):
    """Per-sequence folder under a remembered Mac handoff root (Essay Bot or ESSAY_WRITER_MAC_DIR)."""
    from pathlib import Path

    from essay_writer.workspace.paths import module_code

    return Path(handoff_root) / module_code(seq) / seq


ESSAY = "MOD1004AA"
OTHER = "MOD1011AA"
TOPIC = "How do chokepoints constrain the corridor?"
TEXT = "Smith, J. (2020) Chokepoints and crude.\nThe Strait handles a large share of flows.\n"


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


def unquoted_exact(text: str, gathered_texts: list[str]) -> list[str]:
    """Run live vNext unquoted-exact gate on ``text`` against ``gathered_texts``."""
    from essay_writer.domain.ir import ManuscriptIR
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.engine.gates import _audit_unquoted_exact

    section = parse_section_markdown(
        section_id="sec-1",
        heading="Body",
        body_markdown=text,
        heading_locked=False,
    )
    manuscript = ManuscriptIR(
        sequence_id="MOD1004AA-1",
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Draft",
        sections=(section,),
    )
    return [f.excerpt for f in _audit_unquoted_exact(manuscript, gathered_texts)]


def setup_workspace(tmp_path: Path, monkeypatch: Any, *, isolate_home: bool = False) -> Path:
    """Create a temporary workspace root under ``tmp_path`` and point ``ESSAY_WRITER_ROOT`` at it."""
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    if isolate_home:
        fake_home = tmp_path / "home"
        fake_home.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("HOME", str(fake_home))
    return root


def write_standard_pdf(folder: Path, rel: str, pages: Sequence[Sequence[str]]) -> Path:
    """Write a standard multi-page PDF at ``folder / rel`` and return its path."""
    dest = folder / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(make_standard_pdf([list(page) for page in pages]))
    return dest


AES128_LOCKED_USER_PASSWORD_PDF_B64 = (
    "JVBERi0xLjYKJeLjz9MKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4K"
    "ZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4K"
    "ZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAg"
    "MCA2MTIgNzkyXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA0IDAgUiA+PiA+PiAvQ29udGVu"
    "dHMgNSAwIFIgPj4KZW5kb2JqCjQgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUx"
    "IC9CYXNlRm9udCAvSGVsdmV0aWNhIC9FbmNvZGluZyAvV2luQW5zaUVuY29kaW5nID4+CmVuZG9i"
    "ago1IDAgb2JqCjw8IC9MZW5ndGggOTYgPj4Kc3RyZWFtCmZlZGNiYTk4NzY1NDMyMTC2nas9FwAa"
    "KpeJSjIvSiWGKDtreyDxH4AWuqj5aYcJjo31hziEv12OqqqqB9AKedh1qu6yZz5IqJOTwqKsqnEo"
    "XZ/8eWdloJvCaFXIwXtAsQplbmRzdHJlYW0KZW5kb2JqCjYgMCBvYmoKPDwgL0ZpbHRlciAvU3Rh"
    "bmRhcmQgL1YgNCAvUiA0IC9MZW5ndGggMTI4IC9QIC00IC9PIDw0Q0I1MzU1MjI2NzZCOTgzRkU2"
    "MjZBQTcwNDk5RDdBRjNFRTk4OEFCNjYxOTlEMEY1MkQ3NTJCQkZBMjQ0MjZFPiAvVSA8REE4NEFD"
    "NzZBMUY4RjBEM0JGOEFFRjEwRTBBNTdGQzQwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAw"
    "MD4gL0NGIDw8IC9TdGRDRiA8PCAvQXV0aEV2ZW50IC9Eb2NPcGVuIC9DRk0gL0FFU1YyIC9MZW5n"
    "dGggMTYgPj4gPj4gL1N0bUYgL1N0ZENGIC9TdHJGIC9TdGRDRiA+PgplbmRvYmoKeHJlZgowIDcK"
    "MDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDE1IDAwMDAwIG4gCjAwMDAwMDAwNjQgMDAwMDAg"
    "biAKMDAwMDAwMDEyMSAwMDAwMCBuIAowMDAwMDAwMjQ3IDAwMDAwIG4gCjAwMDAwMDAzNDQgMDAw"
    "MDAgbiAKMDAwMDAwMDQ5MCAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDcgL1Jvb3QgMSAwIFIg"
    "L0VuY3J5cHQgNiAwIFIgL0lEIFs8MzAzMTMyMzMzNDM1MzYzNzM4Mzk2MTYyNjM2NDY1NjY+IDwz"
    "MDMxMzIzMzM0MzUzNjM3MzgzOTYxNjI2MzY0NjU2Nj5dID4+CnN0YXJ0eHJlZgo3ODkKJSVFT0YK"
)


def assemble_pdf(objects: dict[int, bytes], *, root_id: int = 1) -> bytes:
    """Assemble a valid PDF 1.6 document with an accurate byte-offset xref table."""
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
        (
            f"trailer\n<< /Size {max_id + 1} /Root {root_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def build_tounicode_pdf(lines: list[str]) -> bytes:
    """Build a valid PDF using a custom ToUnicode CMap and hex glyph strings."""
    unique_chars: list[str] = []
    char_to_code: dict[str, int] = {}
    for line in lines:
        for ch in line:
            if ch not in char_to_code:
                code = len(unique_chars) + 1
                assert code <= 0xFE, "too many unique characters for single-byte test CMap"
                char_to_code[ch] = code
                unique_chars.append(ch)

    bf_entries = "\n".join(f"<{code:02X}> <{ord(ch):04X}>" for ch, code in char_to_code.items())
    cmap = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\n"
        "begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n"
        "<01> <FF>\n"
        "endcodespacerange\n"
        f"{len(char_to_code)} beginbfchar\n"
        f"{bf_entries}\n"
        "endbfchar\n"
        "endcmap\n"
        "CMapName currentdict /CMap defineresource pop\n"
        "end\n"
        "end\n"
    ).encode("ascii")

    stream_ops = ["BT", "/F1 12 Tf", "72 720 Td"]
    for idx, line in enumerate(lines):
        if idx > 0:
            stream_ops.append("0 -18 Td")
        hex_codes = "".join(f"{char_to_code[ch]:02X}" for ch in line)
        stream_ops.append(f"<{hex_codes}> Tj")
    stream_ops.append("ET")
    content_stream = "\n".join(stream_ops).encode("ascii")

    widths = " ".join("500" for _ in range(len(unique_chars)))
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 6 0 R >>"
        ),
        4: (
            f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            f"/FirstChar 1 /LastChar {len(unique_chars)} /Widths [{widths}] "
            f"/ToUnicode 5 0 R >>"
        ).encode("ascii"),
        5: f"<< /Length {len(cmap)} >>\nstream\n".encode("ascii") + cmap + b"\nendstream",
        6: (
            f"<< /Length {len(content_stream)} >>\nstream\n".encode("ascii")
            + content_stream
            + b"\nendstream"
        ),
    }
    return assemble_pdf(objects)


def build_scanned_image_only_pdf() -> bytes:
    """Build a valid PDF with an image-only draw command and zero selectable text."""
    scanned_stream = b"q 612 0 0 792 0 0 cm /Im0 Do Q"
    return assemble_pdf(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
            4: (
                f"<< /Length {len(scanned_stream)} >>\nstream\n".encode("ascii")
                + scanned_stream
                + b"\nendstream"
            ),
        }
    )


def json_url_response(
    url: str,
    payload: Any,
    *,
    status: int = 200,
    headers: Mapping[str, str] | None = None,
) -> Any:
    """Build a ``safe_url.Response`` carrying JSON-encoded ``payload``."""
    import json

    from essay_writer.research import safe_url

    merged_headers = dict(headers) if headers else {}
    if not any(key.lower() == "content-type" for key in merged_headers):
        merged_headers["content-type"] = "application/json"
    _ = url
    return safe_url.Response(status, merged_headers, json.dumps(payload).encode("utf-8"))


def is_lock_held(lock_path: Path | str) -> bool:
    """True when the current thread already holds ``durable.file_lock`` for ``lock_path``."""
    from essay_writer.workspace import durable

    return durable._lock_key(Path(lock_path)) in durable._held_locks()
