"""Style-agnostic messy ``.docx`` generator for the Camp Cite and Word import torture corpus."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches
from lxml import etree

from camp_cite import (
    CitationCluster,
    CitationItem,
    SourceCard,
    TextRun,
    get_style,
    list_styles,
    mapping_to_source_card,
)
from camp_cite.pages import parse_locator

CORPUS_CASES_PATH = Path(__file__).resolve().parent / "cases.json"

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_COMMENTS_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
_COMMENTS_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
)
_HYPERLINK_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
)
_STYLES_WITH_EFFECTS_REL = (
    "http://schemas.microsoft.com/office/2007/relationships/stylesWithEffects"
)
_URL_OR_DOI_RE = re.compile(r"(https?://\S+|doi:\S+)", re.IGNORECASE)
_COMPACT_STYLES_XML = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    b'<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
    b'<w:name w:val="Normal"/>'
    b"</w:style>"
    b'<w:style w:type="paragraph" w:styleId="Heading1">'
    b'<w:name w:val="heading 1"/>'
    b'<w:basedOn w:val="Normal"/>'
    b"</w:style>"
    b'<w:style w:type="character" w:default="1" w:styleId="DefaultParagraphFont">'
    b'<w:name w:val="Default Paragraph Font"/>'
    b"</w:style>"
    b'<w:style w:type="table" w:default="1" w:styleId="TableNormal">'
    b'<w:name w:val="Normal Table"/>'
    b"</w:style>"
    b'<w:style w:type="table" w:styleId="TableGrid">'
    b'<w:name w:val="Table Grid"/>'
    b'<w:basedOn w:val="TableNormal"/>'
    b"</w:style>"
    b"</w:styles>"
)
_COMPACT_THEME_XML = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Office Theme">'
    b"<a:themeElements>"
    b'<a:clrScheme name="Office">'
    b'<a:dk1><a:srgbClr val="000000"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
    b'<a:dk2><a:srgbClr val="44546A"/></a:dk2><a:lt2><a:srgbClr val="E7E6E6"/></a:lt2>'
    b'<a:accent1><a:srgbClr val="4472C4"/></a:accent1><a:accent2><a:srgbClr val="ED7D31"/></a:accent2>'
    b'<a:accent3><a:srgbClr val="A5A5A5"/></a:accent3><a:accent4><a:srgbClr val="FFC000"/></a:accent4>'
    b'<a:accent5><a:srgbClr val="5B9BD5"/></a:accent5><a:accent6><a:srgbClr val="70AD47"/></a:accent6>'
    b'<a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink>'
    b"</a:clrScheme>"
    b'<a:fontScheme name="Office">'
    b'<a:majorFont><a:latin typeface="Calibri Light"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
    b'<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
    b"</a:fontScheme>"
    b'<a:fmtScheme name="Office">'
    b'<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
    b'<a:lnStyleLst><a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="12700"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
    b"<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>"
    b'<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
    b"</a:fmtScheme>"
    b"</a:themeElements>"
    b"</a:theme>"
)


@dataclass(frozen=True)
class BuiltCorpusDocx:
    case_id: str
    category: str
    style_id: str
    path: Path
    source_cards: tuple[SourceCard, ...]
    expected: Mapping[str, Any]
    quoted_verbatim_snippets: tuple[str, ...] = ()


def load_corpus_manifest(
    path: Path = CORPUS_CASES_PATH,
) -> tuple[dict[str, SourceCard], list[dict[str, Any]]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    sources = {sid: mapping_to_source_card(card_dict) for sid, card_dict in raw["sources"].items()}
    return sources, list(raw["cases"])


def _set_text_preserve(t_el: Any, text: str) -> None:
    t_el.text = text
    if text and (text[0].isspace() or text[-1].isspace()):
        t_el.set(_XML_SPACE, "preserve")


def _make_run(
    text: str,
    *,
    italic: bool = False,
    bold: bool = False,
    rsid: str | None = None,
    lang: str | None = None,
    size_half_pt: int | None = None,
    last_rendered_pb: bool = False,
    nobreak_hyphen: bool = False,
) -> Any:
    r = OxmlElement("w:r")
    if rsid:
        r.set(qn("w:rsidR"), rsid)
    if italic or bold or lang or size_half_pt:
        rpr = OxmlElement("w:rPr")
        if bold:
            rpr.append(OxmlElement("w:b"))
        if italic:
            rpr.append(OxmlElement("w:i"))
        if size_half_pt is not None:
            sz = OxmlElement("w:sz")
            sz.set(qn("w:val"), str(size_half_pt))
            rpr.append(sz)
        if lang:
            lang_el = OxmlElement("w:lang")
            lang_el.set(qn("w:val"), lang)
            rpr.append(lang_el)
        r.append(rpr)
    if last_rendered_pb:
        r.append(OxmlElement("w:lastRenderedPageBreak"))
    if nobreak_hyphen and "-" in text:
        parts = text.split("-")
        for idx, part in enumerate(parts):
            if idx > 0:
                r.append(OxmlElement("w:noBreakHyphen"))
            if part:
                t = OxmlElement("w:t")
                _set_text_preserve(t, part)
                r.append(t)
    else:
        t = OxmlElement("w:t")
        _set_text_preserve(t, text)
        r.append(t)
    return r


def _make_fld_char_run(kind: str) -> Any:
    r = OxmlElement("w:r")
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), kind)
    r.append(fc)
    return r


def _make_instr_runs(instr: str, chunks: int) -> list[Any]:
    count = max(1, min(chunks, len(instr)))
    step = max(1, (len(instr) + count - 1) // count)
    out: list[Any] = []
    for idx in range(0, len(instr), step):
        r = OxmlElement("w:r")
        it = OxmlElement("w:instrText")
        it.set(_XML_SPACE, "preserve")
        it.text = instr[idx : idx + step]
        r.append(it)
        out.append(r)
    return out


def _split_text_runs(runs: Sequence[TextRun], target_chunks: int) -> list[TextRun]:
    full = "".join(r.text for r in runs)
    if len(full) <= 1 or target_chunks <= 1:
        return list(runs)
    char_styles: list[tuple[str, bool, bool]] = []
    for r in runs:
        for ch in r.text:
            char_styles.append((ch, r.italic, r.bold))
    step = max(1, (len(char_styles) + target_chunks - 1) // target_chunks)
    out: list[TextRun] = []
    for start in range(0, len(char_styles), step):
        chunk = char_styles[start : start + step]
        cur_txt: list[str] = []
        cur_style = (chunk[0][1], chunk[0][2])
        for ch, it, bd in chunk:
            if (it, bd) == cur_style:
                cur_txt.append(ch)
            else:
                out.append(TextRun("".join(cur_txt), italic=cur_style[0], bold=cur_style[1]))
                cur_txt = [ch]
                cur_style = (it, bd)
        if cur_txt:
            out.append(TextRun("".join(cur_txt), italic=cur_style[0], bold=cur_style[1]))
    return out


def _transform_runs_typography(
    runs: Sequence[TextRun],
    *,
    nbsp: bool = False,
    curly: bool = False,
) -> list[TextRun]:
    out: list[TextRun] = []
    for r in runs:
        txt = r.text
        if curly:
            txt = txt.replace("'", "\u2019")
            txt = re.sub(r"(\d)-(\d)", lambda m: f"{m.group(1)}\u2013{m.group(2)}", txt)
        if nbsp:
            txt = re.sub(r"\b(pp?\.) ", lambda m: f"{m.group(1)}\u202f", txt)
            txt = txt.replace(" ", "\u00a0")
        out.append(TextRun(txt, italic=r.italic, bold=r.bold))
    return out


def _attach_possessive(runs: Sequence[TextRun]) -> list[TextRun]:
    out: list[TextRun] = []
    inserted = False
    for r in runs:
        if not inserted and " (" in r.text:
            idx = r.text.index(" (")
            out.append(
                TextRun(r.text[:idx] + "\u2019s" + r.text[idx:], italic=r.italic, bold=r.bold)
            )
            inserted = True
        else:
            out.append(r)
    return out


def _build_citation_cluster(
    seg: Mapping[str, Any],
    occ_idx: int,
) -> CitationCluster:
    items: list[CitationItem] = []
    for item_spec in seg["items"]:
        loc_raw = str(item_spec.get("locator") or "").strip()
        loc_obj = parse_locator(loc_raw) if loc_raw else None
        items.append(CitationItem(source_id=str(item_spec["source_id"]), locator=loc_obj))
    return CitationCluster(
        occurrence_id=f"occ-{occ_idx}",
        form=str(seg.get("form") or "parenthetical"),
        items=tuple(items),
        position_index=occ_idx,
    )


def _zotero_instr_json(cards: Sequence[SourceCard], visible_text: str) -> str:
    payload = {
        "citationID": "cit1",
        "properties": {"formattedCitation": visible_text, "plainCitation": visible_text},
        "citationItems": [
            {
                "id": card.source_id,
                "itemData": {
                    "id": card.source_id,
                    "type": "article-journal",
                    "title": card.title,
                    "issued": {
                        "date-parts": [[card.published_date.year]]
                        if card.published_date and card.published_date.year
                        else []
                    },
                },
            }
            for card in cards
        ],
    }
    return json.dumps(payload, separators=(",", ":"))


def _endnote_instr_xml(cards: Sequence[SourceCard]) -> str:
    cites = []
    for card in cards:
        lead = card.authors[0].family if card.authors else "Unknown"
        yr = (
            str(card.published_date.year)
            if card.published_date and card.published_date.year
            else ""
        )
        cites.append(f"<Cite><Author>{lead}</Author><Year>{yr}</Year><RecNum>1</RecNum></Cite>")
    return f" ADDIN EN.CITE <EndNote>{''.join(cites)}</EndNote> "


def _append_mutated_citation(
    p_el: Any,
    runs: list[TextRun],
    mutation: Mapping[str, Any] | None,
    *,
    cited_cards: Sequence[SourceCard],
    bookmark_seq: list[int],
    comments_out: list[dict[str, str]],
) -> None:
    if not mutation:
        for r in runs:
            p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold))
        return

    kind = str(mutation["kind"])
    visible_text = "".join(r.text for r in runs)

    if kind in {"zotero_complex", "mendeley_csl", "endnote_complex", "word_native_complex"}:
        if kind == "zotero_complex":
            instr = (
                f" ADDIN ZOTERO_ITEM CSL_CITATION {_zotero_instr_json(cited_cards, visible_text)} "
            )
        elif kind == "mendeley_csl":
            if mutation.get("mendeley_only"):
                instr = f" ADDIN MENDELEY_CITATION {_zotero_instr_json(cited_cards, visible_text)} "
            elif mutation.get("pure_csl"):
                instr = f" ADDIN CSL_CITATION {_zotero_instr_json(cited_cards, visible_text)} "
            else:
                instr = (
                    f" ADDIN CSL_CITATION MENDELEY {_zotero_instr_json(cited_cards, visible_text)} "
                )
        elif kind == "endnote_complex":
            instr = _endnote_instr_xml(cited_cards)
        else:
            tag = str(mutation.get("tag") or "Cite2023")
            instr = f" CITATION {tag} \\l 1033 "

        chunks = int(mutation.get("instr_chunks", 1))
        container = p_el
        if mutation.get("wrap_sdt"):
            sdt = OxmlElement("w:sdt")
            sc = OxmlElement("w:sdtContent")
            sdt.append(sc)
            p_el.append(sdt)
            container = sc
        container.append(_make_fld_char_run("begin"))
        for ir in _make_instr_runs(instr, chunks):
            container.append(ir)
        container.append(_make_fld_char_run("separate"))
        vis_runs = _split_text_runs(runs, 3) if mutation.get("split_result") else runs
        for r in vis_runs:
            container.append(_make_run(r.text, italic=r.italic, bold=r.bold))
        container.append(_make_fld_char_run("end"))
        return

    if kind in {"fld_simple_third_party", "word_native_fld_simple"}:
        fs = OxmlElement("w:fldSimple")
        if kind == "fld_simple_third_party":
            mgr = str(mutation.get("manager") or "EndNote")
            if mgr == "Zotero":
                instr = f" ADDIN ZOTERO_ITEM CSL_CITATION {_zotero_instr_json(cited_cards, visible_text)} "
            else:
                instr = _endnote_instr_xml(cited_cards)
        else:
            tag = str(mutation.get("tag") or "Cite2023")
            instr = f" CITATION {tag} \\l 1033 "
        fs.set(qn("w:instr"), instr)
        override_vis = mutation.get("override_visible")
        if override_vis is not None:
            fs.append(_make_run(str(override_vis)))
        else:
            vis_runs = _split_text_runs(runs, 3) if mutation.get("split_result") else runs
            for r in vis_runs:
                fs.append(_make_run(r.text, italic=r.italic, bold=r.bold))
        p_el.append(fs)
        return

    if kind == "bookmark_split":
        bid = str(bookmark_seq[0])
        bookmark_seq[0] += 1
        bname = f"_RefCorpus{bid}"
        pieces = _split_text_runs(runs, 4)
        mode = str(mutation.get("mode") or "mid_surname")
        start_idx = (
            1
            if mode == "mid_surname"
            else (max(1, len(pieces) - 2) if mode == "around_year" else 0)
        )
        end_idx = min(len(pieces) - 1, start_idx + 1)
        bs = OxmlElement("w:bookmarkStart")
        bs.set(qn("w:id"), bid)
        bs.set(qn("w:name"), bname)
        be = OxmlElement("w:bookmarkEnd")
        be.set(qn("w:id"), bid)
        for idx, r in enumerate(pieces):
            if idx == start_idx:
                p_el.append(bs)
            p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold))
            if idx == end_idx:
                p_el.append(be)
        return

    if kind == "smarttag_wrap":
        st = OxmlElement("w:smartTag")
        st.set(qn("w:uri"), "urn:schemas-microsoft-com:office:smarttags")
        st.set(qn("w:element"), "PersonName")
        for r in runs:
            st.append(_make_run(r.text, italic=r.italic, bold=r.bold))
        p_el.append(st)
        return

    if kind == "smarttag_split":
        pieces = _split_text_runs(runs, 3)
        p_el.append(_make_run(pieces[0].text, italic=pieces[0].italic, bold=pieces[0].bold))
        st = OxmlElement("w:smartTag")
        st.set(qn("w:uri"), "urn:schemas-microsoft-com:office:smarttags")
        st.set(qn("w:element"), "PersonName")
        mid = pieces[1] if len(pieces) > 1 else TextRun("")
        if mid.text:
            st.append(_make_run(mid.text, italic=mid.italic, bold=mid.bold))
        p_el.append(st)
        for tail in pieces[2:]:
            p_el.append(_make_run(tail.text, italic=tail.italic, bold=tail.bold))
        return

    if kind == "hyperlink_wrap":
        anchor = str(mutation.get("anchor") or "ref_anchor_1")
        if mutation.get("mode") == "split":
            pieces = _split_text_runs(runs, 3)
            p_el.append(_make_run(pieces[0].text, italic=pieces[0].italic, bold=pieces[0].bold))
            hl = OxmlElement("w:hyperlink")
            hl.set(qn("w:anchor"), anchor)
            for mid in pieces[1:-1] or pieces[1:]:
                hl.append(_make_run(mid.text, italic=mid.italic, bold=mid.bold))
            p_el.append(hl)
            if len(pieces) >= 3:
                p_el.append(
                    _make_run(pieces[-1].text, italic=pieces[-1].italic, bold=pieces[-1].bold)
                )
        else:
            hl = OxmlElement("w:hyperlink")
            hl.set(qn("w:anchor"), anchor)
            for r in runs:
                hl.append(_make_run(r.text, italic=r.italic, bold=r.bold))
            p_el.append(hl)
        return

    if kind == "nbsp_nnbsp":
        for r in _transform_runs_typography(runs, nbsp=True):
            p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold))
        return

    if kind == "curly_typography":
        for r in _transform_runs_typography(runs, curly=True):
            p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold))
        return

    if kind == "nobreak_hyphen":
        for r in runs:
            p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold, nobreak_hyphen=True))
        return

    if kind == "soft_break_inside":
        full = "".join(r.text for r in runs)
        split_at = full.rfind(" ")
        if split_at <= 0:
            split_at = max(1, len(full) // 2)
        p_el.append(_make_run(full[:split_at]))
        br_r = OxmlElement("w:r")
        br_r.append(OxmlElement("w:br"))
        p_el.append(br_r)
        p_el.append(_make_run(full[split_at + 1 :]))
        return

    if kind == "split_styled_runs":
        transformed = _transform_runs_typography(
            runs,
            nbsp=bool(mutation.get("nbsp")),
            curly=bool(mutation.get("curly")),
        )
        pieces = _split_text_runs(transformed, int(mutation.get("chunks", 4)))
        rsids = ("00A10001", "00A10002", "00A10003", "00A10004", "00A10005")
        langs = ("en-GB", "en-US", "en-AU", "en-GB", "en-US")
        proof_err = bool(mutation.get("proof_err"))
        vary_rpr = bool(mutation.get("vary_rpr"))
        last_pb = bool(mutation.get("last_rendered_pb"))
        for idx, r in enumerate(pieces):
            if proof_err and idx == 1:
                pe_start = OxmlElement("w:proofErr")
                pe_start.set(qn("w:type"), "spellStart")
                p_el.append(pe_start)
            p_el.append(
                _make_run(
                    r.text,
                    italic=r.italic,
                    bold=r.bold,
                    rsid=rsids[idx % len(rsids)],
                    lang=langs[idx % len(langs)] if vary_rpr else None,
                    size_half_pt=24 if (vary_rpr and idx % 2 == 0) else None,
                    last_rendered_pb=last_pb and idx == 1,
                )
            )
            if proof_err and idx == 1:
                pe_end = OxmlElement("w:proofErr")
                pe_end.set(qn("w:type"), "spellEnd")
                p_el.append(pe_end)
        return

    if kind in {"comment_wrap", "comment_split"}:
        cid = str(mutation.get("comment_id") or "1")
        comments_out.append(
            {
                "id": cid,
                "author": str(mutation.get("author") or "Dr. Supervisor"),
                "date": "2026-03-10T10:00:00Z",
                "text": str(mutation.get("text") or "Check this citation."),
            }
        )
        crs = OxmlElement("w:commentRangeStart")
        crs.set(qn("w:id"), cid)
        cre = OxmlElement("w:commentRangeEnd")
        cre.set(qn("w:id"), cid)
        ref_r = OxmlElement("w:r")
        cref = OxmlElement("w:commentReference")
        cref.set(qn("w:id"), cid)
        ref_r.append(cref)

        if kind == "comment_split":
            pieces = _split_text_runs(runs, 3)
            p_el.append(_make_run(pieces[0].text, italic=pieces[0].italic, bold=pieces[0].bold))
            p_el.append(crs)
            for tail in pieces[1:]:
                p_el.append(_make_run(tail.text, italic=tail.italic, bold=tail.bold))
            p_el.append(cre)
            p_el.append(ref_r)
        else:
            p_el.append(crs)
            for r in runs:
                p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold))
            p_el.append(cre)
            p_el.append(ref_r)
        return

    raise ValueError(f"Unknown corpus citation mutation kind: {kind!r}")


def _append_ref_runs(
    p_el: Any,
    runs: Sequence[TextRun],
    *,
    doc_part: Any,
    hyperlink_doi: bool = False,
    nbsp_curly: bool = False,
) -> None:
    transformed = (
        _transform_runs_typography(runs, nbsp=nbsp_curly, curly=nbsp_curly)
        if nbsp_curly
        else list(runs)
    )
    for r in transformed:
        if hyperlink_doi and _URL_OR_DOI_RE.search(r.text):
            cursor = 0
            for m in _URL_OR_DOI_RE.finditer(r.text):
                if m.start() > cursor:
                    p_el.append(_make_run(r.text[cursor : m.start()], italic=r.italic, bold=r.bold))
                raw_target = m.group(0).rstrip(".")
                trailing_dot = m.group(0)[len(raw_target) :]
                url_target = (
                    f"https://doi.org/{raw_target[4:]}"
                    if raw_target.casefold().startswith("doi:")
                    else raw_target
                )
                rid = doc_part.relate_to(url_target, _HYPERLINK_REL_TYPE, is_external=True)
                hl = OxmlElement("w:hyperlink")
                hl.set(f"{{{_R_NS}}}id", rid)
                hl.append(_make_run(raw_target, italic=r.italic, bold=r.bold))
                p_el.append(hl)
                if trailing_dot:
                    p_el.append(_make_run(trailing_dot, italic=r.italic, bold=r.bold))
                cursor = m.end()
            if cursor < len(r.text):
                p_el.append(_make_run(r.text[cursor:], italic=r.italic, bold=r.bold))
        else:
            p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold))


_COMPACT_FONT_TABLE_XML = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<w:fonts xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    b'<w:font w:name="Calibri"/>'
    b'<w:font w:name="Times New Roman"/>'
    b"</w:fonts>"
)
_COMPACT_TEMPLATE_BYTES: bytes | None = None


def _new_compact_document() -> Any:
    global _COMPACT_TEMPLATE_BYTES
    if _COMPACT_TEMPLATE_BYTES is None:
        base = Document()
        _drop_stale_styles_with_effects(base)
        drop_doc_rels = ("numbering", "webSettings", "customXml")
        for rid, rel in list(base.part.rels.items()):
            if any(k in str(getattr(rel, "reltype", "")) for k in drop_doc_rels):
                del base.part.rels[rid]
        for rid, rel in list(base.part.package.rels.items()):
            if "thumbnail" in str(getattr(rel, "reltype", "")):
                del base.part.package.rels[rid]
        buf = io.BytesIO()
        base.save(buf)
        with zipfile.ZipFile(io.BytesIO(buf.getvalue()), "r") as zin:
            members = {name: zin.read(name) for name in zin.namelist()}
        members["word/styles.xml"] = _COMPACT_STYLES_XML
        if "word/theme/theme1.xml" in members:
            members["word/theme/theme1.xml"] = _COMPACT_THEME_XML
        if "word/fontTable.xml" in members:
            members["word/fontTable.xml"] = _COMPACT_FONT_TABLE_XML
        out_buf = io.BytesIO()
        with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for name, data in members.items():
                zout.writestr(name, data)
        _COMPACT_TEMPLATE_BYTES = out_buf.getvalue()
    return Document(io.BytesIO(_COMPACT_TEMPLATE_BYTES))


def _finalize_docx_bytes(docx_bytes: bytes, comments: Sequence[Mapping[str, str]]) -> bytes:
    if not comments:
        return docx_bytes
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zin:
        members = {name: zin.read(name) for name in zin.namelist()}

    if comments:
        root = etree.Element(f"{{{_W_NS}}}comments", nsmap={"w": _W_NS})
        for item in comments:
            c_el = etree.SubElement(
                root,
                f"{{{_W_NS}}}comment",
                {
                    f"{{{_W_NS}}}id": item["id"],
                    f"{{{_W_NS}}}author": item["author"],
                    f"{{{_W_NS}}}date": item["date"],
                },
            )
            p_el = etree.SubElement(c_el, f"{{{_W_NS}}}p")
            r_el = etree.SubElement(p_el, f"{{{_W_NS}}}r")
            t_el = etree.SubElement(r_el, f"{{{_W_NS}}}t")
            t_el.text = item["text"]
        members["word/comments.xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8")

        ct_root = etree.fromstring(members["[Content_Types].xml"])
        if not any(el.get("PartName") == "/word/comments.xml" for el in ct_root):
            etree.SubElement(
                ct_root,
                f"{{{_CT_NS}}}Override",
                {"PartName": "/word/comments.xml", "ContentType": _COMMENTS_CONTENT_TYPE},
            )
        members["[Content_Types].xml"] = etree.tostring(
            ct_root, xml_declaration=True, encoding="UTF-8"
        )

        rels_name = "word/_rels/document.xml.rels"
        rels_root = etree.fromstring(members[rels_name])
        if not any(el.get("Type") == _COMMENTS_REL_TYPE for el in rels_root):
            existing_ids = {el.get("Id") for el in rels_root}
            rid = "rIdComments1"
            while rid in existing_ids:
                rid += "x"
            etree.SubElement(
                rels_root,
                f"{{{_REL_NS}}}Relationship",
                {"Id": rid, "Type": _COMMENTS_REL_TYPE, "Target": "comments.xml"},
            )
        members[rels_name] = etree.tostring(rels_root, xml_declaration=True, encoding="UTF-8")

    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in members.items():
            zout.writestr(name, data)
    return out_buf.getvalue()


def _drop_stale_styles_with_effects(doc: Any) -> None:
    rels = getattr(getattr(doc, "part", None), "rels", None)
    if rels is None:
        return
    for rid, rel in list(rels.items()):
        if getattr(rel, "reltype", None) == _STYLES_WITH_EFFECTS_REL:
            del rels[rid]


def _alternate_style_id(style_id: str, offset: int) -> str:
    registered = [m.style_id for m in list_styles() if m.capabilities.supports_convert]
    others = [sid for sid in registered if sid != style_id]
    if not others:
        return style_id
    return others[(offset - 1) % len(others)]


def build_case_docx(
    case_spec: Mapping[str, Any],
    *,
    style_id: str,
    sources_by_id: Mapping[str, SourceCard],
    output_dir: Path,
) -> BuiltCorpusDocx:
    plugin = get_style(style_id)
    source_ids = [str(sid) for sid in case_spec["source_ids"]]
    cards = tuple(sources_by_id[sid] for sid in source_ids)

    all_clusters: list[CitationCluster] = []
    cluster_keys: dict[tuple[int, int, int], CitationCluster] = {}
    occ_idx = 0
    for b_idx, block in enumerate(case_spec["body"]):
        if block["kind"] == "paragraph":
            for s_idx, seg in enumerate(block["segments"]):
                if seg["type"] == "cite":
                    cl = _build_citation_cluster(seg, occ_idx)
                    occ_idx += 1
                    all_clusters.append(cl)
                    cluster_keys[(b_idx, -1, s_idx)] = cl
        elif block["kind"] == "table":
            for r_idx, row in enumerate(block["rows"]):
                for c_idx, cell_segs in enumerate(row):
                    for s_idx, seg in enumerate(cell_segs):
                        if seg["type"] == "cite":
                            cl = _build_citation_cluster(seg, occ_idx)
                            occ_idx += 1
                            all_clusters.append(cl)
                            cluster_keys[(b_idx, r_idx * 100 + c_idx, s_idx)] = cl

    bib_plan = plugin.plan_document(cards)
    plan = plugin.plan_document(cards, tuple(all_clusters))
    alt_plans: dict[str, tuple[Any, Any]] = {}

    def _render_alt_cluster(alt_offset: int, seg: Mapping[str, Any]) -> list[TextRun]:
        alt_sid = _alternate_style_id(style_id, alt_offset)
        if alt_sid not in alt_plans:
            alt_plugin = get_style(alt_sid)
            alt_plans[alt_sid] = (alt_plugin, alt_plugin.plan_document(cards))
        alt_plugin, alt_plan = alt_plans[alt_sid]
        cl = _build_citation_cluster(seg, 999)
        return list(alt_plugin.render_cluster(cl, alt_plan).inline_runs)

    doc = _new_compact_document()
    doc.add_heading(f"Policy Review: {case_spec['id']}", level=1)

    bookmark_seq = [100]
    comments: list[dict[str, str]] = []
    quoted_snippets: list[str] = []

    def _populate_segments(
        p_el: Any,
        segments: Sequence[Mapping[str, Any]],
        b_idx: int,
        cell_key: int,
    ) -> None:
        for s_idx, seg in enumerate(segments):
            stype = seg["type"]
            if stype == "text":
                p_el.append(_make_run(str(seg["text"])))
            elif stype == "soft_break":
                r = OxmlElement("w:r")
                r.append(OxmlElement("w:br"))
                p_el.append(r)
            elif stype == "cite":
                cl = cluster_keys[(b_idx, cell_key, s_idx)]
                rendered = plugin.render_cluster(cl, plan)
                runs = list(rendered.inline_runs)
                if seg.get("possessive"):
                    runs = _attach_possessive(runs)
                cited = tuple(sources_by_id[str(it["source_id"])] for it in seg["items"])
                _append_mutated_citation(
                    p_el,
                    runs,
                    seg.get("mutation"),
                    cited_cards=cited,
                    bookmark_seq=bookmark_seq,
                    comments_out=comments,
                )
            elif stype == "quoted_cite":
                cl = _build_citation_cluster(seg, 900 + s_idx)
                rendered = plugin.render_cluster(cl, plan)
                open_q, close_q = (
                    ("\u201c", "\u201d") if seg.get("quote_style") == "curly" else ('"', '"')
                )
                snippet = f"{open_q}{seg.get('prefix', '')}{rendered.inline_text}{seg.get('suffix', '')}{close_q}"
                quoted_snippets.append(snippet)
                p_el.append(_make_run(snippet))
            elif stype == "other_style_cite":
                runs = _render_alt_cluster(int(seg.get("alt_style_offset", 1)), seg)
                for r in runs:
                    p_el.append(_make_run(r.text, italic=r.italic, bold=r.bold))
            elif stype == "raw_field":
                _append_mutated_citation(
                    p_el,
                    [],
                    seg.get("mutation"),
                    cited_cards=(),
                    bookmark_seq=bookmark_seq,
                    comments_out=comments,
                )
            else:
                raise ValueError(f"Unknown segment type: {stype!r}")

    for b_idx, block in enumerate(case_spec["body"]):
        if block["kind"] == "paragraph":
            p = doc.add_paragraph()
            _populate_segments(p._p, block["segments"], b_idx, -1)
        elif block["kind"] == "table":
            rows_spec = block["rows"]
            tbl = doc.add_table(rows=len(rows_spec), cols=len(rows_spec[0]))
            for r_idx, row in enumerate(rows_spec):
                for c_idx, cell_segs in enumerate(row):
                    cell = tbl.cell(r_idx, c_idx)
                    p = cell.paragraphs[0]
                    _populate_segments(p._p, cell_segs, b_idx, r_idx * 100 + c_idx)
        else:
            raise ValueError(f"Unknown body block kind: {block['kind']!r}")

    bib_entries = plugin.render_bibliography(bib_plan)
    ref_mut = case_spec.get("ref_mutation") or {}
    ref_mut_kind = str(ref_mut.get("kind") or "")

    if ref_mut_kind == "sdt_wrap_references":
        sdt = OxmlElement("w:sdt")
        sc = OxmlElement("w:sdtContent")
        h_p = OxmlElement("w:p")
        h_ppr = OxmlElement("w:pPr")
        h_ps = OxmlElement("w:pStyle")
        h_ps.set(qn("w:val"), "Heading1")
        h_ppr.append(h_ps)
        h_p.append(h_ppr)
        h_p.append(_make_run(plugin.metadata.default_heading))
        sc.append(h_p)
        for entry in bib_entries:
            rp = OxmlElement("w:p")
            _append_ref_runs(rp, entry.runs or (TextRun(entry.text),), doc_part=doc.part)
            sc.append(rp)
        sdt.append(sc)
        body_el = doc.element.body
        sect_pr = body_el.find(qn("w:sectPr"))
        if sect_pr is not None:
            sect_pr.addprevious(sdt)
        else:
            body_el.append(sdt)
    elif ref_mut_kind in {"soft_break_multiline", "soft_break_with_appendix"}:
        doc.add_heading(plugin.metadata.default_heading, level=1)
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Inches(0.5)
        p.paragraph_format.first_line_indent = Inches(-0.5)
        for idx, entry in enumerate(bib_entries):
            if idx > 0:
                br_r = OxmlElement("w:r")
                br_r.append(OxmlElement("w:br"))
                p._p.append(br_r)
            _append_ref_runs(p._p, entry.runs or (TextRun(entry.text),), doc_part=doc.part)
        if ref_mut_kind == "soft_break_with_appendix":
            for extra_line in (ref_mut["appendix_heading"], ref_mut["appendix_body"]):
                br_r = OxmlElement("w:r")
                br_r.append(OxmlElement("w:br"))
                p._p.append(br_r)
                p._p.append(_make_run(str(extra_line)))
    else:
        doc.add_heading(plugin.metadata.default_heading, level=1)
        for idx, entry in enumerate(bib_entries, start=1):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.5)
            p.paragraph_format.first_line_indent = Inches(-0.5)
            if ref_mut_kind == "bookmark_refs":
                bid = str(bookmark_seq[0])
                bookmark_seq[0] += 1
                bs = OxmlElement("w:bookmarkStart")
                bs.set(qn("w:id"), bid)
                bs.set(qn("w:name"), f"ref_anchor_{idx}")
                p._p.append(bs)
            _append_ref_runs(
                p._p,
                entry.runs or (TextRun(entry.text),),
                doc_part=doc.part,
                hyperlink_doi=(ref_mut_kind == "hyperlink_doi_url"),
                nbsp_curly=(ref_mut_kind == "nbsp_and_curly_quotes"),
            )
            if ref_mut_kind == "bookmark_refs":
                be = OxmlElement("w:bookmarkEnd")
                be.set(qn("w:id"), bid)
                p._p.append(be)

    appendix = case_spec.get("appendix")
    if appendix:
        if appendix.get("heading_styled"):
            doc.add_heading(str(appendix["heading"]), level=1)
        else:
            doc.add_paragraph(str(appendix["heading"]))
        for line in appendix.get("paragraphs", ()):
            doc.add_paragraph(str(line))
        if appendix.get("table_rows"):
            rows = appendix["table_rows"]
            atbl = doc.add_table(rows=len(rows), cols=len(rows[0]))
            for r_idx, row in enumerate(rows):
                for c_idx, val in enumerate(row):
                    atbl.cell(r_idx, c_idx).text = str(val)

    _drop_stale_styles_with_effects(doc)
    buf = io.BytesIO()
    doc.save(buf)
    docx_bytes = _finalize_docx_bytes(buf.getvalue(), comments)

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{style_id}__{case_spec['id']}.docx"
    out_path.write_bytes(docx_bytes)
    return BuiltCorpusDocx(
        case_id=str(case_spec["id"]),
        category=str(case_spec["category"]),
        style_id=style_id,
        path=out_path,
        source_cards=cards,
        expected=dict(case_spec["expected"]),
        quoted_verbatim_snippets=tuple(quoted_snippets),
    )
