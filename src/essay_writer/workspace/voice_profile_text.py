"""Text scrubbing, header/reference filtering, and excerpt trimming for voice profiles."""

from __future__ import annotations

import re
from collections.abc import Sequence

from essay_writer.citations.writer_markers import is_reference_line
from essay_writer.domain.manuscript_codec import split_sentences
from essay_writer.domain.stylometry_cleaning import sub_folded_emails
from essay_writer.word.docx_primitives import strip_control_and_bidi

MAX_CEILING_RULES = 12
MAX_CEILING_RULE_CHARS = 240
MAX_EXCERPTS = 2
MAX_EXCERPT_WORDS = 140
MAX_EXCERPT_CHARS = 1_200
MAX_SOURCE_LABELS = 10
MAX_SOURCE_LABEL_CHARS = 120
MAX_TEXT_SAMPLE_BYTES = 2 * 1024 * 1024

_MIN_PREFERRED_BODY_WORDS = 20
_MIN_FALLBACK_BODY_WORDS = 10

# All compiled regexes use non-overlapping character classes to stay linear-time.
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9])"
)
_UNIX_PATH_RE = re.compile(
    r"(?<!\w)(?:~|/(?:Users|home|private|Volumes|workspace|var|tmp|opt|etc))(?:/[^\s,;)\]>\"'/]+)+",
    re.IGNORECASE,
)
_WIN_BACKSLASH_PATH_RE = re.compile(r"(?<!\w)[A-Za-z]:(?:\\[^\s,;)\]>\"'\\]+)+")
_WIN_SLASH_PATH_RE = re.compile(r"(?<!\w)[A-Za-z]:(?:/[^\s,;)\]>\"'/]+)+")
_URL_RE = re.compile(r"(?<!\w)(?:https?://|www\.)[^\s,;)\]>\"']+", re.IGNORECASE)
_DOI_RE = re.compile(r"(?<!\w)(?:doi\s*:\s*)?10\.\d{4,9}/[^\s,;)\]>\"']+", re.IGNORECASE)
INLINE_STUDENT_ID_RE = re.compile(
    r"\bstudent[ \t]+(?:id|number|no\.?)(?:[ \t]*[:#-][ \t]*|[ \t]+)[A-Za-z]?\d{4,12}\b",
    re.IGNORECASE,
)

_STRONG_HEADER_KEYS = (
    "student name",
    "student id",
    "student number",
    "student no.",
    "student no",
    "full name",
    "candidate number",
    "candidate no.",
    "candidate no",
    "matriculation number",
    "matriculation no.",
    "matriculation no",
    "registration number",
    "roll number",
    "id number",
    "submitted by",
    "submission date",
    "due date",
    "word count",
    "module code",
    "module title",
    "course code",
    "course title",
    "unit code",
    "essay title",
    "assignment title",
    "e-mail",
    "email",
    "sid",
)
_SHORT_HEADER_KEYS = (
    "name",
    "student",
    "author",
    "id",
    "module",
    "course",
    "unit",
    "subject",
    "lecturer",
    "tutor",
    "instructor",
    "supervisor",
    "professor",
    "department",
    "faculty",
    "university",
    "date",
    "assignment",
    "assessment",
    "title",
)
_STRONG_HEADER_RE = re.compile(
    rf"^(?:{'|'.join(re.escape(k) for k in _STRONG_HEADER_KEYS)})\s*[:\-–—]\s*.*$",
    re.IGNORECASE,
)
_SHORT_HEADER_RE = re.compile(
    rf"^(?:{'|'.join(re.escape(k) for k in _SHORT_HEADER_KEYS)})\s*:\s*.*$",
    re.IGNORECASE,
)
_BARE_CODE_RE = re.compile(r"^(?:[A-Z]{1,6}\d{3,10}[A-Z]{0,6}|\d{5,12})$")
_BARE_DATE_RE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\s+\d{4})$",
    re.IGNORECASE,
)
BARE_WORD_COUNT_RE = re.compile(
    r"^word[ \t]+count(?:[ \t]*[:\-][ \t]*|[ \t]+)[\d,]+(?:[ \t]+words)?$",
    re.IGNORECASE,
)
REF_SECTION_RE = re.compile(
    r"^(?:#{1,6}[ \t]+)?(?:\*\*|__|\*)?(?:\d+(?:\.\d+){0,4}\.?[ \t]+)?"
    r"(?:list[ \t]+of[ \t]+references|references|reference[ \t]+list|bibliography|works[ \t]+cited|sources[ \t]+cited)"
    r"[ \t]*(?::[ \t]*)?(?:\*\*|__|\*)?$",
    re.IGNORECASE,
)
_MARKDOWN_HEADING_RE = re.compile(r"^#{1,6}\s+\S")
_NUMBERED_HEADING_RE = re.compile(r"^(?:section\s+\d+|\d+(?:\.\d+){0,3}\.?)\s+\S", re.IGNORECASE)
_REF_ENTRY_START_RE = re.compile(
    r"^(?:\[\d{1,3}\]\s+\S|\d{1,3}\.\s+[^\W\d_][^\W\d_'\-]+,\s+[^\W\d_]|[^\W\d_][^\W\d_'\-]+(?:\s+[^\W\d_'\-]+){0,2},\s+[A-Z]\.(?:\s*[A-Z]\.?)*)"
)
_NARRATIVE_CITE_OPEN_RE = re.compile(
    r"^[^(\n]{1,80}\(\s*(?:1[6-9]|20)\d{2}[a-z]?(?:\s*[,:]\s*(?:pp?\.|\d)|\s*\)\s+[a-z])"
)
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}[a-z]?\b")
_REF_MARKERS_RE = re.compile(
    r"(?:\bpp\.\s*\d+|\bvol\.\s*\d+|\bavailable\s+at\s*:|\baccessed\s*:|\bretrieved\s+from\b|\bhttps?://|\bdoi\s*:|10\.\d{4,9}/)",
    re.IGNORECASE,
)
_FENCE_MARKER_RE = re.compile(r"(?:={3,}|-{3,})")
_SPACE_BEFORE_PUNCT_RE = re.compile(r" +([.,;:?!])")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_EMPTY_PARENS_RE = re.compile(r"\(\s*\)")

_HEADING_STYLE_PREFIXES = ("heading", "title", "subtitle", "toc")


def is_header_line(line: str) -> bool:
    """True for standalone cover-page / student-ID metadata lines, never analytical paragraphs."""
    stripped = line.strip()
    if not stripped:
        return True
    words = stripped.split()
    if _BARE_CODE_RE.fullmatch(stripped) or _BARE_DATE_RE.fullmatch(stripped):
        return True
    if BARE_WORD_COUNT_RE.fullmatch(stripped):
        return True
    if INLINE_STUDENT_ID_RE.search(stripped) and len(words) <= 10:
        return True
    if _STRONG_HEADER_RE.match(stripped) and len(words) <= 20:
        return True
    if _SHORT_HEADER_RE.match(stripped) and len(words) <= 12 and len(stripped) <= 100:
        if len(split_sentences(stripped)) <= 1:
            return True
    without_tokens = strip_inline_sensitive_tokens(stripped)
    if not without_tokens or not any(ch.isalpha() for ch in without_tokens):
        return True
    return False


def _drop_token_keep_sentence_period(match: re.Match[str]) -> str:
    token = match.group(0)
    return "." if token.endswith(".") else ""


def strip_inline_sensitive_tokens(text: str) -> str:
    cleaned = strip_control_and_bidi(text)
    cleaned = sub_folded_emails(cleaned, "", EMAIL_RE)
    cleaned = INLINE_STUDENT_ID_RE.sub("", cleaned)
    cleaned = _URL_RE.sub(_drop_token_keep_sentence_period, cleaned)
    cleaned = _DOI_RE.sub(_drop_token_keep_sentence_period, cleaned)
    cleaned = _UNIX_PATH_RE.sub(_drop_token_keep_sentence_period, cleaned)
    cleaned = _WIN_BACKSLASH_PATH_RE.sub(_drop_token_keep_sentence_period, cleaned)
    cleaned = _WIN_SLASH_PATH_RE.sub(_drop_token_keep_sentence_period, cleaned)
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    return cleaned.strip()


def _scrub_prose(text: str) -> str:
    """Remove header lines, emails, URLs/DOIs, and local host paths from prose."""
    kept_lines: list[str] = []
    for raw_line in strip_control_and_bidi(text).splitlines():
        if is_header_line(raw_line):
            continue
        cleaned = strip_inline_sensitive_tokens(raw_line)
        if cleaned and any(ch.isalpha() for ch in cleaned):
            kept_lines.append(cleaned)
    return " ".join(" ".join(kept_lines).split())


def _neutralize_fence_markers(text: str) -> str:
    """Keep single-line sample text unable to mimic prompt fence delimiters."""
    single_line = " ".join(strip_control_and_bidi(text).split())
    return _FENCE_MARKER_RE.sub("--", single_line)


def scrub_voice_sample(text: str) -> str:
    """Scrub cover headers, local paths, emails, student IDs, BiDi, and prompt fences."""
    if not isinstance(text, str) or not text.strip():
        return ""
    return _neutralize_fence_markers(_scrub_prose(text))


def _trim_excerpt(
    text: str,
    *,
    max_words: int = MAX_EXCERPT_WORDS,
    max_chars: int = MAX_EXCERPT_CHARS,
) -> str:
    """Trim one excerpt cleanly at sentence or word boundaries."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return ""
    words = cleaned.split()
    if len(words) <= max_words and len(cleaned) <= max_chars:
        return cleaned

    sentences = [part.strip() for part in split_sentences(cleaned) if part.strip()]
    kept: list[str] = []
    kept_words = 0
    kept_chars = 0
    for sentence in sentences:
        s_words = len(sentence.split())
        extra_chars = len(sentence) + (1 if kept else 0)
        if kept_words + s_words <= max_words and kept_chars + extra_chars <= max_chars:
            kept.append(sentence)
            kept_words += s_words
            kept_chars += extra_chars
        else:
            break
    if kept:
        return " ".join(kept)

    chosen: list[str] = []
    total_chars = 0
    for word in words[:max_words]:
        if len(word) > max_chars:
            break
        extra = len(word) + (1 if chosen else 0)
        if total_chars + extra > max_chars:
            break
        chosen.append(word)
        total_chars += extra
    if not chosen:
        return cleaned[:max_chars].rstrip()
    return " ".join(chosen).rstrip(",;:-–—")


def clean_source_labels(source_labels: Sequence[str] | None) -> list[str]:
    if source_labels is None:
        return []
    if isinstance(source_labels, (str, bytes)) or not isinstance(source_labels, Sequence):
        raise ValueError("source_labels must be a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in source_labels:
        if not isinstance(raw, str):
            raise ValueError("Each source label must be a string.")
        normalized = strip_control_and_bidi(raw).strip().replace("\\", "/").rstrip("/")
        if not normalized:
            continue
        base = normalized.rsplit("/", 1)[-1].strip()
        if not base or base in {".", ".."}:
            continue
        base = base[:MAX_SOURCE_LABEL_CHARS]
        key = base.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(base)
        if len(cleaned) >= MAX_SOURCE_LABELS:
            break
    return cleaned


def clean_ceiling_rules(ceiling: Sequence[str]) -> list[str]:
    if isinstance(ceiling, (str, bytes)) or not isinstance(ceiling, Sequence):
        raise ValueError("ceiling must be a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in ceiling:
        if not isinstance(raw, str):
            raise ValueError("Each ceiling rule must be a string.")
        item = _neutralize_fence_markers(strip_inline_sensitive_tokens(" ".join(raw.split())))
        if not item:
            continue
        item = item[:MAX_CEILING_RULE_CHARS].rstrip()
        key = item.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
        if len(cleaned) >= MAX_CEILING_RULES:
            break
    return cleaned


def clean_excerpts(excerpts: Sequence[str] | None) -> list[str]:
    if excerpts is None:
        return []
    if isinstance(excerpts, (str, bytes)) or not isinstance(excerpts, Sequence):
        raise ValueError("excerpts must be a list of strings.")
    cleaned: list[str] = []
    for raw in excerpts:
        if not isinstance(raw, str):
            raise ValueError("Each excerpt must be a string.")
        scrubbed = scrub_voice_sample(raw)
        if not scrubbed:
            continue
        trimmed = _trim_excerpt(
            scrubbed,
            max_words=MAX_EXCERPT_WORDS,
            max_chars=MAX_EXCERPT_CHARS,
        )
        if trimmed:
            cleaned.append(trimmed)
        if len(cleaned) >= MAX_EXCERPTS:
            break
    return cleaned


def is_heading_style(style_name: str) -> bool:
    folded = style_name.strip().casefold()
    return any(folded.startswith(prefix) for prefix in _HEADING_STYLE_PREFIXES)


def _is_short_heading(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if _MARKDOWN_HEADING_RE.match(stripped):
        return True
    words = stripped.split()
    if len(words) <= 12 and not stripped.endswith((".", "!", "?")):
        if _NUMBERED_HEADING_RE.match(stripped):
            return True
        if len(words) <= 8:
            return True
    return False


def is_reference_entry(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return is_reference_line(stripped) or bool(
        _REF_ENTRY_START_RE.match(stripped)
        and not _NARRATIVE_CITE_OPEN_RE.match(stripped)
        and _YEAR_RE.search(stripped)
        and _REF_MARKERS_RE.search(stripped)
    )


def split_plain_paragraphs(raw_text: str) -> list[tuple[str, bool]]:
    if len(raw_text.encode("utf-8")) > MAX_TEXT_SAMPLE_BYTES:
        raise ValueError("Sample text exceeds the size limit.")
    sanitized = strip_control_and_bidi(raw_text)
    blocks = [block for block in re.split(r"\r?\n\s*\r?\n", sanitized) if block.strip()]
    if len(blocks) == 1 and "\n" in blocks[0]:
        lines = [line.strip() for line in blocks[0].splitlines() if line.strip()]
        full_prose_lines = sum(
            1
            for line in lines
            if len(line.split()) >= _MIN_FALLBACK_BODY_WORDS and line.endswith((".", "!", "?"))
        )
        if full_prose_lines >= 2:
            return [(line, False) for line in lines]
    return [(block, False) for block in blocks]


def select_representative(candidates: list[str], limit: int) -> list[str]:
    if len(candidates) <= limit:
        return candidates
    if limit == 1:
        return [candidates[0]]
    selected: list[str] = []
    step = (len(candidates) - 1) / (limit - 1)
    seen_indices: set[int] = set()
    for slot in range(limit):
        idx = round(slot * step)
        while idx in seen_indices and idx + 1 < len(candidates):
            idx += 1
        seen_indices.add(idx)
        selected.append(candidates[idx])
    return selected


def extract_excerpts_from_paragraphs(
    raw_paragraphs: list[tuple[str, bool]],
    *,
    max_excerpts: int = MAX_EXCERPTS,
    max_words: int = MAX_EXCERPT_WORDS,
) -> list[str]:
    preferred: list[str] = []
    fallback: list[str] = []

    for raw_block, is_styled_heading in raw_paragraphs:
        lines = [line.strip() for line in raw_block.splitlines() if line.strip()]
        if not lines:
            continue
        if REF_SECTION_RE.match(lines[0]):
            break
        if is_styled_heading:
            continue

        kept_lines: list[str] = []
        hit_references = False
        for line in lines:
            if REF_SECTION_RE.match(line):
                hit_references = True
                break
            if _MARKDOWN_HEADING_RE.match(line) or is_header_line(line):
                continue
            cleaned_line = strip_inline_sensitive_tokens(line)
            if cleaned_line and any(ch.isalpha() for ch in cleaned_line):
                kept_lines.append(cleaned_line)

        if kept_lines:
            candidate = " ".join(" ".join(kept_lines).split())
            if not _is_short_heading(candidate) and not is_reference_entry(candidate):
                word_count = len(candidate.split())
                trimmed = _trim_excerpt(
                    candidate,
                    max_words=max_words,
                    max_chars=MAX_EXCERPT_CHARS,
                )
                if trimmed:
                    if word_count >= _MIN_PREFERRED_BODY_WORDS:
                        preferred.append(trimmed)
                    elif word_count >= _MIN_FALLBACK_BODY_WORDS and candidate.endswith(
                        (".", "!", "?")
                    ):
                        fallback.append(trimmed)

        if hit_references:
            break

    pool = preferred if preferred else fallback
    return select_representative(pool, max_excerpts)
