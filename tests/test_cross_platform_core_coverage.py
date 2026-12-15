"""Cross-platform unit tests covering surviving core library and vNext server behaviors."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, open_sequence, write_upload

from essay_writer.brief import assignment_gate, brief_checks, cover_spec
from essay_writer.citations import annotation_prose, cite_open
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.diagnostics import operator_event, pack_backup
from essay_writer.install import update
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.research import (
    min_sources,
    papers_to_download,
    research,
    resolvers,
    saved_sources,
    sources,
)
from essay_writer.workspace.confirm import save_draft
from essay_writer.workspace.paths import essay_dir, relative, work_dir
from essay_writer.workspace.state import load_state, save_state


def _writer_ok(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_writer_tool(tool, args)
    assert res.is_error is False, f"{tool}({args.get('action')}) failed: {res}"
    assert res.structured_content is not None
    data = dict(res.structured_content)
    assert data.get("ok") is True, data
    return data


def test_vnext_project_delete_staged_discard_and_confirmed_flow(workspace: Path) -> None:
    """essay_project(action='delete') stages a pending tx (discardable) and deletes when confirmed."""
    del workspace
    mod = "DEL9001AA"
    created = _writer_ok("essay_project", {"action": "create", "module": mod})
    seq = str(created["essay_id"])

    staged = _writer_ok(
        "essay_project",
        {"action": "delete", "module": mod, "essay_id": seq, "version": seq},
    )
    assert staged["data"]["staged"] is True
    tx_id = str(staged["data"]["tx_id"])

    discarded = _writer_ok(
        "essay_draft",
        {"action": "discard_action", "essay_id": seq, "tx_id": tx_id},
    )
    assert discarded["data"]["resolution"]["status"] == "discarded"
    assert work_dir(seq).exists()

    restaged = _writer_ok(
        "essay_project",
        {"action": "delete", "module": mod, "essay_id": seq, "version": seq, "confirm": True},
    )
    assert restaged["data"]["staged"] is True
    assert work_dir(seq).exists()
    tx_id2 = str(restaged["data"]["tx_id"])

    confirmed = _writer_ok(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq, "tx_id": tx_id2},
    )
    assert confirmed["data"]["resolution"]["status"] == "confirmed"
    assert confirmed["data"]["resolution"]["result"]["result"]["deleted"] is True
    assert not work_dir(seq).exists()


def test_sources_author_groups_and_stored_for_part_matching() -> None:
    """sources.author_groups and stored_for_part resolve exact short forms, DOIs, and unique wordings."""
    groups = sources.author_groups("Smith, J. A., Jones, B. and Clark, C. et al.")
    assert len(groups) == 3
    assert groups[0][0] == "Smith"

    rows = [
        {
            "source_id": "src-smith-2020",
            "doi": "10.1000/smith.2020",
            "in_text": "(Smith, 2020)",
            "author": "Smith, J.",
            "year": "2020",
        },
        {
            "source_id": "src-jones-2021",
            "doi": "10.1000/jones.2021",
            "in_text": "(Jones, 2021)",
            "author": "Jones, A.",
            "year": "2021",
        },
    ]
    assert sources.stored_for_part("Smith, 2020", rows, lambda _p, _e: False) == "Smith, 2020"
    assert (
        sources.stored_for_part("doi:10.1000/smith.2020", rows, lambda _p, _e: False)
        == "Smith, 2020"
    )
    assert (
        sources.stored_for_part("src-jones-2021, 2021", rows, lambda _p, _e: False) == "Jones, 2021"
    )
    assert (
        sources.stored_for_part(
            "custom-label",
            rows,
            lambda _p, entry: entry["source_id"] == "src-smith-2020",
        )
        == "Smith, 2020"
    )
    # Ambiguous wording returns None
    assert sources.stored_for_part("ambiguous", rows, lambda _p, _e: True) is None


def test_saved_sources_prune_usable_and_short_form_rewrite(workspace: Path) -> None:
    """saved_sources prunes dropped papers cleanly while preserving short_ids_issued and rewrites short forms."""
    seq = open_sequence()
    assert saved_sources.prune_dropped_source(seq, {"doi": "10.1000/none"}) is False

    write_upload(workspace, ESSAY, "keep.md", "Smith, J.\n2020\nKept study\n10.1000/keep\n")
    write_upload(workspace, ESSAY, "drop.md", "Jones, A.\n2021\nDropped study\n10.1000/drop\n")

    reviews_dir = work_dir(seq) / "output" / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    keep_note = reviews_dir / "keep.md"
    keep_note.write_text("Critical note.\n\nKept study.\n", encoding="utf-8")
    drop_note = reviews_dir / "drop.md"
    drop_note.write_text("Critical note.\n\nDropped study.\n", encoding="utf-8")
    drop_docx = drop_note.with_suffix(".docx")
    drop_docx.write_bytes(b"PK\x03\x04")

    s_keep = {
        "id": "doi:10.1000/keep",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/keep.md",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Kept study",
        "container": "Maritime Policy",
        "doi": "10.1000/keep",
    }
    s_drop = {
        "id": "doi:10.1000/drop",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/drop.md",
        "author": "Jones, A.",
        "year": "2021",
        "title": "Dropped study",
        "doi": "10.1000/drop",
    }
    saved_sources.receive_sources(
        seq,
        [s_keep, s_drop],
        {s_keep["id"]: relative(keep_note), s_drop["id"]: relative(drop_note)},
    )

    usable = saved_sources.usable_sources(seq)
    assert usable is not None and len(usable) == 2
    assert usable[0]["container"] == "Maritime Policy"

    rewritten = saved_sources.use_stored_short_form(
        seq, "Evidence (doi:10.1000/keep; Smith, 2020; unknown-note)."
    )
    assert "(Smith, 2020; Smith, 2020; unknown-note)" in rewritten
    assert saved_sources.use_stored_short_form(seq, "") == ""
    assert saved_sources.reference_entries_for_token(seq, "doi:10.1000/keep")

    pruned = saved_sources.prune_dropped_source(
        seq,
        {
            "path": f"uploads/{ESSAY}/drop.md",
            "doi": "10.1000/drop",
            "oa_url": "https://example.org/drop.pdf",
        },
    )
    assert pruned is True
    assert not drop_note.exists()
    assert not drop_docx.exists()
    assert keep_note.is_file()
    assert (workspace / "uploads" / ESSAY / "drop.md").is_file()

    stored = json.loads((work_dir(seq) / "sources.json").read_text(encoding="utf-8"))
    assert [e["source_id"] for e in stored["entries"]] == ["doi:10.1000/keep"]
    assert stored["short_ids_issued"] == 2
    assert saved_sources.prune_dropped_source(seq, {"doi": "10.1000/absent"}) is False


def test_research_surface_refuse_and_min_sources_reply_parsing() -> None:
    """research._surface_refuse shapes single/multi-code issues; min_sources._reply_strings parses formats."""
    single = research._surface_refuse([{"code": "not-in-sources", "reason": "Quote missing."}])
    assert single["ok"] is False
    assert single["refused"] == "not-in-sources"
    assert single["invent_forbid"] == "refuse"

    multi = research._surface_refuse(
        [
            {"code": "not-in-sources", "reason": "Quote missing.", "words": ["alpha", "beta"]},
            {"code": "cross-essay", "reason": "Wrong module.", "words": ["beta", "gamma"]},
        ]
    )
    assert multi["ok"] is False
    assert multi["refused"] == "misses"
    assert multi["words"] == ["alpha", "beta", "gamma"]
    assert len(multi["misses"]) == 2

    assert min_sources._reply_strings(None) == []
    assert min_sources._reply_strings("") == []
    assert min_sources._reply_strings(["a", 1, "b"]) == ["a", "b"]
    assert min_sources._reply_strings('["q1", "q2"]') == ["q1", "q2"]
    assert min_sources._reply_strings("[invalid json") == ["[invalid json"]
    assert min_sources._reply_strings("- First question\n2. Second question\n") == [
        "First question",
        "Second question",
    ]
    assert min_sources._reply_strings(123) == []


def test_assignment_gate_contract_refusal_student_fields_and_brief_checks(workspace: Path) -> None:
    """assignment_gate enforces named parts & field labels; brief_checks extracts topic words."""
    del workspace
    mod = "CON9002AA"
    folder = essay_dir(mod)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Module code: {mod}\n"
        "Genre: diary\n"
        "Question: Reflect on four workshop decisions.\n"
        "One entry for each occasion: North workshop, South workshop, East workshop, and West workshop.\n"
        "Title page: include student number and your name.\n",
        encoding="utf-8",
    )
    seq = open_sequence(mod)
    refused = assignment_gate.stage_contract_refusal(seq, "3", "Entry 1 and Entry 2 overview.")
    assert refused is not None and refused["refused"] == "named-parts"

    ok_text = "North workshop, South workshop, East workshop, and West workshop decisions."
    assert assignment_gate.stage_contract_refusal(seq, "3", ok_text) is None
    assert assignment_gate.stage_contract_refusal(seq, "99", "anything") is None

    assert assignment_gate.student_fields_label(seq, {}) == "omitted"
    label = assignment_gate.student_fields_label(
        seq, {"student_number": "123456", "student_name": "Alice Example"}
    )
    assert "registration" in label

    topics = brief_checks._topic_words(
        "Learning outcomes require analysing maritime decarbonisation."
    )
    assert "maritime" in topics and "decarbonisation" in topics
    assert "learning" not in topics
    assert brief_checks.simulation_in_brief("Discuss the simulation events in week 4.") is True
    assert brief_checks.simulation_in_brief("Evaluate port strategy.") is False


def test_harvard_filter_lines_annotation_prose_and_cite_open_author_normalization() -> None:
    """HarvardCatalog.filter_lines/uncovered_markers, annotation_prose, and cite_open author normalization."""
    catalog = HarvardCatalog.from_sources(
        [{"source_id": "S1", "short_id": "S1", "author": "Smith, J.", "year": "2020"}]
    )
    lines = [
        "Smith, J. (2020) 'Kept work'.",
        "Jones, A. (2019) 'Withheld work'.",
        "Clark, B. (2018) 'Rejected work'.",
    ]
    filtered = catalog.filter_lines(
        lines,
        withheld_tokens=["Jones, 2019", "Smith, 2020"],
        rejected_surnames=["Clark"],
    )
    # Smith is in kept catalog sources so it stays; Jones and Clark are dropped.
    assert filtered == ["Smith, J. (2020) 'Kept work'."]
    assert catalog.filter_lines(lines) == lines
    assert catalog.uncovered_markers(filtered, ["Claim [@S1] and unknown [@S9]."]) == ["[@S9]"]

    src = {"author": "Smith, J.", "year": "2020", "title": "Port delays"}
    assert (
        annotation_prose._cite_only("Smith, J. (2020) Available at: https://example.org", src, "")
        is True
    )
    assert annotation_prose._cite_only("Smith, J. (2020)", src, "") is True
    assert annotation_prose._cite_only("Smith (2020) brief", src, "") is True
    issues = annotation_prose._annotation_shape("Entry 1", src, "Smith, J. (2020)")
    assert issues and issues[0]["code"] == "annotation-prose"

    normalized = cite_open._normalize_source_authors(
        {
            "author": "SMITH, JANE",
            "authors": [
                "SMITH, JANE",
                {"family": "JONES", "given": "A."},
                {"organisation": "UNCTAD"},
                42,
            ],
        }
    )
    assert isinstance(normalized["authors"], list) and len(normalized["authors"]) == 4


def test_update_http_helpers_and_operator_event_helpers(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """update._get_json/_get_text handle HTTP/JSON errors cleanly; operator_event maps gates and outcomes."""
    del workspace

    class _Resp(io.BytesIO):
        def __init__(self, payload: bytes, status: int = 200) -> None:
            super().__init__(payload)
            self.status = status

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

    monkeypatch.setattr(
        update.safe_url, "open_url", lambda *_a, **_kw: _Resp(b'{"tag_name": "v0.12.0"}')
    )
    assert update._get_json("https://example.org/release")["tag_name"] == "v0.12.0"

    monkeypatch.setattr(update.safe_url, "open_url", lambda *_a, **_kw: _Resp(b"[]", status=200))
    with pytest.raises(update.UpdateError, match="object"):
        update._get_json("https://example.org/release")

    monkeypatch.setattr(
        update.safe_url, "open_url", lambda *_a, **_kw: _Resp(b"not-json", status=200)
    )
    with pytest.raises(update.UpdateError, match="JSON"):
        update._get_json("https://example.org/release")

    monkeypatch.setattr(update.safe_url, "open_url", lambda *_a, **_kw: _Resp(b"{}", status=503))
    with pytest.raises(update.UpdateError, match="503"):
        update._get_json("https://example.org/release")

    monkeypatch.setattr(
        update.safe_url, "open_url", lambda *_a, **_kw: _Resp(b"feed-text", status=200)
    )
    assert update._get_text("https://example.org/feed") == "feed-text"

    monkeypatch.setattr(
        update.safe_url, "open_url", lambda *_a, **_kw: _Resp(b"\xff\xfe", status=200)
    )
    with pytest.raises(update.UpdateError, match="text"):
        update._get_text("https://example.org/feed")

    monkeypatch.setattr(update.safe_url, "open_url", lambda *_a, **_kw: _Resp(b"", status=404))
    with pytest.raises(update.UpdateError, match="404"):
        update._get_text("https://example.org/feed")

    assert update._local_name("{http://www.w3.org/2005/Atom}entry") == "entry"
    assert update._local_name("entry") == "entry"
    assert (
        update._version_from_release_href("https://example.org/org/repo/releases/tag/v1.2.3")
        == "1.2.3"
    )
    assert update._version_from_release_href("https://example.org/no-tag") is None

    # operator_event helpers
    assert operator_event._failed_gate(None) is None
    assert (
        operator_event._failed_gate({"gates": [{"passed": False, "name": "word-band"}]})
        == "word-band"
    )
    assert operator_event._failed_gate({"gates": [{"passed": False, "gate": 4}]}) == "4"
    assert (
        operator_event._failed_gate({"plagiarism": {"passed": False, "code": "copied"}}) == "copied"
    )
    assert operator_event._failed_gate({"before_word": [{"code": "brief-gap"}]}) == "brief-gap"
    assert operator_event.handoff_outcome(None) == "refused"
    assert operator_event.handoff_outcome({"rebuilt": True}) == "rebuilt"
    assert operator_event.handoff_outcome({"ok": True, "copied": True}) == "copy_only"
    assert operator_event.handoff_outcome({"ok": False, "copied": False}) == "refused"
    assert operator_event._map_refuse_reason("mac-not-mounted") == "unmounted"

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    seq = open_sequence()
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    out_docx.write_bytes(b"PK\x03\x04sample")
    assert operator_event._sequence_sha(seq) is not None
    operator_event.note_stage10_sha(seq)
    operator_event.note_stage10_sha("")


def test_pack_backup_durable_pack_from_validations_and_embed_reviews(workspace: Path) -> None:
    """pack_backup.durable_pack recovers the latest validated pack and embeds stored critical reviews."""
    del workspace
    seq = open_sequence()
    assert pack_backup.durable_pack(seq) is None

    digest = save_draft(
        seq,
        pack_backup.VALIDATE_TOOL,
        {"pack": {"title": "Port Resilience", "word_limit": 2000}},
        {"pack": "v1"},
    )
    state = load_state(seq)
    state["validations"] = {
        "older": {"confirmed_at": "2026-01-01T00:00:00Z", "pack_digest": "missing-digest"},
        "latest": {"confirmed_at": "2026-02-01T00:00:00Z", "pack_digest": digest},
    }
    save_state(seq, state)

    recovered = pack_backup.durable_pack(seq)
    assert recovered == {"title": "Port Resilience", "word_limit": 2000}

    reviews_dir = work_dir(seq) / "output" / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    (reviews_dir / "P1.md").write_text("Critical review of P1.\n", encoding="utf-8")
    embedded = pack_backup._embed_reviews(seq, recovered)
    assert "critical_reviews" in embedded and embedded["critical_reviews"]
    assert pack_backup._embed_reviews(seq, embedded) is embedded


def test_papers_to_download_plan_text_titles_and_argument_overlap(workspace: Path) -> None:
    """papers_to_download resolves plan stage titles, saved stage-3 notes, and argument overlap."""
    del workspace
    assert papers_to_download._plan_stage_title("diary") == "Write a diary plan"
    assert papers_to_download._plan_stage_title("report") == "Write a report plan"
    assert papers_to_download._plan_stage_title("essay") == "Write an essay plan"
    assert papers_to_download._plan_stage_title(None) == "Write the plan"
    assert papers_to_download._plan_stage_title("unmapped-genre") == "Brief mapping missing"

    seq = open_sequence()
    root = work_dir(seq)
    tracking = root / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    note = tracking / "3.md"
    note.write_text(
        "Status: final\n\n## Final look\n\nAnalyse port congestion delays.\n", encoding="utf-8"
    )

    # Pointer exists without stage "3" -> ignored
    ptr_file = root / papers_to_download.STAGE_POINTER_REL
    ptr_file.parent.mkdir(parents=True, exist_ok=True)
    ptr_file.write_text(json.dumps({"saved": ["1", "2"]}), encoding="utf-8")
    assert papers_to_download._plan_text(seq) == ""

    # Pointer includes stage "3" -> returns final look text
    ptr_file.write_text(json.dumps({"saved": ["1", "2", "3"]}), encoding="utf-8")
    assert papers_to_download._plan_text(seq) == "Analyse port congestion delays."

    # Commit file overrides pointer when valid
    commit_file = root / papers_to_download.STAGE_COMMIT
    commit_file.write_text(
        json.dumps({"pointer": {"current": "3", "saved": ["3"]}}), encoding="utf-8"
    )
    assert papers_to_download._plan_text(seq) == "Analyse port congestion delays."

    # Non-final note is ignored
    note.write_text("Status: draft\n\n## Final look\n\nDraft only.\n", encoding="utf-8")
    assert papers_to_download._plan_text(seq) == ""

    overlap = papers_to_download._argument_overlap(
        {"title": "Congestion delays across container ports"},
        "Evaluate maritime trade",
        "Analyse port congestion delays",
    )
    assert overlap > 0
    assert papers_to_download._argument_overlap({"title": ""}, "Question", "Plan") == 0


def test_resolvers_oa_url_unpaywall_and_merge_retraction(monkeypatch: pytest.MonkeyPatch) -> None:
    """resolvers.openalex_oa_url, unpaywall_lookup, and _merge_record preserve OA links and retractions."""
    assert (
        resolvers.openalex_oa_url({"best_oa_location": {"pdf_url": " https://example.org/a.pdf "}})
        == "https://example.org/a.pdf"
    )
    assert (
        resolvers.openalex_oa_url(
            {"best_oa_location": {"landing_page_url": "https://example.org/landing"}}
        )
        == "https://example.org/landing"
    )
    assert (
        resolvers.openalex_oa_url(
            {"primary_location": {"landing_page_url": "https://example.org/primary"}}
        )
        == "https://example.org/primary"
    )
    assert resolvers.openalex_oa_url({}) is None

    assert resolvers.unpaywall_lookup("", "student@example.org") is None
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "fixture")
    hit = resolvers.unpaywall_lookup(resolvers.FIXTURE_SAMPLE["doi"], "student@example.org")
    assert hit == {"url": "https://example.org/fixture-open-access.pdf"}
    assert resolvers.unpaywall_lookup("10.1000/other", "student@example.org") is None

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(
        resolvers,
        "_lookup_json",
        lambda _url: {"best_oa_location": {"url_for_landing_page": "https://example.org/oa"}},
    )
    assert resolvers.unpaywall_lookup("10.1000/live", "student@example.org") == {
        "url": "https://example.org/oa"
    }
    monkeypatch.setattr(resolvers, "_lookup_json", lambda _url: None)
    assert resolvers.unpaywall_lookup("10.1000/live", "student@example.org") is None

    merged: dict[str, Any] = {"container": "Existing Journal"}
    resolvers._merge_record(
        merged,
        {
            "container": "Should not overwrite",
            "volume": "14",
            "retracted": "true",
            "retraction_doi": "10.1000/retract",
        },
    )
    assert merged["container"] == "Existing Journal"
    assert merged["volume"] == "14"
    assert merged["retracted"] == "true"
    assert merged["retraction_doi"] == "10.1000/retract"


def test_cover_spec_house_lines_and_registration_line() -> None:
    """cover_spec fills house cover defaults when brief is silent and skips unmapped active briefs."""
    base_kwargs: dict[str, Any] = {
        "brief": "",
        "spec": {},
        "fields": (),
        "stated_values": (),
        "module_title": "Maritime Logistics",
        "module_code": "MAR1001AA",
        "sequence_label": "MAR1001AA-1",
        "assignment_title": "Port Resilience",
        "registration_number": "",
        "student_name": "",
        "counted_words": 1950,
        "stated_words": None,
        "custom_fields": (),
    }
    unmapped = cover_spec.ResolvedCoverSpec(
        record={"active": True, "mapped": False, "lock": "purpose_and_scope"}, **base_kwargs
    )
    assert cover_spec.ensure_house_cover_lines_from_resolved(unmapped, ["Custom"]) == ["Custom"]

    report_resolved = cover_spec.ResolvedCoverSpec(
        record={"active": True, "mapped": True, "lock": "purpose_and_scope"}, **base_kwargs
    )
    out = cover_spec.ensure_house_cover_lines_from_resolved(report_resolved, [])
    assert "MAR1001AA-1" in out
    assert "Port Resilience" in out
    assert "Word count: 1950" in out

    no_count = cover_spec.ResolvedCoverSpec(
        record={"active": False, "lock": None}, **{**base_kwargs, "counted_words": None}
    )
    assert "Word count:" in cover_spec.ensure_house_cover_lines_from_resolved(no_count, [])

    assert (
        cover_spec.registration_cover_line({"registration": False}, {"student_number": "123"})
        is None
    )
    assert cover_spec.registration_cover_line({"registration": True}, {}) is None
    assert (
        cover_spec.registration_cover_line({"registration": True}, {"student_number": "998877"})
        == "Registration number: 998877"
    )
