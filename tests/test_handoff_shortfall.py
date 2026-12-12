"""A short draft stays as submitted and uses the existing outside-band blocker."""

from pathlib import Path

from helpers import mark_stage7_edited, open_sequence, write_upload

from essay_writer.word.word import essay_pack_render_word, word_manifest
from essay_writer.workspace.paths import essay_dir

MODULE = "MOD1012AA"
SENTENCE = (
    "The corridor carries a large share of crude flows, and the study measures "
    "one year of tanker movements."
)
GATHERED = f"{SENTENCE}\n"


def _brief(words: str) -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: essay\n"
        "Question: How do chokepoints constrain the corridor?\n"
        f"Word count: {words}.\n",
        encoding="utf-8",
    )


def _pack(seq: str, body: str) -> dict:
    return {
        "essay_id": seq,
        "title": "Corridor risk",
        "referencing": "harvard",
        "assessment": "Individual essay",
        "genre": "essay",
        "conclusion": "open",
        "sections": [
            {
                "heading": "Introduction",
                "body": "This essay asks how far the corridor constrains trade.",
            },
            {"heading": "Analysis", "body": body},
            {
                "heading": "Conclusion",
                "body": "The essay treats the corridor as a constraint on trade.",
            },
        ],
        "sources": [
            {
                "id": "src-1",
                "origin": "upload",
                "locator": f"uploads/{MODULE}/abstract.md",
                "quote": SENTENCE,
            }
        ],
    }


def _ready(workspace: Path, words: str) -> tuple[str, str]:
    _brief(words)
    write_upload(workspace, essay_id=MODULE, name="abstract.md", text=GATHERED)
    return open_sequence(MODULE), "\n".join([f'"{SENTENCE}"'] * 12)


def test_short_pack_stays_untouched_with_no_shortfall_mark(workspace):
    """AC1. word_manifest keeps the submitted sentences instead of stretching or marking shortfall."""
    seq, body = _ready(workspace, "2,000 words (1,800 to 2,200)")
    pack = _pack(seq, body)
    prepared, report = word_manifest(seq, pack)
    assert "word_band_shortfall" not in prepared
    assert [section["body"] for section in prepared["sections"]] == [
        section["body"] for section in pack["sections"]
    ]
    assert report["word_count"]["inside"] is False
    assert report["word_count"]["counted"] < 1800
    text = "\n".join(section["body"] for section in prepared["sections"])
    assert text.count(SENTENCE) == 12


def test_word_preview_uses_outside_band_blocker_without_stretching(workspace):
    """AC2. The Word preview keeps submitted sentences and uses the existing outside-band blocker."""
    seq, body = _ready(workspace, "2,000 words (1,800 to 2,200)")
    pack = _pack(seq, body)
    prepared, _report = word_manifest(seq, pack)
    assert prepared["sections"][1]["body"] == body
    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, pack, "preview", stage="7")
    assert preview["ok"] is True, preview
    counted = preview["word_count"]["counted"]
    reasons = [item["reason"] for item in preview["blockers"] if item["code"] == "word-count"]
    assert reasons == [
        f"This draft is {counted} words. The brief allows 1800–2200. "
        "Shorten it, or tell me you accept this length."
    ]
    assert "word_count_acknowledged" not in reasons[0]


def test_ac3_a_draft_inside_the_band_is_not_marked_short(workspace):
    """AC3. A draft already inside the band is left alone with no word-count blocker."""
    seq, body = _ready(workspace, "240 words (216 to 264)")
    pack = _pack(seq, body)
    prepared, report = word_manifest(seq, pack)
    assert "word_band_shortfall" not in prepared
    assert prepared["sections"][1]["body"] == pack["sections"][1]["body"]
    assert report["word_count"]["inside"] is True
    assert [item for item in report["blockers"] if item["code"] == "word-count"] == []
