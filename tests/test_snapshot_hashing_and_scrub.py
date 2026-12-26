"""Regression tests for fail-closed snapshot hashing, nofollow/FIFO guards, and MCP scrubbing."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from essay_writer.mcp.common import make_result
from essay_writer.mcp.tx_snapshots import (
    _sha256_file_bytes,
    _tree_digest_entries,
    module_delete_snapshot_sha256,
)
from essay_writer.store.sequence_db import SequenceStore


def test_sha256_file_bytes_refuses_symlink_and_fifo(tmp_path: Path) -> None:
    """_sha256_file_bytes rejects symlinks (O_NOFOLLOW) and FIFOs immediately (O_NONBLOCK)."""
    real_file = tmp_path / "real.bin"
    real_file.write_bytes(b"hello")
    sym_file = tmp_path / "link.bin"
    sym_file.symlink_to(real_file)
    with pytest.raises(OSError):
        _sha256_file_bytes(sym_file)

    if not hasattr(os, "mkfifo"):
        pytest.skip("os.mkfifo unavailable on this platform")
    fifo_path = tmp_path / "pipe.bin"
    os.mkfifo(fifo_path)
    with pytest.raises(OSError, match="non-regular"):
        _sha256_file_bytes(fifo_path)


def test_tree_digest_entries_fails_closed_on_walk_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_tree_digest_entries propagates os.walk directory errors instead of skipping them."""
    tree_root = tmp_path / "tree"
    tree_root.mkdir()
    walk_err = PermissionError("cannot read directory")

    def _failing_walk(top, *, followlinks=False, onerror=None):
        assert followlinks is False
        assert onerror is not None
        onerror(walk_err)
        return iter(())

    monkeypatch.setattr(os, "walk", _failing_walk)
    with pytest.raises(OSError, match="cannot read directory"):
        _tree_digest_entries(tree_root, tmp_path)


def test_module_delete_snapshot_refuses_toctou_wal_symlink(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inner tx_snapshots WAL-symlink guard fails closed if sequence.db-wal becomes a symlink mid-snapshot."""
    del workspace
    mod = "SNAP6218"
    seq = f"{mod}-1"
    store = SequenceStore(seq)
    store.initialize()
    wal_target = tmp_path / "outside.wal"
    wal_target.write_bytes(b"fake-wal")
    wal_path = store.db_path.with_name(f"{store.db_path.name}-wal")

    orig_load = SequenceStore.load_latest_manuscript

    def _plant_wal_symlink(self: SequenceStore):
        result = orig_load(self)
        if not wal_path.exists() and not wal_path.is_symlink():
            wal_path.symlink_to(wal_target)
        return result

    monkeypatch.setattr(SequenceStore, "load_latest_manuscript", _plant_wal_symlink)
    with pytest.raises(OSError, match="Refusing to snapshot symlinked WAL file"):
        module_delete_snapshot_sha256(mod)


def test_make_result_strips_internal_preview_fp_recursively() -> None:
    """make_result strips internal_preview_fp and previewFingerprint from structuredContent and JSON text."""
    result = make_result(
        tool="essay_project",
        action="delete",
        ok=True,
        summary="Preview ready.",
        data={
            "internal_preview_fp": "top-secret-fp",
            "previewFingerprint": "legacy-secret-fp",
            "nested": {
                "keep": "visible",
                "internal_preview_fp": "nested-secret-fp",
                "items": [{"internal_preview_fp": "list-secret-fp", "ok": True}],
            },
        },
        extra={"internal_preview_fp": "extra-secret-fp"},
    )
    assert result.structured_content is not None
    assert "internal_preview_fp" not in str(result.structured_content)
    assert "top-secret-fp" not in str(result.structured_content)
    assert "nested-secret-fp" not in str(result.structured_content)
    assert "list-secret-fp" not in str(result.structured_content)
    assert "extra-secret-fp" not in str(result.structured_content)
    assert "previewFingerprint" not in str(result.structured_content)
    assert result.structured_content["data"]["nested"]["keep"] == "visible"
    assert result.structured_content["data"]["nested"]["items"] == [{"ok": True}]
    json_text = result.content[1].text
    assert isinstance(json_text, str)
    assert "internal_preview_fp" not in json_text
    assert "top-secret-fp" not in json_text
    assert "previewFingerprint" not in json_text
