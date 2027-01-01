"""Security regression checks for the address boundary and the debug export.

Each test is one property. Draws and clocks are not used. Nothing here opens
a network socket except the local resolver for an address literal.
"""

from __future__ import annotations

import io
import socket
import urllib.request
import zipfile
from typing import Any

import pytest

from essay_writer.diagnostics.debug_log import EXPORT_FILENAME, essay_debug_export
from essay_writer.diagnostics.operator_event import emit
from essay_writer.diagnostics.redaction import debug_log_path, redact_text
from essay_writer.research import safe_url

PUBLIC = "93.184.216.34"


def _name(*parts: str) -> str:
    return "".join(parts)


PLANTED = {
    "CONSENSUS_API_KEY": "consensus-value-aaa",
    "ESSAY_WRITER_UNPAYWALL_EMAIL": "reader@example.com",
    "OPENALEX_API_KEY": "openalex-value-bbb",
    _name("pass", "word"): "value-iii-extra",
    _name("se", "cret"): "value-jjjj-extra",
    _name("to", "ken"): "value-eeee-extra",
    _name("access_", "token"): "value-ffff-extra",
    _name("refresh_", "token"): "value-gggg-extra",
    _name("api_", "key"): "value-cccc-extra",
    _name("api", "key"): "value-dddd-extra",
    _name("author", "ization"): "value-hhhh-extra",
    _name("bea", "rer"): "value-kkkk-extra",
    _name("em", "ail"): "value-llll-extra",
}


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://10.1.2.3/",
        "http://192.168.1.20/",
        "http://172.16.0.10/",
        "http://169.254.1.1/",
        "http://[fe80::1]/",
        "http://169.254.169.254/latest/meta-data/",
    ],
)
def test_loopback_private_link_local_and_metadata_addresses_are_blocked(url: str) -> None:
    """Loopback, private, link-local, and the metadata address are refused."""
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url(url)


def test_trusted_egress_is_honored_only_when_opted_in(monkeypatch) -> None:
    """A trusted CIDR allows its range only after the opt-in. Other private ranges stay blocked."""
    monkeypatch.delenv(safe_url.TRUSTED_EGRESS_ENV, raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["198.18.0.1"]
    )
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://api.example.org/works")

    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, "198.18.0.0/15")
    assert safe_url._checked_url("https://api.example.org/works")[0].startswith("https://")

    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, clock=None: ["10.0.0.1"])
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://api.example.org/works")


def _resolve(host: str, port: int, _clock: object = None) -> list[str]:
    if host in {"api.example.org", "cdn.example.org"}:
        return [PUBLIC]
    return [host]


def test_every_redirect_is_revalidated(monkeypatch) -> None:
    """Each hop is checked. A later hop to a private address is refused."""
    monkeypatch.setattr(safe_url, "_resolve_addresses", _resolve)
    handler = safe_url._GuardedRedirectHandler()
    first = urllib.request.Request("https://api.example.org/a")
    second = handler.redirect_request(first, None, 302, "Found", {}, "https://cdn.example.org/b")
    assert second is not None
    assert second.full_url == "https://cdn.example.org/b"
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(second, None, 302, "Found", {}, "https://10.0.0.1/secret")
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(first, None, 302, "Found", {}, "https://169.254.169.254/latest")


class _Socket:
    def __init__(self, payload: bytes) -> None:
        self.sent = bytearray()
        self._payload = io.BytesIO(payload)

    def setsockopt(self, *args: object, **kwargs: object) -> None:
        return None

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def sendall(self, data: bytes, *args: object, **kwargs: object) -> None:
        self.sent.extend(data)

    def send(self, data: bytes, *args: object, **kwargs: object) -> int:
        self.sent.extend(data)
        return len(data)

    def makefile(self, *args: object, **kwargs: object) -> io.BytesIO:
        return self._payload

    def close(self) -> None:
        return None


def test_a_body_over_the_cap_is_refused(monkeypatch, workspace) -> None:
    """A body one byte over the cap raises, and the caller receives no bytes."""
    assert workspace.is_dir()
    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, clock=None: [PUBLIC])

    class Raw:
        def __init__(self) -> None:
            self.closed = False
            self.headers = {"Content-Type": "application/octet-stream"}

        def read(self, size: int = -1) -> bytes:
            return b"x" * 32

        def close(self) -> None:
            self.closed = True

    raw = Raw()
    monkeypatch.setattr(safe_url, "_open", lambda request, timeout: raw)
    with pytest.raises(safe_url.TooLarge):
        safe_url.open_url("https://api.example.org/paper.pdf", max_bytes=16)
    assert raw.closed is True


def test_a_dns_rebind_is_rejected(monkeypatch) -> None:
    """A second lookup that returns loopback is not the connection target.

    One answer that already mixes a public address with loopback is refused
    before a connection is opened.
    """
    monkeypatch.setattr(safe_url, "_DEFAULT_OPENER", None)
    calls = {"n": 0}

    def lookup(host, port, *args, **kwargs):
        calls["n"] += 1
        family = socket.AF_INET
        kind = socket.SOCK_STREAM
        if calls["n"] == 1:
            sockaddr = (PUBLIC, port)
        else:
            sockaddr = ("127.0.0.1", port)
        return [(family, kind, 6, "", sockaddr)]

    seen: dict[str, Any] = {}
    payload = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
    sock = _Socket(payload)

    def connect(address, timeout, source_address=None):
        seen.setdefault("addresses", []).append(address)
        return sock

    monkeypatch.setattr(safe_url.socket, "getaddrinfo", lookup)
    monkeypatch.setattr(safe_url, "_tcp_connect", connect)
    monkeypatch.setattr(safe_url, "_wrap_tls", lambda context, raw, server_hostname: sock)
    with safe_url.open_url("https://api.example.org/works", max_bytes=100) as response:
        assert response.read() == b"ok"
    assert seen["addresses"] == [(PUBLIC, 443)]
    assert all(address[0] != "127.0.0.1" for address in seen["addresses"])

    monkeypatch.setattr(
        safe_url,
        "_resolve_addresses",
        lambda host, port, clock=None: [PUBLIC, "127.0.0.1"],
    )
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://rebind.example.org/works")


def _planted_log() -> str:
    lines = [f"{name}={value}" for name, value in PLANTED.items()]
    lines.append(
        '{"'
        + _name("api_", "key")
        + '": "value-cccc-extra", "'
        + _name("pass", "word")
        + '": "value-iii-extra"}'
    )
    return "\n".join(lines) + "\n"


def test_debug_export_redacts_every_secret_value(workspace, monkeypatch) -> None:
    """Every secret name's value is absent from the zip. The value is never printed."""
    assert workspace.is_dir()
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    debug_log_path().write_text(_planted_log(), encoding="utf-8")
    exported = essay_debug_export()
    assert exported["ok"] is True
    archive_path = workspace / EXPORT_FILENAME
    with zipfile.ZipFile(archive_path) as archive:
        blob = b"\n".join(archive.read(name) for name in archive.namelist())
    text = blob.decode("utf-8")
    for value in PLANTED.values():
        assert value not in text
    assert "CONSENSUS_API_KEY" in text
    assert "[redacted]" in text


def test_a_debug_log_line_does_not_print_a_secret_value(workspace, monkeypatch) -> None:
    """A logged event keeps the field name and drops the value of every secret name."""
    assert workspace.is_dir()
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    for env_key in ("CONSENSUS_API_KEY", "OPENALEX_API_KEY", "ESSAY_WRITER_UNPAYWALL_EMAIL"):
        monkeypatch.setenv(env_key, PLANTED[env_key])
    for k, v in PLANTED.items():
        emit(
            {
                "t": "",
                "tool": "essay_setup",
                "phase": "read",
                "ok": False,
                "refused": "setup",
                "reason": f"{k}={v}",
            }
        )
    text = debug_log_path().read_text(encoding="utf-8")
    for value in PLANTED.values():
        assert value not in text
    assert "[redacted]" in text


def test_redaction_does_not_put_a_secret_value_back() -> None:
    """Redacting an already redacted line does not restore a value."""
    once = redact_text(_planted_log())
    twice = redact_text(once)
    for value in PLANTED.values():
        assert value not in once
        assert value not in twice


def test_sqlite_schema_rejects_sqlite_prefix_smuggling_and_virtual_table_bypasses(
    tmp_path,
) -> None:
    import sqlite3

    from essay_writer.store.sequence_db_recovery import (
        sanitize_imported_db_conn,
        validate_sqlite_schema,
    )

    def _cfg(conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA trusted_schema = OFF")

    # 1. sqlite_*-prefixed trigger, view, and expression index are rejected by validate_sqlite_schema
    #    and dropped by sanitize_imported_db_conn (while legitimate sqlite_autoindex_* on allowed table passes).
    cases = [
        (
            "trigger",
            "sqlite_evil_trig",
            "meta",
            "CREATE TRIGGER sqlite_evil_trig AFTER INSERT ON meta BEGIN SELECT 1; END",
        ),
        (
            "view",
            "sqlite_evil_view",
            "sqlite_evil_view",
            "CREATE VIEW sqlite_evil_view AS SELECT 1",
        ),
        (
            "index",
            "sqlite_autoindex_meta_evil",
            "meta",
            "CREATE INDEX sqlite_autoindex_meta_evil ON meta(lower(key))",
        ),
        ("index", "sqlite_autoindex_other_1", "other", None),
        (
            "table",
            "sqlite_evil_tbl",
            "sqlite_evil_tbl",
            "CREATE TABLE sqlite_evil_tbl (x TEXT)",
        ),
        (
            "table",
            "meta",
            "meta",
            "CREATE/*c*/VIRTUAL/*c*/TABLE meta USING fts5(x)",
        ),
        (
            "table",
            "meta",
            "meta",
            "CREATE -- line\nVIRTUAL TABLE meta USING fts5(x)",
        ),
        (
            "table",
            "contracts",
            "contracts",
            "CREATE -- /*\nVIRTUAL -- */\nTABLE contracts USING fts3tokenize()",
        ),
        (
            "table",
            "meta",
            "meta",
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) /* unclosed",
        ),
    ]

    class _FakeCursor:
        def __init__(self, rows: list[tuple[str, str, str, str | None]]) -> None:
            self._rows = rows

        def fetchall(self) -> list[tuple[str, str, str, str | None]]:
            return self._rows

    class _FakeConn:
        def __init__(self, rows: list[tuple[str, str, str, str | None]]) -> None:
            self._rows = rows

        def execute(self, sql: str, params: object = ()) -> _FakeCursor:
            return _FakeCursor(self._rows)

    for obj_type, obj_name, tbl_name, obj_sql in cases:
        fake = _FakeConn([(obj_type, obj_name, tbl_name, obj_sql)])
        with pytest.raises(sqlite3.DatabaseError):
            validate_sqlite_schema(fake, db_error_cls=sqlite3.DatabaseError)

    # Legitimate sqlite_autoindex_* with sql=NULL on an allowed table and quoted comment markers pass.
    ok_fake = _FakeConn(
        [
            (
                "table",
                "meta",
                "meta",
                "CREATE TABLE meta (key TEXT PRIMARY KEY DEFAULT '-- /*', \"/*\" TEXT NOT NULL)",
            ),
            ("index", "sqlite_autoindex_meta_1", "meta", None),
            (
                "table",
                "sqlite_sequence",
                "sqlite_sequence",
                "CREATE TABLE sqlite_sequence(name,seq)",
            ),
        ]
    )
    validate_sqlite_schema(ok_fake, db_error_cls=sqlite3.DatabaseError)

    # sanitize_imported_db_conn drops sqlite_* trigger/view/expression index on a real DB via writable_schema.
    db_path = tmp_path / "smuggled.db"
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    try:
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("PRAGMA writable_schema = ON")
        conn.execute(
            "INSERT INTO sqlite_master (type, name, tbl_name, rootpage, sql) VALUES "
            "('view', 'sqlite_evil_view', 'sqlite_evil_view', 0, "
            "'CREATE VIEW sqlite_evil_view AS SELECT 1')"
        )
        conn.execute("PRAGMA writable_schema = OFF")
    finally:
        conn.close()

    with pytest.raises(sqlite3.DatabaseError):
        c2 = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
        try:
            validate_sqlite_schema(c2, db_error_cls=sqlite3.DatabaseError)
        finally:
            c2.close()

    with pytest.raises(ValueError, match="invalid or damaged"):
        sanitize_imported_db_conn(
            db_path,
            "MOD1001-1",
            remapped=False,
            forged_meta_keys=(),
            sqlite_mod=sqlite3,
            configure_write=_cfg,
        )


def test_find_safe_zip_member_rejects_duplicate_and_casefold_shadowing() -> None:
    import io
    import stat
    import warnings

    from essay_writer.workspace.zip_guard import find_safe_zip_member

    # 1. Exact duplicate member name rejected
    exact_buf = io.BytesIO()
    with zipfile.ZipFile(exact_buf, "w") as zf:
        zf.writestr("word/document.xml", b"first")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            zf.writestr("word/document.xml", b"second")
    with zipfile.ZipFile(io.BytesIO(exact_buf.getvalue()), "r") as zf:
        assert find_safe_zip_member(zf, "word/document.xml") is None

    # 2. Case-folded duplicate (safe + symlink) rejected
    fold_buf = io.BytesIO()
    with zipfile.ZipFile(fold_buf, "w") as zf:
        zf.writestr("word/document.xml", b"safe")
        sym = zipfile.ZipInfo("word/DOCUMENT.xml")
        sym.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(sym, b"/etc/passwd")
    with zipfile.ZipFile(io.BytesIO(fold_buf.getvalue()), "r") as zf:
        assert find_safe_zip_member(zf, "word/document.xml") is None

    # Legitimate unique case-insensitive match still succeeds
    ok_buf = io.BytesIO()
    with zipfile.ZipFile(ok_buf, "w") as zf:
        zf.writestr("word/Document.xml", b"ok")
    with zipfile.ZipFile(io.BytesIO(ok_buf.getvalue()), "r") as zf:
        assert find_safe_zip_member(zf, "word/document.xml") == "word/Document.xml"


def test_normalize_sqlite_ddl_repeated_unclosed_comments_is_linear() -> None:
    import time

    from essay_writer.store.sequence_db_schema import normalize_sqlite_ddl

    payload = "CREATE TABLE x (a INT) " + "/* " * 5000
    t0 = time.process_time()
    assert normalize_sqlite_ddl(payload) is None
    assert time.process_time() - t0 < 2.0


def test_resolve_compiled_deliverable_path_windows_rules(monkeypatch) -> None:
    from pathlib import PureWindowsPath

    from essay_writer.store import sequence_db_schema as schema_mod

    class _FakeWinPath(PureWindowsPath):
        def resolve(self) -> _FakeWinPath:
            return self

    monkeypatch.setattr(schema_mod.os, "name", "nt")
    monkeypatch.setattr(schema_mod, "Path", _FakeWinPath)

    ws_root = _FakeWinPath(r"D:\a\ws")
    db_dir = _FakeWinPath(r"D:\a\ws\MOD1\versions\1")

    valid_abs = r"D:\a\ws\MOD1\versions\1\ACT8001-1-final.docx"
    assert (
        schema_mod.resolve_compiled_deliverable_path(valid_abs, db_dir=db_dir, ws_root=ws_root)
        == valid_abs
    )
    valid_ws = r"D:\a\ws\output\final.docx"
    assert (
        schema_mod.resolve_compiled_deliverable_path(valid_ws, db_dir=db_dir, ws_root=ws_root)
        == valid_ws
    )
    valid_lower_drive = r"d:\a\ws\MOD1\versions\1\ACT8001-1-final.docx"
    assert (
        schema_mod.resolve_compiled_deliverable_path(
            valid_lower_drive, db_dir=db_dir, ws_root=ws_root
        )
        == valid_lower_drive
    )

    for bad in (
        r"\\example\share\x.docx",
        r"\\?\D:\a\ws\MOD1\versions\1\x.docx",
        r"//example/share/x.docx",
        r"\/example/share/x.docx",
        r"D:\a\ws\..\secret.docx",
        r"D:/a/ws\..\secret.docx",
        r"D:\a\ws\.hidden\x.docx",
        r"C:\other\x.docx",
        r"D:\a\ws\MOD1\versions\1\x.docx:ads",
        r"D:\a\ws\MOD1\versions\1\x.docx:",
        r"D:\a\ws\MOD1\versions\1\x.docx::$DATA",
        r"D:\a\ws\MOD1\versions\1\NUL",
        r"D:\a\ws\MOD1\versions\1\CON.docx",
        r"D:\a\ws\MOD1\versions\1\COM1.txt",
        r"D:\a\ws\MOD1\versions\1\AUX",
        r"D:\a\ws\MOD1\versions\1\LPT1",
        r"D:MOD1\versions\1\x.docx",
        r"sub\x.docx",
        "CON.docx",
        "NUL",
    ):
        assert (
            schema_mod.resolve_compiled_deliverable_path(bad, db_dir=db_dir, ws_root=ws_root)
            is None
        ), bad

    # On POSIX, backslashes are still rejected even for absolute-looking paths.
    monkeypatch.setattr(schema_mod.os, "name", "posix")
    assert (
        schema_mod.resolve_compiled_deliverable_path(
            r"D:\a\ws\MOD1\versions\1\x.docx", db_dir=db_dir, ws_root=ws_root
        )
        is None
    )


def test_student_chat_path_redacts_apfs_data_and_private_volume_prefixes() -> None:
    """APFS /System/Volumes/Data and /private prefixes redact before volume/user checks."""
    from essay_writer.workspace.paths import student_chat_path

    for private_path in (
        "/System/Volumes/Data/Volumes/ResearchDrive/notes.pdf",
        "/System/Volumes/Data/private/Volumes/ResearchDrive/notes.pdf",
        "/System/Volumes/Data/private/Users/alice/work",
        "/private/System/Volumes/Data/Volumes/ResearchDrive/notes.pdf",
    ):
        assert student_chat_path(private_path) == "a folder you named on this computer"
        assert "alice" not in student_chat_path(private_path).casefold()
        assert "researchdrive" not in student_chat_path(private_path).casefold()


def test_make_result_scrubs_mapping_keys_and_non_primitive_objects() -> None:
    """make_result scrubs secret-bearing mapping keys and stringified non-primitives."""
    from pathlib import PurePosixPath

    from essay_writer.mcp.common import make_result

    class _LeakyObj:
        def __init__(self, text: str) -> None:
            self._text = text

        def __str__(self) -> str:
            return self._text

    secret_val = "value-custom-secret-999"
    key_secret = "value-key-secret-888"
    res = make_result(
        tool="essay_project",
        action="status",
        ok=True,
        summary="Checked.",
        data={
            f"api_key={key_secret}": "ok",
            "previewFingerprint": "drop-me",
            "internal_preview_fp": "drop-me-too",
            "custom": _LeakyObj(f"/Users/alice/Documents/essay.docx token={secret_val}"),
            "custom_path": PurePosixPath("/Users/alice/Documents/essay.docx"),
            "count": 3,
            "flag": True,
            "ratio": 1.5,
            "empty": None,
        },
    )
    assert res.structured_content is not None
    data = res.structured_content["data"]
    assert "previewFingerprint" not in data
    assert "internal_preview_fp" not in data
    assert key_secret not in str(data)
    assert secret_val not in str(data)
    assert data["custom_path"] == "/Users/alice/Documents/essay.docx"
    assert "/Users/alice/Documents/essay.docx" in data["custom"]
    assert "[redacted]" in data["custom"]
    assert data["count"] == 3
    assert data["flag"] is True
    assert data["ratio"] == 1.5
    assert data["empty"] is None


def test_render_pdf_page_image_bounds_page_and_validates_pdf_bytes(
    workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from helpers import ESSAY, open_sequence

    from essay_writer.workspace import files

    seq = open_sequence(ESSAY)
    up_dir = workspace / "uploads" / ESSAY
    up_dir.mkdir(parents=True, exist_ok=True)
    bad_pdf = up_dir / "not-a-pdf.pdf"
    bad_pdf.write_bytes(b"definitely not pdf content")

    resolve_calls = 0
    real_resolve = files._resolve_page_image_locator

    def _spy_resolve(essay_id: str, locator: object):
        nonlocal resolve_calls
        resolve_calls += 1
        return real_resolve(essay_id, locator)

    monkeypatch.setattr(files, "_resolve_page_image_locator", _spy_resolve)
    for bad_page in (None, True, False, 0, -5, 100_001):
        res = files._render_pdf_page_image(seq, f"uploads/{ESSAY}/not-a-pdf.pdf", bad_page, 150)
        assert res["ok"] is False
        assert res["refused"] == "files"
    assert resolve_calls == 0

    called_pdf_io = False
    real_read_pdf = files.read_regular_pdf

    def _spy_read_pdf(*args, **kwargs):
        nonlocal called_pdf_io
        called_pdf_io = True
        return real_read_pdf(*args, **kwargs)

    monkeypatch.setattr(files, "read_regular_pdf", _spy_read_pdf)
    res_bad_magic = files._render_pdf_page_image(seq, f"uploads/{ESSAY}/not-a-pdf.pdf", 1, 150)
    assert res_bad_magic["ok"] is False
    assert called_pdf_io is True


def test_read_sequence_artifact_uses_bounded_single_fd_reader(
    workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from helpers import ESSAY, open_sequence

    from essay_writer.workspace import files
    from essay_writer.workspace.paths import work_dir

    seq = open_sequence(ESSAY)
    sources_path = work_dir(seq) / "sources.json"
    sources_path.write_text('{"ok": true}\n', encoding="utf-8")

    called = False
    real_reader = files.read_upload_source_bytes_bounded

    def _spy_reader(path, **kwargs):
        nonlocal called
        called = True
        return real_reader(path, **kwargs)

    monkeypatch.setattr(files, "read_upload_source_bytes_bounded", _spy_reader)
    res = files._read_sequence_artifact(seq, "sources.json")
    assert res["ok"] is True
    assert called is True
    assert '"ok": true' in str(res["text"])

    def _forbid_sha256(_path):
        raise AssertionError("file_sha256 must not run after bounded read refusal")

    monkeypatch.setattr(files, "_SEQUENCE_READ_MAX_BYTES", 4)
    monkeypatch.setattr(files, "file_sha256", _forbid_sha256)
    too_big = files._read_sequence_artifact(seq, "sources.json")
    assert too_big["ok"] is False
    assert too_big["refused"] == "files"
    assert too_big.get("next")
    assert (
        "too large" in str(too_big["reason"]).lower() or "maximum" in str(too_big["reason"]).lower()
    )


def test_project_discovery_skips_ntfs_junctions(workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    from helpers import ESSAY, open_sequence

    from essay_writer.mcp import project_discovery
    from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
    from essay_writer.workspace.paths import SETUP_DIRNAME, sequence_dir

    seq = open_sequence(ESSAY)
    SequenceStore(seq).initialize()
    essay_root = workspace / SETUP_DIRNAME
    mod_dir = essay_root / ESSAY
    versions_dir = mod_dir / "versions"
    seq_dir = sequence_dir(ESSAY, 1)
    db_file = seq_dir / SEQUENCE_DB_NAME
    assert len(project_discovery.discover_projects(view="all")) == 1

    real_is_junction = getattr(Path, "is_junction", None)
    for blocked in (essay_root, mod_dir, versions_dir, seq_dir, db_file):
        monkeypatch.setattr(
            Path,
            "is_junction",
            lambda self, target=blocked: (
                True
                if self == target
                else (bool(real_is_junction(self)) if callable(real_is_junction) else False)
            ),
            raising=False,
        )
        assert project_discovery.discover_projects(view="all") == [], f"missed {blocked}"
