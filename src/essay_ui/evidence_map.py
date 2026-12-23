"""Pure, zero-I/O stdlib HTML renderer for the private local Evidence Map export.

Generates a self-contained, static HTML document linking each cited reference to its
verified local PDF (and physical PDF page anchors when printed-page mappings are
available). Strictly zero JavaScript, zero inline event handlers, zero external
requests, strict Content-Security-Policy, full HTML/attribute escaping, BiDi/control
stripping, and relative-only local PDF links.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from essay_ui.activity_text import has_forbidden_control_or_bidi, strip_control_and_bidi

NON_SUBMISSION_NOTICE: Final[str] = "For your own checking — do not submit"
EVIDENCE_MAP_CSP: Final[str] = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none';"
)

_MAX_HREF_CHARS: Final[int] = 1024
_MAX_TEXT_CHARS: Final[int] = 1200
_UNRESERVED_PATH_BYTES: Final[frozenset[int]] = frozenset(
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
)
_PERCENT_ENCODED_RE: Final[re.Pattern[str]] = re.compile(r"%[0-9A-Fa-f]{2}")
_PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-–—]")
_FORBIDDEN_HREF_CHARS: Final[frozenset[str]] = frozenset("\\:?#\x00\"'<>")

_STYLESHEET: Final[str] = """\
:root {
  color-scheme: light dark;
  --ui-bg-primary: #ffffff;
  --ui-bg-secondary: #f6f7f9;
  --ui-bg-tertiary: #eceff3;
  --ui-bg-info: #e8f1fb;
  --ui-bg-success: #e7f5ec;
  --ui-bg-warning: #fef4e2;
  --ui-bg-danger: #fdeaea;
  --ui-text-primary: #1b1f24;
  --ui-text-secondary: #4e5968;
  --ui-text-tertiary: #6e7781;
  --ui-text-info: #0b57a4;
  --ui-text-success: #166534;
  --ui-text-warning: #9a4a00;
  --ui-text-danger: #b42318;
  --ui-border-primary: #d0d7de;
  --ui-border-secondary: #e3e8ee;
  --ui-border-info: #a4c8f0;
  --ui-border-warning: #f2c97d;
  --ui-border-danger: #f2b4b0;
  --ui-ring-primary: #0b57a4;
  --ui-font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  --ui-font-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

@media (prefers-color-scheme: dark) {
  :root {
    --ui-bg-primary: #16191d;
    --ui-bg-secondary: #1f242b;
    --ui-bg-tertiary: #29303a;
    --ui-bg-info: #172b45;
    --ui-bg-success: #142f20;
    --ui-bg-warning: #3a2910;
    --ui-bg-danger: #3e1918;
    --ui-text-primary: #e6ebf1;
    --ui-text-secondary: #aeb7c2;
    --ui-text-tertiary: #8b949e;
    --ui-text-info: #7cb4ff;
    --ui-text-success: #6ee7a0;
    --ui-text-warning: #f6c46c;
    --ui-text-danger: #ff938b;
    --ui-border-primary: #37404b;
    --ui-border-secondary: #2a313a;
    --ui-border-info: #2c5282;
    --ui-border-warning: #7a541d;
    --ui-border-danger: #7a2d2b;
    --ui-ring-primary: #7cb4ff;
  }
}

*, *::before, *::after {
  box-sizing: border-box;
}

html, body {
  margin: 0;
  padding: 0;
  background: var(--ui-bg-primary);
  color: var(--ui-text-primary);
  font-family: var(--ui-font-sans);
  font-size: 13.5px;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}

a {
  color: var(--ui-text-info);
  text-decoration: none;
}

a:hover {
  text-decoration: underline;
}

a:focus-visible, summary:focus-visible {
  outline: 2px solid var(--ui-ring-primary);
  outline-offset: 2px;
  border-radius: 4px;
}

.page {
  max-width: 780px;
  margin: 0 auto;
  padding: 18px 18px 40px;
}

.notice-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  margin-bottom: 18px;
  border-radius: 8px;
  background: var(--ui-bg-warning);
  color: var(--ui-text-warning);
  border: 1px solid var(--ui-border-warning);
  font-size: 13px;
  font-weight: 600;
}

.header {
  padding-bottom: 14px;
  margin-bottom: 18px;
  border-bottom: 1px solid var(--ui-border-secondary);
}

.kicker {
  margin: 0 0 4px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--ui-text-tertiary);
}

.essay-title {
  margin: 0 0 6px;
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.3;
}

.essay-question {
  margin: 0 0 10px;
  font-size: 13px;
  color: var(--ui-text-secondary);
}

.meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  align-items: center;
  font-size: 12px;
  color: var(--ui-text-secondary);
  font-variant-numeric: tabular-nums;
}

.pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
  background: var(--ui-bg-tertiary);
  color: var(--ui-text-secondary);
}

.pill-mono {
  font-family: var(--ui-font-mono);
}

.pill-success {
  background: var(--ui-bg-success);
  color: var(--ui-text-success);
}

.pill-info {
  background: var(--ui-bg-info);
  color: var(--ui-text-info);
  border: 1px solid var(--ui-border-info);
}

.pill-muted {
  background: var(--ui-bg-secondary);
  color: var(--ui-text-tertiary);
  border: 1px solid var(--ui-border-secondary);
}

.source-list {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.source-card {
  background: var(--ui-bg-primary);
  border: 1px solid var(--ui-border-secondary);
  border-radius: 10px;
  padding: 14px 16px;
}

.card-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.card-head-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.card-title {
  margin: 0;
  font-size: 14.5px;
  font-weight: 600;
}

.reference-box {
  margin: 0 0 10px;
  padding: 10px 12px;
  border-radius: 7px;
  background: var(--ui-bg-secondary);
  border: 1px solid var(--ui-border-secondary);
  font-size: 13px;
  overflow-wrap: anywhere;
}

.pdf-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 12.5px;
}

.pdf-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 7px;
  background: var(--ui-bg-info);
  color: var(--ui-text-info);
  border: 1px solid var(--ui-border-info);
  font-weight: 600;
}

.pdf-unavailable {
  color: var(--ui-text-tertiary);
  font-size: 12px;
}

.section-label {
  margin: 10px 0 6px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.03em;
  text-transform: uppercase;
  color: var(--ui-text-tertiary);
}

.page-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.page-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  background: var(--ui-bg-secondary);
  color: var(--ui-text-secondary);
  border: 1px solid var(--ui-border-secondary);
}

a.page-chip {
  background: var(--ui-bg-info);
  color: var(--ui-text-info);
  border-color: var(--ui-border-info);
}

.excerpt-list, .quote-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.excerpt-item {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--ui-bg-secondary);
  border: 1px solid var(--ui-border-secondary);
}

.excerpt-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
  font-size: 11.5px;
  color: var(--ui-text-secondary);
}

.excerpt-text {
  margin: 0;
  font-size: 12.5px;
  color: var(--ui-text-primary);
  overflow-wrap: anywhere;
}

.quote-item {
  margin: 0;
  padding: 7px 10px;
  border-left: 3px solid var(--ui-border-primary);
  background: var(--ui-bg-secondary);
  border-radius: 0 7px 7px 0;
  font-size: 12.5px;
  color: var(--ui-text-primary);
  overflow-wrap: anywhere;
}

.card-disclosure {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--ui-border-secondary);
}

.card-disclosure summary {
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  color: var(--ui-text-secondary);
  user-select: none;
}

.card-disclosure[open] summary {
  margin-bottom: 8px;
}

.empty-state {
  padding: 24px 18px;
  border-radius: 10px;
  background: var(--ui-bg-secondary);
  border: 1px solid var(--ui-border-secondary);
  text-align: center;
  color: var(--ui-text-secondary);
}

.footer {
  margin-top: 24px;
  padding-top: 12px;
  border-top: 1px solid var(--ui-border-secondary);
  font-size: 11.5px;
  color: var(--ui-text-tertiary);
}

@media print {
  .page { max-width: 100%; padding: 0; }
  .source-card { break-inside: avoid; }
}
"""


@dataclass(frozen=True)
class EvidenceMapPageRef:
    """One cited printed page or range with optional 1-based physical PDF page."""

    printed_page: str
    pdf_page: int | None = None


@dataclass(frozen=True)
class EvidenceMapExcerpt:
    """One cited sentence or visual excerpt from the compiled essay."""

    text: str
    section_heading: str = ""
    page: str | None = None
    pdf_page: int | None = None
    kind: str = "sentence"


@dataclass(frozen=True)
class EvidenceMapEntry:
    """One cited or verified source entry rendered in the private evidence map."""

    source_id: str
    formatted_reference: str
    title: str = ""
    short_citation: str = ""
    local_pdf_path: str | None = None
    cited_pages: tuple[EvidenceMapPageRef, ...] = ()
    excerpts: tuple[EvidenceMapExcerpt, ...] = ()
    quotes: tuple[str, ...] = ()
    cited: bool = True


def _clean_text(value: object, *, max_chars: int = _MAX_TEXT_CHARS) -> str:
    if not isinstance(value, str):
        return ""
    stripped = strip_control_and_bidi(value)
    collapsed = " ".join(stripped.split())
    if len(collapsed) > max_chars:
        return f"{collapsed[: max_chars - 1].rstrip()}…"
    return collapsed


def _esc(value: object, *, max_chars: int = _MAX_TEXT_CHARS) -> str:
    return html.escape(_clean_text(value, max_chars=max_chars), quote=True)


def _safe_pdf_page(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return None


def _encode_path_segment(segment: str) -> str:
    out: list[str] = []
    for byte in segment.encode("utf-8"):
        if byte in _UNRESERVED_PATH_BYTES:
            out.append(chr(byte))
        else:
            out.append(f"%{byte:02X}")
    return "".join(out)


def validate_relative_pdf_href(raw: object) -> str | None:
    """Validate a relative POSIX PDF path and return an RFC 3986 encoded href, or ``None``.

    Rejects empty strings, whitespace padding, control/BiDi characters, backslashes,
    leading ``/`` or ``~``, colons/schemes/drive prefixes, query/fragment characters,
    percent-encoded sequences, ``.``/``..``/hidden segments, and non-``.pdf`` files.
    """
    if not isinstance(raw, str) or not raw or len(raw) > _MAX_HREF_CHARS:
        return None
    if raw != raw.strip():
        return None
    if has_forbidden_control_or_bidi(raw):
        return None
    for ch in raw:
        code = ord(ch)
        if code <= 0x1F or code == 0x7F or ch in _FORBIDDEN_HREF_CHARS:
            return None
    if raw.startswith("/") or raw.startswith("~"):
        return None
    if _PERCENT_ENCODED_RE.search(raw) is not None:
        return None
    segments = raw.split("/")
    for seg in segments:
        if not seg or seg in (".", "..") or seg.startswith("."):
            return None
    filename = segments[-1]
    if len(filename) <= 4 or not filename.lower().endswith(".pdf"):
        return None
    return "/".join(_encode_path_segment(seg) for seg in segments)


def _page_chip_label(printed_page: str, pdf_page: int | None) -> str:
    cleaned = _clean_text(printed_page, max_chars=64)
    if not cleaned:
        return f"PDF p. {pdf_page}" if pdf_page is not None else ""
    prefix = "pp. " if _PAGE_RANGE_SEP_RE.search(cleaned) else "p. "
    if pdf_page is not None and cleaned != str(pdf_page):
        return f"{prefix}{cleaned} (PDF p. {pdf_page})"
    return f"{prefix}{cleaned}"


def _render_page_chip(
    printed_page: str,
    pdf_page: int | None,
    safe_href: str | None,
) -> str:
    valid_page = _safe_pdf_page(pdf_page)
    label = _page_chip_label(printed_page, valid_page)
    if not label:
        return ""
    esc_label = html.escape(label, quote=True)
    if safe_href is not None and valid_page is not None:
        href_attr = html.escape(f"{safe_href}#page={valid_page}", quote=True)
        return f'<a class="page-chip" href="{href_attr}" rel="noopener noreferrer">{esc_label}</a>'
    return f'<span class="page-chip">{esc_label}</span>'


def _render_entry_card(entry: EvidenceMapEntry) -> str:
    sid = _esc(entry.source_id, max_chars=48) or "Source"
    heading_text = _esc(entry.short_citation or entry.title or entry.source_id, max_chars=240)
    ref_text = _esc(entry.formatted_reference or entry.title, max_chars=1200)
    safe_href = validate_relative_pdf_href(entry.local_pdf_path)

    status_pill = (
        '<span class="pill pill-success">Cited in essay</span>'
        if entry.cited
        else '<span class="pill">Verified source</span>'
    )

    parts: list[str] = [
        '<article class="source-card">',
        '<div class="card-head">',
        '<div class="card-head-left">',
        f'<span class="pill pill-mono">{sid}</span>',
        f'<h2 class="card-title">{heading_text}</h2>',
        "</div>",
        status_pill,
        "</div>",
    ]

    if ref_text:
        parts.append(f'<p class="reference-box">{ref_text}</p>')

    if safe_href is not None:
        href_attr = html.escape(safe_href, quote=True)
        display_rel = _esc(entry.local_pdf_path, max_chars=240)
        parts.append(
            '<div class="pdf-row">'
            f'<a class="pdf-link" href="{href_attr}" rel="noopener noreferrer">'
            f"Open local PDF ({display_rel})</a>"
            "</div>"
        )
    else:
        parts.append(
            '<div class="pdf-row">'
            '<span class="pdf-unavailable">Local PDF link unavailable for this source.</span>'
            "</div>"
        )

    page_chips = [
        chip
        for pref in entry.cited_pages
        if (chip := _render_page_chip(pref.printed_page, pref.pdf_page, safe_href))
    ]
    if page_chips:
        parts.append('<div class="section-label">Cited pages</div>')
        parts.append(f'<div class="page-chips">{"".join(page_chips)}</div>')

    excerpt_items: list[str] = []
    for ex in entry.excerpts:
        ex_text = _esc(ex.text, max_chars=800)
        if not ex_text:
            continue
        meta_bits: list[str] = []
        sec_label = _esc(ex.section_heading, max_chars=160)
        if sec_label:
            meta_bits.append(f"<span>{sec_label}</span>")
        if ex.kind == "visual":
            meta_bits.append('<span class="pill pill-muted">Table / Figure</span>')
        if ex.page:
            chip = _render_page_chip(ex.page, ex.pdf_page, safe_href)
            if chip:
                meta_bits.append(chip)
        meta_html = f'<div class="excerpt-meta">{"".join(meta_bits)}</div>' if meta_bits else ""
        excerpt_items.append(
            f'<li class="excerpt-item">{meta_html}<p class="excerpt-text">{ex_text}</p></li>'
        )
    if excerpt_items:
        parts.append('<div class="section-label">Where cited in essay</div>')
        parts.append(f'<ul class="excerpt-list">{"".join(excerpt_items)}</ul>')

    quote_items = [
        f'<li class="quote-item">&ldquo;{esc_q}&rdquo;</li>'
        for q in entry.quotes
        if (esc_q := _esc(q, max_chars=800))
    ]
    if quote_items:
        parts.append('<details class="card-disclosure" open>')
        parts.append(f"<summary>Verified quotes from source ({len(quote_items)})</summary>")
        parts.append(f'<ul class="quote-list">{"".join(quote_items)}</ul>')
        parts.append("</details>")

    parts.append("</article>")
    return "\n".join(parts)


def build_evidence_map_html(
    *,
    essay_title: str,
    essay_id: str,
    referencing_style_label: str,
    compiled_at: str,
    entries: Sequence[EvidenceMapEntry],
    essay_question: str = "",
    word_count: int | None = None,
) -> str:
    """Render a self-contained, hardened local HTML Evidence Map for private checking."""
    safe_title = _esc(essay_title, max_chars=240) or _esc(essay_id, max_chars=80) or "Evidence Map"
    safe_id = _esc(essay_id, max_chars=80)
    safe_style = _esc(referencing_style_label, max_chars=120)
    safe_compiled = _esc(compiled_at, max_chars=80)
    safe_question = _esc(essay_question, max_chars=400)
    safe_notice = html.escape(NON_SUBMISSION_NOTICE, quote=True)

    meta_items: list[str] = []
    if safe_id:
        meta_items.append(f'<span class="pill pill-mono">{safe_id}</span>')
    if safe_style:
        meta_items.append(f'<span class="pill">{safe_style}</span>')
    if isinstance(word_count, int) and not isinstance(word_count, bool) and word_count >= 0:
        meta_items.append(f'<span class="pill">{word_count:,} words</span>')
    meta_items.append(f'<span class="pill">{len(entries)} source(s)</span>')
    if safe_compiled:
        meta_items.append(f"<span>Compiled {safe_compiled}</span>")

    if entries:
        body_main = (
            '<section class="source-list" aria-label="Cited sources">'
            + "\n".join(_render_entry_card(entry) for entry in entries)
            + "</section>"
        )
    else:
        body_main = (
            '<div class="empty-state">'
            "No cited sources were recorded for this compiled version."
            "</div>"
        )

    question_html = f'<p class="essay-question">{safe_question}</p>' if safe_question else ""
    doc_title = f"{safe_title} — Private Evidence Map"

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="referrer" content="no-referrer">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{EVIDENCE_MAP_CSP}">\n'
        f"<title>{doc_title}</title>\n"
        f"<style>\n{_STYLESHEET}</style>\n"
        "</head>\n"
        "<body>\n"
        '<main class="page">\n'
        f'<div class="notice-bar" role="note" aria-label="Non-submission notice">{safe_notice}</div>\n'
        '<header class="header">\n'
        '<p class="kicker">Private Reference-to-PDF Evidence Map</p>\n'
        f'<h1 class="essay-title">{safe_title}</h1>\n'
        f"{question_html}\n"
        f'<div class="meta-row">{"".join(meta_items)}</div>\n'
        "</header>\n"
        f"{body_main}\n"
        '<footer class="footer">'
        f"{safe_notice}. Links open local PDF files stored inside this essay folder."
        "</footer>\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )
