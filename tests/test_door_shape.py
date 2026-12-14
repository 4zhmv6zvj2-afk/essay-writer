from helpers import CLARIFY_OPEN, ESSAY, TOPIC, card_digest_for, open_sequence, source, write_upload

from essay_writer.diagnostics.vnext_health import vnext_essay_health as essay_health
from essay_writer.research.research import essay_research_full, essay_research_summary


def _note(root, name="subject.md"):
    folder = root / "Essay-writer" / ESSAY / "kb1"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("Local subject note. Not a citation by itself.\n", encoding="utf-8")
    return f"Essay-writer/{ESSAY}/kb1/{name}"


def test_health_lists_local_packs_only_from_disk(workspace):
    name = _note(workspace)
    report = essay_health()
    assert report["local_packs"] == [{"essay_id": ESSAY, "name": name}]


def test_full_refuses_an_invented_pack(workspace):
    write_upload(workspace)
    _note(workspace)
    seq = open_sequence()
    invented = essay_research_full(
        seq,
        TOPIC,
        "preview",
        [source()],
        clarify_context=CLARIFY_OPEN,
        packs=["HKIS Valuation Standards 2024"],
    )
    assert invented["ok"] is False
    assert invented["refused"] == "packs"
    assert invented["stored"] is False


def test_full_accepts_two_local_packs_and_not_three(workspace):
    write_upload(workspace)
    first = _note(workspace, "one.md")
    second = _note(workspace, "two.md")
    third = _note(workspace, "three.md")
    seq = open_sequence()
    opened = essay_research_full(
        seq,
        TOPIC,
        "preview",
        [source()],
        clarify_context=CLARIFY_OPEN,
        packs=[first, second],
        industry={"module": ESSAY},
        host_voice="third person",
    )
    assert opened["ok"] is True
    assert opened["stored"] is False
    assert [item["name"] for item in opened["packs"]] == [first, second]
    assert opened["not_evidence"]["industry"] == {"module": ESSAY}
    assert opened["sources"][0]["locator"].endswith("smith.md")
    assert all(item["evidence"] is False for item in opened["packs"])
    too_many = essay_research_full(
        seq,
        TOPIC,
        "preview",
        [source()],
        clarify_context=CLARIFY_OPEN,
        packs=[first, second, third],
    )
    assert too_many["refused"] == "packs"


def test_exclude_section_blocks_the_source(workspace):
    write_upload(workspace)
    seq = open_sequence()
    blocked = essay_research_summary(
        seq,
        TOPIC,
        "preview",
        [source()],
        exclude_section_ids=["src-1"],
    )
    assert blocked["refused"] == "exclude"
    assert blocked["stored"] is False


def test_industry_change_needs_a_fresh_draft(workspace):
    write_upload(workspace)
    kwargs = {
        "sources": [source()],
        "clarify_context": CLARIFY_OPEN,
        "industry": {"lane": "oil"},
    }
    seq = open_sequence()
    draft = essay_research_full(seq, TOPIC, "preview", **kwargs)
    assert draft["ok"] is True
    moved = essay_research_full(
        seq,
        TOPIC,
        "save",
        sources=kwargs["sources"],
        clarify_context=CLARIFY_OPEN,
        industry={"lane": "containers"},
        previewFingerprint=card_digest_for(seq, "essay_research_full"),
    )
    assert moved["refused"] == "preview"
    assert moved["stored"] is False


def test_packs_refusal_uses_local_reference_sets_and_research_save_locks_state_outside_ship_4a(
    workspace, monkeypatch
):
    from essay_writer.research import research as research_mod
    from essay_writer.workspace.durable import is_lock_held
    from essay_writer.workspace.state import load_state, save_state, state_lock, state_lock_path

    write_upload(workspace)
    first = _note(workspace, "one.md")
    second = _note(workspace, "two.md")
    third = _note(workspace, "three.md")
    seq = open_sequence()

    # Non-list / blank packs refusal.
    bad_type = essay_research_summary(seq, TOPIC, "preview", [source()], packs=[""])
    assert bad_type["refused"] == "packs"
    assert "local reference set" in bad_type["reason"].casefold()
    assert "local draft" not in bad_type["reason"].casefold()

    # Over-limit packs refusal.
    too_many = essay_research_summary(
        seq, TOPIC, "preview", [source()], packs=[first, second, third]
    )
    assert too_many["refused"] == "packs"
    assert "local reference sets" in too_many["reason"].casefold()
    assert "local draft" not in too_many["reason"].casefold()

    # Unknown pack refusal.
    unknown = essay_research_summary(seq, TOPIC, "preview", [source()], packs=["missing.md"])
    assert unknown["refused"] == "packs"
    assert "local reference set" in unknown["reason"].casefold()
    assert "local draft" not in unknown["reason"].casefold()

    # research save runs ship_4a outside state_lock and preserves sibling state updates made during ship_4a.
    preview = essay_research_summary(seq, TOPIC, "preview", [source()])
    assert preview["ok"] is True

    real_ship_4a = research_mod.ship_4a
    lock_held_during_ship: list[bool] = []

    def spying_ship_4a(essay_id, sources, notes):
        lock_held_during_ship.append(is_lock_held(state_lock_path(essay_id)))
        with state_lock(essay_id):
            cur = load_state(essay_id)
            cur["shelf"]["concurrent_marker"] = "preserved"
            save_state(essay_id, cur)
        return real_ship_4a(essay_id, sources, notes)

    monkeypatch.setattr(research_mod, "ship_4a", spying_ship_4a)
    saved = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert saved["ok"] is True
    assert saved["stored"] is True
    assert lock_held_during_ship == [False]
    final_state = load_state(seq)
    assert final_state["research"]["summary"] is not None
    assert final_state["shelf"]["concurrent_marker"] == "preserved"
