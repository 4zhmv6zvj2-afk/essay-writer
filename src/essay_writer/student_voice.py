"""Words a student may hear or read in Word.

Chat keeps ordinary English, including Confirm, Grok Build, Essay Bot, and
Grok Bot. It still drops internal labels. Word drops builder labels and
invent guidance. Ordinary English such as pack, house, and door stays.
A lenient note keeps ordinary English and the academic verb confirm.
"""

from __future__ import annotations

import re
from pathlib import Path

from essay_writer.workspace.paths import student_chat_path

# Tool names and search-results paths stay. previewFingerprint is an argument name.
_KEEP = re.compile(
    r"essay\.[A-Za-z0-9_.]+|\bessay_(?!id\b|writer\b)[a-z0-9_]+|previewFingerprint|[\w./\\-]*search-results\.(?:json|md)",
    re.IGNORECASE,
)

# Chat only. Ordinary English stays, including confirm, dig as a verb,
# Grok Build, Essay Bot, and Grok Bot. Capital pass/go tokens stay capitals-only.
_CHAT_SWAPS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bdig card\b", re.IGNORECASE), "source card"),
    (re.compile(r"SuperGrok", re.IGNORECASE), ""),
    (re.compile(r"\bCursor\b"), ""),
    (re.compile(r"\bfront office\b", re.IGNORECASE), ""),
    (re.compile(r"\bmid office\b", re.IGNORECASE), ""),
    (re.compile(r"\bfront-office\b", re.IGNORECASE), ""),
    (re.compile(r"\bmid-office\b", re.IGNORECASE), ""),
    (re.compile(r"\bEQR\b"), "the independent review"),
    (re.compile(r"\bGO\b"), ""),
    (re.compile(r"\bPASS\b"), ""),
)

# Word only. Builder labels. Ordinary English stays. These no longer run through say().
_WORD_SWAPS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bdig card\b", re.IGNORECASE), "source card"),
    (re.compile(r"SuperGrok", re.IGNORECASE), ""),
    (re.compile(r"Grok Build", re.IGNORECASE), ""),
    (re.compile(r"Grok Bot", re.IGNORECASE), ""),
    (re.compile(r"(?<!Documents[/\\])\bEssay Bot\b", re.IGNORECASE), ""),
    (re.compile(r"\bfront office\b", re.IGNORECASE), ""),
    (re.compile(r"\bmid office\b", re.IGNORECASE), ""),
    (re.compile(r"\bfront-office\b", re.IGNORECASE), ""),
    (re.compile(r"\bmid-office\b", re.IGNORECASE), ""),
    (re.compile(r"\bEQR\b"), "independent review"),
    (re.compile(r"\bdig\b", re.IGNORECASE), "look-up"),
    (re.compile(r"\bConfirm\b"), "approve"),
    (re.compile(r"\bGO\b"), ""),
    (re.compile(r"\bPASS\b"), ""),
    (re.compile(r"\bCursor\b", re.IGNORECASE), ""),
)

_INVENT_TRIGGER = re.compile(
    r"invent-forbid|\bdo not invent\b|\bdon't invent\b",
    re.IGNORECASE,
)
_INVENT_CLAUSE = re.compile(r"[^.!?\n]+[.!?]?|[.!?\n]")


def _drop_invent_clauses(text: str) -> str:
    if "invent" not in text.casefold():
        return text
    return "".join(
        " " if _INVENT_TRIGGER.search(m.group(0)) is not None else m.group(0)
        for m in _INVENT_CLAUSE.finditer(text)
    )


_DIG_WORD = re.compile(r"\bdig\b", re.IGNORECASE)
_INVENT_TOKEN = re.compile(r"invent-forbid", re.IGNORECASE)
_EQR_WORD = re.compile(r"\bEQR\b")
_GROK_BUILD = re.compile(r"Grok Build", re.IGNORECASE)
_GROK_BOT = re.compile(r"Grok Bot", re.IGNORECASE)
_ESSAY_BOT = re.compile(r"(?<!Documents[/\\])\bEssay Bot\b", re.IGNORECASE)
_SUPER = re.compile(r"SuperGrok", re.IGNORECASE)
_CONFIRM_SLANG = re.compile(r"\bConfirm\b")
_OFFICE_LABEL = re.compile(r"\b(?:mid|front)[-\s]office\b", re.IGNORECASE)

# Drop the model line itself. A sentence start, and the following word, stay intact.
_AI_LEAD = re.compile(
    r"(?:^|(?<=[.!?]\s))as an? (?:large language model|ai language model|language model|ai)\s*,\s*",
    re.IGNORECASE,
)
_AI_SELF = re.compile(
    r"(?:^|(?<=[.!?]\s))i(?:'m| am) (?:just |only )?an? "
    r"(?:large language model|ai language model|language model|ai)\b[.,]?\s*",
    re.IGNORECASE,
)


def _drop_assistant_voice(text: str) -> str:
    """Remove a model self-reference, then keep a capital at the sentence start."""
    cleaned = _AI_SELF.sub("", _AI_LEAD.sub("", text))
    if cleaned != text and cleaned[:1].islower():
        cleaned = cleaned[:1].upper() + cleaned[1:]
    return cleaned


_QUOTED_SPAN = re.compile(r'"[^"]*"|“[^”]*”')
_ESSAY_TOOL_ID = re.compile(r"essay\.[A-Za-z0-9_.]+|\bessay_(?!id\b|writer\b)[a-z0-9_]+")
_DIG_CARD_FILE = re.compile(r"[\w./\\-]*search-results\.(?:json|md)")


def _drop_student_identifiers(text: str) -> str:
    """Remove a tool id or search-results file name outside a quotation, then close the gap."""

    def outside(part: str) -> str:
        return _DIG_CARD_FILE.sub("", _ESSAY_TOOL_ID.sub("", part))

    pieces: list[str] = []
    last = 0
    for match in _QUOTED_SPAN.finditer(text):
        pieces.append(outside(text[last : match.start()]))
        pieces.append(match.group(0))
        last = match.end()
    pieces.append(outside(text[last:]))
    cleaned = "".join(pieces)
    if cleaned == text:
        return text
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return re.sub(r" +([.,;:])", r"\1", cleaned)


def strip_word_labels(text: str) -> str:
    """Word and paper-note text. The academic verb confirm stays.

    A tool id and a search-results file name are removed first, outside a quotation.
    The word dig does not remain. The not-in-the-sources token does not. Ordinary
    words such as pack in a quotation stay, so a gathered sentence is not rewritten.
    """
    if not isinstance(text, str) or not text:
        return text
    text = _drop_assistant_voice(text)
    text = scrub_paths_in_text(text)
    text = _drop_student_identifiers(text)
    text = _INVENT_TOKEN.sub("do not invent sources", text)
    text = _EQR_WORD.sub("independent review", text)
    text = _GROK_BUILD.sub("", text)
    text = _GROK_BOT.sub("", text)
    text = _ESSAY_BOT.sub("", text)
    text = _SUPER.sub("", text)
    text = _CONFIRM_SLANG.sub("approve", text)
    text = _OFFICE_LABEL.sub("", text)
    text = _DIG_WORD.sub("look-up", text)
    return re.sub(r"[ \t]{2,}", " ", text)


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" +([.,;:])", r"\1", text)
    return text.strip()


_CHAT_PLACE = "the chat"
_CHAT_PLACE_TOKEN = "\x01chatplace\x01"
_CONFIRM_CARD = "Confirm card"
_CONFIRM_CARD_TOKEN = "\x01confirmcard\x01"
# A refusal names the confirm record. Keep that phrase.
_CONFIRM_RECORD = "confirm record"
_CONFIRM_RECORD_TOKEN = "\x01confirmrecord\x01"
_PATH_KEYS = frozenset(
    {
        "app",
        "app_path",
        "beside_setup",
        "kb1",
        "setup",
        "path",
        "source",
        "module_path",
        "shared_path",
        "mac_path",
        "tracking_path",
        "localPaths",
        "computer_list",
        "removed_local",
    }
)
_BINARY_PATH_KEYS = frozenset({"python_executable"})
_DOC_LABEL_KEYS = frozenset({"handbook", "csl"})
_CHAT_TEXT_KEYS = frozenset({"local_notice", "local_discovery", "targets", "notice"})
_SKIP_SCRUB_KEYS = frozenset(
    {
        "docx_base64",
        "zip_base64",
        "sha256",
        "digest",
        "previewFingerprint",
        "cardDigest",
        "code",
        "refused",
        "stage",
        "essay_id",
        "version_id",
        "module",
        "verdict",
        "step",
    }
)
_SPACE_STOP = r"(?!and\b|or\b|to\b|in\b|on\b|at\b|for\b|from\b|with\b|by\b|of\b|is\b|was\b|are\b|were\b|the\b|a\b|an\b)"
_SEG = r"[^\s/\"'`,;}\])<>\\]+"
_DIR_SEG = rf"{_SEG}(?: {_SEG}){{0,3}}"
_SPACE_SEG = rf"{_SEG}(?: {_SPACE_STOP}{_SEG}){{0,3}}"
_TILDE_PATH = re.compile(rf"(?<![\w.])~(?:/{_DIR_SEG})*(?:/{_SPACE_SEG})")
_VOLUME_TEXT_PATH = re.compile(
    rf"(?:/private)?/Volumes/(?:{_DIR_SEG}/(?:{_DIR_SEG}/)*{_SEG}|{_SPACE_SEG})",
    re.IGNORECASE,
)
_ABS_TEXT_PATH = re.compile(
    rf"(?:/(?:private|System/Volumes/Data))?(?:/Users/|/home/|/private/|/workspace/)(?:{_DIR_SEG}/)*{_SEG}",
    re.IGNORECASE,
)
_WIN_SEP = r"[\\/]+"
_WIN_SEG = r"[^\s/\"'`,;}\])<>\\:]+"
_WIN_UNC_HOST = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_WIN_DIR_PART = r"(?:[^\s/\"'`,;}\])<>\\:.]|\.(?!\s))+"
_WIN_DIR_SEG = rf"{_WIN_DIR_PART}(?: {_WIN_DIR_PART}){{0,3}}"
_WIN_DRIVE_TEXT_PATH = re.compile(
    rf"(?<![A-Za-z0-9._/\\-])(?:(?:\\\\|\\{{4}}|//)[?.]{_WIN_SEP})?[A-Za-z]:(?:"
    rf"{_WIN_SEP}(?:{_WIN_DIR_SEG}{_WIN_SEP})*{_WIN_SEG}"
    rf"|OneDrive(?: - {_WIN_DIR_PART})?(?:{_WIN_SEP}(?:{_WIN_DIR_SEG}{_WIN_SEP})*{_WIN_SEG})?"
    rf"|Users{_WIN_SEP}(?:{_WIN_DIR_SEG}{_WIN_SEP})*{_WIN_SEG}"
    rf"|{_WIN_SEG}\\+(?:{_WIN_DIR_SEG}{_WIN_SEP})*{_WIN_SEG}"
    rf")",
    re.IGNORECASE,
)
_WIN_UNC_TEXT_PATH = re.compile(
    rf"(?<![A-Za-z0-9._:\\/-])(?:(?:\\\\|//)[?.]{_WIN_SEP}UNC{_WIN_SEP}|\\\\|//){_WIN_UNC_HOST}{_WIN_SEP}{_WIN_SEG}(?:{_WIN_SEP}{_WIN_DIR_SEG})*(?:{_WIN_SEP}{_WIN_SEG})?",
    re.IGNORECASE,
)


def scrub_paths_in_text(text: str) -> str:
    """Replace private host, home, volume, Windows, and UNC paths inside prose with student-safe labels."""

    def replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        trimmed = raw.rstrip(".,;:!?")
        suffix = raw[len(trimmed) :]
        cleaned = student_chat_path(trimmed)
        return (cleaned + suffix) if cleaned else raw

    text = _TILDE_PATH.sub(replace, text)
    text = _VOLUME_TEXT_PATH.sub(replace, text)
    text = _WIN_DRIVE_TEXT_PATH.sub(replace, text)
    text = _WIN_UNC_TEXT_PATH.sub(replace, text)
    return _ABS_TEXT_PATH.sub(replace, text)


_PROTECTED_URL_OR_DOI = re.compile(
    r"(?i)(?:https?://[^\s\"'<>()\[\]]+|(?:doi:\s*)?\b10\.\d{4,9}/[^\s\"'<>()\[\]]+)"
)


def scrub_local_paths_preserving_urls(text: str) -> str:
    """Redact local filesystem paths while preserving ``http(s)://`` URLs and DOIs verbatim."""
    if not isinstance(text, str) or not text:
        return text
    out: list[str] = []
    cursor = 0
    for match in _PROTECTED_URL_OR_DOI.finditer(text):
        if match.start() > cursor:
            out.append(scrub_paths_in_text(text[cursor : match.start()]))
        out.append(match.group(0))
        cursor = match.end()
    if cursor < len(text):
        out.append(scrub_paths_in_text(text[cursor:]))
    return "".join(out)


def say(text: str) -> str:
    """Student chat. Invent guidance is left in place."""
    if not isinstance(text, str) or not text:
        return text
    text = _drop_assistant_voice(text)
    text = scrub_paths_in_text(text)
    text = text.replace(_CHAT_PLACE, _CHAT_PLACE_TOKEN)
    text = text.replace(_CONFIRM_CARD, _CONFIRM_CARD_TOKEN)
    text = text.replace(_CONFIRM_RECORD, _CONFIRM_RECORD_TOKEN)
    kept: list[str] = []

    def protect(match: re.Match[str]) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    masked = _KEEP.sub(protect, text)
    for pattern, replacement in _CHAT_SWAPS:
        masked = pattern.sub(replacement, masked)

    def restore(match: re.Match[str]) -> str:
        idx = int(match.group(1))
        return kept[idx] if 0 <= idx < len(kept) else match.group(0)

    restored = _tidy(re.sub(r"\x00(\d+)\x00", restore, masked))
    restored = restored.replace(_CHAT_PLACE_TOKEN, _CHAT_PLACE)
    restored = restored.replace(_CONFIRM_RECORD_TOKEN, _CONFIRM_RECORD)
    return restored.replace(_CONFIRM_CARD_TOKEN, _CONFIRM_CARD)


def annotation_prose(text: str) -> str:
    """Full annotation sentences for the Word file.

    House labels are still replaced. The claim and the brief's mark-scheme
    words stay. This does not score simple words and does not shorten the
    paragraph to a citation line.
    """
    return prose_for_surface(text, "annotation")


def prose_for_surface(text: str, surface: str) -> str:
    """Student prose for word, annotation, or review.

    Quoted spans keep ordinary English such as pack, door, house, seat, tip,
    or smoke on every surface. Outside a quotation, Word, annotation, and
    critical review markdown keep ordinary English.
    Word still drops builder labels and invent guidance.
    """
    if not isinstance(text, str) or not text:
        return text

    def outside(part: str, *, after_quote: bool, before_quote: bool) -> str:
        if not part:
            return part
        if surface == "word":
            cleaned = for_word(part)
            if not cleaned:
                if after_quote and before_quote and part[0].isspace():
                    return " "
                return ""
            prefix = " " if after_quote and part[0].isspace() and cleaned[0] not in ".,;:" else ""
            suffix = " " if before_quote and part[-1].isspace() else ""
            return f"{prefix}{cleaned}{suffix}"
        cleaned = strip_word_labels(part)
        if after_quote:
            cleaned = re.sub(r"^ +([.,;:])", r"\1", cleaned)
        return cleaned

    pieces: list[str] = []
    last = 0
    for match in _QUOTED_SPAN.finditer(text):
        pieces.append(outside(text[last : match.start()], after_quote=last > 0, before_quote=True))
        pieces.append(strip_word_labels(match.group(0)))
        last = match.end()
    pieces.append(outside(text[last:], after_quote=last > 0, before_quote=False))
    return "".join(pieces)


def for_word(text: str) -> str:
    """Word file text. Builder labels and invent guidance are omitted.

    Ordinary English such as pack, house, and door stays. This does not
    call say(). Tool ids and search-results file names are dropped here, outside
    a quotation. Grok Build, Grok Bot, and bare Essay Bot are dropped here.
    """
    if not isinstance(text, str) or not text:
        return text
    cleaned = _drop_assistant_voice(text)
    cleaned = scrub_paths_in_text(cleaned)
    cleaned = _drop_student_identifiers(cleaned)
    for pattern, replacement in _WORD_SWAPS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = _tidy(_drop_invent_clauses(cleaned))
    return _tidy(_DIG_WORD.sub("look-up", cleaned))


def _binary_label(value: str) -> str:
    if "/" in value or "\\" in value:
        name = Path(value.replace("\\", "/")).name
        return name or "python"
    return value


def _doc_label(value: str) -> str:
    normalized = value.strip().replace("\\", "/")
    is_drive = len(normalized) >= 3 and normalized[0].isalpha() and normalized[1:3] == ":/"
    if normalized.startswith("/") or normalized.startswith("~") or is_drive:
        path = Path(normalized)
        if path.parent.name == "docs" and path.name:
            return f"docs/{path.name}"
        return path.name or normalized
    return value


def _scrub_value(value: object, *, key: str | None = None, parent_key: str | None = None) -> object:
    if key in _SKIP_SCRUB_KEYS:
        return value
    if isinstance(value, str):
        if key in {"reason", "next"}:
            return say(value)
        if key in _BINARY_PATH_KEYS or (parent_key == "grokbuild" and key == "path"):
            return _binary_label(value)
        if key in _DOC_LABEL_KEYS:
            return _doc_label(value)
        if key in _PATH_KEYS:
            return student_chat_path(value)
        if key in _CHAT_TEXT_KEYS or (parent_key == "card" and key == "text"):
            return scrub_paths_in_text(value)
        return value
    if isinstance(value, list):
        if key == "targets":
            return [
                scrub_paths_in_text(item)
                if isinstance(item, str)
                else _scrub_value(item, parent_key=key)
                for item in value
            ]
        if key in _PATH_KEYS:
            return [
                student_chat_path(item)
                if isinstance(item, str)
                else _scrub_value(item, parent_key=key)
                for item in value
            ]
        return [_scrub_value(item, parent_key=key) for item in value]
    if isinstance(value, dict):
        scrubbed: dict[object, object] = {}
        for sub_key, sub_value in value.items():
            if sub_key == "show_image":
                continue
            key_name = sub_key if isinstance(sub_key, str) else None
            scrubbed[sub_key] = _scrub_value(sub_value, key=key_name, parent_key=key)
        return scrubbed
    return value


def speak(body: dict) -> dict:
    """Clean the strings a person reads on a tool reply. Codes stay."""
    body.pop("show_image", None)
    for key, value in list(body.items()):
        if key == "next":
            continue
        key_name = key if isinstance(key, str) else None
        body[key] = _scrub_value(value, key=key_name)
    nxt = body.get("next")
    if isinstance(nxt, str):
        body["next"] = say(nxt)
    return body
