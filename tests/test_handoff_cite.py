"""Word manifest keeps the submitted sentences without appending from gathered files.

Stable ids: AC1–AC3. Whether a source has a stored author and year or not,
word_manifest keeps the submitted section bodies as written and invents no
citation.
"""

from helpers import open_sequence, plant_gathered_source, write_upload

from essay_writer.word.gates import unquoted_exact
from essay_writer.word.word import word_manifest
from essay_writer.workspace.paths import essay_dir

MODULE = "MOD1013AA"
OTHER = "MOD1014AA"
S1 = (
    "This article presents the corridor as a single point of failure, and it "
    "argues that a short closure raises freight costs."
)
S2 = (
    "It argues that the study measures one year of tanker movements, as well as "
    "insurance spreads, and that the sample is narrow."
)
BODY = (
    "The corridor report treats the strait as a single point of failure and "
    "weighs a short closure against freight costs."
)
GATHERED = f"Smith, J. (2020). Chokepoints and crude.\n{S1} {S2}\n"


def _brief(module: str) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: essay\n"
        "Question: How do chokepoints constrain the corridor?\n"
        "Word count: 600 words (540 to 660).\n",
        encoding="utf-8",
    )


def _pack(seq: str, module: str, *, authored: bool) -> dict:
    source = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{module}/smith.md",
        "quote": S1,
    }
    if authored:
        source["author"] = "Smith, J."
        source["year"] = "2020"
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
            {"heading": "Analysis", "body": " ".join([BODY] * 20)},
            {
                "heading": "Conclusion",
                "body": "The essay treats the corridor as a constraint on trade.",
            },
        ],
        "sources": [source],
    }


def test_word_manifest_keeps_body_unchanged_with_authored_source(workspace):
    """AC1. word_manifest keeps the submitted body unchanged even with authored gathered sources."""
    _brief(MODULE)
    seq = open_sequence(MODULE)
    plant_gathered_source(seq)
    write_upload(workspace, essay_id=MODULE, name="smith.md", text=GATHERED)
    pack = _pack(seq, MODULE, authored=True)
    prepared, _report = word_manifest(seq, pack)
    body = prepared["sections"][1]["body"]
    assert body == pack["sections"][1]["body"]
    assert "(Smith, 2020)" not in body
    assert unquoted_exact(body, [GATHERED]) == []


def test_word_manifest_keeps_body_unchanged_without_author_year(workspace):
    """AC2. Without a stored author and year, word_manifest keeps the submitted body unchanged."""
    _brief(OTHER)
    write_upload(workspace, essay_id=OTHER, name="smith.md", text=GATHERED)
    seq = open_sequence(OTHER)
    pack = _pack(seq, OTHER, authored=False)
    prepared, _report = word_manifest(seq, pack)
    assert prepared["sections"][1]["body"] == pack["sections"][1]["body"]
    assert "word_band_shortfall" not in prepared


def test_ac3_no_citation_is_invented(workspace):
    """AC3. A missing author or year leaves no empty, partial, or invented citation."""
    _brief(OTHER)
    write_upload(workspace, essay_id=OTHER, name="smith.md", text=GATHERED)
    seq = open_sequence(OTHER)
    pack = _pack(seq, OTHER, authored=False)
    prepared, _report = word_manifest(seq, pack)
    text = "\n".join(section["body"] for section in prepared["sections"])
    for invented in ("()", "(, )", "(, 2020)", "(Smith, )", "(Smith, 2020)"):
        assert invented not in text
