"""Local photo preparation and safety checks (`essay-writer --read-photo`)."""

from __future__ import annotations

import json
import struct
import zlib

import pytest

from essay_writer.brief.vision import PHOTO_PROMPT, SOURCE, prepare_photo
from essay_writer.server import main as server_main

BANNED = ("OCR", "ocr", "mid office", "mid-office", "EQR", "vision", "Grok", "Cursor")


def _chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def _png(width: int = 1, height: int = 1) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = b"".join(b"\x00" + (b"\xff\x00\x00" * width) for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(rows))
        + _chunk(b"IEND", b"")
    )


def _jpeg(width: int = 1, height: int = 1) -> bytes:
    body = struct.pack(">BHHB", 8, height, width, 1) + bytes([1, 0x11, 0])
    sof = b"\xff\xc0" + struct.pack(">H", len(body) + 2) + body
    return b"\xff\xd8" + sof + b"\xff\xd9"


def _gif(width: int = 1, height: int = 1) -> bytes:
    return b"GIF89a" + struct.pack("<HHBBB", width, height, 0, 0, 0)


def _webp(width: int = 1, height: int = 1) -> bytes:
    vp8_payload = b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", width, height)
    vp8_chunk = b"VP8 " + struct.pack("<I", len(vp8_payload)) + vp8_payload
    return b"RIFF" + struct.pack("<I", 4 + len(vp8_chunk)) + b"WEBP" + vp8_chunk


def _png_header_only(width: int, height: int) -> bytes:
    """Compact valid-header PNG with arbitrary IHDR dimensions (<2 KB on disk)."""
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
        + _chunk(b"IEND", b"")
    )


def _quiet(body: dict) -> None:
    for key in ("next", "reason"):
        text = body.get(key)
        if not isinstance(text, str):
            continue
        for banned in BANNED:
            assert banned not in text


def test_empty_and_bad_photos_are_refused(tmp_path):
    empty_path = tmp_path / "blank.png"
    empty_path.write_bytes(b"")
    empty = prepare_photo(empty_path)
    assert empty["ok"] is False
    assert "empty" in empty["reason"]
    _quiet(empty)

    zero_path = tmp_path / "zero.png"
    zero_path.write_bytes(_png(width=0, height=1))
    zero = prepare_photo(zero_path)
    assert zero["ok"] is False
    assert "empty" in zero["reason"]

    bad_path = tmp_path / "notes.png"
    bad_path.write_bytes(b"this is not a photo")
    bad = prepare_photo(bad_path)
    assert bad["ok"] is False
    assert "isn't a photo" in bad["reason"]
    _quiet(bad)

    torn_path = tmp_path / "torn.png"
    torn_path.write_bytes(b"\x89PNG\r\n\x1a\n")
    torn = prepare_photo(torn_path)
    assert torn["ok"] is False
    assert "damaged" in torn["reason"]

    heic_path = tmp_path / "scan.heic"
    heic_path.write_bytes(b"not-really-heic")
    heic = prepare_photo(heic_path)
    assert heic["ok"] is False


def test_build_photo_vision_is_the_shared_helper(tmp_path, capsys):
    photo = tmp_path / "brief.jpg"
    photo.write_bytes(_jpeg())
    payload = prepare_photo(photo)
    assert payload["ok"] is True
    assert payload["source"] == SOURCE
    assert payload["media_type"] == "image/jpeg"
    assert payload["prompt"] == PHOTO_PROMPT

    png = tmp_path / "brief.png"
    png.write_bytes(_png())
    assert prepare_photo(png)["media_type"] == "image/png"

    gif = tmp_path / "notes.gif"
    gif.write_bytes(_gif())
    assert prepare_photo(gif)["media_type"] == "image/gif"
    webp = tmp_path / "shot.webp"
    webp.write_bytes(_webp())
    assert prepare_photo(webp)["ok"] is True
    assert prepare_photo(tmp_path / "empty.gif")["ok"] is False
    (tmp_path / "empty.gif").write_bytes(_gif(0, 0))
    assert "empty" in prepare_photo(tmp_path / "empty.gif")["reason"]
    assert "isn't there" in prepare_photo(tmp_path / "missing.png")["reason"]

    server_main(["--read-photo", str(photo)])
    printed = json.loads(capsys.readouterr().out)
    assert printed == payload

    with pytest.raises(SystemExit) as caught:
        server_main(["--read-photo", str(tmp_path / "missing.png")])
    assert caught.value.code == 1
    refused = json.loads(capsys.readouterr().out)
    assert refused["ok"] is False
    assert refused["source"] == SOURCE


def test_prepare_photo_refuses_pixel_bombs_and_symlinks(tmp_path):
    """Oversized image dimensions (65535x65535 PNG, >40Mpx, >10k side) and symlinks are refused."""
    bomb_png = tmp_path / "bomb.png"
    bomb_png.write_bytes(_png_header_only(65535, 65535))
    assert bomb_png.stat().st_size < 2048
    bomb_res = prepare_photo(bomb_png)
    assert bomb_res["ok"] is False, bomb_res
    assert "show_image" not in bomb_res
    assert "too large" in str(bomb_res["reason"]).casefold()

    wide_px = tmp_path / "pixels.png"
    wide_px.write_bytes(_png_header_only(8000, 8000))
    px_res = prepare_photo(wide_px)
    assert px_res["ok"] is False, px_res
    assert "too large" in str(px_res["reason"]).casefold()

    tall_jpg = tmp_path / "tall.jpg"
    tall_jpg.write_bytes(_jpeg(12000, 100))
    jpg_res = prepare_photo(tall_jpg)
    assert jpg_res["ok"] is False, jpg_res
    assert "too large" in str(jpg_res["reason"]).casefold()

    wide_gif = tmp_path / "wide.gif"
    wide_gif.write_bytes(_gif(12000, 100))
    gif_res = prepare_photo(wide_gif)
    assert gif_res["ok"] is False, gif_res

    ok_png = tmp_path / "ok.png"
    ok_png.write_bytes(_png_header_only(4000, 3000))
    ok_res = prepare_photo(ok_png)
    assert ok_res["ok"] is True, ok_res

    link_png = tmp_path / "linked.png"
    link_png.symlink_to(ok_png)
    link_res = prepare_photo(link_png)
    assert link_res["ok"] is False, link_res
    assert "show_image" not in link_res
