"""Stage 4a keeps the full gather, then downloads a shorter set.

The hyphen acceptance ids for this file live in the docstrings below.
Each id is seated once. Opaque ids name a wording hit. The phrases
themselves are not pytest node ids.

 Both shells call this download shortlist.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from docx import Document
from helpers import OTHER, card_digest_for, open_sequence, write_proof

from essay_writer.brief.assignment_gate import confirmed_question
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.research.min_sources import ASK_QUESTION
from essay_writer.research.papers_to_download import (
    PLAN_STEP,
    QUESTION_STEP,
    choose_downloads,
    download_hold,
    essay_cite_bounds,
    return_sentence,
    rows_for_download,
)
from essay_writer.research.search import _open_candidates, essay_dig
from essay_writer.research.sources import stable_source_id
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.essay_draft import ship_4a
from essay_writer.workspace.paths import essay_dir, work_dir


def note_path(seq: str, stage: str) -> Path:
    return work_dir(seq) / "tracking" / f"{stage}.md"


def render_tracking(
    stage: str, *, status: str = "final", look: str = "", essay_id: str = ""
) -> str:
    return f"# Stage {stage}\nEssay: {essay_id}\nStatus: {status}\n\n## Final look\n\n{look}\n"


REPO = Path(__file__).resolve().parents[1]
QUESTION = "How should a coastal community judge a fishery closure so a fish stock can recover?"
PLAN = "Coastal community bears the cost. Measured recovery is the test of the closure."
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
HTML = b"<html><body>Abstract only.</body></html>"
# Opaque ids. A hit reports the id, not the phrase.
_DENY = {
    "d-1": "f73d3f95d9fedff94a4a4b54b65bb5b2794170c702e6b3ab3fd35783050faed8",
    "d-2": "782faac2e1aff56f344451429f660d818aa3ca5ac13bb8d095f1249cd7a9a1f7",
    "d-3": "16b1492c8daa8a3eddcf56388e33b4b1f094a98bd5f46536875d3dde4be76e92",
    "d-4": "c89de1c0dd3f16b6b3462941a5bb2f2ef3c8728d3e7f48e221727e858b123a04",
    "d-5": "459415a966d88d3e30f7e0408fa7b6ce3eef5316ab8bde26d78213aaf583a606",
}


def _pieces(text: str) -> set[str]:
    folded = text.casefold()
    tokens = re.findall(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", folded)
    found = set(tokens)
    found.update(f"{left} {right}" for left, right in zip(tokens, tokens[1:], strict=False))
    found.update(line.strip() for line in folded.splitlines() if line.strip())
    return found


def _leaked(text: str) -> list[str]:
    digests = {hashlib.sha256(piece.encode()).hexdigest() for piece in _pieces(text)}
    return [opaque for opaque, digest in _DENY.items() if digest in digests]


def _docx(path: Path) -> str:
    return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)


def _brief(seq: str, extra: str) -> None:
    folder = essay_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(f"Question: {QUESTION}\n{extra}", encoding="utf-8")


def _plan(seq: str) -> None:
    path = note_path(seq, "3")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_tracking("3", status="final", look=PLAN, essay_id=seq),
        encoding="utf-8",
    )


def _title(number: int) -> str:
    label = f"case{number:02d}"
    if number <= 30:
        return f"Coastal community bears fishery closure cost {label}"
    if number <= 36:
        return f"Fair fishery stock access {label}"
    return f"Quantum entanglement superconductors {label}"


def _work(number: int) -> dict:
    label = f"case{number:02d}"
    return {
        "title": _title(number),
        "publication_year": 2020,
        "doi": f"10.1000/{label}",
        "authorships": [{"author": {"display_name": f"Writer {label}"}}],
        "best_oa_location": {"pdf_url": f"https://publisher.example/{label}.pdf"},
    }


def _install(monkeypatch, calls: list[str]) -> None:
    works = [_work(number) for number in range(1, 41)]
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")

    def fake(url, headers=None):
        del headers
        host = (urlparse(str(url)).hostname or "").casefold()
        if host == "api.openalex.org":
            return {"results": works}
        return None

    def fetch(url: str):
        calls.append(url)
        if url.endswith("/case24.pdf"):
            return 200, "text/html", HTML
        return 200, "application/pdf", PDF

    monkeypatch.setattr("essay_writer.research.search._get_json", fake)
    monkeypatch.setattr("essay_writer.research.downloads.fetch_url", fetch)


def _confirm(seq: str, door) -> dict:
    draft = door(seq, "fishery closure", "preview")
    assert draft["ok"] is True, draft
    saved = door(
        seq,
        "fishery closure",
        "save",
        previewFingerprint=card_digest_for(seq, "essay_search"),
    )
    assert saved["ok"] is True, saved
    assert saved["stored"] is True, saved
    return saved


def _card(seq: str) -> dict:
    return json.loads((work_dir(seq) / "search-results.json").read_text(encoding="utf-8"))


def _choice(seq: str) -> dict:
    return choose_downloads(seq, _open_candidates(_card(seq)))


def _ids(rows: list[dict]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for row in rows:
        ident = stable_source_id(row)
        if ident and ident not in seen:
            seen.add(ident)
            found.append(ident)
    return found


def _lines(rows: list[dict]) -> list[str]:
    lines = []
    for row in rows:
        title = row.get("title") or ""
        doi = row.get("doi") or ""
        lines.append(f"{doi}  {title}".strip())
    return lines


def _gather(seq: str, monkeypatch) -> tuple[dict, list[str], dict]:
    calls: list[str] = []
    _brief(seq, "The assignment is 2,000 words.\n")
    _plan(seq)
    _install(monkeypatch, calls)
    saved = _confirm(seq, essay_dig)
    return saved, calls, _choice(seq)


def _source(number: int) -> dict:
    label = f"case{number:02d}"
    return {
        "id": label,
        "author": f"Writer {label}",
        "year": "2020",
        "title": _title(number),
        "url": f"https://library.example/{label}",
    }


def test_the_full_gather_stays_on_the_card(workspace, monkeypatch):
    """AC-4a-fetch-1: Stage 4a may fetch every research source and keep the full list."""
    seq = open_sequence()
    _saved, calls, choice = _gather(seq, monkeypatch)
    hits = _card(seq)["openalex"]["hits"]
    candidates = _open_candidates(_card(seq))
    assert len(hits) == 40
    assert len(choice["full"]) == 40
    assert len(rows_for_download(seq, candidates, candidates)) < len(hits)
    assert len(calls) == len(hits)
    titles = [hit["title"] for hit in hits]
    assert any(title.startswith("Quantum") for title in titles)
    assert any(title.startswith("Fair fishery") for title in titles)
    write_proof(
        "download-full-list.txt",
        "\n".join(
            [
                f"gather: {len(hits)}",
                f"download set: {len(_ids(choice['shortlist']))}",
                *titles,
                "",
            ]
        ),
    )
    assert workspace is not None


def test_works_outside_the_question_are_dropped_first(workspace, monkeypatch):
    """AC-4a-rel-1: After the full list exists, works outside the question are dropped."""
    seq = open_sequence()
    _saved, _calls, choice = _gather(seq, monkeypatch)
    dropped = choice["question_dropped"]
    candidates = _open_candidates(_card(seq))
    shortlist_urls = {row["url"] for row in rows_for_download(seq, candidates, candidates)}
    assert len(choice["full"]) == 40
    assert len(dropped) == 4
    assert all(str(row["title"]).startswith("Quantum") for row in dropped)
    listed = _docx(work_dir(seq) / "output" / "download-list.docx")
    for row in dropped:
        assert row["doi"] not in listed
        assert row["url"] not in shortlist_urls
    write_proof(
        "download-question-filter.txt",
        "\n".join(
            [
                f"full: {len(choice['full'])}",
                f"dropped: {len(dropped)}",
                f"kept for the question: {len(choice['question_kept'])}",
                *_lines(dropped),
                "",
            ]
        ),
    )
    assert workspace is not None


def test_the_plan_keeps_works_that_support_the_argument(workspace, monkeypatch):
    """AC-4a-plan-1: From the remaining works, keep those that support the plan."""
    seq = open_sequence()
    _saved, _calls, choice = _gather(seq, monkeypatch)
    candidates = _open_candidates(_card(seq))
    shortlist_urls = {row["url"] for row in rows_for_download(seq, candidates, candidates)}
    assert len(choice["question_kept"]) == 36
    assert len(choice["plan_kept"]) == 30
    assert all("Coastal community" in str(row["title"]) for row in choice["plan_kept"])
    fair = [row for row in choice["question_kept"] if str(row["title"]).startswith("Fair fishery")]
    assert len(fair) == 6
    assert all(row not in choice["plan_kept"] for row in fair)
    for row in fair:
        assert row["url"] not in shortlist_urls
    short_titles = [str(row["title"]) for row in choice["shortlist"]]
    assert short_titles
    assert all(title.startswith("Coastal community") for title in short_titles)
    write_proof(
        "download-plan-shortlist.txt",
        "\n".join(
            [
                f"after the question: {len(choice['question_kept'])}",
                f"support the plan: {len(choice['plan_kept'])}",
                f"shortlist: {len(_ids(choice['shortlist']))}",
                *short_titles,
                "",
            ]
        ),
    )
    assert workspace is not None


def test_open_pdf_downloads_use_only_the_shortlist(workspace, monkeypatch):
    """AC-4a-rel-2: Automatic open-PDF downloads run only for the shortlist.

    AC-4a-happy-1: When the confirmed question and the stage 3 plan are both
    present, that shortlist is the download set.
    """
    seq = open_sequence()
    _saved, _calls, choice = _gather(seq, monkeypatch)
    candidates = _open_candidates(_card(seq))
    assert download_hold(seq, candidates) is None
    shortlist_rows = rows_for_download(seq, candidates, candidates)
    wanted = {row["url"] for row in choice["shortlist"]}
    shortlist_urls = [row["url"] for row in shortlist_rows]
    assert shortlist_urls
    assert set(shortlist_urls) == wanted
    assert len(shortlist_urls) == len(wanted) == 24
    touched = {item.get("doi") for item in shortlist_rows}
    assert touched == {row["doi"] for row in choice["shortlist"]}
    assert "10.1000/case37" not in touched
    assert "10.1000/case31" not in touched
    write_proof(
        "download-set.txt",
        "\n".join(
            [
                f"shortlisted: {len(shortlist_urls)}",
                f"shortlist: {len(_ids(choice['shortlist']))}",
                *sorted(shortlist_urls),
                "",
            ]
        ),
    )
    assert workspace is not None


def test_the_manual_list_uses_only_the_shortlist(workspace, monkeypatch):
    """AC-4a-rel-3: The student download list contains only the shortlist."""
    seq = open_sequence()
    _saved, _calls, _choice = _gather(seq, monkeypatch)
    listed = _docx(work_dir(seq) / "output" / "download-list.docx")
    assert "10.1000/case24" in listed
    assert "10.1000/case01" not in listed
    assert "10.1000/case25" not in listed
    assert "10.1000/case31" not in listed
    assert "10.1000/case37" not in listed
    manual = open_sequence(OTHER)
    _brief(manual, "The assignment is 2,000 words.\n")
    _plan(manual)
    sources = [_source(number) for number in range(1, 41)]
    ship_4a(manual, sources, {})
    manual_text = _docx(work_dir(manual) / "output" / "download-list.docx")
    annotation = _docx(work_dir(manual) / "output" / "annotation.docx")
    manual_choice = choose_downloads(manual, sources)
    assert len(sources) == 40
    assert "Quantum entanglement superconductors case37" in annotation
    assert "Fair fishery stock access case31" in annotation
    assert "Quantum entanglement superconductors case37" not in manual_text
    assert "Fair fishery stock access case31" not in manual_text
    assert "Coastal community bears fishery closure cost case01" in manual_text
    assert "Coastal community bears fishery closure cost case25" not in manual_text
    assert len(_ids(manual_choice["shortlist"])) == 24
    write_proof(
        "download-manual-list.txt",
        "\n".join(
            [
                "look-up download list:",
                listed,
                "",
                "student download list:",
                manual_text,
                "",
            ]
        ),
    )
    assert workspace is not None


def test_the_shortlist_stops_at_twelve_works_per_thousand_words(workspace, monkeypatch):
    """AC-4a-cap-1: The download shortlist has at most 12 distinct works per 1,000 words."""
    seq = open_sequence()
    _saved, _calls, choice = _gather(seq, monkeypatch)
    bounds = essay_cite_bounds(seq)
    candidates = _open_candidates(_card(seq))
    shortlist_rows = rows_for_download(seq, candidates, candidates)
    assert bounds["maximum"] == 24
    assert len(choice["full"]) == 40
    assert len(choice["plan_kept"]) == 30
    assert len(_ids(choice["shortlist"])) == 24
    assert len({row["url"] for row in shortlist_rows}) == 24
    write_proof(
        "download-cap-count.txt",
        "\n".join(
            [
                "words: 2000",
                "maximum: 24",
                f"gather: {len(choice['full'])}",
                f"support the plan: {len(_ids(choice['plan_kept']))}",
                f"shortlist: {len(_ids(choice['shortlist']))}",
                "",
            ]
        ),
    )
    assert workspace is not None


def test_the_shortlist_meets_the_essay_floor(workspace):
    """AC-4a-floor-1: The download shortlist meets the essay floor. A stated count wins."""
    silent = open_sequence()
    _brief(silent, "The assignment is 2,000 words.\n")
    _plan(silent)
    silent_choice = choose_downloads(silent, [_source(number) for number in range(1, 41)])
    silent_bounds = essay_cite_bounds(silent)
    assert silent_bounds["from"] != "stated"
    assert silent_bounds["minimum"] == 16
    assert len(_ids(silent_choice["shortlist"])) >= 16

    stated = open_sequence()
    _brief(stated, "The assignment is 2,000 words.\nUse at least 20 sources.\n")
    _plan(stated)
    stated_sources = [_source(number) for number in list(range(1, 23)) + [31, 32, 37, 38]]
    stated_choice = choose_downloads(stated, stated_sources)
    stated_bounds = essay_cite_bounds(stated)
    assert stated_bounds["from"] == "stated"
    assert stated_bounds["minimum"] == 20
    assert stated_bounds["minimum"] != 16
    assert len(_ids(stated_choice["plan_kept"])) == 22
    assert len(_ids(stated_choice["shortlist"])) >= 20
    assert len(_ids(stated_choice["shortlist"])) == 22
    ship_4a(stated, stated_sources, {})
    listed = _docx(work_dir(stated) / "output" / "download-list.docx")
    assert listed.count("Coastal community") == 22
    assert "Coastal community bears fishery closure cost case01" in listed
    assert "Fair fishery stock access case31" not in listed
    assert "Quantum entanglement superconductors case37" not in listed
    write_proof(
        "download-floor-count.txt",
        "\n".join(
            [
                f"silent floor: {silent_bounds['minimum']}",
                f"silent shortlist: {len(_ids(silent_choice['shortlist']))}",
                f"stated floor: {stated_bounds['minimum']}",
                f"stated shortlist: {len(_ids(stated_choice['shortlist']))}",
                "",
            ]
        ),
    )
    assert workspace is not None


def test_student_download_notes_stay_plain(workspace):
    """AC-public-1: Student-facing notes and the download list stay in plain words."""
    seq = open_sequence()
    _brief(seq, "The assignment is 2,000 words.\n")
    _plan(seq)
    ship_4a(seq, [_source(number) for number in range(1, 21)], {})
    listed = _docx(work_dir(seq) / "output" / "download-list.docx")
    helpers = (REPO / "docs" / "academic-writing-helpers.md").read_text(encoding="utf-8")
    question_line = return_sentence(seq, QUESTION_STEP)
    plan_line = return_sentence(seq, PLAN_STEP)
    assert _leaked(listed) == []
    assert _leaked(question_line) == []
    assert _leaked(plan_line) == []
    assert _leaked(helpers) == []
    assert "Critical note" not in question_line
    assert "Critical note" not in plan_line
    write_proof(
        "download-wording.txt",
        "\n".join(
            [
                f"list leaked: {_leaked(listed)}",
                f"question line leaked: {_leaked(question_line)}",
                f"plan line leaked: {_leaked(plan_line)}",
                f"helper leaked: {_leaked(helpers)}",
                "question line:",
                question_line,
                "plan line:",
                plan_line,
                "",
            ]
        ),
    )
    assert workspace is not None


def _length_only(seq: str) -> None:
    folder = essay_dir(seq)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text("The assignment is 2,000 words.\n", encoding="utf-8")


def _missing(monkeypatch, *, question: bool, plan: bool):
    calls: list[str] = []
    seq = open_sequence()
    if question:
        _brief(seq, "The assignment is 2,000 words.\n")
    else:
        _length_only(seq)
    if plan:
        _plan(seq)
    brief = (essay_dir(seq) / "brief.md").read_text(encoding="utf-8")
    _install(monkeypatch, calls)
    if question:
        saved = _confirm(seq, essay_dig)
        return seq, saved, calls, _choice(seq), brief
    searched: list[str] = []

    def fake(url, headers=None):
        searched.append(str(url))
        return {"results": []}

    monkeypatch.setattr("essay_writer.research.search._get_json", fake)
    saved = essay_dig(seq, "fishery closure", "preview")
    assert searched == [], searched
    assert saved["ok"] is False, saved
    assert saved["reason"] == ASK_QUESTION
    choice = choose_downloads(seq, [_work(number) for number in range(1, 41)])
    return seq, saved, calls, choice, brief


def _manual(seq: str) -> str:
    ship_4a(seq, [_source(number) for number in range(1, 41)], {})
    return _docx(work_dir(seq) / "output" / "download-list.docx")


def _extract(saved: dict, calls: list[str], choice: dict, listed: str, target: str) -> str:
    return "\n".join(
        [
            f"return to: {target}",
            f"next: {saved.get('next')}",
            "download ready: no",
            "download set:",
            "(empty)",
            f"automatic downloads: {len(calls)}",
            f"gather kept: {len(choice['full'])}",
            "manual download list:",
            listed,
            "",
        ]
    )


def test_a_missing_question_returns_before_any_download(workspace, monkeypatch):
    """AC-4a-miss-q-1: A missing essay question asks for the question and downloads nothing."""
    seq, saved, calls, choice, _brief_text = _missing(monkeypatch, question=False, plan=True)
    listed = _manual(seq)
    works = [_source(number) for number in range(1, 41)]
    sentence = return_sentence(seq, QUESTION_STEP)
    assert saved["reason"] == ASK_QUESTION
    assert saved["wrote"] is False
    assert "downloads" not in saved
    assert "confirm the essay question" in sentence
    assert "before any papers are downloaded" in sentence
    assert "Stage 3" not in sentence
    assert calls == []
    assert not (work_dir(seq) / "search-results.json").exists()
    assert choice["ready"] is False
    assert choice["return_to"] == QUESTION_STEP
    assert choice["shortlist"] == []
    assert len(choice["full"]) == 40
    held = download_hold(seq, works)
    assert held is not None
    assert held["return_to"] == QUESTION_STEP
    assert rows_for_download(seq, works, works) == []
    assert "Nothing is waiting on this list." in listed
    assert "10.1000/case01" not in listed
    assert "10.1000/case37" not in listed
    write_proof(
        "missing-question-return.txt",
        _extract(saved, calls, choice, listed, "question-confirm step"),
    )
    assert workspace is not None


def test_a_missing_plan_returns_before_any_download(workspace, monkeypatch):
    """AC-4a-miss-plan-1: A missing plan returns to the plan stage and downloads nothing."""
    seq, _saved, _calls, choice, _brief_text = _missing(monkeypatch, question=True, plan=False)
    listed = _manual(seq)
    works = [_source(number) for number in range(1, 41)]
    held = download_hold(seq, works)
    assert held is not None
    assert held["return_to"] == PLAN_STEP
    assert "Write the plan" in held["next"]
    assert "No papers are downloaded until that plan is saved." in held["next"]
    assert choice["ready"] is False
    assert choice["return_to"] == PLAN_STEP
    assert choice["shortlist"] == []
    assert len(choice["full"]) == 40
    assert rows_for_download(seq, works, works) == []
    assert "Nothing is waiting on this list." in listed
    assert "10.1000/case01" not in listed
    write_proof(
        "missing-plan-return.txt",
        _extract(held, [], choice, listed, "plan stage"),
    )
    assert workspace is not None


def test_both_missing_returns_to_the_question_first(workspace, monkeypatch):
    """AC-4a-miss-both-1: When the question and the plan are both missing, the gather asks for the question first."""
    seq, saved, calls, choice, _brief_text = _missing(monkeypatch, question=False, plan=False)
    listed = _manual(seq)
    sentence = return_sentence(seq, QUESTION_STEP)
    held = download_hold(seq, [_source(number) for number in range(1, 41)])
    assert held is not None
    assert held["return_to"] == QUESTION_STEP
    assert saved["reason"] == ASK_QUESTION
    assert choice["return_to"] == QUESTION_STEP
    assert choice["shortlist"] == []
    assert calls == []
    assert not (work_dir(seq) / "search-results.json").exists()
    assert "confirm the essay question" in sentence
    assert "Stage 3" not in sentence
    assert "Nothing is waiting on this list." in listed
    assert "10.1000/case37" not in listed
    write_proof(
        "missing-both-return.txt",
        _extract(saved, calls, choice, listed, "question-confirm step"),
    )
    assert workspace is not None


def test_a_missing_step_keeps_the_gather_without_downloading_it(workspace, monkeypatch):
    """AC-4a-miss-keep-1: The gathered list may stay. It is not the download set."""
    sections: list[str] = []
    for question, plan, target in (
        (False, True, "question-confirm step"),
        (True, False, "plan stage"),
        (False, False, "question-confirm step"),
    ):
        seq, saved, calls, choice, _brief_text = _missing(monkeypatch, question=question, plan=plan)
        listed = _manual(seq)
        if not question:
            assert saved["reason"] == ASK_QUESTION
            assert calls == []
            assert choice["shortlist"] == []
            assert choice["return_to"] == QUESTION_STEP
            assert len(choice["full"]) == 40
            assert "Quantum entanglement" not in listed
            assert "Coastal community bears fishery closure cost case01" not in listed
            sections.extend(
                [
                    f"return to: {target}",
                    "gather written: no",
                    f"download set: {len(choice['shortlist'])}",
                    f"automatic downloads: {len(calls)}",
                    "manual download list:",
                    listed,
                    "",
                ]
            )
            continue
        hits = _card(seq)["openalex"]["hits"]
        candidates = _open_candidates(_card(seq))
        held = download_hold(seq, candidates)
        titles = [str(hit["title"]) for hit in hits]
        annotation = _docx(work_dir(seq) / "output" / "annotation.docx")
        assert len(hits) == 40
        assert len(choice["full"]) == 40
        assert choice["shortlist"] == []
        assert held is not None
        assert held["return_to"] == PLAN_STEP
        assert rows_for_download(seq, candidates, candidates) == []
        assert any(title.startswith("Quantum") for title in titles)
        assert any(title.startswith("Coastal community") for title in titles)
        assert "Quantum entanglement" not in listed
        assert "Coastal community bears fishery closure cost case01" not in listed
        assert "Quantum entanglement" in annotation or "Coastal community" in annotation
        sections.extend(
            [
                f"return to: {target}",
                f"download set: {len(choice['shortlist'])}",
                "shortlist downloads: 0",
                f"gather kept: {len(hits)}",
                "manual download list:",
                listed,
                "one kept title:",
                titles[0],
                "",
            ]
        )
    write_proof("missing-gather-kept.txt", "\n".join(sections))
    assert workspace is not None


def test_a_missing_step_does_not_invent_a_question_or_start_the_essay(workspace, monkeypatch):
    """AC-4a-miss-no-invent-1: No question or plan is invented, and the essay write does not start."""
    lines: list[str] = []
    for question, plan in ((False, False), (True, False), (False, True)):
        seq, saved, _calls, _choice, brief = _missing(monkeypatch, question=question, plan=plan)
        assert (essay_dir(seq) / "brief.md").read_text(encoding="utf-8") == brief
        assert not (essay_dir(seq) / "brief-meta.json").exists()
        if question:
            assert confirmed_question(seq) == QUESTION
        else:
            assert saved["reason"] == ASK_QUESTION
            assert confirmed_question(seq) == ""
        if plan:
            assert note_path(seq, "3").is_file()
        else:
            assert not note_path(seq, "3").is_file()
        assert not (work_dir(seq) / "tracking" / "5.md").is_file()
        assert not (work_dir(seq) / "output" / f"{seq}.docx").exists()
        assert "Stage 5" not in str(saved.get("next"))
        assert "first draft" not in str(saved.get("next")).casefold()
        lines.extend(
            [
                f"question stored: {confirmed_question(seq) or '(none)'}",
                f"plan file: {'yes' if plan else 'no'}",
                "essay file: no",
                f"next: {saved.get('next')}",
                "",
            ]
        )
    write_proof("missing-no-invent.txt", "\n".join(lines))
    assert workspace is not None


def _ranked_works() -> list[dict[str, str]]:
    return [
        {
            "title": "Fishery ledger",
            "doi": "10.1000/a-early",
            "author": "Ann Early",
            "year": "2020",
            "url": "https://library.example/a-early",
        },
        {
            "title": "Fishery eastern ledger berth capacity",
            "doi": "10.1000/z-late",
            "author": "Zed Late",
            "year": "2021",
            "url": "https://library.example/z-late",
        },
    ]


def test_the_shortlist_ranks_by_the_plan_not_by_the_work_id(workspace):
    """Under the cap, the closer plan match stays. A later id is not dropped for an earlier letter."""
    seq = open_sequence()
    _brief(seq, "The assignment is 50 words.\n")
    path = note_path(seq, "3")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_tracking(
            "3",
            status="final",
            look="The eastern ledger records berth capacity.",
            essay_id=seq,
        ),
        encoding="utf-8",
    )
    choice = choose_downloads(seq, _ranked_works())
    assert choice["ready"] is True
    assert choice["maximum"] == 1
    assert [row["doi"] for row in choice["shortlist"]] == ["10.1000/z-late"]
    tied = [
        {
            "title": "Fishery ledger",
            "doi": "10.1000/z-first",
            "author": "Zed First",
            "year": "2020",
            "url": "https://library.example/z-first",
        },
        {
            "title": "Fishery ledger",
            "doi": "10.1000/a-second",
            "author": "Ann Second",
            "year": "2020",
            "url": "https://library.example/a-second",
        },
    ]
    tie = choose_downloads(seq, tied)
    assert [row["doi"] for row in tie["shortlist"]] == ["10.1000/z-first"]
    assert workspace is not None


def test_a_draft_plan_does_not_start_downloads(workspace):
    """A draft plan is not saved. The student goes back to the plan, and nothing is downloaded."""
    seq = open_sequence()
    _brief(seq, "The assignment is 1,000 words.\n")
    path = note_path(seq, "3")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_tracking(
            "3",
            status="draft",
            look="The eastern ledger records berth capacity.",
            essay_id=seq,
        ),
        encoding="utf-8",
    )
    choice = choose_downloads(seq, _ranked_works())
    assert choice["ready"] is False
    assert choice["return_to"] == PLAN_STEP
    assert choice["shortlist"] == []
    assert rows_for_download(seq, _ranked_works(), _ranked_works()) == []
    missing_question = open_sequence()
    _length_only(missing_question)
    path = note_path(missing_question, "3")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_tracking("3", status="final", look=PLAN, essay_id=missing_question),
        encoding="utf-8",
    )
    both = choose_downloads(missing_question, _ranked_works())
    assert both["return_to"] == QUESTION_STEP
    assert both["shortlist"] == []
    assert workspace is not None


def _vnext_contract(
    *,
    question: str = QUESTION,
    headings: tuple[str, ...] = ("Introduction", "Coastal recovery costs", "Conclusion"),
    target_words: int = 2000,
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question=question,
        word_band=WordBand(
            min_words=target_words - 400,
            max_words=target_words + 400,
            target_words=target_words,
        ),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=headings,
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=100.0,
                top_band_description="Uses peer-reviewed sources.",
            ),
        ),
        gather_floor=12,
    )


def test_overrides_apply_only_when_legacy_brief_and_plan_are_absent(workspace):
    """Overrides unblock vNext calls without replacing existing legacy brief or plan files."""
    seq = open_sequence()
    works = [_source(number) for number in (1, 31, 37)]

    # Without overrides and without brief.md / tracking/3.md, behavior is unchanged.
    missing = choose_downloads(seq, works)
    assert missing["ready"] is False
    assert missing["return_to"] == QUESTION_STEP
    held_missing = download_hold(seq, works)
    assert held_missing is not None
    assert held_missing["return_to"] == QUESTION_STEP
    assert rows_for_download(seq, works, works) == []

    # Overrides supply fallback question (whitespace-collapsed) and plan text.
    overridden = choose_downloads(
        seq,
        works,
        question_override=f"  {QUESTION.replace(' ', '  ')}  ",
        plan_override=PLAN,
    )
    assert overridden["ready"] is True
    assert overridden["return_to"] is None
    assert [row["id"] for row in overridden["shortlist"]] == ["case01"]
    assert download_hold(seq, works, question_override=QUESTION, plan_override=PLAN) is None
    assert [
        row["id"]
        for row in rows_for_download(
            seq, works, works, question_override=QUESTION, plan_override=PLAN
        )
    ] == ["case01"]

    # When legacy brief.md and tracking/3.md exist, they take precedence over overrides.
    legacy_seq = open_sequence(OTHER)
    _brief(legacy_seq, "The assignment is 2,000 words.\n")
    _plan(legacy_seq)
    precedence = choose_downloads(
        legacy_seq,
        works,
        question_override="Quantum entanglement superconductors",
        plan_override="Quantum superconductors",
    )
    assert precedence["ready"] is True
    assert [row["id"] for row in precedence["shortlist"]] == ["case01"]
    assert workspace is not None


def test_ship_4a_uses_vnext_contract_and_claim_graph_without_legacy_brief(workspace):
    """ship_4a reads vNext contract/claim-graph when brief.md and tracking/3.md do not exist."""
    seq = open_sequence()
    assert not (essay_dir(seq) / "brief.md").exists()
    assert not note_path(seq, "3").exists()

    store = SequenceStore(seq)
    store.save_contract(_vnext_contract(), actor="student")
    sources = [_source(1), _source(31), _source(37)]

    delivered = ship_4a(seq, sources, {})
    assert "return_to" not in delivered
    assert delivered.get("download_ready") is not False
    assert "Question: the brief does not name one" not in str(delivered.get("next") or "")
    listed = _docx(work_dir(seq) / "output" / "download-list.docx")
    assert "Coastal community bears fishery closure cost case01" in listed
    assert "Quantum entanglement superconductors case37" not in listed

    # Saving a ClaimGraph steers the plan filter using thesis_or_purpose + node.claim_text.
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Fair fishery stock access protects local fleets.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Fishery access rules shape stock equity.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1"),),
                ),
            ),
        ),
        actor="assistant",
    )
    delivered_graph = ship_4a(seq, sources, {})
    assert "return_to" not in delivered_graph
    assert delivered_graph.get("download_ready") is not False
    graph_listed = _docx(work_dir(seq) / "output" / "download-list.docx")
    assert "Fair fishery stock access case31" in graph_listed
    assert "Quantum entanglement superconductors case37" not in graph_listed
    assert workspace is not None
