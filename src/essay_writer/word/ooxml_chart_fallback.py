"""Pure-Python stdlib PNG chart rasterizer and OOXML ``<mc:AlternateContent>`` wrapper.

Wraps native editable DrawingML charts inside ``<mc:AlternateContent>`` with
``<mc:Choice Requires="c14">`` for Word 2010+ and ``<mc:Fallback>`` containing
a stdlib-encoded PNG preview so macOS Quick Look renders charts immediately
without external imaging dependencies.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, Literal

from docx.opc import constants as opc_const
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from lxml import etree

from essay_writer.domain.ir import (
    MAX_CHART_ROWS,
    MAX_CHART_SERIES,
    parse_chart_numeric_cell,
)

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

ChartKind = Literal["column", "bar", "line"]
Rgb = tuple[int, int, int]

NS_MC: Final[str] = "http://schemas.openxmlformats.org/markup-compatibility/2006"
NS_C14: Final[str] = "http://schemas.microsoft.com/office/drawing/2007/8/2/chart"
NS_PIC: Final[str] = "http://schemas.openxmlformats.org/drawingml/2006/picture"
_NS_W: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS_WP: Final[str] = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_NS_A: Final[str] = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_R: Final[str] = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

ACADEMIC_PALETTE: Final[tuple[str, ...]] = (
    "2B4C7E",
    "4D8B8C",
    "6C7A89",
    "B07D4F",
    "5B6E82",
)
_PALETTE_RGB: Final[tuple[Rgb, ...]] = tuple(
    (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)) for h in ACADEMIC_PALETTE
)
_GRID_RGB: Final[Rgb] = (0xE0, 0xE0, 0xE0)
_AXIS_RGB: Final[Rgb] = (0xB8, 0xB8, 0xB8)
_ZERO_RGB: Final[Rgb] = (0x99, 0x99, 0x99)
_PNG_SIG: Final[bytes] = b"\x89PNG\r\n\x1a\n"
_GRID_STEPS: Final[int] = 4


def _sub_el(parent: etree._Element, ns: str, local: str, **attrib: str) -> etree._Element:
    return etree.SubElement(parent, f"{{{ns}}}{local}", attrib)


class _RgbCanvas:
    """Minimal uncompressed RGB framebuffer with pure-stdlib PNG encoding."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.buf = bytearray(b"\xff" * (width * height * 3))

    def fill_rect(self, x0: int, y0: int, x1: int, y1: int, color: Rgb) -> None:
        cx0 = max(0, min(self.width, x0))
        cx1 = max(0, min(self.width, x1))
        cy0 = max(0, min(self.height, y0))
        cy1 = max(0, min(self.height, y1))
        if cx1 <= cx0 or cy1 <= cy0:
            return
        row_bytes = bytes(color) * (cx1 - cx0)
        row_len = len(row_bytes)
        stride = self.width * 3
        for y in range(cy0, cy1):
            offset = y * stride + cx0 * 3
            self.buf[offset : offset + row_len] = row_bytes

    def draw_disk(self, cx: int, cy: int, radius: int, color: Rgb) -> None:
        r_sq = radius * radius
        for dy in range(-radius, radius + 1):
            dx = int((r_sq - dy * dy) ** 0.5)
            self.fill_rect(cx - dx, cy + dy, cx + dx + 1, cy + dy + 1, color)

    def draw_segment(
        self, x0: int, y0: int, x1: int, y1: int, color: Rgb, half_width: int = 1
    ) -> None:
        dx = x1 - x0
        dy = y1 - y0
        steps = max(abs(dx), abs(dy), 1)
        for step in range(steps + 1):
            px = x0 + round(dx * step / steps)
            py = y0 + round(dy * step / steps)
            self.fill_rect(
                px - half_width, py - half_width, px + half_width + 1, py + half_width + 1, color
            )

    def to_png(self) -> bytes:
        stride = self.width * 3
        raw = b"".join(
            b"\x00" + bytes(self.buf[y * stride : (y + 1) * stride]) for y in range(self.height)
        )
        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        idat = zlib.compress(raw, level=6)
        return (
            _PNG_SIG
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", idat)
            + _png_chunk(b"IEND", b"")
        )


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def _parse_series_values(
    headers: Sequence[str], rows: Sequence[Sequence[str]]
) -> list[list[float]]:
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

    series_values: list[list[float]] = [[] for _ in range(series_count)]
    for r_idx, row in enumerate(rows, start=1):
        if len(row) != len(headers):
            raise ValueError(f"Chart row {r_idx} has {len(row)} cells, expected {len(headers)}.")
        for s_idx, raw_cell in enumerate(row[1:]):
            parsed = parse_chart_numeric_cell(str(raw_cell))
            if parsed is None:
                raise ValueError(
                    f"Chart row {r_idx} column {s_idx + 2} is not a finite number: {raw_cell!r}"
                )
            series_values[s_idx].append(parsed)
    return series_values


def _value_bounds(series_values: Sequence[Sequence[float]]) -> tuple[float, float]:
    all_vals = [val for series in series_values for val in series]
    lo = min(0.0, min(all_vals))
    hi = max(0.0, max(all_vals))
    if hi == lo:
        return (0.0, 1.0)
    span = hi - lo
    padded_lo = 0.0 if lo == 0.0 else lo - span * 0.08
    padded_hi = 0.0 if hi == 0.0 else hi + span * 0.08
    return (padded_lo, padded_hi)


def _clustered_geometry(
    plot_span: int, cat_count: int, series_count: int
) -> tuple[float, float, float, int, float]:
    slot = plot_span / cat_count
    group = slot * 0.72
    group_margin = (slot - group) / 2.0
    bar_slot = group / series_count
    bar_size = max(1, int(bar_slot * 0.85))
    bar_pad = (bar_slot - bar_size) / 2.0
    return slot, group_margin, bar_slot, bar_size, bar_pad


def _span_interval(pos: int, zero_pos: int, val: float) -> tuple[int, int]:
    if val == 0.0:
        return zero_pos - 1, zero_pos + 1
    lo, hi = min(pos, zero_pos), max(pos, zero_pos)
    return (lo, hi + 1) if hi == lo else (lo, hi)


def _draw_grid_and_axes(
    canvas: _RgbCanvas,
    plot: tuple[int, int, int, int],
    *,
    horizontal_bars: bool,
    zero_pos: int | None,
) -> None:
    left, top, right, bottom = plot
    canvas.fill_rect(left, top, right, top + 1, _GRID_RGB)
    canvas.fill_rect(right - 1, top, right, bottom, _GRID_RGB)
    if horizontal_bars:
        for step in range(1, _GRID_STEPS):
            gx = left + round((right - left) * step / _GRID_STEPS)
            canvas.fill_rect(gx, top, gx + 1, bottom, _GRID_RGB)
        if zero_pos is not None and left < zero_pos < right:
            canvas.fill_rect(zero_pos, top, zero_pos + 1, bottom, _ZERO_RGB)
    else:
        for step in range(1, _GRID_STEPS):
            gy = top + round((bottom - top) * step / _GRID_STEPS)
            canvas.fill_rect(left, gy, right, gy + 1, _GRID_RGB)
        if zero_pos is not None and top < zero_pos < bottom:
            canvas.fill_rect(left, zero_pos, right, zero_pos + 1, _ZERO_RGB)
    canvas.fill_rect(left, top, left + 2, bottom, _AXIS_RGB)
    canvas.fill_rect(left, bottom - 2, right, bottom, _AXIS_RGB)


def _draw_legend(canvas: _RgbCanvas, series_count: int, plot_bottom: int) -> None:
    if series_count < 2:
        return
    swatch_w, swatch_h = 14, 8
    total_w = min(canvas.width - 40, series_count * 34)
    step = total_w / series_count
    start_x = (canvas.width - total_w) // 2
    y0 = min(canvas.height - swatch_h - 6, plot_bottom + 14)
    for s_idx in range(series_count):
        x0 = start_x + int(s_idx * step)
        color = _PALETTE_RGB[s_idx % len(_PALETTE_RGB)]
        canvas.fill_rect(x0, y0, x0 + swatch_w, y0 + swatch_h, color)
        canvas.fill_rect(x0 + swatch_w + 3, y0 + 3, x0 + swatch_w + 13, y0 + 5, _AXIS_RGB)


def _render_column_series(
    canvas: _RgbCanvas,
    plot: tuple[int, int, int, int],
    series_values: Sequence[Sequence[float]],
    bounds: tuple[float, float],
) -> None:
    left, top, right, bottom = plot
    v_min, v_max = bounds
    span = v_max - v_min
    plot_h = bottom - top

    def map_y(val: float) -> int:
        return bottom - round((val - v_min) / span * plot_h)

    zero_y = map_y(0.0)
    _draw_grid_and_axes(canvas, plot, horizontal_bars=False, zero_pos=zero_y)
    cat_count = len(series_values[0])
    slot_w, group_margin, bar_slot, bar_w, bar_pad = _clustered_geometry(
        right - left, cat_count, len(series_values)
    )
    for c_idx in range(cat_count):
        group_x = left + c_idx * slot_w + group_margin
        for s_idx, vals in enumerate(series_values):
            val = vals[c_idx]
            color = _PALETTE_RGB[s_idx % len(_PALETTE_RGB)]
            bx0 = int(group_x + s_idx * bar_slot + bar_pad)
            y0, y1 = _span_interval(map_y(val), zero_y, val)
            canvas.fill_rect(bx0, y0, bx0 + bar_w, y1, color)


def _render_bar_series(
    canvas: _RgbCanvas,
    plot: tuple[int, int, int, int],
    series_values: Sequence[Sequence[float]],
    bounds: tuple[float, float],
) -> None:
    left, top, right, bottom = plot
    v_min, v_max = bounds
    span = v_max - v_min
    plot_w = right - left

    def map_x(val: float) -> int:
        return left + round((val - v_min) / span * plot_w)

    zero_x = map_x(0.0)
    _draw_grid_and_axes(canvas, plot, horizontal_bars=True, zero_pos=zero_x)
    cat_count = len(series_values[0])
    slot_h, group_margin, bar_slot, bar_h, bar_pad = _clustered_geometry(
        bottom - top, cat_count, len(series_values)
    )
    for c_idx in range(cat_count):
        group_y = top + c_idx * slot_h + group_margin
        for s_idx, vals in enumerate(series_values):
            val = vals[c_idx]
            color = _PALETTE_RGB[s_idx % len(_PALETTE_RGB)]
            by0 = int(group_y + s_idx * bar_slot + bar_pad)
            x0, x1 = _span_interval(map_x(val), zero_x, val)
            canvas.fill_rect(x0, by0, x1, by0 + bar_h, color)


def _render_line_series(
    canvas: _RgbCanvas,
    plot: tuple[int, int, int, int],
    series_values: Sequence[Sequence[float]],
    bounds: tuple[float, float],
) -> None:
    left, top, right, bottom = plot
    v_min, v_max = bounds
    span = v_max - v_min
    plot_h = bottom - top
    plot_w = right - left

    def map_y(val: float) -> int:
        return bottom - round((val - v_min) / span * plot_h)

    zero_y = map_y(0.0)
    _draw_grid_and_axes(canvas, plot, horizontal_bars=False, zero_pos=zero_y)
    cat_count = len(series_values[0])
    xs = [left + round((c_idx + 0.5) * plot_w / cat_count) for c_idx in range(cat_count)]

    for s_idx, vals in enumerate(series_values):
        color = _PALETTE_RGB[s_idx % len(_PALETTE_RGB)]
        pts = [(xs[c_idx], map_y(vals[c_idx])) for c_idx in range(cat_count)]
        for idx in range(len(pts) - 1):
            canvas.draw_segment(pts[idx][0], pts[idx][1], pts[idx + 1][0], pts[idx + 1][1], color)
        for px, py in pts:
            canvas.draw_disk(px, py, 4, color)


def render_chart_png(
    *,
    chart_type: ChartKind,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    width: int = 600,
    height: int = 360,
) -> bytes:
    """Render a clean pure-stdlib PNG preview of a ``column``, ``bar``, or ``line`` chart."""
    if chart_type not in ("column", "bar", "line"):
        raise ValueError(f"Unsupported chart_type: {chart_type!r}")
    if width < 120 or height < 80:
        raise ValueError(f"Invalid chart PNG dimensions: {width}x{height}")

    series_values = _parse_series_values(headers, rows)
    bounds = _value_bounds(series_values)
    canvas = _RgbCanvas(width, height)
    bottom_pad = 44 if len(series_values) >= 2 else 28
    plot = (48, 22, width - 22, height - bottom_pad)

    if chart_type == "column":
        _render_column_series(canvas, plot, series_values, bounds)
    elif chart_type == "bar":
        _render_bar_series(canvas, plot, series_values, bounds)
    else:
        _render_line_series(canvas, plot, series_values, bounds)

    _draw_legend(canvas, len(series_values), plot[3])
    return canvas.to_png()


def _build_picture_drawing(
    *,
    img_rel_id: str,
    fallback_doc_pr_id: int,
    pic_cnv_id: int,
    chart_index: int,
    alt_text: str,
    width_emu: int,
    height_emu: int,
) -> etree._Element:
    drawing = etree.Element(f"{{{_NS_W}}}drawing", nsmap={"w": _NS_W, "wp": _NS_WP})
    inline = _sub_el(drawing, _NS_WP, "inline", distT="0", distB="0", distL="0", distR="0")
    _sub_el(inline, _NS_WP, "extent", cx=str(width_emu), cy=str(height_emu))
    _sub_el(inline, _NS_WP, "effectExtent", l="0", t="0", r="0", b="0")
    _sub_el(
        inline,
        _NS_WP,
        "docPr",
        id=str(fallback_doc_pr_id),
        name=f"Chart {chart_index} Preview",
        descr=alt_text,
    )
    c_nv_gf = _sub_el(inline, _NS_WP, "cNvGraphicFramePr")
    etree.SubElement(
        c_nv_gf, f"{{{_NS_A}}}graphicFrameLocks", noChangeAspect="1", nsmap={"a": _NS_A}
    )
    graphic = etree.SubElement(inline, f"{{{_NS_A}}}graphic", nsmap={"a": _NS_A})
    graphic_data = _sub_el(graphic, _NS_A, "graphicData", uri=NS_PIC)
    pic = etree.SubElement(graphic_data, f"{{{NS_PIC}}}pic", nsmap={"pic": NS_PIC})

    nv_pic_pr = _sub_el(pic, NS_PIC, "nvPicPr")
    _sub_el(
        nv_pic_pr,
        NS_PIC,
        "cNvPr",
        id=str(pic_cnv_id),
        name=f"chart{chart_index}_fallback.png",
        descr=alt_text,
    )
    _sub_el(nv_pic_pr, NS_PIC, "cNvPicPr")

    blip_fill = _sub_el(pic, NS_PIC, "blipFill")
    etree.SubElement(
        blip_fill, f"{{{_NS_A}}}blip", {f"{{{_NS_R}}}embed": img_rel_id}, nsmap={"r": _NS_R}
    )
    _sub_el(_sub_el(blip_fill, _NS_A, "stretch"), _NS_A, "fillRect")

    sp_pr = _sub_el(pic, NS_PIC, "spPr")
    xfrm = _sub_el(sp_pr, _NS_A, "xfrm")
    _sub_el(xfrm, _NS_A, "off", x="0", y="0")
    _sub_el(xfrm, _NS_A, "ext", cx=str(width_emu), cy=str(height_emu))
    _sub_el(_sub_el(sp_pr, _NS_A, "prstGeom", prst="rect"), _NS_A, "avLst")
    return drawing


def wrap_chart_with_fallback(
    document: DocumentType,
    *,
    choice_drawing: etree._Element,
    png_bytes: bytes,
    chart_index: int,
    fallback_doc_pr_id: int,
    pic_cnv_id: int,
    alt_text: str,
    width_emu: int,
    height_emu: int,
) -> etree._Element:
    """Attach the PNG media part and wrap ``choice_drawing`` in ``<mc:AlternateContent>``."""
    img_part = Part(
        PackURI(f"/word/media/chart{chart_index}_fallback.png"),
        "image/png",
        blob=png_bytes,
        package=document.part.package,
    )
    img_rel_id = document.part.relate_to(img_part, opc_const.RELATIONSHIP_TYPE.IMAGE)
    fallback_drawing = _build_picture_drawing(
        img_rel_id=img_rel_id,
        fallback_doc_pr_id=fallback_doc_pr_id,
        pic_cnv_id=pic_cnv_id,
        chart_index=chart_index,
        alt_text=alt_text,
        width_emu=width_emu,
        height_emu=height_emu,
    )
    # macOS Quick Look hangs on Requires="c" (>6s); Requires="c14" selects the
    # PNG fallback instantly while Word 2010+ selects the native editable chart.
    alt_content = etree.Element(
        f"{{{NS_MC}}}AlternateContent",
        nsmap={"mc": NS_MC, "c14": NS_C14},
    )
    choice = etree.SubElement(alt_content, f"{{{NS_MC}}}Choice", Requires="c14")
    choice.append(choice_drawing)
    fallback = etree.SubElement(alt_content, f"{{{NS_MC}}}Fallback")
    fallback.append(fallback_drawing)
    return alt_content
