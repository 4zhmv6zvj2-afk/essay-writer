"""AC. Word keeps submitted sentences without stretching a short pack into the brief band."""

from helpers import open_sequence, plant_gathered_source, write_upload

import essay_writer.word.draft_record as writer
from essay_writer.brief.assignment_gate import document_word_band
from essay_writer.word.gates import essay_gates
from essay_writer.word.word import essay_pack_render_word, word_manifest
from essay_writer.workspace.paths import essay_dir

MODULE = "MOD1011AA"
USED = (
    "This article presents the author's development of a year-long module on "
    "Africa in Greco-Roman literature and its receptions."
)
UNUSED = (
    "It argues that the equivalence of curriculum diversification with "
    "decolonization can be pernicious in its tokenizing effects, and that a "
    "committed practice of decolonizing pedagogy cannot be limited to studying "
    "Africa in Greco-Roman texts, but should involve serious engagement with "
    "postcolonial and critical race theorists as well as African authors and "
    "authors from the African diaspora engaging meaningfully with the Greco-Roman "
    "traditions of displacement, identity, and place in Roman writing about Africa."
)
GATHERED = f"Smith, J. (2020). Chokepoints and crude.\n{USED} {UNUSED}\n"
PARAPHRASE = (
    "The gathered study sets out the author's development of a year-long module "
    "on Africa in Greco-Roman literature and its receptions."
)


def _brief() -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: essay\n"
        "Question: To what extent do Roman texts show Africa as a locus of displacement?\n"
        "Word count: 800 words (720 to 880).\n",
        encoding="utf-8",
    )


def _with_source(workspace):
    """One confirmed gathered source whose author and year are stored."""
    seq = open_sequence(MODULE)
    plant_gathered_source(seq)
    write_upload(workspace, essay_id=MODULE, name="smith.md", text=GATHERED)
    return seq


def _short_pack(seq: str, repeats: int = 22) -> dict:
    middle = " ".join([PARAPHRASE] * repeats)
    return {
        "essay_id": seq,
        "title": "Africa as a locus of Roman displacement",
        "referencing": "harvard",
        "assessment": "Individual essay",
        "genre": "essay",
        "conclusion": "open",
        "sections": [
            {
                "heading": "Introduction",
                "body": "This essay asks how far Roman writing treats Africa as a site of displacement.",
            },
            {"heading": "Africa in Roman writing", "body": middle},
            {
                "heading": "Conclusion",
                "body": "The essay therefore treats Africa as a Roman problem of place and self.",
            },
        ],
        "sources": [
            {
                "id": "src-1",
                "origin": "upload",
                "locator": f"uploads/{MODULE}/smith.md",
                "author": "Smith, J.",
                "year": "2020",
                "quote": USED,
            }
        ],
    }


def test_short_pack_keeps_submitted_sentences_without_stretching(workspace):
    """A short pack keeps its submitted sentences and does not stretch from gathered files."""
    _brief()
    seq = _with_source(workspace)
    assert not hasattr(writer, "recover_short_word_band")
    assert not hasattr(writer, "_write_up_to_band")
    band = document_word_band(seq)
    assert band["min"] == 720
    assert band["max"] == 880
    payload = _short_pack(seq, repeats=28)
    before_bodies = [section["body"] for section in payload["sections"]]
    before_words = " ".join(before_bodies).split()
    assert len(before_words) < 720

    prepared, report = word_manifest(seq, payload)
    after_bodies = [section["body"] for section in prepared["sections"]]
    assert after_bodies == before_bodies
    text = "\n".join(after_bodies)
    assert "tokenizing" not in text.casefold()
    assert "word_band_shortfall" not in prepared
    assert report["word_count"]["inside"] is False
    assert report["word_count"]["counted"] < 720

    gates = essay_gates(seq, prepared)
    word_band = next(item for item in gates["gates"] if item["name"] == "word-band")
    assert word_band["passed"] is False
    assert gates["plagiarism"]["passed"] is True

    preview = essay_pack_render_word(seq, payload, "preview", stage="6")
    assert preview["ok"] is False, preview
    assert preview.get("refused") == "gates"
    assert preview["word_count"]["inside"] is False
    reasons = [item["reason"] for item in preview["blockers"] if item["code"] == "word-count"]
    assert reasons == [
        f"This draft is {preview['word_count']['counted']} words. "
        "The brief allows 720–880. Shorten it, or tell me you accept this length."
    ]
    assert prepared["sections"][1]["heading"] == "Africa in Roman writing"
    cover = " ".join(preview.get("cover") or [])
    assert "Teaching partner" not in cover
    assert "Awarding university" not in cover
    assert "Undergraduate programme" not in cover
    assert "PROG01" not in cover


def _report_pack(seq: str, headings: list[str]) -> dict:
    """A short report pack whose sections carry the headings under test."""
    pack = _short_pack(seq, repeats=28)
    method = " ".join([PARAPHRASE] * 28)
    return {
        **pack,
        "genre": "report",
        "sections": [
            {"heading": heading, "body": method if index == 1 else "A short line."}
            for index, heading in enumerate(headings)
        ],
    }


def test_short_report_keeps_every_section_body_untouched(workspace):
    """A short report keeps every section body untouched, including Methodology and Findings."""
    _brief()
    seq = _with_source(workspace)

    method_only = _report_pack(seq, ["Introduction", "Methodology", "Conclusion"])
    left, _report = word_manifest(seq, method_only)
    assert [section["body"] for section in left["sections"]] == [
        section["body"] for section in method_only["sections"]
    ]
    assert "word_band_shortfall" not in left

    with_findings = _report_pack(seq, ["Introduction", "Methodology", "Findings", "Conclusion"])
    kept, _report2 = word_manifest(seq, with_findings)
    assert [section["body"] for section in kept["sections"]] == [
        section["body"] for section in with_findings["sections"]
    ]
    assert "tokenizing" not in kept["sections"][2]["body"].casefold()
