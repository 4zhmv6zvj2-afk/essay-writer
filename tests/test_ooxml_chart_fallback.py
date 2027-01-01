"""Tests for OOXML ``<mc:AlternateContent>`` chart fallback and stdlib PNG rasterizer."""

from __future__ import annotations

import io
import struct
import time
import xml.etree.ElementTree as stdlib_et
import zipfile
import zlib
from pathlib import Path

import pytest
from docx import Document
from lxml import etree
from openxml_audit import OpenXmlValidator

from essay_writer.word.docx_primitives import drop_stale_styles_with_effects
from essay_writer.word.ooxml_chart_fallback import NS_C14, NS_MC, NS_PIC, render_chart_png
from essay_writer.word.ooxml_charts import (
    NS_A,
    NS_C,
    NS_R,
    NS_WP,
    ChartEmbedState,
    add_native_chart,
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"


def _decode_rgb_png(data: bytes) -> tuple[int, int, bytes]:
    """Independently verify PNG structure, chunk CRCs, and return ``(w, h, rgb_bytes)``."""
    assert data.startswith(_PNG_SIGNATURE), "missing PNG signature"
    pos = len(_PNG_SIGNATURE)
    width = 0
    height = 0
    idat_parts: list[bytes] = []
    seen_ihdr = False
    seen_iend = False

    while pos < len(data):
        assert pos + 8 <= len(data), "truncated PNG chunk header"
        length, chunk_type = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        assert pos + length + 4 <= len(data), f"truncated PNG chunk {chunk_type!r}"
        payload = data[pos : pos + length]
        pos += length
        (stored_crc,) = struct.unpack(">I", data[pos : pos + 4])
        pos += 4
        expected_crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
        assert stored_crc == expected_crc, f"CRC mismatch on chunk {chunk_type!r}"

        if chunk_type == b"IHDR":
            seen_ihdr = True
            width, height, bit_depth, color_type, comp, flt, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            assert bit_depth == 8
            assert color_type == 2
            assert comp == 0
            assert flt == 0
            assert interlace == 0
        elif chunk_type == b"IDAT":
            idat_parts.append(payload)
        elif chunk_type == b"IEND":
            seen_iend = True
            assert length == 0

    assert seen_ihdr, "missing IHDR chunk"
    assert seen_iend, "missing IEND chunk"
    assert pos == len(data), "trailing bytes after IEND"
    assert width > 0 and height > 0
    assert len(idat_parts) >= 1

    raw = zlib.decompress(b"".join(idat_parts))
    stride = width * 3
    expected_len = height * (1 + stride)
    assert len(raw) == expected_len

    rgb = bytearray()
    for row_idx in range(height):
        offset = row_idx * (1 + stride)
        assert raw[offset] == 0, "expected uncompressed scanline filter byte 0"
        rgb.extend(raw[offset + 1 : offset + 1 + stride])
    return width, height, bytes(rgb)


def _unique_rgb_pixels(rgb: bytes) -> set[tuple[int, int, int]]:
    assert len(rgb) >= 3 and len(rgb) % 3 == 0
    return {(rgb[i], rgb[i + 1], rgb[i + 2]) for i in range(0, len(rgb), 3)}


def _assert_strict_xml(xml_bytes: bytes) -> None:
    strict_parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
    lxml_root = etree.fromstring(xml_bytes, parser=strict_parser)
    stdlib_root = stdlib_et.fromstring(  # noqa: S314 - locally generated OOXML verified entity-free above
        xml_bytes
    )
    assert lxml_root.tag == stdlib_root.tag
    assert bool(lxml_root.tag)


class TestChartAlternateContentFallback:
    @pytest.mark.parametrize("chart_type", ("column", "bar", "line"))
    def test_add_native_chart_emits_mc_alternate_content_and_passes_validators(
        self, tmp_path: Path, chart_type: str
    ) -> None:
        doc = Document()
        state = ChartEmbedState()
        idx = add_native_chart(
            doc,
            chart_type=chart_type,
            headers=["City", "Before (%)", "After (%)"],
            rows=[["Cardiff", "14%", "21%"], ["Bristol", "19%", "26%"], ["Swansea", "11%", "18%"]],
            x_label="City",
            y_label="Bus share (%)",
            alt_text="Bus share comparison",
            state=state,
        )
        assert idx == 1

        out = tmp_path / f"fallback-{chart_type}.docx"
        drop_stale_styles_with_effects(doc)
        doc.save(str(out))

        validation = OpenXmlValidator().validate(str(out))
        assert validation.is_valid, [str(err) for err in validation.errors]
        assert validation.errors == []

        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
            assert "word/charts/chart1.xml" in names
            assert "word/media/chart1_fallback.png" in names

            doc_xml = zf.read("word/document.xml")
            chart_xml = zf.read("word/charts/chart1.xml")
            rels_xml = zf.read("word/_rels/document.xml.rels")
            ct_xml = zf.read("[Content_Types].xml")
            png_bytes = zf.read("word/media/chart1_fallback.png")

        for xml_blob in (doc_xml, chart_xml, rels_xml, ct_xml):
            _assert_strict_xml(xml_blob)

        ct_root = etree.fromstring(ct_xml)
        png_defaults = [
            el.get("ContentType")
            for el in ct_root.iter(f"{{{_NS_CT}}}Default")
            if (el.get("Extension") or "").lower() == "png"
        ]
        assert "image/png" in png_defaults

        root = etree.fromstring(doc_xml)
        alt_nodes = list(root.iter(f"{{{NS_MC}}}AlternateContent"))
        assert len(alt_nodes) == 1
        alt_node = alt_nodes[0]
        assert alt_node.nsmap.get("mc") == NS_MC
        assert alt_node.nsmap.get("c14") == NS_C14

        choice = alt_node.find(f"{{{NS_MC}}}Choice")
        fallback = alt_node.find(f"{{{NS_MC}}}Fallback")
        assert choice is not None
        assert fallback is not None
        assert choice.get("Requires") == "c14"

        choice_charts = list(choice.iter(f"{{{NS_C}}}chart"))
        assert len(choice_charts) == 1
        chart_rid = choice_charts[0].get(f"{{{NS_R}}}id")
        assert chart_rid

        fallback_pics = list(fallback.iter(f"{{{NS_PIC}}}pic"))
        assert len(fallback_pics) == 1
        fallback_blips = list(fallback.iter(f"{{{NS_A}}}blip"))
        assert len(fallback_blips) == 1
        img_rid = fallback_blips[0].get(f"{{{NS_R}}}embed")
        assert img_rid
        assert img_rid != chart_rid

        rels_root = etree.fromstring(rels_xml)
        rel_targets = {
            el.get("Id"): el.get("Target") for el in rels_root.iter(f"{{{_NS_REL}}}Relationship")
        }
        assert rel_targets.get(chart_rid) == "charts/chart1.xml"
        assert rel_targets.get(img_rid) == "media/chart1_fallback.png"

        choice_doc_prs = [el.get("id") for el in choice.iter(f"{{{NS_WP}}}docPr")]
        fallback_doc_prs = [el.get("id") for el in fallback.iter(f"{{{NS_WP}}}docPr")]
        pic_cnv_prs = [el.get("id") for el in fallback.iter(f"{{{NS_PIC}}}cNvPr")]
        assert len(choice_doc_prs) == 1
        assert len(fallback_doc_prs) == 1
        assert len(pic_cnv_prs) == 1
        all_ids = [choice_doc_prs[0], fallback_doc_prs[0], pic_cnv_prs[0]]
        assert len(set(all_ids)) == 3

        width, height, rgb = _decode_rgb_png(png_bytes)
        assert width == 600 and height == 360
        colors = _unique_rgb_pixels(rgb)
        assert (255, 255, 255) in colors
        assert (0x2B, 0x4C, 0x7E) in colors
        assert (0x4D, 0x8B, 0x8C) in colors

    def test_multiple_charts_have_distinct_media_parts_and_unique_ids(self, tmp_path: Path) -> None:
        doc = Document()
        state = ChartEmbedState()
        idx1 = add_native_chart(
            doc,
            chart_type="column",
            headers=["City", "Score"],
            rows=[["Cardiff", "10"], ["Bristol", "20"]],
            state=state,
        )
        idx2 = add_native_chart(
            doc,
            chart_type="line",
            headers=["Year", "Index"],
            rows=[["2021", "100"], ["2022", "115"], ["2023", "132"]],
            state=state,
        )
        assert (idx1, idx2) == (1, 2)

        buf = io.BytesIO()
        drop_stale_styles_with_effects(doc)
        doc.save(buf)
        out = tmp_path / "two-fallback-charts.docx"
        out.write_bytes(buf.getvalue())

        validation = OpenXmlValidator().validate(str(out))
        assert validation.is_valid, [str(err) for err in validation.errors]
        assert validation.errors == []

        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
            assert "word/media/chart1_fallback.png" in names
            assert "word/media/chart2_fallback.png" in names
            root = etree.fromstring(zf.read("word/document.xml"))

        doc_pr_ids = [el.get("id") for el in root.iter(f"{{{NS_WP}}}docPr")]
        pic_ids = [el.get("id") for el in root.iter(f"{{{NS_PIC}}}cNvPr")]
        assert len(doc_pr_ids) == 4
        assert len(pic_ids) == 2
        assert len(set(doc_pr_ids + pic_ids)) == 6


class TestStdlibPngChartRasterizer:
    def test_chart_types_produce_distinct_valid_pngs(self) -> None:
        headers = ["Category", "Series A", "Series B"]
        rows = [["Alpha", "15", "22"], ["Beta", "30", "18"], ["Gamma", "24", "35"]]
        rendered = {
            kind: render_chart_png(chart_type=kind, headers=headers, rows=rows)
            for kind in ("column", "bar", "line")
        }
        assert len(set(rendered.values())) == 3
        for png_bytes in rendered.values():
            w, h, rgb = _decode_rgb_png(png_bytes)
            assert (w, h) == (600, 360)
            colors = _unique_rgb_pixels(rgb)
            assert (0x2B, 0x4C, 0x7E) in colors
            assert (0x4D, 0x8B, 0x8C) in colors

    @pytest.mark.parametrize("chart_type", ("column", "bar", "line"))
    @pytest.mark.parametrize(
        ("case_name", "headers", "rows"),
        [
            (
                "all_zeros",
                ["Cat", "Val"],
                [["A", "0"], ["B", "0"], ["C", "0"]],
            ),
            (
                "all_negative",
                ["Cat", "Loss"],
                [["A", "-12.5"], ["B", "-40"], ["C", "-5.2"]],
            ),
            (
                "mixed_sign_multi_series",
                ["Quarter", "North", "South", "East", "West", "Central", "Extra"],
                [
                    ["Q1", "-15%", "20%", "0%", "12%", "-4%", "8%"],
                    ["Q2", "18%", "-10%", "25%", "-3%", "9%", "14%"],
                ],
            ),
            (
                "identical_positive_values",
                ["Item", "Constant"],
                [["One", "42"], ["Two", "42"], ["Three", "42"]],
            ),
        ],
    )
    def test_edge_case_datasets_render_without_error_and_non_uniform(
        self,
        chart_type: str,
        case_name: str,
        headers: list[str],
        rows: list[list[str]],
    ) -> None:
        png_bytes = render_chart_png(
            chart_type=chart_type,  # type: ignore[arg-type]
            headers=headers,
            rows=rows,
        )
        w, h, rgb = _decode_rgb_png(png_bytes)
        assert (w, h) == (600, 360), case_name
        colors = _unique_rgb_pixels(rgb)
        assert len(colors) >= 3, (case_name, colors)
        assert (255, 255, 255) in colors
        assert (0xB8, 0xB8, 0xB8) in colors

    def test_max_scale_chart_renders_fast_under_cpu_budget(self) -> None:
        headers = ["Row", *[f"S{i}" for i in range(1, 13)]]
        rows = [[f"R{r}", *[str((r * s) % 47 - 15) for s in range(1, 13)]] for r in range(1, 101)]
        t0 = time.process_time()
        png_bytes = render_chart_png(chart_type="column", headers=headers, rows=rows)
        elapsed = time.process_time() - t0
        assert elapsed < 2.0, f"PNG rendering took too long: {elapsed:.3f}s"
        w, h, rgb = _decode_rgb_png(png_bytes)
        assert (w, h) == (600, 360)
        assert len(_unique_rgb_pixels(rgb)) >= 6

    def test_render_chart_png_rejects_invalid_inputs(self) -> None:
        with pytest.raises(ValueError, match="chart_type"):
            render_chart_png(
                chart_type="pie",  # type: ignore[arg-type]
                headers=["A", "B"],
                rows=[["x", "1"], ["y", "2"]],
            )
        with pytest.raises(ValueError, match="headers"):
            render_chart_png(chart_type="column", headers=["OnlyCat"], rows=[["x"], ["y"]])
        with pytest.raises(ValueError, match="rows"):
            render_chart_png(chart_type="column", headers=["Cat", "Val"], rows=[["x", "1"]])
        with pytest.raises(ValueError, match="finite number"):
            render_chart_png(
                chart_type="line",
                headers=["Cat", "Val"],
                rows=[["x", "1"], ["y", "NaN"]],
            )
