"""Pure OOXML 2006 native inline editable Word chart builder (zero external dependencies).

Generates schema-valid ECMA-376 DrawingML charts (``c:`` namespace) with inline
``<c:strLit>`` / ``<c:numLit>`` data caches attached as ``/word/charts/chartN.xml``
parts — zero ``<c:externalData>``, zero embedded ``.xlsx`` workbooks, and zero
raw ``.style.name`` access.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc import constants as opc_const
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.shared import Inches
from lxml import etree

from essay_writer.domain.ir import (
    MAX_CHART_ROWS,
    MAX_CHART_SERIES,
    MAX_CHART_TEXT_CHARS,
    MAX_CHARTS_PER_DOC,
    parse_chart_numeric_cell,
)
from essay_writer.domain.manuscript_codec import strip_citation_markers
from essay_writer.word.docx_primitives import strip_control_and_bidi
from essay_writer.word.ooxml_chart_fallback import (
    ACADEMIC_PALETTE as _ACADEMIC_PALETTE,
)
from essay_writer.word.ooxml_chart_fallback import (
    render_chart_png,
    wrap_chart_with_fallback,
)

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

ChartKind = Literal["column", "bar", "line"]

NS_C: Final[str] = "http://schemas.openxmlformats.org/drawingml/2006/chart"
NS_A: Final[str] = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R: Final[str] = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_WP: Final[str] = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
NS_W: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_AXIS_LINE_HEX: Final[str] = "B8B8B8"
_GRIDLINE_HEX: Final[str] = "E0E0E0"
_TEXT_HEX: Final[str] = "333333"
_DEFAULT_WIDTH_EMU: Final[int] = int(Inches(6.0))
_DEFAULT_HEIGHT_EMU: Final[int] = int(Inches(3.6))
_AX_ID_BASE: Final[int] = 100_000_000
_MAX_DOC_PR_ID: Final[int] = 2_147_483_647


def _q(ns: str, local: str) -> str:
    return f"{{{ns}}}{local}"


def _sub(parent: etree._Element, ns: str, local: str, **attrib: str) -> etree._Element:
    return etree.SubElement(parent, _q(ns, local), attrib)


def _clean_chart_text(text: str) -> str:
    """Remove control/BiDi/noncharacter chars and raw @S# markers, clamped to MAX_CHART_TEXT_CHARS."""
    cleaned = strip_control_and_bidi(text)
    cleaned = strip_citation_markers(cleaned)
    collapsed = " ".join(cleaned.split()).strip()
    if len(collapsed) > MAX_CHART_TEXT_CHARS:
        return collapsed[:MAX_CHART_TEXT_CHARS].rstrip()
    return collapsed


def _format_numeric_value(num: float) -> str:
    """Format a finite float cleanly for OOXML <c:numLit><c:v>."""
    if num == 0.0:
        return "0"
    if num.is_integer() and abs(num) < 1e15:
        return str(int(num))
    return f"{num:.12g}"


def _append_axis_title(axis_el: etree._Element, text: str) -> None:
    clean = _clean_chart_text(text)
    if not clean:
        return
    title = _sub(axis_el, NS_C, "title")
    tx = _sub(title, NS_C, "tx")
    rich = _sub(tx, NS_C, "rich")
    _sub(rich, NS_A, "bodyPr")
    _sub(rich, NS_A, "lstStyle")
    p = _sub(rich, NS_A, "p")
    p_pr = _sub(p, NS_A, "pPr")
    def_rpr = _sub(p_pr, NS_A, "defRPr", sz="1000", b="1")
    fill = _sub(def_rpr, NS_A, "solidFill")
    _sub(fill, NS_A, "srgbClr", val=_TEXT_HEX)
    _sub(def_rpr, NS_A, "latin", typeface="Arial")
    r = _sub(p, NS_A, "r")
    r_pr = _sub(r, NS_A, "rPr", lang="en-GB", sz="1000", b="1")
    r_fill = _sub(r_pr, NS_A, "solidFill")
    _sub(r_fill, NS_A, "srgbClr", val=_TEXT_HEX)
    _sub(r_pr, NS_A, "latin", typeface="Arial")
    t = _sub(r, NS_A, "t")
    t.text = clean
    _sub(title, NS_C, "overlay", val="0")


def _append_axis_sp_pr(axis_el: etree._Element, line_hex: str) -> None:
    sp_pr = _sub(axis_el, NS_C, "spPr")
    ln = _sub(sp_pr, NS_A, "ln", w="9525")
    fill = _sub(ln, NS_A, "solidFill")
    _sub(fill, NS_A, "srgbClr", val=line_hex)


def _append_series_cache(
    ser_el: etree._Element,
    categories: Sequence[str],
    values: Sequence[float],
) -> None:
    cat = _sub(ser_el, NS_C, "cat")
    str_lit = _sub(cat, NS_C, "strLit")
    _sub(str_lit, NS_C, "ptCount", val=str(len(categories)))
    for idx, label in enumerate(categories):
        pt = _sub(str_lit, NS_C, "pt", idx=str(idx))
        v = _sub(pt, NS_C, "v")
        v.text = label

    val = _sub(ser_el, NS_C, "val")
    num_lit = _sub(val, NS_C, "numLit")
    fmt = _sub(num_lit, NS_C, "formatCode")
    fmt.text = "General"
    _sub(num_lit, NS_C, "ptCount", val=str(len(values)))
    for idx, num in enumerate(values):
        pt = _sub(num_lit, NS_C, "pt", idx=str(idx))
        v = _sub(pt, NS_C, "v")
        v.text = _format_numeric_value(num)


def _append_dlbls(chart_el: etree._Element) -> None:
    dlbls = _sub(chart_el, NS_C, "dLbls")
    _sub(dlbls, NS_C, "showLegendKey", val="0")
    _sub(dlbls, NS_C, "showVal", val="0")
    _sub(dlbls, NS_C, "showCatName", val="0")
    _sub(dlbls, NS_C, "showSerName", val="0")
    _sub(dlbls, NS_C, "showPercent", val="0")
    _sub(dlbls, NS_C, "showBubbleSize", val="0")


def build_chart_xml(
    *,
    chart_type: ChartKind,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    x_label: str = "",
    y_label: str = "",
    chart_index: int = 1,
) -> bytes:
    """Build schema-valid OOXML 2006 ``chartN.xml`` bytes for ``column``, ``bar``, or ``line``."""
    if chart_type not in ("column", "bar", "line"):
        raise ValueError(f"Unsupported chart_type: {chart_type!r}")
    if (
        isinstance(chart_index, bool)
        or not isinstance(chart_index, int)
        or not (1 <= chart_index <= MAX_CHARTS_PER_DOC)
    ):
        raise ValueError(
            f"chart_index must be between 1 and {MAX_CHARTS_PER_DOC}, got {chart_index!r}"
        )
    if len(headers) < 2:
        raise ValueError(
            "Chart requires at least 2 headers (category + at least 1 numeric series)."
        )
    series_count = len(headers) - 1
    if series_count > MAX_CHART_SERIES:
        raise ValueError(f"Chart has {series_count} series; maximum allowed is {MAX_CHART_SERIES}.")
    if len(rows) < 2:
        raise ValueError("Chart requires at least 2 data rows.")
    if len(rows) > MAX_CHART_ROWS:
        raise ValueError(f"Chart has {len(rows)} rows; maximum allowed is {MAX_CHART_ROWS}.")

    series_names = [
        _clean_chart_text(str(h)) or f"Series {idx + 1}" for idx, h in enumerate(headers[1:])
    ]
    categories: list[str] = []
    series_values: list[list[float]] = [[] for _ in range(series_count)]

    for r_idx, row in enumerate(rows, start=1):
        if len(row) != len(headers):
            raise ValueError(f"Chart row {r_idx} has {len(row)} cells, expected {len(headers)}.")
        categories.append(_clean_chart_text(str(row[0])) or f"Item {r_idx}")
        for s_idx, raw_cell in enumerate(row[1:]):
            parsed = parse_chart_numeric_cell(str(raw_cell))
            if parsed is None:
                raise ValueError(
                    f"Chart row {r_idx} column {s_idx + 2} is not a finite number: {raw_cell!r}"
                )
            series_values[s_idx].append(parsed)

    cat_ax_id = _AX_ID_BASE + chart_index * 2 - 1
    val_ax_id = _AX_ID_BASE + chart_index * 2

    nsmap = {"c": NS_C, "a": NS_A, "r": NS_R}
    chart_space = etree.Element(_q(NS_C, "chartSpace"), nsmap=nsmap)
    _sub(chart_space, NS_C, "date1904", val="0")
    _sub(chart_space, NS_C, "lang", val="en-GB")
    _sub(chart_space, NS_C, "roundedCorners", val="0")

    chart = _sub(chart_space, NS_C, "chart")
    _sub(chart, NS_C, "autoTitleDeleted", val="1")

    plot_area = _sub(chart, NS_C, "plotArea")
    _sub(plot_area, NS_C, "layout")

    if chart_type in ("column", "bar"):
        bar_chart = _sub(plot_area, NS_C, "barChart")
        _sub(bar_chart, NS_C, "barDir", val="col" if chart_type == "column" else "bar")
        _sub(bar_chart, NS_C, "grouping", val="clustered")
        _sub(bar_chart, NS_C, "varyColors", val="0")
        for s_idx, s_name in enumerate(series_names):
            color = _ACADEMIC_PALETTE[s_idx % len(_ACADEMIC_PALETTE)]
            ser = _sub(bar_chart, NS_C, "ser")
            _sub(ser, NS_C, "idx", val=str(s_idx))
            _sub(ser, NS_C, "order", val=str(s_idx))
            tx = _sub(ser, NS_C, "tx")
            v = _sub(tx, NS_C, "v")
            v.text = s_name
            sp_pr = _sub(ser, NS_C, "spPr")
            solid = _sub(sp_pr, NS_A, "solidFill")
            _sub(solid, NS_A, "srgbClr", val=color)
            ln = _sub(sp_pr, NS_A, "ln")
            _sub(ln, NS_A, "noFill")
            _sub(ser, NS_C, "invertIfNegative", val="0")
            _append_series_cache(ser, categories, series_values[s_idx])
        _append_dlbls(bar_chart)
        _sub(bar_chart, NS_C, "gapWidth", val="150")
        _sub(bar_chart, NS_C, "axId", val=str(cat_ax_id))
        _sub(bar_chart, NS_C, "axId", val=str(val_ax_id))
    else:
        line_chart = _sub(plot_area, NS_C, "lineChart")
        _sub(line_chart, NS_C, "grouping", val="standard")
        _sub(line_chart, NS_C, "varyColors", val="0")
        for s_idx, s_name in enumerate(series_names):
            color = _ACADEMIC_PALETTE[s_idx % len(_ACADEMIC_PALETTE)]
            ser = _sub(line_chart, NS_C, "ser")
            _sub(ser, NS_C, "idx", val=str(s_idx))
            _sub(ser, NS_C, "order", val=str(s_idx))
            tx = _sub(ser, NS_C, "tx")
            v = _sub(tx, NS_C, "v")
            v.text = s_name
            sp_pr = _sub(ser, NS_C, "spPr")
            ln = _sub(sp_pr, NS_A, "ln", w="28575", cap="rnd")
            solid = _sub(ln, NS_A, "solidFill")
            _sub(solid, NS_A, "srgbClr", val=color)
            marker = _sub(ser, NS_C, "marker")
            _sub(marker, NS_C, "symbol", val="circle")
            _sub(marker, NS_C, "size", val="5")
            m_sp_pr = _sub(marker, NS_C, "spPr")
            m_fill = _sub(m_sp_pr, NS_A, "solidFill")
            _sub(m_fill, NS_A, "srgbClr", val=color)
            m_ln = _sub(m_sp_pr, NS_A, "ln")
            m_ln_fill = _sub(m_ln, NS_A, "solidFill")
            _sub(m_ln_fill, NS_A, "srgbClr", val=color)
            _append_series_cache(ser, categories, series_values[s_idx])
            _sub(ser, NS_C, "smooth", val="0")
        _append_dlbls(line_chart)
        _sub(line_chart, NS_C, "marker", val="1")
        _sub(line_chart, NS_C, "smooth", val="0")
        _sub(line_chart, NS_C, "axId", val=str(cat_ax_id))
        _sub(line_chart, NS_C, "axId", val=str(val_ax_id))

    cat_pos = "l" if chart_type == "bar" else "b"
    val_pos = "b" if chart_type == "bar" else "l"

    # Category axis (strict ECMA-376 EG_AxShared + CT_CatAx element order).
    cat_ax = _sub(plot_area, NS_C, "catAx")
    _sub(cat_ax, NS_C, "axId", val=str(cat_ax_id))
    cat_scaling = _sub(cat_ax, NS_C, "scaling")
    _sub(cat_scaling, NS_C, "orientation", val="minMax")
    _sub(cat_ax, NS_C, "delete", val="0")
    _sub(cat_ax, NS_C, "axPos", val=cat_pos)
    _append_axis_title(cat_ax, x_label)
    _sub(cat_ax, NS_C, "majorTickMark", val="none")
    _sub(cat_ax, NS_C, "minorTickMark", val="none")
    _sub(cat_ax, NS_C, "tickLblPos", val="nextTo")
    _append_axis_sp_pr(cat_ax, _AXIS_LINE_HEX)
    _sub(cat_ax, NS_C, "crossAx", val=str(val_ax_id))
    _sub(cat_ax, NS_C, "crosses", val="autoZero")
    _sub(cat_ax, NS_C, "auto", val="1")
    _sub(cat_ax, NS_C, "lblAlgn", val="ctr")
    _sub(cat_ax, NS_C, "lblOffset", val="100")

    # Value axis (strict ECMA-376 EG_AxShared + CT_ValAx element order).
    val_ax = _sub(plot_area, NS_C, "valAx")
    _sub(val_ax, NS_C, "axId", val=str(val_ax_id))
    val_scaling = _sub(val_ax, NS_C, "scaling")
    _sub(val_scaling, NS_C, "orientation", val="minMax")
    _sub(val_ax, NS_C, "delete", val="0")
    _sub(val_ax, NS_C, "axPos", val=val_pos)
    grid = _sub(val_ax, NS_C, "majorGridlines")
    _append_axis_sp_pr(grid, _GRIDLINE_HEX)
    _append_axis_title(val_ax, y_label)
    _sub(val_ax, NS_C, "numFmt", formatCode="General", sourceLinked="1")
    _sub(val_ax, NS_C, "majorTickMark", val="none")
    _sub(val_ax, NS_C, "minorTickMark", val="none")
    _sub(val_ax, NS_C, "tickLblPos", val="nextTo")
    _append_axis_sp_pr(val_ax, _AXIS_LINE_HEX)
    _sub(val_ax, NS_C, "crossAx", val=str(cat_ax_id))
    _sub(val_ax, NS_C, "crosses", val="autoZero")
    _sub(val_ax, NS_C, "crossBetween", val="between")

    if series_count >= 2:
        legend = _sub(chart, NS_C, "legend")
        _sub(legend, NS_C, "legendPos", val="b")
        _sub(legend, NS_C, "overlay", val="0")

    _sub(chart, NS_C, "plotVisOnly", val="1")
    _sub(chart, NS_C, "dispBlanksAs", val="gap")

    tx_pr = _sub(chart_space, NS_C, "txPr")
    _sub(tx_pr, NS_A, "bodyPr")
    _sub(tx_pr, NS_A, "lstStyle")
    p = _sub(tx_pr, NS_A, "p")
    p_pr = _sub(p, NS_A, "pPr")
    def_rpr = _sub(p_pr, NS_A, "defRPr", sz="900")
    fill = _sub(def_rpr, NS_A, "solidFill")
    _sub(fill, NS_A, "srgbClr", val=_TEXT_HEX)
    _sub(def_rpr, NS_A, "latin", typeface="Arial")
    _sub(p, NS_A, "endParaRPr", lang="en-GB")

    return etree.tostring(
        chart_space,
        xml_declaration=True,
        encoding="UTF-8",
        standalone=True,
    )


@dataclass
class ChartEmbedState:
    """Monotonic chart index and ``wp:docPr`` ID allocator for one Word document."""

    chart_index: int = 0
    next_doc_pr_id: int = 0

    def allocate_chart_index(self) -> int:
        next_idx = self.chart_index + 1
        if not (1 <= next_idx <= MAX_CHARTS_PER_DOC):
            raise ValueError(
                f"chart_index must be between 1 and {MAX_CHARTS_PER_DOC}, got {next_idx}"
            )
        self.chart_index = next_idx
        return self.chart_index

    def allocate_doc_pr_id(self, document: DocumentType) -> int:
        part_next = int(document.part.next_id)
        if self.next_doc_pr_id < part_next:
            self.next_doc_pr_id = part_next
        allocated = self.next_doc_pr_id
        if not (1 <= allocated <= _MAX_DOC_PR_ID):
            raise ValueError(f"wp:docPr id must be between 1 and {_MAX_DOC_PR_ID}, got {allocated}")
        self.next_doc_pr_id += 1
        return allocated


def _build_chart_drawing(
    *,
    rel_id: str,
    doc_pr_id: int,
    chart_index: int,
    alt_text: str,
    width_emu: int = _DEFAULT_WIDTH_EMU,
    height_emu: int = _DEFAULT_HEIGHT_EMU,
) -> etree._Element:
    drawing = etree.Element(_q(NS_W, "drawing"), nsmap={"w": NS_W, "wp": NS_WP})
    inline = _sub(
        drawing,
        NS_WP,
        "inline",
        distT="0",
        distB="0",
        distL="0",
        distR="0",
    )
    _sub(inline, NS_WP, "extent", cx=str(width_emu), cy=str(height_emu))
    _sub(inline, NS_WP, "effectExtent", l="0", t="0", r="0", b="0")
    clean_alt = _clean_chart_text(alt_text) or f"Chart {chart_index}"
    _sub(
        inline,
        NS_WP,
        "docPr",
        id=str(doc_pr_id),
        name=f"Chart {chart_index}",
        descr=clean_alt,
    )
    _sub(inline, NS_WP, "cNvGraphicFramePr")
    graphic = etree.SubElement(inline, _q(NS_A, "graphic"), nsmap={"a": NS_A})
    graphic_data = _sub(
        graphic,
        NS_A,
        "graphicData",
        uri=NS_C,
    )
    etree.SubElement(
        graphic_data,
        _q(NS_C, "chart"),
        {_q(NS_R, "id"): rel_id},
        nsmap={"c": NS_C, "r": NS_R},
    )
    return drawing


def add_native_chart(
    document: DocumentType,
    *,
    chart_type: ChartKind,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    x_label: str = "",
    y_label: str = "",
    alt_text: str = "",
    state: ChartEmbedState | None = None,
) -> int:
    """Attach a native editable OOXML chart part and append its inline ``<w:drawing>`` paragraph."""
    embed_state = state if state is not None else ChartEmbedState()
    chart_index = embed_state.allocate_chart_index()
    chart_xml = build_chart_xml(
        chart_type=chart_type,
        headers=headers,
        rows=rows,
        x_label=x_label,
        y_label=y_label,
        chart_index=chart_index,
    )
    chart_part = Part(
        PackURI(f"/word/charts/chart{chart_index}.xml"),
        opc_const.CONTENT_TYPE.DML_CHART,
        blob=chart_xml,
        package=document.part.package,
    )
    rel_id = document.part.relate_to(chart_part, opc_const.RELATIONSHIP_TYPE.CHART)
    doc_pr_id = embed_state.allocate_doc_pr_id(document)
    fallback_doc_pr_id = embed_state.allocate_doc_pr_id(document)
    pic_cnv_id = embed_state.allocate_doc_pr_id(document)
    clean_alt = _clean_chart_text(alt_text) or f"Chart {chart_index}"
    drawing = _build_chart_drawing(
        rel_id=rel_id,
        doc_pr_id=doc_pr_id,
        chart_index=chart_index,
        alt_text=clean_alt,
    )
    png_bytes = render_chart_png(
        chart_type=chart_type,
        headers=headers,
        rows=rows,
    )
    alt_content = wrap_chart_with_fallback(
        document,
        choice_drawing=drawing,
        png_bytes=png_bytes,
        chart_index=chart_index,
        fallback_doc_pr_id=fallback_doc_pr_id,
        pic_cnv_id=pic_cnv_id,
        alt_text=clean_alt,
        width_emu=_DEFAULT_WIDTH_EMU,
        height_emu=_DEFAULT_HEIGHT_EMU,
    )
    para = document.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    para.add_run()._r.append(alt_content)
    return chart_index
