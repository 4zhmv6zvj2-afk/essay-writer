"""Stage 7 ask, then edit. The delta lists changed claim and limit sentences.

Word saves at stage 7 and stage 9 rewrite first-draft.md in the sequence
folder in that same step. That note is not a second student file.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from essay_writer.brief.brief_io import module_brief_text
from essay_writer.brief.diary import diary_ask
from essay_writer.citations.textutil import sentences
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
    paragraph_text,
)
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.records import read_json, write_json

_GLOSSARY = re.compile(r"\b(means|stands for|short for|that is)\b", re.IGNORECASE)
_LOCATOR = re.compile(r"\b(available at|doi:|pp?\.\s*\d+)\b", re.IGNORECASE)
_CLAIM = re.compile(
    r"\b(because|shows|finds|limit|claim|argues|suggests|reduces|rose|fell)\b", re.IGNORECASE
)
_YEAR_OR_PCT = re.compile(r"\b(?:19|20)\d{2}\b|\b\d+(?:\.\d+)?%|\[@S\d+", re.IGNORECASE)
_VAGUE = re.compile(
    r"\b(?:many|some|various|several|often|generally|broadly|overall|others|significant|important)\b",
    re.IGNORECASE,
)
_COVER_META = re.compile(
    r"^(?:word count|module|sequence|programme|program|student|registration|date)\s*:",
    re.IGNORECASE,
)
_BRIEF_QUESTION = re.compile(
    r"^(?:assignment\s+question|question|prompt|task)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_REFERENCE_HEADINGS = frozenset({"references", "bibliography", "reference list", "works cited"})
_FINDING_SKIP = re.compile(
    r"^(?:overall judgement|verdict|pass|fail|summary|north star|claim checks|checks pass|"
    r"what the mark scheme scores|how to score high|top band|independent review|stage \d+|"
    r"no mark scheme is on this module|the assignment question is answered|"
    r"the brief lists percentage weights|format\s*:)\b",
    re.IGNORECASE,
)
_MAX_HOST_QUESTIONS = 5
_MAX_DERIVED_QUESTIONS = 4


def _record_path(essay_id: str):
    return work_dir(essay_id) / "tracking" / "stage7.json"


def load_stage7(essay_id: str) -> dict[str, Any]:
    path = _record_path(essay_id)
    blank: dict[str, Any] = {
        "asked": False,
        "edited": False,
        "questions": [],
        "answers": "",
        "delta": [],
        "comments": "",
    }
    data = read_json(path)
    if data is None:
        return blank
    blank["asked"] = data.get("asked") is True
    blank["edited"] = data.get("edited") is True
    questions = data.get("questions")
    if isinstance(questions, list):
        blank["questions"] = [item for item in questions if isinstance(item, str)]
    answers = data.get("answers")
    if isinstance(answers, str):
        blank["answers"] = answers
    delta = data.get("delta")
    if isinstance(delta, list):
        blank["delta"] = [item for item in delta if isinstance(item, str)]
    comments = data.get("comments")
    if isinstance(comments, str):
        blank["comments"] = comments
    return blank


def save_stage7(essay_id: str, record: dict[str, Any]) -> None:
    write_json(_record_path(essay_id), record, mkdir=True)


def stage7_edited(essay_id: str) -> bool:
    return load_stage7(essay_id).get("edited") is True


_NO_CHANGE_PARTS = frozenset(
    {
        "all fine",
        "all good",
        "fine",
        "fine as is",
        "fine as it is",
        "keep as is",
        "keep it as is",
        "leave as is",
        "leave it as is",
        "looks fine",
        "looks good",
        "looks good to me",
        "none",
        "no change",
        "no changes",
        "no edit",
        "no edits",
        "nothing",
        "nothing to change",
    }
)
_QUOTE_TRANSLATE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)
_NO_CHANGE_COURTESY_SUFFIX = re.compile(r"(?:[,\s]+(?:needed|required|thanks|thank you|please))+$")
_SKIP_COURTESY_SUFFIX = re.compile(r"(?:[,\s]+(?:thanks|thank you|please))+$")


def _normalize_stage7_reply(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_QUOTE_TRANSLATE)).strip().casefold()


def answers_mean_no_change(answers: str | None) -> bool:
    """True when the reply says the draft should stay as it is (including skip)."""
    if not isinstance(answers, str):
        return False
    if answers_mean_skip(answers):
        return True
    folded = _normalize_stage7_reply(answers).strip(" \"'.!?")
    if not folded:
        return False
    folded = _NO_CHANGE_COURTESY_SUFFIX.sub("", folded).strip(" \"'.!?,")
    if not folded:
        return False
    raw_parts = [
        part.strip(" \"'.!?")
        for part in re.split(r"\s*/\s*|\s*,\s*|\s+and\s+", folded)
        if part.strip(" \"'.!?")
    ]
    if not raw_parts:
        return False
    cleaned_parts: list[str] = []
    for part in raw_parts:
        core = _NO_CHANGE_COURTESY_SUFFIX.sub("", part).strip(" \"'.!?,")
        if not core:
            return False
        cleaned_parts.append(core)
    return all(part in _NO_CHANGE_PARTS or answers_mean_skip(part) for part in cleaned_parts)


_SKIP_PROBES = frozenset(
    {
        "skip",
        "skipped",
        "skip it",
        "skip this",
        "skip them",
        "skip the questions",
        "skip questions",
        "skip question",
        "skip feedback",
        "skip for now",
    }
)


def answers_mean_skip(answers: str | None) -> bool:
    """True when the reply is a standalone request to skip the stage 7 questions."""
    if not isinstance(answers, str):
        return False
    folded = _normalize_stage7_reply(answers).strip(" \"'.!?")
    if not folded or len(folded) > 48:
        return False
    core = _SKIP_COURTESY_SUFFIX.sub("", folded).strip(" \"'.!?,")
    if not core:
        return False
    return core in _SKIP_PROBES


def _normalize_host_questions(questions: list[str] | None) -> list[str]:
    """Clean and deduplicate optional host-supplied tailored Stage 7 questions."""
    if not isinstance(questions, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in questions:
        if not isinstance(item, str):
            continue
        text = re.sub(r"\s+", " ", item).strip()
        if not text:
            continue
        folded = text.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        cleaned.append(text)
        if len(cleaned) >= _MAX_HOST_QUESTIONS:
            break
    return cleaned


def note_questions(
    essay_id: str,
    questions: list[str] | None = None,
) -> dict[str, Any]:
    """Essay Bot has read the stage 6 draft and asked tailored questions. No edit yet."""
    record = load_stage7(essay_id)
    supplied = _normalize_host_questions(questions)
    record["asked"] = True
    record["questions"] = supplied or questions_for(essay_id)
    record["edited"] = False
    save_stage7(essay_id, record)
    return {
        "questions": record["questions"],
        "draft_read": bool(draft_text(essay_id)),
        "file_work": "chat",
        "delta": [],
    }


ASK_FIRST = "Ask the questions in this chat before editing from the answers."
NEED_ANSWERS = "The edits need the answers to those questions."
NEED_EDIT = (
    "Send the edited sentences from those answers, or say there are no changes. "
    "Do not invent the sentences."
)
NEED_CHECK = (
    "The light check needs currency, and academic tone or clarity, before the edit is kept."
)


def _stage7_block(reason: str) -> dict[str, Any]:
    """A missed stage 7 step names the next ask. It does not sit silent."""
    return {"ok": False, "reason": reason, "next": reason}


def note_edits(
    essay_id: str,
    *,
    answers: str | None,
    edited: str | None,
    web_check: object,
) -> dict[str, Any]:
    """Edits from the answers, after the questions. The door does not invent sentences."""
    record = load_stage7(essay_id)
    if not record.get("asked"):
        return _stage7_block(ASK_FIRST)
    if not isinstance(answers, str) or not answers.strip():
        return _stage7_block(NEED_ANSWERS)
    no_change = answers_mean_no_change(answers) or answers_mean_skip(answers)
    kept = edited if isinstance(edited, str) else ""
    if not kept.strip():
        if no_change:
            # Nothing new was written. Keep the stage 6 draft that is already there.
            kept = draft_text(essay_id)
        else:
            return _stage7_block(NEED_EDIT)
    if web_check is None and no_change:
        # "No changes" is the light check: currency and tone already stand.
        web_check = {"currency": True, "tone": True, "clarity": True}
    if not web_check_ready(web_check):
        return _stage7_block(NEED_CHECK)
    delta = claim_delta(draft_text(essay_id), kept)
    record["edited"] = True
    record["answers"] = answers.strip()
    record["delta"] = delta
    record["comments"] = comment_text(
        {
            "questions": record.get("questions") or questions_for(essay_id),
            "answers": answers.strip(),
            "delta": delta,
        }
    )
    save_stage7(essay_id, record)
    return {
        "ok": True,
        "answers": answers.strip(),
        "edited": kept,
        "webCheck": web_check,
        "questions": record.get("questions") or [],
        "draft_read": bool(draft_text(essay_id)),
        "file_work": "chat",
        "delta": delta,
    }


def _read_bounded_markdown(path: Path, max_bytes: int = MAX_DOCX_TEXT_CHARS) -> str:
    """Read a regular non-symlink UTF-8 markdown file within a strict byte limit."""
    if path.is_symlink():
        return ""
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError:
        return ""
    chunks: list[bytes] = []
    total = 0
    limit = max_bytes + 1
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return ""
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
    except OSError:
        return ""
    finally:
        os.close(fd)
    if total > max_bytes:
        return ""
    try:
        return b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        return ""


def draft_text(essay_id: str) -> str:
    """Text of the saved draft Word file, or first-draft.md when no Word file exists."""
    path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if path.is_file() and not path.is_symlink():
        try:
            document = open_docx_safe(path)
        except DOCX_OPEN_ERRORS:
            document = None
        if document is not None:
            lines: list[str] = []
            total_chars = 0
            for paragraph in document.paragraphs:
                line = paragraph_text(paragraph).strip()
                if not line:
                    continue
                total_chars += len(line)
                if total_chars > MAX_DOCX_TEXT_CHARS:
                    break
                lines.append(line)
            if lines:
                return "\n".join(lines)
    md_path = work_dir(essay_id) / "first-draft.md"
    if md_path.is_file() and not md_path.is_symlink():
        text = _read_bounded_markdown(md_path).strip()
        if text:
            return text
    return ""


def _clip(text: str, limit: int) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip().strip('"')
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut or cleaned[: limit - 1]}…"


def _is_cover_line(line: str, essay_id: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if stripped.casefold() == essay_id.casefold():
        return True
    return bool(_COVER_META.match(stripped))


def _draft_headings_and_paragraphs(essay_id: str) -> tuple[list[str], list[str]]:
    """Extract section headings and body paragraphs from the saved .docx, first-draft.md, or draft.json."""
    headings: list[str] = []
    paragraphs: list[str] = []
    docx_path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if docx_path.is_file() and not docx_path.is_symlink():
        try:
            document = open_docx_safe(docx_path)
        except DOCX_OPEN_ERRORS:
            document = None
        if document is not None:
            style_names = docx_style_names(document)
            total_chars = 0
            for paragraph in document.paragraphs:
                raw_para = paragraph_text(paragraph)
                total_chars += len(raw_para)
                if total_chars > MAX_DOCX_TEXT_CHARS:
                    break
                line = re.sub(r"\s+", " ", raw_para).strip()
                if not line or _is_cover_line(line, essay_id):
                    continue
                if line.casefold() in _REFERENCE_HEADINGS:
                    break
                style_name = paragraph_style_name(paragraph, style_names)
                if style_name.casefold().startswith("heading"):
                    headings.append(line)
                else:
                    paragraphs.append(line)
            if headings or paragraphs:
                return headings, paragraphs

    md_path = work_dir(essay_id) / "first-draft.md"
    if md_path.is_file() and not md_path.is_symlink():
        raw_md = _read_bounded_markdown(md_path)
        for raw_line in raw_md.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped == "---" or _is_cover_line(stripped, essay_id):
                continue
            if stripped.startswith("#"):
                heading = re.sub(r"\s+", " ", stripped.lstrip("#").strip())
                if heading.casefold() in _REFERENCE_HEADINGS:
                    break
                if heading:
                    headings.append(heading)
            else:
                if stripped.casefold() in _REFERENCE_HEADINGS:
                    break
                paragraphs.append(re.sub(r"\s+", " ", stripped))
        if headings or paragraphs:
            return headings, paragraphs

    draft_data = read_json(work_dir(essay_id) / "draft.json")
    if isinstance(draft_data, dict):
        sections = draft_data.get("sections")
        if isinstance(sections, list):
            for section in sections:
                if not isinstance(section, dict):
                    continue
                heading_val = section.get("heading")
                if isinstance(heading_val, str) and heading_val.strip():
                    heading_clean = re.sub(r"\s+", " ", heading_val).strip()
                    if heading_clean.casefold() in _REFERENCE_HEADINGS:
                        continue
                    headings.append(heading_clean)
                body_val = section.get("body")
                if isinstance(body_val, str) and body_val.strip():
                    for raw_line in body_val.splitlines():
                        line = re.sub(r"\s+", " ", raw_line).strip()
                        if (
                            not line
                            or _is_cover_line(line, essay_id)
                            or line.casefold() in _REFERENCE_HEADINGS
                        ):
                            continue
                        paragraphs.append(line)
                paras_val = section.get("paragraphs")
                if isinstance(paras_val, list):
                    for para in paras_val:
                        if not isinstance(para, str) or not para.strip():
                            continue
                        for raw_line in para.splitlines():
                            line = re.sub(r"\s+", " ", raw_line).strip()
                            if (
                                not line
                                or _is_cover_line(line, essay_id)
                                or line.casefold() in _REFERENCE_HEADINGS
                            ):
                                continue
                            paragraphs.append(line)
    return headings, paragraphs


def _brief_question(essay_id: str) -> str:
    """Extract the main assignment question from the module brief, when present."""
    raw = module_brief_text(essay_id)
    if not raw.strip():
        return ""
    for line in raw.splitlines():
        stripped = line.strip().lstrip("-* ").strip()
        match = _BRIEF_QUESTION.match(stripped)
        if match:
            found = re.sub(r"\s+", " ", match.group(1)).strip()
            if found:
                return found
    for sentence in sentences(raw):
        cleaned = re.sub(r"\s+", " ", sentence).strip()
        if cleaned.endswith("?") and 12 <= len(cleaned) <= 220:
            return cleaned
    aim = diary_ask(raw)
    if aim:
        cleaned_aim = re.sub(r"\s+", " ", aim).strip()
        if cleaned_aim:
            return cleaned_aim
    return ""


def _stage6_note(essay_id: str) -> str:
    """Extract one concrete Stage 6 finding or review note, when present."""
    state = read_json(work_dir(essay_id) / "state.json")
    if isinstance(state, dict):
        eqr = state.get("eqr")
        rec6 = eqr.get("6") if isinstance(eqr, dict) else None
        findings = rec6.get("findings") if isinstance(rec6, dict) else None
        if isinstance(findings, str) and findings.strip():
            for raw_line in findings.splitlines():
                line = re.sub(r"^(?:[-*•]+|\d+[.)])\s*", "", raw_line.strip()).strip()
                if not line or _FINDING_SKIP.match(line):
                    continue
                if re.match(r"^overall judgement\s*:\s*(?:pass|fail)\.?\s*$", line, re.IGNORECASE):
                    continue
                if len(line.split()) >= 5:
                    return re.sub(r"\s+", " ", line)
    return ""


def questions_for(essay_id: str) -> list[str]:
    """Derive 2–4 specific, draft-tailored Stage 7 questions (never generic boilerplate)."""
    headings, paragraphs = _draft_headings_and_paragraphs(essay_id)
    brief_q = _brief_question(essay_id)
    stage6 = _stage6_note(essay_id)

    body_sentences = [
        re.sub(r"\s+", " ", sentence).strip()
        for para in paragraphs
        for sentence in sentences(para)
        if len(sentence.strip().split()) >= 4
    ]
    opening = body_sentences[0] if body_sentences else (paragraphs[0] if paragraphs else "")

    dated_or_claim = next(
        (s for s in body_sentences if _YEAR_OR_PCT.search(s)),
        next((s for s in body_sentences if _CLAIM.search(s)), opening),
    )

    quoted_sentences: set[str] = set()
    questions: list[str] = []

    def add(question: str) -> None:
        if question and question not in questions and len(questions) < _MAX_DERIVED_QUESTIONS:
            questions.append(question)

    # 1. Structure / headings / brief-fit question grounded in real headings or brief prompt.
    if len(headings) >= 2 and brief_q:
        add(
            f'Your draft moves from "{_clip(headings[0], 50)}" to "{_clip(headings[-1], 50)}" '
            f'— does that section flow answer "{_clip(brief_q, 90)}" directly, '
            "or should any section move or expand?"
        )
    elif len(headings) >= 2:
        add(
            f'Does the flow from "{_clip(headings[0], 50)}" to "{_clip(headings[-1], 50)}" '
            "match how you want the argument to build, or should any section move or expand?"
        )
    elif len(headings) == 1 and brief_q:
        add(
            f'Under "{_clip(headings[0], 60)}", does the draft answer "{_clip(brief_q, 90)}" '
            "directly enough, or is a key point missing?"
        )
    elif len(headings) == 1:
        add(
            f'Under "{_clip(headings[0], 60)}", should any part be split into its own section, '
            "expanded, or trimmed?"
        )
    elif brief_q and opening:
        quoted_sentences.add(opening)
        add(
            f'Your draft opens with "{_clip(opening, 90)}" — does that answer '
            f'"{_clip(brief_q, 85)}" directly enough, or should the opening claim shift?'
        )
    elif brief_q:
        add(
            f'Against the assignment question ("{_clip(brief_q, 95)}"), '
            "which part of your draft still needs a sharper answer?"
        )

    # 2. Stage 6 findings / review note question when available.
    if stage6:
        add(
            f'Stage 6 noted "{_clip(stage6, 100)}" — how would you like to address that '
            "in this edit?"
        )

    # 3. Specific claim / date / source-defence question grounded in an actual draft sentence.
    claim_target = dated_or_claim
    if claim_target in quoted_sentences:
        claim_target = next((s for s in body_sentences if s not in quoted_sentences), claim_target)
    if claim_target:
        quoted_sentences.add(claim_target)
        if _YEAR_OR_PCT.search(claim_target):
            add(
                f'On "{_clip(claim_target, 100)}", should that figure or date and claim stay '
                "as written, or does it need tightening or a clearer limit from your sources?"
            )
        else:
            add(
                f'On "{_clip(claim_target, 100)}", does that claim match what your opened '
                "sources support, or should it be narrowed or stated more plainly?"
            )

    # 4. Clarity / vague or second concrete sentence from the draft.
    remaining = [s for s in body_sentences if s not in quoted_sentences]
    clarity_target = next(
        (s for s in remaining if len(s.split()) >= 22 or _VAGUE.search(s)),
        remaining[-1] if remaining else "",
    )
    if clarity_target:
        quoted_sentences.add(clarity_target)
        add(
            f'Is "{_clip(clarity_target, 100)}" specific and clear enough as written, '
            "or would you like to tighten or rephrase it?"
        )

    # Ensure 2–4 questions even on minimal drafts or empty workspaces, without generic boilerplate.
    if len(questions) < 2 and opening:
        add(
            f'In "{_clip(opening, 100)}", are there any terms, limits, or claims you want '
            "tightened before the next edit?"
        )
    if len(questions) < 2 and brief_q:
        add(
            f'Are any claims in your draft for "{_clip(brief_q, 90)}" still too broad '
            "to defend from your opened sources?"
        )
    if len(questions) < 2:
        add(
            f"For {essay_id}, which section or claim in your current draft feels weakest "
            "against the assignment brief?"
        )
    if len(questions) < 2:
        add(
            f"For {essay_id}, which specific sentence or citation should be tightened "
            "or checked before the next edit?"
        )
    return questions[:_MAX_DERIVED_QUESTIONS]


def web_check_ready(value: object) -> bool:
    """Currency, plus academic tone or clarity. No new look-up."""
    if not isinstance(value, dict):
        return False
    if value.get("currency") is not True:
        return False
    return value.get("tone") is True or value.get("clarity") is True


def _claim_or_limit(sentence: str) -> bool:
    if _GLOSSARY.search(sentence):
        return False
    if _LOCATOR.search(sentence) and not _CLAIM.search(sentence):
        return False
    return True


def claim_delta(before: str, after: str) -> list[str]:
    """Every claim or limit sentence that changed. Not only glossary or locator lines."""
    before_claims = [sentence for sentence in sentences(before) if _claim_or_limit(sentence)]
    after_claims = [sentence for sentence in sentences(after) if _claim_or_limit(sentence)]
    before_set = set(before_claims)
    changed: list[str] = []
    for sentence in before_claims:
        if sentence not in after_claims and sentence not in changed:
            changed.append(sentence)
    for sentence in after_claims:
        if sentence not in before_set and sentence not in changed:
            changed.append(sentence)
    return changed


def comment_text(record: dict[str, Any]) -> str:
    lines: list[str] = []
    questions = record.get("questions") or []
    if questions:
        lines.append("Questions")
        lines.extend(f"- {item}" for item in questions if isinstance(item, str))
    answers = record.get("answers")
    if isinstance(answers, str) and answers.strip():
        lines.append("Answers")
        lines.append(answers.strip())
    delta = record.get("delta") or []
    if delta:
        lines.append("Sentences whose claim or limit changed")
        lines.extend(f"- {item}" for item in delta if isinstance(item, str))
    return "\n".join(lines)


def rewrite_first_draft_md(essay_id: str, docx_path) -> None:
    """Rewrite the sequence note from the saved Word file. Same step. Not chat."""
    target = work_dir(essay_id) / "first-draft.md"
    if target.is_symlink():
        raise ValueError("first-draft.md destination must not be a symlink.")
    document = open_docx_safe(docx_path)
    lines: list[str] = []
    total_chars = 0
    for paragraph in document.paragraphs:
        line = paragraph_text(paragraph).strip()
        if not line:
            continue
        total_chars += len(line)
        if total_chars > MAX_DOCX_TEXT_CHARS:
            break
        lines.append(line)
    replace_text(
        target,
        "\n\n".join(lines) + ("\n" if lines else ""),
        mkdir=True,
    )
