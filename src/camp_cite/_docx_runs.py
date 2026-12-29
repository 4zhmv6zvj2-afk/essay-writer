"""Pure-stdlib OOXML run-element builders shared by Camp Cite Word writers."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Final

from camp_cite._docx_zip_guard import _strip_control_and_bidi
from camp_cite.model import TextRun

_W_NS: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_RPR: Final[str] = f"{{{_W_NS}}}rPr"
_W_RSTYLE: Final[str] = f"{{{_W_NS}}}rStyle"
_W_B: Final[str] = f"{{{_W_NS}}}b"
_W_COLOR: Final[str] = f"{{{_W_NS}}}color"
_W_HIGHLIGHT: Final[str] = f"{{{_W_NS}}}highlight"
_W_U: Final[str] = f"{{{_W_NS}}}u"
_W_VERT_ALIGN: Final[str] = f"{{{_W_NS}}}vertAlign"
_W_SMALL_CAPS: Final[str] = f"{{{_W_NS}}}smallCaps"
_W_VAL: Final[str] = f"{{{_W_NS}}}val"
_XML_SPACE_ATTR: Final[str] = "{http://www.w3.org/XML/1998/namespace}space"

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
