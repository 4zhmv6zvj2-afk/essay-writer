import json
from pathlib import Path

from essay_writer.citations import referencing_guide
from essay_writer.diagnostics.health import essay_health
from essay_writer.server import HANDLERS
from essay_writer.specialists.grok_bot import front_office_call


def test_health_lists_doors_and_packs(workspace):
    report = essay_health()
    assert report["ok"] is True
    assert report["alive"] is True
    assert report["read_only"] is True
    names = {door["tool"] for door in report["doors"]}
    assert names == set(HANDLERS)
    assert report["packs"] == []
    assert report["word"] == "docx-only"
    assert report["slack"] == "out"
    assert report["invent_forbid"] is True
    assert report["referencing"]["style"] == "harvard"
    assert "student" not in json.dumps(report["programme"]).casefold()


def test_health_sees_one_essay(workspace):
    (workspace / "uploads" / "MOD1004AA").mkdir()
    report = essay_health()
    assert report["essay_ids"] == ["MOD1004AA"]
    assert report["packs"][0]["stage"] == "open"


def test_front_office_health_scrubs_executable_and_referencing_paths(
    workspace, tmp_path, monkeypatch
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    handbook = docs / "referencing-harvard.md"
    csl = docs / "harvard.csl"
    csl.write_text("<style/>", encoding="utf-8")
    handbook.write_text(
        "EndNote style to select: **Harvard**\n- CSL file: harvard.csl\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(referencing_guide, "handbook_path", lambda: handbook)

    reply = front_office_call("essay_health", {})
    assert reply["python_executable"] == Path(reply["python_executable"]).name
    assert "/" not in reply["python_executable"]
    assert reply["referencing"]["handbook"] == "docs/referencing-harvard.md"
    assert reply["referencing"]["csl"] == "docs/harvard.csl"
