"""Which gathered works annotated bibliography downloads.

The gather may stay long. After that list exists, works that are not
relevant to the confirmed question are dropped. From what remains, the
works that support the stage 3 plan are the download set. That set stays
within the essay cite cap, and it stays at least at the essay floor when
enough supporting works were gathered.

A missing confirmed question or a missing stage 3 plan does not turn the
full gather into the download set. The student goes back to the earlier
missing step, and the download set is empty. The gather itself may stay.
Nothing here fetches a file or invents a work, a question, or a plan.
"""

from __future__ import annotations

import json
import re
from typing import Any

from essay_writer.brief.assignment_gate import (
    assignment_requirements,
    confirmed_question,
    question_gap_line,
    read_assignment,
    study_defaults_allowed,
)
from essay_writer.brief.brief_checks import BRIEF_GENRE, brief_file_genre
from essay_writer.brief.brief_contract import has_mapping
from essay_writer.citations.cite_open import source_by_short_id
from essay_writer.citations.textutil import COMMON_STOPWORDS, fold_name
from essay_writer.citations.writer_markers import marker_ids
from essay_writer.research.min_sources import assignment_floor, cap_for_words
from essay_writer.research.sources import stable_source_id, token_overlap
from essay_writer.student_voice import say
from essay_writer.workspace.paths import STAGE_POINTER_REL, module_code, work_dir
from essay_writer.workspace.state import STAGE_COMMIT, raise_if_journal_damaged

# The earlier step the student completes before any download is chosen.
QUESTION_STEP = "question-confirm"
PLAN_STEP = "plan"

_STOP = COMMON_STOPWORDS | frozenset(
    {
        "are",
        "as",
        "at",
        "be",
        "by",
        "how",
        "into",
        "is",
        "it",
        "was",
        "were",
        "what",
        "when",
        "which",
        "who",
    }
)


def essay_cite_bounds(essay_id: str) -> dict[str, Any]:
    """Minimum and maximum distinct works for the essay, not the saved sources.

    A stated count is the minimum. When it is above the rate cap, it is also
    the maximum. The rate is not added to the stated number.
    """

    floor = assignment_floor(essay_id)
    raw_floor = floor.get("floor")
    minimum = raw_floor if isinstance(raw_floor, int) and not isinstance(raw_floor, bool) else 0
    words = floor.get("words")
    counted = words if isinstance(words, int) and not isinstance(words, bool) else None
    maximum = cap_for_words(counted)
    if maximum is not None and minimum > maximum:
        maximum = minimum
    return {
        "minimum": minimum,
        "maximum": maximum,
        "words": counted,
        "from": floor.get("floor_from") or "",
    }


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _stems(text: str) -> set[str]:
    found: set[str] = set()
    for word in re.findall(r"[a-z0-9]+", text.casefold()):
        if len(word) < 4 or word in _STOP:
            continue
        found.add(_stem(word))
    return found


def work_is_relevant(work: dict[str, Any], question: str, plan: str) -> bool:
    """True when the title bears on both the question and the plan.

    Being on the saved sources is not relevance.
    """
    title = work.get("title")
    if not isinstance(title, str) or not title.strip():
        return False
    if not question.strip() or not plan.strip():
        return False
    title_words = _stems(title)
    if not title_words:
        return False
    return bool(title_words & _stems(question)) and bool(title_words & _stems(plan))


def _inner(source: dict[str, Any]) -> str:
    stored = source.get("in_text")
    if not isinstance(stored, str):
        return ""
    text = stored.strip()
    if text.startswith("(") and text.endswith(")"):
        return text[1:-1].strip()
    return text


def _id_match(token: str, source: dict[str, Any]) -> bool:
    ident = source.get("id")
    if not isinstance(ident, str) or not ident.strip():
        return False
    return fold_name(token).casefold() == fold_name(ident).casefold()


def _short_match(token: str, source: dict[str, Any]) -> bool:
    inner = _inner(source)
    return bool(inner and fold_name(inner).casefold() == fold_name(token).casefold())


def works_for_token(token: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Works named by this token.

    A source id names that work. A short form names a work only when one
    stored work uses it. A shared short form does not choose one work.
    """
    by_id = [source for source in sources if _id_match(token, source)]
    if by_id:
        return by_id[:1] if len(by_id) == 1 else []
    short = [source for source in sources if _short_match(token, source)]
    if len(short) == 1:
        return short
    return []


def cited_source_ids(text: str, sources: list[dict[str, Any]]) -> list[str]:
    """Distinct source ids the essay text cites via source markers."""

    found: list[str] = []
    seen: set[str] = set()
    for short_id in marker_ids(text):
        hit = source_by_short_id(short_id, sources)
        if hit is None:
            continue
        ident = hit.get("id") or hit.get("source_id")
        if not isinstance(ident, str) or not ident.strip() or ident in seen:
            continue
        seen.add(ident)
        found.append(ident)
    return found


def _title(work: dict[str, Any]) -> str:
    title = work.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return ""


def matches_question(work: dict[str, Any], question: str) -> bool:
    """True when the title shares a word with the confirmed question."""
    title = _title(work)
    if not title or not question.strip():
        return False
    return bool(_stems(title) & _stems(question))


def supports_argument(work: dict[str, Any], question: str, plan: str) -> bool:
    """True when the title supports the plan, not only the question.

    Words the plan copies from the question are not the argument. When the
    plan adds no word of its own, the plan text is the argument.
    """
    title = _title(work)
    if not title or not plan.strip():
        return False
    title_stems = _stems(title)
    plan_stems = _stems(plan)
    argument = plan_stems - _stems(question)
    if not argument:
        argument = plan_stems
    return bool(title_stems & argument)


def _work_id(work: dict[str, Any]) -> str:
    ident = stable_source_id(work)
    if ident:
        return ident
    title = _title(work).casefold()
    url_value = work.get("url")
    url = url_value if isinstance(url_value, str) else ""
    doi_value = work.get("doi")
    doi = doi_value if isinstance(doi_value, str) else ""
    return "row:" + title + "|" + doi.casefold().strip() + "|" + url.strip()


def _question_text(essay_id: str) -> str:

    return confirmed_question(essay_id)


def _plan_genre(essay_id: str) -> str | None:
    record = assignment_requirements(essay_id)
    if record.get("active") is True:
        prescribed = record.get("format")
        if not isinstance(prescribed, str) or not prescribed.strip():
            return None
        name = prescribed.strip().casefold()
        return "diary" if name == "reflective diary" else name
    parsed = brief_file_genre(essay_id)
    if isinstance(parsed, str) and parsed.strip():
        return parsed.strip().casefold()
    if study_defaults_allowed(essay_id):
        genre = BRIEF_GENRE.get(module_code(essay_id), {}).get("genre")
        if genre in {"essay", "report"}:
            return genre
    return None


def _plan_stage_title(genre: str | None) -> str:
    if genre == "diary":
        return "Write a diary plan"
    if genre == "report":
        return "Write a report plan"
    if genre == "essay":
        return "Write an essay plan"
    if isinstance(genre, str) and genre not in {"essay", "report", "diary"}:
        return "Write the plan" if has_mapping(genre) else "Brief mapping missing"
    return "Write the plan"


def _plan_text(essay_id: str) -> str:
    """The saved stage 3 plan. A draft note is not a saved plan."""
    root = work_dir(essay_id)
    pointer_file = root / STAGE_POINTER_REL
    commit_file = root / STAGE_COMMIT
    if pointer_file.is_file() or commit_file.is_file():
        raise_if_journal_damaged(root)
        saved: list[Any] = []
        if commit_file.is_file():
            try:
                commit_data = json.loads(commit_file.read_text(encoding="utf-8"))
                ptr = commit_data.get("pointer") if isinstance(commit_data, dict) else None
                if isinstance(ptr, dict) and isinstance(ptr.get("saved"), list):
                    saved = ptr["saved"]
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                saved = []
        elif pointer_file.is_file():
            try:
                ptr_data = json.loads(pointer_file.read_text(encoding="utf-8"))
                if isinstance(ptr_data, dict) and isinstance(ptr_data.get("saved"), list):
                    saved = ptr_data["saved"]
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                saved = []
        if "3" not in saved:
            return ""
    note_file = root / "tracking" / "3.md"
    if not note_file.is_file():
        return ""
    try:
        text = note_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    marker = "\n## Final look\n\n"
    if marker not in text:
        return ""
    header, body = text.split(marker, 1)
    if "\n## " in header or "Status: final" not in header.splitlines():
        return ""
    return body.removesuffix("\n").strip()


def _argument_overlap(work: dict[str, Any], question: str, plan: str) -> int:
    title = _title(work)
    if not title or not plan.strip():
        return 0
    argument = _stems(plan) - _stems(question)
    if not argument:
        argument = _stems(plan)
    return len(_stems(title) & argument)


def _cap(
    rows: list[dict[str, Any]],
    maximum: int | None,
    question: str,
    plan: str,
) -> list[dict[str, Any]]:
    """Keep the works that fit the plan best, up to the cap.

    A tie keeps the earlier gathered work. The work id is not the order.
    """
    if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 1:
        return list(rows)
    ranked = sorted(
        range(len(rows)),
        key=lambda index: (-_argument_overlap(rows[index], question, plan), index),
    )
    chosen = set(ranked[:maximum])
    return [row for index, row in enumerate(rows) if index in chosen]


def missing_step(question: str, plan: str) -> str | None:
    """The earlier missing step. The essay question comes before the plan."""
    if question.strip() and plan.strip():
        return None
    if not question.strip():
        return QUESTION_STEP
    return PLAN_STEP


def return_sentence(essay_id: str, step: str) -> str:
    """Plain sentence that sends the student back to the missing step.

    The plan sentence is the same stage-opening line used after a save.
    The question sentence uses the same gap line the opening already speaks.
    """
    if step == PLAN_STEP:
        title = _plan_stage_title(_plan_genre(essay_id))
        opening = f"Start {title} in this chat."
        return f"{opening} No papers are downloaded until that plan is saved."

    record = read_assignment(essay_id)
    gap = question_gap_line(essay_id, record.get("question"))
    return f"{gap} Go back and confirm the essay question before any papers are downloaded."


def choose_downloads(essay_id: str, works: list[dict[str, Any]]) -> dict[str, Any]:
    """Full list, question filter, then the plan shortlist used for downloads.

    A missing question or a missing plan does not use the full gather as
    the download set. The student goes back to the earlier missing step,
    and the shortlist is empty. The full list stays on ``full``. The works
    are not trimmed to fill a floor, and a work is not invented to fill one.
    """
    rows = [item for item in works if isinstance(item, dict)]
    bounds = essay_cite_bounds(essay_id)
    minimum = int(bounds.get("minimum") or 0)
    maximum = bounds.get("maximum")
    if not isinstance(maximum, int) or isinstance(maximum, bool):
        maximum = None
    question = _question_text(essay_id)
    plan = _plan_text(essay_id)
    step = missing_step(question, plan)
    if step is not None:
        return {
            "ready": False,
            "full": rows,
            "question_kept": [],
            "question_dropped": [],
            "plan_kept": [],
            "shortlist": [],
            "minimum": minimum,
            "maximum": maximum,
            "return_to": step,
        }
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for row in rows:
        if matches_question(row, question):
            kept.append(row)
        else:
            dropped.append(row)
    plan_kept = [row for row in kept if supports_argument(row, question, plan)]
    return {
        "ready": True,
        "full": rows,
        "question_kept": kept,
        "question_dropped": dropped,
        "plan_kept": plan_kept,
        "shortlist": _cap(plan_kept, maximum, question, plan),
        "minimum": minimum,
        "maximum": maximum,
        "return_to": None,
    }


def download_hold(essay_id: str, works: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Student return when the download set cannot be chosen yet.

    None when the confirmed question and the stage 3 plan are both present.
    The caller then keeps the existing shortlist. This does not invent a
    question or a plan, and it does not fetch a file.
    """

    choice = choose_downloads(essay_id, works)
    step = choice.get("return_to")
    if choice.get("ready") is True or not isinstance(step, str):
        return None
    return {
        "ready": False,
        "return_to": step,
        "download_set": [],
        "full": choice["full"],
        "next": say(return_sentence(essay_id, step)),
    }


def _on_shortlist(row: dict[str, Any], other: dict[str, Any]) -> bool:
    """True when the stable id matches, or the opened-file tokens overlap."""

    ident = stable_source_id(row)
    if ident and ident == stable_source_id(other):
        return True
    return token_overlap(row, other)


def rows_for_download(
    essay_id: str,
    rows: list[dict[str, Any]],
    works: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Rows from ``rows`` that belong to the download shortlist of ``works``.

    A missing question or a missing plan yields no rows. The full gather is
    not returned as the download set.
    """
    choice = choose_downloads(essay_id, works)
    picked = [item for item in rows if isinstance(item, dict)]
    if not choice["ready"]:
        return []
    shortlist = choice["shortlist"]
    return [row for row in picked if any(_on_shortlist(row, item) for item in shortlist)]
