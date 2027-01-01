"""Style-driven Word (.docx) document layout, typography, field, and academic table helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Mm, Pt, RGBColor

from camp_cite.model import DocumentLayout, HeadingAlignment, PaperSize, TableStyle
from essay_writer.domain.text_norm import strip_control_and_bidi

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

_EMU_PER_TWIP: Final[int] = 635
_HEADING_SPACING_PT: Final[tuple[tuple[int, int], ...]] = ((12, 6), (10, 4), (8, 4))
_THEME_FONT_ATTRS: Final[tuple[str, ...]] = (
    "w:asciiTheme",
    "w:eastAsiaTheme",
    "w:hAnsiTheme",
    "w:cstheme",
)
_THEME_COLOR_ATTRS: Final[tuple[str, ...]] = ("w:themeColor", "w:themeTint", "w:themeShade")

_RPR_ORDER: Final[tuple[str, ...]] = tuple(
    "w:rStyle w:rFonts w:b w:bCs w:i w:iCs w:caps w:smallCaps w:strike w:dstrike "
    "w:outline w:shadow w:emboss w:imprint w:noProof w:snapToGrid w:vanish w:webHidden "
    "w:color w:spacing w:w w:kern w:position w:sz w:szCs w:highlight w:u w:effect "
    "w:bdr w:shd w:fitText w:vertAlign".split()
)
_TBLPR_ORDER: Final[tuple[str, ...]] = tuple(
    "w:tblStyle w:tblpPr w:tblOverlap w:bidiVisual w:tblStyleRowBandSize "
    "w:tblStyleColBandSize w:tblW w:jc w:tblCellSpacing w:tblInd w:tblBorders "
    "w:shd w:tblLayout w:tblCellMar w:tblLook".split()
)
_TRPR_ORDER: Final[tuple[str, ...]] = tuple(
    "w:cnfStyle w:divId w:gridBefore w:gridAfter w:wBefore w:wAfter w:cantSplit "
    "w:trHeight w:tblHeader w:tblCellSpacing w:jc w:hidden".split()
)
_TCPR_ORDER: Final[tuple[str, ...]] = tuple(
    "w:cnfStyle w:tcW w:gridSpan w:hMerge w:vMerge w:tcBorders w:shd w:noWrap "
    "w:tcMar w:textDirection w:tcFitText w:vAlign w:hideMark".split()
)


@dataclass(frozen=True)
class ResolvedDocumentLayout:
    """Effective essay layout after merging explicit brief overrides over style defaults."""

    paper_size: PaperSize
    margin_cm: float
    line_spacing: float
    font_name: str
    body_pt: int
    heading_sizes_pt: tuple[int, int, int]
    heading_alignments: tuple[HeadingAlignment, HeadingAlignment, HeadingAlignment]
    heading_italics: tuple[bool, bool, bool]
    table_style: TableStyle
    justify: bool
    page_number: Literal["center", "right"]


class CoverBreakLatch:
    """Set ``pageBreakBefore`` on the first emitted content paragraph after a cover page."""

    def __init__(self, pending: bool) -> None:
        self._pending = pending

    def apply(self, para: Any) -> None:
        if self._pending:
            para.paragraph_format.page_break_before = True
            self._pending = False


def _insert_ordered(parent: Any, elem: Any, order: tuple[str, ...]) -> None:
    target_tag = elem.tag
    rank = {qn(tag): idx for idx, tag in enumerate(order)}
    target_rank = rank.get(target_tag, len(order))
    for existing in list(parent):
        if existing.tag == target_tag:
            parent.remove(existing)
    for idx, sibling in enumerate(parent):
        if rank.get(sibling.tag, len(order)) > target_rank:
            parent.insert(idx, elem)
            return
    parent.append(elem)


def _positive_float(raw: object, fallback: float) -> float:
    if not isinstance(raw, (int, float, str)) or isinstance(raw, bool):
        return fallback
    try:
        val = float(raw)
    except ValueError:
        return fallback
    return val if val > 0 else fallback


def _positive_int(raw: object, fallback: int) -> int:
    if not isinstance(raw, (int, float, str)) or isinstance(raw, bool):
        return fallback
    try:
        val = int(raw)
    except ValueError:
        return fallback
    return val if val > 0 else fallback


def _resolve_heading_sizes(
    style_layout: DocumentLayout,
    overrides: Mapping[str, Any],
    body_pt: int,
) -> tuple[int, int, int]:
    raw_sizes = overrides.get("heading_sizes_pt")
    if (
        isinstance(raw_sizes, Sequence)
        and not isinstance(raw_sizes, (str, bytes))
        and len(raw_sizes) >= 3
    ):
        return (
            _positive_int(raw_sizes[0], style_layout.heading_sizes_pt[0]),
            _positive_int(raw_sizes[1], style_layout.heading_sizes_pt[1]),
            _positive_int(raw_sizes[2], style_layout.heading_sizes_pt[2]),
        )
    if overrides.get("heading_pt") is not None:
        h1 = _positive_int(overrides["heading_pt"], style_layout.heading_sizes_pt[0])
        if h1 <= body_pt:
            return (h1, h1, h1)
        return (h1, max(body_pt, h1 - 1), max(body_pt, h1 - 2))
    if overrides.get("body_pt") is not None and body_pt != style_layout.body_pt:
        delta = body_pt - style_layout.body_pt
        return (
            max(body_pt, style_layout.heading_sizes_pt[0] + delta),
            max(body_pt, style_layout.heading_sizes_pt[1] + delta),
            max(body_pt, style_layout.heading_sizes_pt[2] + delta),
        )
    return style_layout.heading_sizes_pt


def resolve_document_layout(
    style_layout: DocumentLayout,
    page_layout: Mapping[str, Any] | None = None,
) -> ResolvedDocumentLayout:
    """Resolve effective layout where explicit ``page_layout`` keys win over style defaults."""
    overrides = page_layout if isinstance(page_layout, Mapping) else {}
    raw_paper = str(overrides.get("paper_size") or "").strip().casefold()
    if raw_paper in {"letter", "us_letter", "us letter"}:
        paper_size: PaperSize = "letter"
    elif raw_paper == "a4":
        paper_size = "a4"
    else:
        paper_size = style_layout.paper_size

    raw_font = overrides.get("font_name")
    font_name = (
        raw_font.strip()
        if isinstance(raw_font, str) and raw_font.strip()
        else style_layout.font_name
    )
    body_pt = _positive_int(overrides.get("body_pt"), style_layout.body_pt)
    heading_sizes_pt = _resolve_heading_sizes(style_layout, overrides, body_pt)

    raw_table = str(overrides.get("table_style") or "").strip().casefold()
    if raw_table == "grid":
        table_style: TableStyle = "grid"
    elif raw_table == "academic_rules":
        table_style = "academic_rules"
    else:
        table_style = style_layout.table_style

    page_number_align: Literal["center", "right"] = (
        "right" if overrides.get("page_number") == "right" else "center"
    )
    return ResolvedDocumentLayout(
        paper_size=paper_size,
        margin_cm=_positive_float(overrides.get("margin_cm"), style_layout.margin_cm),
        line_spacing=_positive_float(overrides.get("line_spacing"), style_layout.line_spacing),
        font_name=font_name,
        body_pt=body_pt,
        heading_sizes_pt=heading_sizes_pt,
        heading_alignments=style_layout.heading_alignments,
        heading_italics=style_layout.heading_italics,
        table_style=table_style,
        justify=overrides.get("justify") is True,
        page_number=page_number_align,
    )


def _wd_alignment(name: HeadingAlignment) -> WD_ALIGN_PARAGRAPH:
    if name == "center":
        return WD_ALIGN_PARAGRAPH.CENTER
    if name == "right":
        return WD_ALIGN_PARAGRAPH.RIGHT
    return WD_ALIGN_PARAGRAPH.LEFT


def _remove_tags(parent: Any, tags: tuple[str, ...]) -> None:
    for tag in tags:
        existing = parent.find(qn(tag))
        if existing is not None:
            parent.remove(existing)


def _set_style_run_typography(
    target: Any,
    *,
    font_name: str,
    size_pt: int,
    bold: bool | None = None,
    italic: bool | None = None,
) -> None:
    target.font.name = font_name
    target.font.size = Pt(size_pt)
    target.font.color.rgb = RGBColor(0, 0, 0)

    rpr = target._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        _insert_ordered(rpr, rfonts, _RPR_ORDER)
    for theme_attr in _THEME_FONT_ATTRS:
        rfonts.attrib.pop(qn(theme_attr), None)
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        rfonts.set(qn(attr), font_name)

    color = rpr.find(qn("w:color"))
    if color is not None:
        for theme_attr in _THEME_COLOR_ATTRS:
            color.attrib.pop(qn(theme_attr), None)
        color.set(qn("w:val"), "000000")

    sz_cs = OxmlElement("w:szCs")
    sz_cs.set(qn("w:val"), str(size_pt * 2))
    _insert_ordered(rpr, sz_cs, _RPR_ORDER)

    if bold is True:
        target.font.bold = True
    elif bold is False:
        _remove_tags(rpr, ("w:b", "w:bCs"))
    if italic is True:
        target.font.italic = True
    elif italic is False:
        _remove_tags(rpr, ("w:i", "w:iCs"))


def append_page_number_field(
    paragraph: Any,
    *,
    inline_font_name: str | None = None,
    inline_font_pt: int | None = None,
) -> None:
    """Insert an updatable Word PAGE field with ``separate`` and cached ``1`` value."""
    for tag, attr, attr_val, text in (
        ("w:fldChar", "w:fldCharType", "begin", None),
        ("w:instrText", "xml:space", "preserve", " PAGE "),
        ("w:fldChar", "w:fldCharType", "separate", None),
        ("w:t", None, None, "1"),
        ("w:fldChar", "w:fldCharType", "end", None),
    ):
        run = paragraph.add_run()
        if inline_font_name is not None and inline_font_pt is not None:
            _set_style_run_typography(run, font_name=inline_font_name, size_pt=inline_font_pt)
        el = OxmlElement(tag)
        if attr is not None and attr_val is not None:
            el.set(qn(attr), attr_val)
        if text is not None:
            el.text = text
        run._r.append(el)


def apply_essay_document_layout(
    document: DocumentType,
    layout: ResolvedDocumentLayout,
    *,
    different_first_page: bool = False,
) -> None:
    """Configure page geometry, ``styles.xml`` typography, footer PAGE field, and core properties."""
    normal = document.styles["Normal"]
    _set_style_run_typography(normal, font_name=layout.font_name, size_pt=layout.body_pt)
    normal.paragraph_format.line_spacing = layout.line_spacing
    normal.paragraph_format.widow_control = True
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(0) if layout.line_spacing >= 2.0 else Pt(6)

    for idx in range(3):
        heading_style = document.styles[f"Heading {idx + 1}"]
        _set_style_run_typography(
            heading_style,
            font_name=layout.font_name,
            size_pt=layout.heading_sizes_pt[idx],
            bold=True,
            italic=layout.heading_italics[idx],
        )
        p_fmt = heading_style.paragraph_format
        p_fmt.keep_with_next = True
        p_fmt.keep_together = True
        p_fmt.line_spacing = layout.line_spacing
        p_fmt.alignment = _wd_alignment(layout.heading_alignments[idx])
        before_pt, after_pt = _HEADING_SPACING_PT[idx]
        p_fmt.space_before = Pt(before_pt)
        p_fmt.space_after = Pt(after_pt)

    for list_style_name in ("List Bullet", "List Number"):
        if list_style_name in document.styles:
            ls = document.styles[list_style_name]
            _set_style_run_typography(ls, font_name=layout.font_name, size_pt=layout.body_pt)
            ls.paragraph_format.line_spacing = layout.line_spacing
            ls.paragraph_format.widow_control = True

    if "Footer" in document.styles:
        _set_style_run_typography(
            document.styles["Footer"],
            font_name=layout.font_name,
            size_pt=layout.body_pt,
        )

    section = document.sections[0]
    if layout.paper_size == "letter":
        section.page_width = Inches(8.5)
        section.page_height = Inches(11)
    else:
        section.page_width = Mm(210)
        section.page_height = Mm(297)

    margin = Cm(layout.margin_cm)
    section.left_margin = margin
    section.right_margin = margin
    section.top_margin = margin
    section.bottom_margin = margin

    footer = section.footer.paragraphs[0]
    footer.alignment = (
        WD_ALIGN_PARAGRAPH.RIGHT if layout.page_number == "right" else WD_ALIGN_PARAGRAPH.CENTER
    )
    append_page_number_field(footer)
    if different_first_page:
        section.different_first_page_header_footer = True

    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    document.core_properties.comments = ""
    document.core_properties.category = ""


def add_styled_run(
    para: Any,
    raw_text: str,
    *,
    bold: bool = False,
    italic: bool = False,
    superscript: bool = False,
    small_caps: bool = False,
    size_pt: int | None = None,
) -> None:
    """Append a style-inheriting run emitting only inline properties that differ from the style."""
    cleaned = strip_control_and_bidi(raw_text)
    if not cleaned:
        return
    run = para.add_run(cleaned)
    if bold:
        run.bold = True
    if italic:
        run.italic = True
    if superscript:
        run.font.superscript = True
    if small_caps:
        run.font.small_caps = True
    if size_pt is not None:
        run.font.size = Pt(size_pt)
        rpr = run._element.get_or_add_rPr()
        sz_cs = OxmlElement("w:szCs")
        sz_cs.set(qn("w:val"), str(size_pt * 2))
        _insert_ordered(rpr, sz_cs, _RPR_ORDER)


def add_cover_paragraphs(
    document: DocumentType,
    cover_lines: Sequence[str],
    layout: ResolvedDocumentLayout,
) -> None:
    """Render centered bold cover lines inheriting font family from ``Normal``."""
    for idx, line in enumerate(cover_lines):
        cleaned = strip_control_and_bidi(line)
        if not cleaned.strip():
            continue
        para = document.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.line_spacing = layout.line_spacing
        add_styled_run(para, cleaned, bold=True, size_pt=16 if idx == 0 else 14)


def _border_el(tag: str, val: str, sz: str, color: str) -> Any:
    el = OxmlElement(tag)
    el.set(qn("w:val"), val)
    el.set(qn("w:sz"), sz)
    el.set(qn("w:space"), "0")
    el.set(qn("w:color"), color)
    return el


def _set_table_widths(table: Any, total_twips: int, cols: int) -> None:
    tbl_pr = table._tbl.tblPr
    tbl_w = OxmlElement("w:tblW")
    tbl_w.set(qn("w:w"), str(total_twips))
    tbl_w.set(qn("w:type"), "dxa")
    _insert_ordered(tbl_pr, tbl_w, _TBLPR_ORDER)

    col_twips = max(1, total_twips // max(1, cols))
    tbl_grid = table._tbl.find(qn("w:tblGrid"))
    if tbl_grid is not None:
        for grid_col in tbl_grid.findall(qn("w:gridCol")):
            grid_col.set(qn("w:w"), str(col_twips))
    for row in table.rows:
        for cell in row.cells:
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_w = OxmlElement("w:tcW")
            tc_w.set(qn("w:w"), str(col_twips))
            tc_w.set(qn("w:type"), "dxa")
            _insert_ordered(tc_pr, tc_w, _TCPR_ORDER)


def style_visual_table(
    document: DocumentType,
    table: Any,
    layout: ResolvedDocumentLayout,
    *,
    has_header: bool,
) -> None:
    """Apply full printable width, cell padding, ``cantSplit``, and academic three-line rules."""
    section = document.sections[0]
    page_w = int(section.page_width or Mm(210))
    left_m = int(section.left_margin or Cm(2.54))
    right_m = int(section.right_margin or Cm(2.54))
    printable_emu = page_w - left_m - right_m
    total_twips = max(1440, round(printable_emu / _EMU_PER_TWIP))
    cols = len(table.columns)

    if layout.table_style == "grid" and "Table Grid" in document.styles:
        table.style = "Table Grid"

    _set_table_widths(table, total_twips, cols)

    tbl_pr = table._tbl.tblPr
    if layout.table_style == "academic_rules":
        borders = OxmlElement("w:tblBorders")
        borders.append(_border_el("w:top", "single", "8", "333333"))
        borders.append(_border_el("w:left", "none", "0", "auto"))
        borders.append(_border_el("w:bottom", "single", "8", "333333"))
        borders.append(_border_el("w:right", "none", "0", "auto"))
        borders.append(_border_el("w:insideH", "single", "4", "CCCCCC"))
        borders.append(_border_el("w:insideV", "none", "0", "auto"))
        _insert_ordered(tbl_pr, borders, _TBLPR_ORDER)

    cell_mar = OxmlElement("w:tblCellMar")
    for side, twips in (("top", "80"), ("left", "108"), ("bottom", "80"), ("right", "108")):
        side_el = OxmlElement(f"w:{side}")
        side_el.set(qn("w:w"), twips)
        side_el.set(qn("w:type"), "dxa")
        cell_mar.append(side_el)
    _insert_ordered(tbl_pr, cell_mar, _TBLPR_ORDER)

    for row in table.rows:
        tr_pr = row._tr.get_or_add_trPr()
        if tr_pr.find(qn("w:cantSplit")) is None:
            _insert_ordered(tr_pr, OxmlElement("w:cantSplit"), _TRPR_ORDER)

    if has_header and table.rows:
        header_row = table.rows[0]
        tr_pr = header_row._tr.get_or_add_trPr()
        if tr_pr.find(qn("w:tblHeader")) is None:
            _insert_ordered(tr_pr, OxmlElement("w:tblHeader"), _TRPR_ORDER)
        for cell in header_row.cells:
            tc_pr = cell._tc.get_or_add_tcPr()
            if layout.table_style == "academic_rules":
                tc_borders = OxmlElement("w:tcBorders")
                tc_borders.append(_border_el("w:bottom", "single", "6", "333333"))
                _insert_ordered(tc_pr, tc_borders, _TCPR_ORDER)
            if tc_pr.find(qn("w:shd")) is None:
                shd = OxmlElement("w:shd")
                shd.set(qn("w:val"), "clear")
                shd.set(qn("w:color"), "auto")
                shd.set(qn("w:fill"), "EDEDED")
                _insert_ordered(tc_pr, shd, _TCPR_ORDER)
