"""Search keys reach the essay-writer process and stay off disk."""

from __future__ import annotations

import html
import importlib.util
import io
import json
import os
import re
import socket
import zipfile
from pathlib import Path

from docx import Document
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("record_run", ROOT / "tools" / "record_run.py")
assert _SPEC is not None and _SPEC.loader is not None
record_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(record_run)

_VALUE = "consensus-value-9f3c"
_SHORT = "abzzqq"
_NOTICE = "CONSENSUS_API_KEY must be rotated"


def test_the_wrapper_fetches_the_key_and_does_not_store_it(tmp_path, monkeypatch):
    relay = record_run.SearchKeySocket({"CONSENSUS_API_KEY": _VALUE})
    try:
        body = record_run.write_key_wrapper(tmp_path, relay).read_text(encoding="utf-8")
        assert _VALUE not in body and _VALUE[-4:] not in body
        with socket.create_connection(("127.0.0.1", relay.port), 1) as conn:
            conn.sendall(relay.token.encode())
            fetched = json.loads(conn.recv(65536).decode() or "{}")
        assert fetched["CONSENSUS_API_KEY"] == _VALUE
        monkeypatch.setattr(record_run, "essay_setup", lambda **_kwargs: {"ok": True})
        monkeypatch.setattr(record_run, "attach_build_mcp", lambda *_args, **_kwargs: None)
        student = tmp_path / "student"
        home = tmp_path / "home"
        student.mkdir()
        home.mkdir()
        brief = tmp_path / "brief.md"
        brief.write_text("Question: ponds\n", encoding="utf-8")
        before_root = os.environ.get("ESSAY_WRITER_ROOT")
        assert record_run._prepare(student, brief, home, {}, Path("grok"), relay) is None
        assert os.environ.get("ESSAY_WRITER_ROOT") == before_root
        config = (home / "config.toml").read_text(encoding="utf-8")
        project = (student / ".grok" / "config.toml").read_text(encoding="utf-8")
        wrapper = (student / ".bin" / "essay-writer").read_text(encoding="utf-8")
        assert str(student / ".bin" / "essay-writer") in config
        assert _VALUE not in config and _VALUE[-4:] not in config
        assert _VALUE not in project and _VALUE not in wrapper
        child = record_run.child_env({"CONSENSUS_API_KEY": _VALUE, "PATH": "/usr/bin"}, home)
        assert "CONSENSUS_API_KEY" not in child and "9f3c" not in "".join(child.values())
    finally:
        relay.close()


def test_a_leaked_key_names_itself_for_rotation():
    assert record_run.rotation_line("CONSENSUS_API_KEY") == "CONSENSUS_API_KEY must be rotated"
    keys = {"CONSENSUS_API_KEY": _VALUE, "OPENALEX_API_KEY": "openalex-value-77ab"}
    assert record_run.key_leak(f"seen {_VALUE}", keys) == "CONSENSUS_API_KEY"
    assert record_run.key_leak(f"seen {_VALUE[-4:]}", keys) is None
    assert record_run.key_leak(_SHORT, {"CONSENSUS_API_KEY": _SHORT}) == "CONSENSUS_API_KEY"
    assert record_run.key_leak("openalex-value-77ab", keys) == "OPENALEX_API_KEY"
    assert record_run.key_leak("no key here", keys) is None


def _probe_text() -> str:
    return json.dumps(
        {
            "groups": [
                {"name": "essay-writer", "tools": sorted(record_run.writer_tools())},
                {"name": "essay-reviewer", "tools": sorted(record_run.reviewer_tools())},
            ],
            "prompt": "",
        }
    )


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return "\n".join(
            archive.read(name).decode("utf-8", errors="replace")
            for name in archive.namelist()
            if name.endswith((".xml", ".rels"))
        )


def _run_text(path: Path) -> str:
    pieces: list[str] = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not (name.startswith("word/") and name.endswith(".xml")):
                continue
            xml = archive.read(name).decode("utf-8", errors="replace")
            pieces.extend(
                html.unescape(match)
                for match in re.findall(r"<w:t\b[^>]*>(.*?)</w:t>", xml, re.DOTALL)
            )
    return "".join(pieces)


def _split_runs(path: Path, left: str, right: str) -> None:
    document = Document()
    document.add_paragraph("placeholder")
    document.save(path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(buffer, "w") as copied:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "word/document.xml":
                text = data.decode("utf-8")
                text = text.replace(
                    ">placeholder<",
                    f">{left}</w:t></w:r><w:r><w:t>{right}<",
                    1,
                )
                data = text.encode("utf-8")
            copied.writestr(info, data)
    path.write_bytes(buffer.getvalue())


def test_a_stage_message_does_not_keep_a_search_key(tmp_path, monkeypatch):
    calls = {"n": 0}

    def launch(_binary, _env, _args, _timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            return 0, _probe_text()
        return 0, json.dumps({"stopReason": "end_turn", "num_turns": 1, "text": f"used {_VALUE}"})

    monkeypatch.setattr(record_run, "_prepare", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(record_run, "_launch", launch)
    dest = tmp_path / "out"
    home = tmp_path / "home"
    home.mkdir()
    brief = tmp_path / "okavango-brief-v1.md"
    brief.write_text("Question: water\n", encoding="utf-8")
    env = {"CONSENSUS_API_KEY": _VALUE, "PATH": "/usr/bin", "HOME": str(home)}
    code = record_run._record_brief(Path("grok"), home, brief, dest, env, {})
    saved = (dest / "stages" / "1.json").read_text(encoding="utf-8")
    assert _VALUE not in saved and _VALUE[-4:] not in saved
    assert code == 1
    assert "CONSENSUS_API_KEY must be rotated" in (dest / "error.txt").read_text(encoding="utf-8")


def test_a_copied_word_file_does_not_keep_a_search_key(tmp_path):
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course" / "output"
    folder.mkdir(parents=True)
    source = folder / "draft.docx"
    document = Document()
    document.add_paragraph(f"note {_VALUE} end")
    document.save(source)
    dest = tmp_path / "out"
    leaks: list[str] = []
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert saved.is_file()
    text = _docx_text(saved)
    assert _VALUE not in text and _VALUE[-4:] not in text
    assert leaks == ["CONSENSUS_API_KEY"]


def test_the_rotation_notice_keeps_the_key_name(tmp_path):
    env = {"GIT_CONFIG_KEY_0": "hostval_KEY", "CONSENSUS_API_KEY": _VALUE}
    facts = {
        "version": "grok 2.0.0",
        "mcp_sources": ["essay-writer"],
        "effort_accepted": True,
        "high_accepted": False,
        "sign_in": "saved sign-in",
        "key_variables": ["CONSENSUS_API_KEY"],
        "memory": False,
        "brief": "okavango-brief-v1",
        "rotate": ["CONSENSUS_API_KEY"],
    }
    text = record_run.render_run_log(facts, env)
    assert _NOTICE in text
    dest = tmp_path / "out"
    record_run.save_error(dest, _NOTICE + "\n", env)
    assert (dest / "error.txt").read_text(encoding="utf-8") == _NOTICE + "\n"


def test_a_short_search_key_is_removed_from_saved_files(tmp_path):
    stage_dest = tmp_path / "stage"
    leaks: list[str] = []
    record_run._save_stage(
        stage_dest,
        "1",
        {"exit_code": 0, "stop_reason": "end_turn", "message": f"used {_SHORT} now", "turns": 1},
        {"CONSENSUS_API_KEY": _SHORT},
        leaks,
    )
    saved = (stage_dest / "stages" / "1.json").read_text(encoding="utf-8")
    assert _SHORT not in saved
    assert leaks == ["CONSENSUS_API_KEY"]
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course" / "output"
    folder.mkdir(parents=True)
    source = folder / "draft.docx"
    document = Document()
    document.add_paragraph(f"note {_SHORT} end")
    document.save(source)
    word_dest = tmp_path / "word"
    word_leaks: list[str] = []
    record_run._copy_tree(student, word_dest, {"CONSENSUS_API_KEY": _SHORT}, word_leaks)
    copied = word_dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert _SHORT not in _docx_text(copied)
    assert word_leaks == ["CONSENSUS_API_KEY"]


def test_a_word_run_split_does_not_keep_a_search_key(tmp_path):
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course" / "output"
    folder.mkdir(parents=True)
    source = folder / "draft.docx"
    _split_runs(source, _VALUE[:-2], _VALUE[-2:])
    assert _VALUE not in _docx_text(source)
    assert _VALUE in _run_text(source)
    dest = tmp_path / "out"
    leaks: list[str] = []
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    plain = _run_text(saved)
    assert _VALUE not in plain and _VALUE[-4:] not in plain
    assert leaks == ["CONSENSUS_API_KEY"]


def _member_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return "\n".join(
            archive.read(name).decode("utf-8", errors="replace") for name in archive.namelist()
        )


def _plant(path: Path, name: str, payload: bytes, drop: str | None = None) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(buffer, "w") as copied:
        written = False
        for info in source.infolist():
            if drop is not None and info.filename == drop:
                continue
            if info.filename == name:
                copied.writestr(info, payload)
                written = True
                continue
            copied.writestr(info, source.read(info.filename))
        if not written:
            copied.writestr(name, payload)
    path.write_bytes(buffer.getvalue())


def _word_copy(tmp_path: Path, name: str) -> tuple[Path, Path, list[str]]:
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course" / "output"
    folder.mkdir(parents=True)
    source = folder / name
    document = Document()
    document.add_paragraph("a plain note")
    document.save(source)
    return student, source, []


def test_a_hyperlink_target_does_not_keep_a_search_key(tmp_path):
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    with zipfile.ZipFile(source) as archive:
        rels = archive.read("word/_rels/document.xml.rels").decode("utf-8")
    rels = rels.replace(
        "</Relationships>",
        '<Relationship Id="rIdNeedle" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        f'Target="https://example.test/{_VALUE}" TargetMode="External"/></Relationships>',
        1,
    )
    _plant(source, "word/_rels/document.xml.rels", rels.encode())
    assert _VALUE not in _run_text(source)
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert saved.is_file()
    assert _VALUE not in _member_text(saved)
    assert leaks == ["CONSENSUS_API_KEY"]


def test_an_unreadable_word_file_is_not_copied(tmp_path):
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course" / "output"
    folder.mkdir(parents=True)
    (folder / "draft.docx").write_bytes(b"PK\x03\x04" + _VALUE.encode())
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, [])
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert not saved.is_file()
    assert not any(
        path.is_file() and _VALUE.encode() in path.read_bytes() for path in dest.rglob("*")
    )


def test_a_key_in_document_properties_is_removed(tmp_path):
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    with zipfile.ZipFile(source) as archive:
        core = archive.read("docProps/core.xml").decode("utf-8")
    core = core.replace(
        "</cp:coreProperties>",
        f"<dc:title>{_VALUE}</dc:title></cp:coreProperties>",
        1,
    )
    _plant(source, "docProps/core.xml", core.encode())
    _plant(
        source,
        "customXml/item1.xml",
        f'<?xml version="1.0" encoding="UTF-8"?><root>{_VALUE}</root>'.encode(),
    )
    assert _VALUE not in _run_text(source)
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert saved.is_file()
    assert _VALUE not in _member_text(saved)
    assert leaks == ["CONSENSUS_API_KEY"]


def test_a_rotation_notice_names_a_search_key(tmp_path):
    dest = tmp_path / "out"
    record_run.save_error(dest, f"{_VALUE} must be rotated\n", {"CONSENSUS_API_KEY": _VALUE})
    assert _VALUE not in (dest / "error.txt").read_text(encoding="utf-8")


_AMP = "ab&cd-key-123456"


def test_a_utf16_part_does_not_keep_a_search_key(tmp_path):
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    payload = f'<?xml version="1.0" encoding="UTF-16"?><root>{_VALUE}</root>'.encode("utf-16")
    _plant(source, "customXml/item1.xml", payload)
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert saved.is_file()
    with zipfile.ZipFile(saved) as archive:
        stored = archive.read("customXml/item1.xml")
    assert _VALUE.encode("utf-16-le") not in stored
    assert _VALUE.encode("utf-8") not in stored
    assert leaks == ["CONSENSUS_API_KEY"]


def test_an_escaped_hyperlink_target_does_not_keep_a_search_key(tmp_path):
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    with zipfile.ZipFile(source) as archive:
        rels = archive.read("word/_rels/document.xml.rels").decode("utf-8")
    escaped = _AMP.replace("&", "&amp;")
    rels = rels.replace(
        "</Relationships>",
        '<Relationship Id="rIdNeedle" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        f'Target="https://example.test/{escaped}" TargetMode="External"/></Relationships>',
        1,
    )
    _plant(source, "word/_rels/document.xml.rels", rels.encode())
    assert _AMP not in _run_text(source)
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _AMP}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert saved.is_file()
    stored = _member_text(saved)
    assert _AMP not in stored and escaped not in stored
    assert leaks == ["CONSENSUS_API_KEY"]


def test_an_unscannable_word_file_voids_the_run_and_copy_continues(tmp_path, monkeypatch):
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course" / "output"
    folder.mkdir(parents=True)
    document = Document()
    document.add_paragraph("a plain note")
    document.save(folder / "draft.docx")
    (folder / "broken.docx").write_bytes(b"PK\x03\x04truncated")
    (student / "Essay-writer" / "notes.md").write_text("kept note\n", encoding="utf-8")
    real = record_run.zipfile.ZipFile

    class _Encrypted(real):
        def read(self, name, pwd=None):
            raise RuntimeError("encrypted")

    monkeypatch.setattr(record_run.zipfile, "ZipFile", _Encrypted)
    dest = tmp_path / "out"
    problem = record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, [])
    assert problem == "A Word file could not be scanned.\n"
    assert not (dest / "Essay-writer" / "course" / "output" / "draft.docx").is_file()
    assert not (dest / "Essay-writer" / "course" / "output" / "broken.docx").is_file()
    assert (dest / "Essay-writer" / "notes.md").read_text(encoding="utf-8") == "kept note\n"

    def prepare(root, *_args, **_kwargs):
        held = root / "Essay-writer"
        held.mkdir(parents=True)
        (held / "notes.md").write_text("kept note\n", encoding="utf-8")
        (held / "bad.docx").write_bytes(b"PK\x03\x04truncated")
        return None

    monkeypatch.setattr(record_run, "_prepare", prepare)
    monkeypatch.setattr(record_run, "_run_stages", lambda *_args, **_kwargs: (None, None))
    monkeypatch.setattr(record_run.zipfile, "ZipFile", real)
    home = tmp_path / "home"
    home.mkdir()
    brief = tmp_path / "brief.md"
    brief.write_text("Question: water\n", encoding="utf-8")
    run = tmp_path / "run"
    code = record_run._record_brief(
        Path("grok"),
        home,
        brief,
        run,
        {"CONSENSUS_API_KEY": _VALUE, "PATH": "/usr/bin", "HOME": str(home)},
        {},
    )
    assert code == 1
    assert not (run / "Essay-writer" / "bad.docx").is_file()
    assert (run / "Essay-writer" / "notes.md").read_text(encoding="utf-8") == "kept note\n"
    assert "could not be scanned" in (run / "error.txt").read_text(encoding="utf-8")


def test_a_word_rewrite_does_not_change_other_text(tmp_path):
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    document = Document()
    document.add_paragraph("price=ab&cd")
    document.add_paragraph(_VALUE)
    document.save(source)
    with zipfile.ZipFile(source) as archive:
        original = archive.read("word/document.xml").decode("utf-8")
    assert "price=ab&amp;cd" in original and "price=ab&amp;amp;cd" not in original
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    with zipfile.ZipFile(saved) as archive:
        rewritten = archive.read("word/document.xml").decode("utf-8")
    assert "price=ab&amp;cd" in rewritten
    assert "price=ab&amp;amp;cd" not in rewritten
    assert _VALUE not in rewritten
    assert leaks == ["CONSENSUS_API_KEY"]


def _recode_part(path: Path, name: str, encoding: str) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(buffer, "w") as copied:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == name:
                text = data.decode("utf-8").replace('encoding="UTF-8"', f'encoding="{encoding}"')
                data = text.encode(encoding)
            copied.writestr(info, data)
    path.write_bytes(buffer.getvalue())


def _character_data(data: bytes) -> str:
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        remove_comments=False,
        huge_tree=False,
    )
    root = etree.fromstring(data, parser)
    pieces: list[str] = []

    def walk(el: etree._Element) -> None:
        if isinstance(el.tag, str):
            pieces.append(el.text or "")
        for child in el:
            walk(child)
            pieces.append(child.tail or "")

    walk(root)
    return "".join(pieces)


def _write_document(path: Path, xml: str) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(buffer, "w") as copied:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "word/document.xml":
                data = xml.encode("utf-8")
            copied.writestr(info, data)
    path.write_bytes(buffer.getvalue())


def _plant_split_elements(path: Path, kind: str) -> None:
    left, right = _VALUE[:-2], _VALUE[-2:]
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    if kind == "delText":
        repl = (
            "<w:r><w:t>Marked essay</w:t></w:r>"
            '<w:del w:id="1" w:author="A" w:date="2020-01-01T00:00:00Z">'
            f"<w:r><w:delText>{left}</w:delText></w:r>"
            f"<w:r><w:delText>{right}</w:delText></w:r></w:del>"
        )
        xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    elif kind == "instrText":
        repl = (
            "<w:r><w:t>Marked essay</w:t></w:r>"
            f'<w:r><w:instrText xml:space="preserve">{left}</w:instrText></w:r>'
            f'<w:r><w:instrText xml:space="preserve">{right}</w:instrText></w:r>'
        )
        xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    elif kind == "empty-t":
        repl = f"<w:r><w:t>{left}</w:t></w:r><w:r><w:t/></w:r><w:r><w:t>{right}</w:t></w:r>"
        xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    elif kind == "empty-del":
        repl = (
            '<w:del w:id="1" w:author="A" w:date="2020-01-01T00:00:00Z">'
            f"<w:r><w:delText>{left}</w:delText></w:r><w:r><w:delText/></w:r>"
            f"<w:r><w:delText>{right}</w:delText></w:r></w:del>"
        )
        xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    elif kind == "empty-instr":
        repl = (
            f"<w:r><w:instrText>{left}</w:instrText></w:r><w:r><w:instrText/></w:r>"
            f"<w:r><w:instrText>{right}</w:instrText></w:r>"
        )
        xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    elif kind == "cdata":
        repl = f"<w:r><w:t><![CDATA[{left}]]></w:t></w:r><w:r><w:t>{right}</w:t></w:r>"
        xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    elif kind == "comment":
        repl = f"<w:r><w:t>{left}<!-- note -->{right}</w:t></w:r>"
        xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    elif kind == "wx":
        xml = xml.replace(
            "<w:document ",
            '<w:document xmlns:wx="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ',
            1,
        )
        repl = (
            f"<w:t>Marked essay</w:t></w:r><w:r><wx:t>{left}</wx:t></w:r><w:r><wx:t>{right}</wx:t>"
        )
        xml = xml.replace("<w:t>placeholder</w:t>", repl, 1)
    else:
        raise AssertionError(kind)
    _write_document(path, xml)


def _saved_document(tmp_path: Path, kind: str, encoding: str) -> tuple[Path, list[str]]:
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    document = Document()
    document.add_paragraph("placeholder")
    document.save(source)
    _plant_split_elements(source, kind)
    if encoding != "utf-8":
        _recode_part(source, "word/document.xml", encoding)
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    return dest / "Essay-writer" / "course" / "output" / "draft.docx", leaks


def _text_markup(name: str, text: str) -> str:
    if name == "t":
        return f"<w:r><w:t>{text}</w:t></w:r>"
    if name == "delText":
        return (
            '<w:del w:id="1" w:author="A" w:date="2020-01-01T00:00:00Z">'
            f"<w:r><w:delText>{text}</w:delText></w:r></w:del>"
        )
    if name == "instrText":
        return f"<w:r><w:instrText>{text}</w:instrText></w:r>"
    if name == "delInstrText":
        return (
            '<w:del w:id="2" w:author="A" w:date="2020-01-01T00:00:00Z">'
            f"<w:r><w:delInstrText>{text}</w:delInstrText></w:r></w:del>"
        )
    if name == "fldData":
        return f'<w:r><w:fldChar w:fldCharType="begin"/><w:fldData>{text}</w:fldData></w:r>'
    if name == "m:t":
        return f"<m:oMath><m:r><m:t>{text}</m:t></m:r></m:oMath>"
    raise AssertionError(name)


def _plant_pair(path: Path, left_kind: str, right_kind: str) -> None:
    left, right = _VALUE[:-2], _VALUE[-2:]
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    if "m:t" in (left_kind, right_kind) and "xmlns:m=" not in xml:
        xml = xml.replace(
            "<w:document ",
            '<w:document xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" ',
            1,
        )
    repl = _text_markup(left_kind, left) + _text_markup(right_kind, right)
    xml = xml.replace("<w:r><w:t>placeholder</w:t></w:r>", repl, 1)
    _write_document(path, xml)


def _saved_pair(
    tmp_path: Path, left_kind: str, right_kind: str, encoding: str
) -> tuple[Path, list[str]]:
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    document = Document()
    document.add_paragraph("placeholder")
    document.save(source)
    _plant_pair(source, left_kind, right_kind)
    if encoding != "utf-8":
        _recode_part(source, "word/document.xml", encoding)
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    return dest / "Essay-writer" / "course" / "output" / "draft.docx", leaks


def test_a_split_across_any_text_element_does_not_keep_a_search_key(tmp_path):
    pairs = (
        ("t", "delInstrText"),
        ("instrText", "delInstrText"),
        ("delText", "delInstrText"),
        ("delInstrText", "delInstrText"),
        ("t", "fldData"),
        ("fldData", "fldData"),
        ("delText", "fldData"),
        ("instrText", "fldData"),
        ("delInstrText", "fldData"),
        ("m:t", "m:t"),
        ("t", "m:t"),
    )
    for left_kind, right_kind in pairs:
        for encoding in ("utf-8", "utf-16"):
            saved, leaks = _saved_pair(
                tmp_path / f"{left_kind}-{right_kind}" / encoding,
                left_kind,
                right_kind,
                encoding,
            )
            assert saved.is_file()
            with zipfile.ZipFile(saved) as archive:
                stored = archive.read("word/document.xml")
            assert _VALUE not in _character_data(stored)
            assert leaks == ["CONSENSUS_API_KEY"]


def _plant_split_part(path: Path, part: str) -> None:
    left, right = _VALUE[:-2], _VALUE[-2:]
    if part == "docProps/core.xml":
        with zipfile.ZipFile(path) as archive:
            xml = archive.read(part).decode("utf-8")
        xml = xml.replace(
            "<dc:title/><dc:subject/>",
            f"<dc:title>{left}</dc:title><dc:subject>{right}</dc:subject>",
            1,
        )
        _plant(path, part, xml.encode())
        return
    if part == "docProps/app.xml":
        with zipfile.ZipFile(path) as archive:
            xml = archive.read(part).decode("utf-8")
        xml = xml.replace(
            "<Manager/>\n  <Company/>",
            f"<Company>{left}</Company><Manager>{right}</Manager>",
            1,
        )
        _plant(path, part, xml.encode())
        return
    if part == "customXml/item1.xml":
        payload = (
            "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>"
            '<root xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:t>{left}</w:t><w:t>{right}</w:t></root>"
        )
        _plant(path, part, payload.encode())
        return
    if part == "word/_rels/document.xml.rels":
        with zipfile.ZipFile(path) as archive:
            xml = archive.read(part).decode("utf-8")
        xml = xml.replace(
            "</Relationships>",
            f'<Relationship Id="rIdLeft">{left}</Relationship>'
            f'<Relationship Id="rIdRight">{right}</Relationship></Relationships>',
            1,
        )
        _plant(path, part, xml.encode())
        return
    if part == "word/document.XML":
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml").decode("utf-8")
        xml = xml.replace(
            "<w:r><w:t>a plain note</w:t></w:r>",
            f"<w:r><w:t>{left}</w:t></w:r><w:r><w:t>{right}</w:t></w:r>",
            1,
        )
        _plant(path, part, xml.encode(), drop="word/document.xml")
        return
    raise AssertionError(part)


def test_a_split_in_any_text_part_does_not_keep_a_search_key(tmp_path):
    parts = (
        "docProps/core.xml",
        "docProps/app.xml",
        "customXml/item1.xml",
        "word/_rels/document.xml.rels",
        "word/document.XML",
    )
    kept: list[str] = []
    for part in parts:
        for encoding in ("utf-8", "utf-16"):
            root = tmp_path / part.replace("/", "-") / encoding
            student, source, leaks = _word_copy(root, "draft.docx")
            _plant_split_part(source, part)
            if encoding != "utf-8":
                _recode_part(source, part, encoding)
            dest = root / "out"
            problem = record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
            saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
            joined = ""
            if saved.is_file():
                with zipfile.ZipFile(saved) as archive:
                    joined = _character_data(archive.read(part))
            if problem is not None or _VALUE in joined or leaks != ["CONSENSUS_API_KEY"]:
                kept.append(f"{part} {encoding}")
    assert kept == []


def _assert_saved_text_lost(saved: Path, leaks: list[str], *, paragraphs: bool) -> None:
    assert saved.is_file()
    with zipfile.ZipFile(saved) as archive:
        stored = archive.read("word/document.xml")
    assert _VALUE not in _character_data(stored)
    if paragraphs:
        assert _VALUE not in "\n".join(paragraph.text for paragraph in Document(saved).paragraphs)
    assert leaks == ["CONSENSUS_API_KEY"]


def test_a_self_closing_text_split_does_not_keep_a_search_key(tmp_path):
    for kind in ("empty-t", "empty-del", "empty-instr"):
        for encoding in ("utf-8", "utf-16"):
            saved, leaks = _saved_document(tmp_path / kind / encoding, kind, encoding)
            _assert_saved_text_lost(saved, leaks, paragraphs=kind == "empty-t")


def test_a_cdata_split_does_not_keep_a_search_key(tmp_path):
    for encoding in ("utf-8", "utf-16"):
        saved, leaks = _saved_document(tmp_path / encoding, "cdata", encoding)
        _assert_saved_text_lost(saved, leaks, paragraphs=True)


def test_a_comment_inside_text_does_not_keep_a_search_key(tmp_path):
    for encoding in ("utf-8", "utf-16"):
        saved, leaks = _saved_document(tmp_path / encoding, "comment", encoding)
        _assert_saved_text_lost(saved, leaks, paragraphs=True)


def test_a_split_deleted_text_does_not_keep_a_search_key(tmp_path):
    for encoding in ("utf-8", "utf-16"):
        saved, leaks = _saved_document(tmp_path / encoding, "delText", encoding)
        assert saved.is_file()
        with zipfile.ZipFile(saved) as archive:
            stored = archive.read("word/document.xml")
        assert _VALUE not in _character_data(stored)
        assert leaks == ["CONSENSUS_API_KEY"]


def test_a_split_field_instruction_does_not_keep_a_search_key(tmp_path):
    for encoding in ("utf-8", "utf-16"):
        saved, leaks = _saved_document(tmp_path / encoding, "instrText", encoding)
        assert saved.is_file()
        with zipfile.ZipFile(saved) as archive:
            stored = archive.read("word/document.xml")
        assert _VALUE not in _character_data(stored)
        assert leaks == ["CONSENSUS_API_KEY"]


def test_a_split_text_with_another_word_prefix_does_not_keep_a_search_key(tmp_path):
    for encoding in ("utf-8", "utf-16"):
        saved, leaks = _saved_document(tmp_path / encoding, "wx", encoding)
        assert saved.is_file()
        with zipfile.ZipFile(saved) as archive:
            stored = archive.read("word/document.xml")
        joined = _character_data(stored)
        assert _VALUE not in joined
        assert _VALUE not in "\n".join(paragraph.text for paragraph in Document(saved).paragraphs)
        assert leaks == ["CONSENSUS_API_KEY"]


def test_a_split_value_in_utf16_runs_is_removed(tmp_path):
    student, source, leaks = _word_copy(tmp_path, "draft.docx")
    _split_runs(source, _VALUE[:-2], _VALUE[-2:])
    _recode_part(source, "word/document.xml", "utf-16")
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert saved.is_file()
    with zipfile.ZipFile(saved) as archive:
        stored = archive.read("word/document.xml")
    assert _VALUE not in _character_data(stored)
    assert _VALUE not in "\n".join(paragraph.text for paragraph in Document(saved).paragraphs)
    assert leaks == ["CONSENSUS_API_KEY"]


def test_a_utf32_word_part_does_not_keep_a_search_key(tmp_path):
    for encoding in ("utf-32", "utf-32-le", "utf-32-be"):
        student, source, leaks = _word_copy(tmp_path / encoding, "draft.docx")
        document = Document()
        document.add_paragraph(f"note {_VALUE} end")
        document.save(source)
        _recode_part(source, "word/document.xml", encoding)
        dest = tmp_path / encoding / "out"
        record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
        saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
        assert saved.is_file()
        with zipfile.ZipFile(saved) as archive:
            stored = archive.read("word/document.xml")
        assert _VALUE not in _character_data(stored)
        assert _VALUE.encode(encoding) not in stored
        assert leaks == ["CONSENSUS_API_KEY"]


def test_a_utf16_text_file_does_not_keep_a_search_key(tmp_path):
    student = tmp_path / "student"
    folder = student / "Essay-writer"
    folder.mkdir(parents=True)
    (folder / "notes.md").write_bytes(f"note {_VALUE} end\n".encode("utf-16"))
    (folder / "notes.txt").write_bytes(f"line {_VALUE} end\n".encode("utf-16"))
    leaks: list[str] = []
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    for name in ("notes.md", "notes.txt"):
        saved = dest / "Essay-writer" / name
        assert saved.is_file()
        assert _VALUE.encode("utf-16-le") not in saved.read_bytes()
        assert _VALUE not in saved.read_bytes().decode("utf-16")
    assert leaks == ["CONSENSUS_API_KEY"]


def test_a_forwarded_email_and_a_host_key_are_not_needles(tmp_path):
    student = tmp_path / "student"
    folder = student / "Essay-writer"
    folder.mkdir(parents=True)
    (folder / "notes.md").write_text("Read Path and notes.example.com today.\n", encoding="utf-8")
    env = {
        "ESSAY_WRITER_UNPAYWALL_EMAIL": "reader@example.com",
        "GIT_CONFIG_KEY_0": "config-Path",
        "CONSENSUS_API_KEY": _VALUE,
    }
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, env, [])
    saved = (dest / "Essay-writer" / "notes.md").read_text(encoding="utf-8")
    assert "Path" in saved
    assert ".com" in saved


def _saved_names(dest: Path) -> str:
    return "\n".join(str(path.relative_to(dest)) for path in dest.rglob("*"))


def test_a_search_key_in_a_file_or_folder_name_is_not_copied(tmp_path):
    """A search-key value in a saved path is not copied, and the key is named."""
    student = tmp_path / "student"
    folder = student / "Essay-writer" / _VALUE / "notes"
    folder.mkdir(parents=True)
    (folder / "notes.md").write_text("plain note\n", encoding="utf-8")
    (folder / f"{_VALUE}.txt").write_text("plain note\n", encoding="utf-8")
    leaks: list[str] = []
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    assert _VALUE not in _saved_names(dest)
    assert leaks == ["CONSENSUS_API_KEY"]


def test_a_paper_note_does_not_keep_a_search_key_in_its_name(tmp_path):
    """save_paper does not write path.name when that name holds a search-key value."""
    source = tmp_path / f"{_VALUE}.md"
    source.write_text("A short paper.\n", encoding="utf-8")
    dest = tmp_path / "papers"
    written = record_run.save_paper(source, dest, {"CONSENSUS_API_KEY": _VALUE})
    assert written is None
    assert not dest.exists()


def test_a_voided_run_does_not_keep_a_leaking_leftover(tmp_path):
    """A file or folder already saved with a search-key value is removed when the run is voided."""
    dest = tmp_path / "out"
    kept = dest / "Essay-writer"
    nested = kept / _VALUE
    nested.mkdir(parents=True)
    (kept / "notes.md").write_text("plain note\n", encoding="utf-8")
    (nested / "leaf.txt").write_text("plain note\n", encoding="utf-8")
    (kept / "wide.txt").write_bytes(f"note {_VALUE} end\n".encode("utf-16-le"))
    record_run.save_error(
        dest,
        "CONSENSUS_API_KEY must be rotated\n",
        {"CONSENSUS_API_KEY": _VALUE},
    )
    assert (kept / "notes.md").read_text(encoding="utf-8") == "plain note\n"
    assert not nested.exists()
    assert not (kept / "wide.txt").exists()
    notice = (dest / "error.txt").read_text(encoding="utf-8")
    assert notice == "CONSENSUS_API_KEY must be rotated\n"
    assert _VALUE not in notice


def test_a_csv_copy_does_not_keep_a_search_key(tmp_path):
    """A .csv file is copied with the search-key value removed."""
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course"
    folder.mkdir(parents=True)
    (folder / "marks.csv").write_text(f"name,note\nAda,{_VALUE}\n", encoding="utf-8")
    leaks: list[str] = []
    dest = tmp_path / "out"
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "marks.csv"
    assert saved.is_file()
    text = saved.read_text(encoding="utf-8")
    assert _VALUE not in text
    assert "name,note" in text
    assert "Ada" in text
    assert leaks == ["CONSENSUS_API_KEY"]


def test_a_wide_saved_file_does_not_hide_a_search_key(tmp_path):
    """A later scan reads the file's encoding and does not drop bytes to hide a value."""
    root = tmp_path / "saved"
    folder = root / "logs"
    folder.mkdir(parents=True)
    (folder / "session.json").write_bytes(
        json.dumps({"name": "SendToAgent", "input": {}}).encode("utf-16-le")
    )
    (folder / "note.txt").write_bytes(f"used {_VALUE}\n".encode("utf-16-le"))
    (folder / "odd.log").write_bytes(_VALUE.encode("utf-8") + b"\xff")
    void, _warning = record_run._scan_dir(folder)
    assert void == "SendToAgent"
    assert record_run._leak_dir(root, {"CONSENSUS_API_KEY": _VALUE}) == ["CONSENSUS_API_KEY"]


def test_a_search_key_in_a_saved_name_is_reported(tmp_path):
    """Leak detection covers file and folder names, not only file contents."""
    root = tmp_path / "saved"
    folder = root / "Essay-writer" / _VALUE
    folder.mkdir(parents=True)
    (folder / "notes.md").write_text("plain note\n", encoding="utf-8")
    assert record_run._leak_dir(root, {"CONSENSUS_API_KEY": _VALUE}) == ["CONSENSUS_API_KEY"]


def test_bomless_little_endian_declares_the_written_encoding(tmp_path):
    """A BOM-less little-endian part names the encoding that was written."""
    for encoding, declared in (("utf-16-le", "UTF-16LE"), ("utf-32-le", "UTF-32LE")):
        student, source, leaks = _word_copy(tmp_path / encoding, "draft.docx")
        document = Document()
        document.add_paragraph(f"note {_VALUE} end")
        document.save(source)
        _recode_part(source, "word/document.xml", encoding)
        dest = tmp_path / encoding / "out"
        record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
        saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
        assert saved.is_file()
        with zipfile.ZipFile(saved) as archive:
            stored = archive.read("word/document.xml")
        assert not stored.startswith((b"\xff\xfe", b"\xfe\xff"))
        text = stored.decode(encoding)
        assert f"encoding='{declared}'" in text or f'encoding="{declared}"' in text
        assert _VALUE not in _character_data(stored)
        assert leaks == ["CONSENSUS_API_KEY"]
