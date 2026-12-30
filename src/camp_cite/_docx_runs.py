"""Pure-stdlib OOXML run-element builders shared by Camp Cite Word writers."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Final

from camp_cite._docx_zip_guard import _strip_control_and_bidi
from camp_cite.model import CheckCoverage, TextRun

_W_NS: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_P: Final[str] = f"{{{_W_NS}}}p"
_W_TBL: Final[str] = f"{{{_W_NS}}}tbl"
_W_SDT: Final[str] = f"{{{_W_NS}}}sdt"
_W_SDT_CONTENT: Final[str] = f"{{{_W_NS}}}sdtContent"
_W_R: Final[str] = f"{{{_W_NS}}}r"
_W_RPR: Final[str] = f"{{{_W_NS}}}rPr"
_W_T: Final[str] = f"{{{_W_NS}}}t"
_W_BR: Final[str] = f"{{{_W_NS}}}br"
_W_CR: Final[str] = f"{{{_W_NS}}}cr"
_W_NO_BREAK_HYPHEN: Final[str] = f"{{{_W_NS}}}noBreakHyphen"
_W_LAST_RENDERED_PAGE_BREAK: Final[str] = f"{{{_W_NS}}}lastRenderedPageBreak"
_W_FLD_CHAR: Final[str] = f"{{{_W_NS}}}fldChar"
_W_FLD_CHAR_TYPE: Final[str] = f"{{{_W_NS}}}fldCharType"
_W_FLD_SIMPLE: Final[str] = f"{{{_W_NS}}}fldSimple"
_W_INSTR_ATTR: Final[str] = f"{{{_W_NS}}}instr"
_W_INSTR_TEXT: Final[str] = f"{{{_W_NS}}}instrText"
_W_TYPE: Final[str] = f"{{{_W_NS}}}type"
_W_RSTYLE: Final[str] = f"{{{_W_NS}}}rStyle"
_W_B: Final[str] = f"{{{_W_NS}}}b"
_W_COLOR: Final[str] = f"{{{_W_NS}}}color"
_W_HIGHLIGHT: Final[str] = f"{{{_W_NS}}}highlight"
_W_U: Final[str] = f"{{{_W_NS}}}u"
_W_VERT_ALIGN: Final[str] = f"{{{_W_NS}}}vertAlign"
_W_SMALL_CAPS: Final[str] = f"{{{_W_NS}}}smallCaps"
_W_VAL: Final[str] = f"{{{_W_NS}}}val"
_XML_SPACE_ATTR: Final[str] = "{http://www.w3.org/XML/1998/namespace}space"
_MAX_SDT_DEPTH: Final[int] = 16
_SIMPLE_RUN_TAGS: Final[frozenset[str]] = frozenset(
    {_W_RPR, _W_T, _W_LAST_RENDERED_PAGE_BREAK, _W_NO_BREAK_HYPHEN}
)

_RESET_BASE_RPR_TAGS: Final[frozenset[str]] = frozenset({_W_RSTYLE, _W_U, _W_COLOR, _W_HIGHLIGHT})


@dataclass(frozen=True)
class DocxRunToolkit:
    """Lazy-imported ``python-docx`` factories injected from ``docx_io.py``."""

    oxml_element: Callable[[str], Any]
    run_cls: Callable[[Any, Any], Any]
    pt_cls: Callable[[float], Any]
    rgb_color_cls: Callable[[int, int, int], Any]


def _bool_prop(rpr: Any, tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(tag)
    if el is None:
        return False
    val = el.get(_W_VAL)
    if val is None:
        return True
    return str(val).strip().casefold() not in {"0", "false", "off", "none"}


def _is_superscript(rpr: Any) -> bool:
    if rpr is None:
        return False
    el = rpr.find(_W_VERT_ALIGN)
    if el is None:
        return False
    return str(el.get(_W_VAL) or "").strip().casefold() == "superscript"


def _build_run_element(
    text: str,
    base_rpr: Any | None,
    *,
    oxml_element: Callable[[str], Any],
) -> Any:
    clean_text = _strip_control_and_bidi(text)
    r_el = oxml_element("w:r")
    if base_rpr is not None:
        r_el.append(deepcopy(base_rpr))
    t_el = oxml_element("w:t")
    t_el.text = clean_text
    if clean_text and (clean_text[0].isspace() or clean_text[-1].isspace()):
        t_el.set(_XML_SPACE_ATTR, "preserve")
    r_el.append(t_el)
    return r_el


def _make_styled_run_element(
    text: str,
    *,
    base_rpr: Any | None,
    italic: bool,
    bold: bool,
    superscript: bool,
    small_caps: bool,
    parent_para: Any,
    oxml_element: Callable[[str], Any],
    run_cls: Callable[[Any, Any], Any],
) -> Any:
    """Create a schema-valid ``<w:r>`` element inheriting font family, size, and language."""
    r_el = _build_run_element(text, base_rpr, oxml_element=oxml_element)
    rpr = r_el.find(_W_RPR)
    if rpr is not None:
        for child in list(rpr):
            ctag = getattr(child, "tag", None)
            if ctag in _RESET_BASE_RPR_TAGS or (not superscript and ctag == _W_VERT_ALIGN):
                rpr.remove(child)
    run_obj = run_cls(r_el, parent_para)
    run_obj.italic = italic
    if bold:
        run_obj.bold = True
    elif base_rpr is not None and _bool_prop(base_rpr, _W_B):
        run_obj.bold = False
    if superscript:
        run_obj.font.superscript = True
    if small_caps:
        run_obj.font.small_caps = True
    elif base_rpr is not None and _bool_prop(base_rpr, _W_SMALL_CAPS):
        run_obj.font.small_caps = False
    return r_el


def _clone_run_with_text(
    orig_r: Any,
    text: str,
    *,
    oxml_element: Callable[[str], Any],
) -> Any:
    return _build_run_element(text, orig_r.find(_W_RPR), oxml_element=oxml_element)


def _append_replacement_runs(
    out_nodes: list[Any],
    runs: Sequence[TextRun],
    *,
    base_rpr: Any | None,
    parent_para: Any,
    toolkit: DocxRunToolkit,
) -> None:
    """Append styled replacement ``<w:r>`` elements, dropping control/BiDi-only runs."""
    for tr in runs:
        clean_text = _strip_control_and_bidi(tr.text)
        if not clean_text:
            continue
        out_nodes.append(
            _make_styled_run_element(
                clean_text,
                base_rpr=base_rpr,
                italic=tr.italic,
                bold=tr.bold,
                superscript=tr.superscript,
                small_caps=tr.small_caps,
                parent_para=parent_para,
                oxml_element=toolkit.oxml_element,
                run_cls=toolkit.run_cls,
            )
        )


def _append_styled_runs_to_paragraph(
    para_obj: Any,
    runs: Sequence[TextRun],
    *,
    base_rpr: Any | None = None,
    default_font_name: str | None = None,
    default_font_size_pt: float | None = None,
    default_rgb: tuple[int, int, int] | None = None,
    toolkit: DocxRunToolkit,
) -> None:
    """Append styled ``TextRun`` elements to ``para_obj`` (shared by write & convert writers)."""
    for tr in runs:
        clean_text = _strip_control_and_bidi(tr.text)
        if not clean_text:
            continue
        if base_rpr is not None:
            r_el = _make_styled_run_element(
                clean_text,
                base_rpr=base_rpr,
                italic=tr.italic,
                bold=tr.bold,
                superscript=tr.superscript,
                small_caps=tr.small_caps,
                parent_para=para_obj,
                oxml_element=toolkit.oxml_element,
                run_cls=toolkit.run_cls,
            )
            para_obj._p.append(r_el)
        else:
            r = para_obj.add_run(clean_text)
            r.italic = tr.italic
            r.bold = tr.bold
            r.font.superscript = tr.superscript
            r.font.small_caps = tr.small_caps
            if default_font_name:
                r.font.name = default_font_name
            if default_font_size_pt is not None:
                r.font.size = toolkit.pt_cls(default_font_size_pt)
            if default_rgb is not None:
                r.font.color.rgb = toolkit.rgb_color_cls(*default_rgb)


def iter_body_block_elements(container: Any, *, depth: int = 0) -> list[Any]:
    """Return ``<w:p>`` and ``<w:tbl>`` elements in document order, unwrapping ``<w:sdt>``."""
    if depth > _MAX_SDT_DEPTH:
        return []
    blocks: list[Any] = []
    for child in list(container):
        tag = getattr(child, "tag", None)
        if tag in {_W_P, _W_TBL}:
            blocks.append(child)
        elif tag == _W_SDT:
            sdt_content = child.find(_W_SDT_CONTENT)
            if sdt_content is not None:
                blocks.extend(iter_body_block_elements(sdt_content, depth=depth + 1))
    return blocks


def is_soft_line_break(el: Any) -> bool:
    """True for inline Word soft line breaks (``<w:cr/>`` or non-page/non-column ``<w:br/>``)."""
    tag = getattr(el, "tag", None)
    if tag == _W_CR:
        return True
    if tag != _W_BR:
        return False
    br_type = str(el.get(_W_TYPE) or "").strip().casefold()
    return br_type not in {"page", "column"}


def overlapping_run_is_safe(r_el: Any, covered_br_ids: frozenset[int]) -> bool:
    """True when every child of ``r_el`` is a simple text tag or a span-covered soft break."""
    for child in r_el:
        ctag = getattr(child, "tag", None)
        if ctag in _SIMPLE_RUN_TAGS:
            continue
        if is_soft_line_break(child) and id(child) in covered_br_ids:
            continue
        return False
    return True


def resolve_safe_touched_runs(
    overlapping: Sequence[tuple[int, int, str, Any, Any]],
) -> tuple[list[Any], Any] | None:
    """Validate overlapping visible segments share one parent and only safe run tags."""
    if not overlapping:
        return None
    parent = overlapping[0][3].getparent()
    if parent is None:
        return None
    covered_br_ids: set[int] = set()
    touched_runs: list[Any] = []
    for _start, _end, _text, r_el, leaf_el in overlapping:
        if r_el.getparent() is not parent:
            return None
        leaf_tag = getattr(leaf_el, "tag", None)
        if leaf_tag not in {_W_T, _W_NO_BREAK_HYPHEN}:
            if not is_soft_line_break(leaf_el):
                return None
            covered_br_ids.add(id(leaf_el))
        if not touched_runs or touched_runs[-1] is not r_el:
            touched_runs.append(r_el)
    frozen_br_ids = frozenset(covered_br_ids)
    if not all(overlapping_run_is_safe(r_el, frozen_br_ids) for r_el in touched_runs):
        return None
    return (touched_runs, parent)


def _unwrap_third_party_fld_simple(
    container: Any,
    is_third_party_instr: Callable[[str], bool],
) -> None:
    for child in list(container):
        if getattr(child, "tag", None) != _W_FLD_SIMPLE:
            continue
        instr = str(child.get(_W_INSTR_ATTR) or "")
        if not is_third_party_instr(instr):
            continue
        idx = list(container).index(child)
        for sub in list(child):
            container.insert(idx, sub)
            idx += 1
        container.remove(child)


def _flatten_complex_fields_direct(
    container: Any,
    is_third_party_instr: Callable[[str], bool],
) -> None:
    children = list(container)
    stack: list[dict[str, Any]] = []
    remove_indices: set[int] = set()

    for idx, el in enumerate(children):
        if getattr(el, "tag", None) != _W_R:
            continue
        for sub in el:
            stag = getattr(sub, "tag", None)
            if stag == _W_FLD_CHAR:
                kind = str(sub.get(_W_FLD_CHAR_TYPE) or "")
                if kind == "begin":
                    stack.append({"begin_idx": idx, "sep_idx": None, "instr_parts": []})
                elif kind == "separate" and stack and stack[-1]["sep_idx"] is None:
                    stack[-1]["sep_idx"] = idx
                elif kind == "end" and stack:
                    frame = stack.pop()
                    if not stack and is_third_party_instr("".join(frame["instr_parts"])):
                        b_idx = int(frame["begin_idx"])
                        s_idx = frame["sep_idx"]
                        if s_idx is not None:
                            remove_indices.update(range(b_idx, int(s_idx) + 1))
                            remove_indices.add(idx)
                        else:
                            remove_indices.update(range(b_idx, idx + 1))
            elif stag == _W_INSTR_TEXT and stack and stack[-1]["sep_idx"] is None and sub.text:
                stack[-1]["instr_parts"].append(sub.text)

    for r_idx in sorted(remove_indices, reverse=True):
        container.remove(children[r_idx])


def flatten_third_party_fields_in_paragraph(
    container: Any,
    *,
    is_third_party_instr: Callable[[str], bool],
    depth: int = 0,
) -> None:
    """Replace live third-party citation fields in ``container`` and nested ``<w:sdt>`` with visible runs."""
    if depth > _MAX_SDT_DEPTH:
        return
    _unwrap_third_party_fld_simple(container, is_third_party_instr)
    _flatten_complex_fields_direct(container, is_third_party_instr)
    for child in list(container):
        if getattr(child, "tag", None) == _W_SDT:
            sdt_content = child.find(_W_SDT_CONTENT)
            if sdt_content is not None:
                flatten_third_party_fields_in_paragraph(
                    sdt_content,
                    is_third_party_instr=is_third_party_instr,
                    depth=depth + 1,
                )


def build_read_docx_coverage(
    *,
    body_count: int,
    table_count: int,
    ref_count: int,
    footnote_count: int,
    endnote_count: int,
    comment_count: int,
    has_tracked_changes: bool,
    text_box_count: int,
    third_party_sorted: tuple[str, ...],
    native_fields_total: int,
    appendix_stop_label: str,
    appendix_skipped: int,
) -> CheckCoverage:
    """Build the ``CheckCoverage`` summary reported by ``read_docx()``."""
    notes: list[str] = []
    if footnote_count:
        notes.append(f"Footnotes detected ({footnote_count}) — not scanned.")
    if endnote_count:
        notes.append(f"Endnotes detected ({endnote_count}) — not scanned.")
    if comment_count:
        notes.append(f"Word comments detected ({comment_count}) — not scanned.")
    if has_tracked_changes:
        notes.append("Track Changes detected — checked accepted text only.")
    if text_box_count:
        notes.append(f"Text boxes detected ({text_box_count}) — skipped.")
    if third_party_sorted:
        notes.append(f"Citation manager fields detected ({', '.join(third_party_sorted)}).")
    if native_fields_total:
        notes.append(f"Native Word citation fields detected ({native_fields_total}).")
    if appendix_stop_label:
        notes.append(
            f"Stopped References scan at '{appendix_stop_label}' "
            f"({appendix_skipped} post-reference paragraph(s) skipped)."
        )
    notes.append("PDF page/quote checks not verified (no PDFs attached).")
    return CheckCoverage(
        body_paragraphs_scanned=body_count,
        tables_scanned=table_count,
        references_scanned=ref_count,
        footnotes_scanned=0,
        text_boxes_skipped=text_box_count,
        citation_manager_fields_detected=len(third_party_sorted) + native_fields_total,
        pdf_page_checks_run=False,
        notes=tuple(notes),
    )
