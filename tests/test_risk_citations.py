"""Regressions for invent-forbid citation bugs.

A citation may name only a file that was gathered. A year, a page, a
quotation, and a download address come from that file, not from a look-up
miss, a file timestamp, or a shared topic.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import ClassVar

from docx import Document
from helpers import ESSAY, open_sequence, unquoted_exact, write_upload

from essay_writer.citations.citation_grounding import citation_year, page_span_printed
from essay_writer.citations.not_in_sources import check_claims, read_gathered_text
from essay_writer.citations.pdf_metadata import publication_year
from essay_writer.research import safe_url
from essay_writer.research.downloads import classify_download, links_card
from essay_writer.research.resolvers import doi_org_lookup


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf(lines: list[str]) -> bytes:
    commands = " ".join(f"({_escape(line)}) Tj" for line in lines)
    stream = f"BT /F1 12 Tf 72 720 Td {commands} ET".encode()
    return (
        b"%PDF-1.4\n1 0 obj<</Length "
        + str(len(stream)).encode()
        + b">>stream\n"
        + stream
        + b"\nendstream\nendobj\ntrailer<<>>\n%%EOF\n"
    )


def _plant(seq: str, name: str, **source: object) -> None:
    from essay_writer.workspace.state import load_state, save_state

    row = {
        "id": "src-hasan",
        "author": "Hasan, M. and Sarker, S.",
        "year": "1999",
        "title": "Corridor risk",
        "locator": f"uploads/{ESSAY}/{name}",
    }
    row.update(source)
    state = load_state(seq)
    research = state.setdefault("research", {})
    research["summary"] = {"sources": [row]}
    save_state(seq, state)


class _Handle:
    status = 200
    headers: ClassVar[dict[str, str]] = {"Content-Type": "application/json"}

    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            data, self._payload = self._payload, b""
            return data
        data, self._payload = self._payload[:size], self._payload[size:]
        return data

    def close(self) -> None:
        return None


def test_check_claims_rejects_a_source_that_was_not_gathered(workspace):
    """A claim is not evidence when the source would not survive gather."""
    quote = "The strait handles a large share of flows."
    write_upload(workspace, name="smith.md", text=quote + "\n")
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(quote + "\n", encoding="utf-8")
    locator = f"uploads/{ESSAY}/smith.md"
    cases = [
        (
            {"id": "sample", "origin": "sample", "locator": locator},
            "sample reference list",
        ),
        ({"id": "none", "origin": "upload"}, "no gathered locator"),
        (
            {"id": "paid", "origin": "upload", "locator": locator, "resolver": "Scopus"},
            "paid resolver",
        ),
        (
            {
                "id": "mismatch",
                "origin": "upload",
                "locator": f"Essay-writer/{ESSAY}/brief.md",
            },
            "does not match",
        ),
        (
            {"id": "missing", "origin": "upload", "locator": f"uploads/{ESSAY}/gone.md"},
            "not a file",
        ),
        (
            {"id": "kb1", "origin": "kb1", "locator": f"kb1/{ESSAY}/note.md"},
            "not a file",
        ),
    ]
    for source, needle in cases:
        texts = {source["locator"]: quote} if "locator" in source else {}
        issues = check_claims(
            [source],
            [{"source_id": source["id"], "quote": quote}],
            texts,
        )
        assert issues, source
        assert any(needle in item["reason"] for item in issues), (needle, issues)
    clean = check_claims(
        [{"id": "real", "origin": "upload", "locator": locator}],
        [{"source_id": "real", "quote": quote}],
        {locator: quote},
    )
    assert clean == []
    other = workspace / "uploads" / "RPT1008AA"
    other.mkdir(parents=True)
    (other / "foreign.md").write_text(quote + "\n", encoding="utf-8")
    foreign = "uploads/RPT1008AA/foreign.md"
    crossed = check_claims(
        [{"id": "other", "origin": "upload", "locator": foreign}],
        [{"source_id": "other", "quote": quote}],
        {foreign: quote},
        ESSAY,
    )
    assert any(item["code"] == "cross-essay" for item in crossed), crossed


def test_check_claims_quote_must_be_an_exact_span_of_the_opened_pdf(workspace):
    folder = workspace / "uploads" / ESSAY
    folder.mkdir(parents=True)
    path = folder / "strait.pdf"
    real = "The strait handles a large share of flows."
    path.write_bytes(_pdf([real, "32"]))
    fake = "The strait was closed for nine months."
    source = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/{path.name}",
    }
    issues = check_claims(
        [source],
        [{"source_id": "src-1", "quote": fake}],
        {source["locator"]: fake},
    )
    assert any("exact span" in item["reason"] for item in issues), issues
    clean = check_claims(
        [source],
        [{"source_id": "src-1", "quote": real}],
        {source["locator"]: fake},
    )
    assert clean == []


def test_cite_look_is_absent():
    import essay_writer.citations.cite_open as cite_open

    assert not hasattr(cite_open, "cite_look")


def test_page_span_requires_every_page_in_the_printed_list():
    assert page_span_printed("1-3", ("1", "3")) is False
    assert page_span_printed("1-3", ("1", "2", "3")) is True
    assert page_span_printed("32", ("32",)) is True
    assert page_span_printed("12–14", ("12", "14")) is False
    assert page_span_printed("1, 3", ("1", "3")) is True


def test_publication_year_uses_the_printed_header_not_a_download(workspace):
    header = "Journal of Transport Geography 76 (2019) 102-115"
    download = "Downloaded by Awarding university (2024)"
    assert publication_year(f"{header}\n{download}") == "2019"
    assert publication_year(header) == "2019"
    assert publication_year(download) is None
    folder = workspace / "uploads" / ESSAY
    folder.mkdir(parents=True)
    path = folder / "header-2019.pdf"
    path.write_bytes(_pdf([header, download]))
    stamped = datetime(2024, 6, 1, tzinfo=UTC).timestamp()
    os.utime(path, (stamped, stamped))
    assert citation_year(path) == "2019"


def test_unquoted_exact_flags_an_unquoted_copy_and_keeps_a_quotation():
    sentence = "The corridor depends on a narrow strait that carries crude today."
    both = f'"{sentence}" Later the draft copies it. {sentence}'
    assert sentence in unquoted_exact(both, [sentence])
    quoted = f'A gathered line says "{sentence}" and then stops.'
    assert unquoted_exact(quoted, [sentence]) == []
    inner = 'The corridor depends on a narrow "strait" that carries crude today.'
    wrapped = f'"{inner}"'
    assert unquoted_exact(wrapped, [inner]) == []


def test_unquoted_exact_reads_a_gathered_pdf_and_a_docx_table(workspace):
    sentence = "The strait handles a large share of seaborne crude flows."
    folder = workspace / "uploads" / ESSAY
    folder.mkdir(parents=True)
    pdf_path = folder / "flows.pdf"
    pdf_path.write_bytes(_pdf([sentence]))
    docx_path = folder / "flows.docx"
    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = sentence
    document.save(docx_path)
    seq = open_sequence()
    assert sentence in unquoted_exact(sentence, [read_gathered_text(pdf_path, seq)])
    assert sentence in unquoted_exact(sentence, [read_gathered_text(docx_path, seq)])


def test_classify_download_does_not_save_html_or_a_paywall_as_pdf():
    paywall = b"%PDF-1.4\nPlease subscribe to read this article\n"
    assert classify_download(200, "application/pdf", paywall) == "paywall"
    html = b"%PDF-1.4\n<html><body>Abstract only</body></html>"
    assert classify_download(200, "application/pdf", html) == "html-abstract"
    assert classify_download(200, "application/pdf", b"This is not a pdf body") == "not-pdf"
    assert classify_download(200, "application/octet-stream", b"PDF-1.4\n%%EOF\n") != "paper"


def test_links_card_does_not_invent_a_doi_url():
    card = links_card([{"doi": "10.1000/strait", "title": "Chokepoints", "bucket": "leftover"}])
    assert card["items"]
    assert "url" not in card["items"][0]
    given = links_card(
        [
            {
                "doi": "10.1000/strait",
                "title": "Chokepoints",
                "url": "https://doi.org/10.1000/strait",
                "bucket": "leftover",
            }
        ]
    )
    assert given["items"][0]["url"] == "https://doi.org/10.1000/strait"


def test_doi_org_miss_does_not_invent_a_url(monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    payloads = [
        json.dumps(
            {"values": [{"type": "HS_ADMIN", "data": {"value": "10.1000/not-a-match"}}]}
        ).encode(),
        json.dumps(
            {
                "values": [
                    {
                        "type": "URL",
                        "data": {"value": "https://publisher.example/paper"},
                    }
                ]
            }
        ).encode(),
    ]

    def fake_open(request, timeout: int = 15) -> _Handle:
        return _Handle(payloads.pop(0))

    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["93.184.216.34"]
    )
    monkeypatch.setattr(safe_url, "_open", fake_open)
    assert doi_org_lookup("10.1000/not-a-match") is None
    found = doi_org_lookup("10.1000/not-a-match")
    assert found == {"doi": "10.1000/not-a-match", "url": "https://publisher.example/paper"}


def test_span_in_gathered_text_and_not_in_sources_real_world_matching(workspace):
    from essay_writer.citations.annotation_prose import prose_issues
    from essay_writer.citations.not_in_sources import (
        _norm_personal_piece,
        check_claims,
        gather_source,
    )
    from essay_writer.citations.pdf_folio_verify import printed_numbers as _printed_numbers
    from essay_writer.citations.textutil import span_in_gathered_text

    gathered = (
        "Ricard Segura\n"
        "Journal of\nMaritime Policy\n"
        "Elsevier B.V.\n"
        "https://doi.org/10.1016/j.marpol.\n2020.104123\n"
        "Cafe\u0301 supply chains in the after-\nnoon show ‘long-\nterm’ gains.\n"
    )
    assert span_in_gathered_text(
        "Caf\u00e9 supply chains in the afternoon show 'long-term' gains.", gathered
    )
    assert not span_in_gathered_text("fabricated sentence not in file", gathered)
    assert not span_in_gathered_text("afternoon", "The after-noon shift")

    # _norm_personal_piece strips trailing periods.
    assert _norm_personal_piece("Segura.") == "segura"

    # Multi-line / curly / hyphenated / single-author / BV / wrapped-DOI matching in gather_source.
    folder = workspace / "uploads" / ESSAY
    folder.mkdir(parents=True, exist_ok=True)
    note = folder / "segura.md"
    note.write_text(gathered, encoding="utf-8")

    for author_form in ("Segura, R.", "R. Segura"):
        kept, issues = gather_source(
            ESSAY,
            {
                "id": "src-segura",
                "origin": "upload",
                "locator": f"uploads/{ESSAY}/segura.md",
                "author": author_form,
                "title": "Caf\u00e9 supply chains in the afternoon",
                "container": "Journal of Maritime Policy",
                "publisher": "Elsevier BV",
                "doi": "10.1016/j.marpol.2020.104123",
                "quote": "Caf\u00e9 supply chains in the afternoon show 'long-term' gains.",
            },
            0,
        )
        assert issues == [], (author_form, issues)
        assert kept is not None

    # Negative guards: wrong initial, wrong publisher, fake DOI must still refuse.
    _k_bad, bad_author = gather_source(
        ESSAY,
        {
            "id": "src-bad",
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/segura.md",
            "author": "Segura, J.",
        },
        0,
    )
    assert bad_author and bad_author[0]["code"] == "not-in-sources"

    _k_pub, bad_pub = gather_source(
        ESSAY,
        {
            "id": "src-bad-pub",
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/segura.md",
            "publisher": "Elsevier Ltd",
        },
        0,
    )
    assert bad_pub and bad_pub[0]["code"] == "not-in-sources"

    _k_doi, bad_doi = gather_source(
        ESSAY,
        {
            "id": "src-bad-doi",
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/segura.md",
            "doi": "10.1016/j.marpol.2020.999999",
        },
        0,
    )
    assert bad_doi and bad_doi[0]["code"] == "not-in-sources"

    # PDF with spacing acute R´obert matches Róbert after _normalize_page_text.
    pdf_robert = folder / "robert.pdf"
    pdf_robert.write_bytes(_pdf(["R\u00b4obert Segura (2022)", "After-\nnoon flows rose sharply."]))
    kept_r, issues_r = gather_source(
        ESSAY,
        {
            "id": "src-rob",
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/robert.pdf",
            "author": "Segura, R.",
            "quote": "Afternoon flows rose sharply.",
        },
        0,
    )
    assert issues_r == [], issues_r
    assert kept_r is not None

    # Folio runs in 1600-2099 and header/footer edge folios (with negative prose guards).
    folio_pages = [
        "1650   Journal of Business Ethics\nCopyright \u00a9 2022\nThe sample was 42\nBody text.",
        "Smith and Jones | 1651\n1 Introduction\nBody text with 1995 in prose.\nVolume 12",
        "Sustainability 2022   1652\nBody text.\n2022",
    ]
    printed = _printed_numbers(folio_pages, None)
    assert printed == ("1650", "1651", "1652")

    # Isolated or repeated year in 1600-2099 is still excluded.
    assert _printed_numbers(["2022\nBody.", "2022\nMore body."], None) == ()

    # check_claims and prose_issues fall back to lookup_page_covers when printed == ().
    unnumbered_pdf = folder / "unnumbered.pdf"
    unnumbered_pdf.write_bytes(
        _pdf(["Smith, J. (2021) Study", "The after-\nnoon shift succeeded."])
    )
    src_lookup = {
        "id": "src-unnum",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/unnumbered.pdf",
        "pages": "10-20",
        "field_sources": {"pages": "lookup"},
    }
    texts = {src_lookup["locator"]: "Smith, J. (2021) Study\nThe after-\nnoon shift succeeded."}
    ok_claims = check_claims(
        [src_lookup],
        [{"source_id": "src-unnum", "quote": "The afternoon shift succeeded.", "page": "15"}],
        texts,
        ESSAY,
    )
    assert ok_claims == [], ok_claims
    bad_claims = check_claims(
        [src_lookup],
        [{"source_id": "src-unnum", "quote": "The afternoon shift succeeded.", "page": "25"}],
        texts,
        ESSAY,
    )
    assert bad_claims and bad_claims[0]["code"] == "not-in-sources"

    ok_prose = prose_issues(
        "src-unnum annotation",
        src_lookup,
        texts[src_lookup["locator"]],
        'Smith (2021, p. 15) reports "The afternoon shift succeeded." This supports the claim.',
    )
    assert ok_prose == [], ok_prose
    bad_prose = prose_issues(
        "src-unnum annotation",
        src_lookup,
        texts[src_lookup["locator"]],
        'Smith (2021, p. 25) reports "The afternoon shift succeeded." This supports the claim.',
    )
    assert bad_prose and bad_prose[0]["code"] == "not-in-sources"


def test_gather_source_intake_and_origin_refusals(workspace):
    from essay_writer.citations.not_in_sources import gather_source

    seq = open_sequence()
    write_upload(workspace, name="valid.md", text="Smith, J. (2022) Study on corridors.\n")
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("Brief note text.\n", encoding="utf-8")

    kept, issues = gather_source(seq, "not-a-dict", 0)
    assert kept is None
    assert issues == [
        {
            "code": "not-in-sources",
            "reason": "Part of the gathered source was not sent in a form I can read.",
        }
    ]

    kept, issues = gather_source(
        seq,
        {
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/valid.md",
            "retracted": True,
        },
        0,
    )
    assert kept is None
    assert issues[0]["code"] == "retracted-source"
    assert "has been retracted and cannot be used in this essay." in issues[0]["reason"]

    kept, issues = gather_source(
        seq,
        {
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/valid.md",
            "resolver": "Scopus",
        },
        0,
    )
    assert kept is None
    assert issues[0]["code"] == "not-in-sources"
    assert "names the paid resolver" in issues[0]["reason"]

    kept, issues = gather_source(seq, {"origin": "upload"}, 0)
    assert kept is None
    assert issues == [{"code": "not-in-sources", "reason": "sources[0] has no gathered locator"}]

    kept, issues = gather_source(
        seq,
        {"origin": "upload", "author": "Smith, J.", "title": "Study"},
        0,
    )
    assert kept is None
    assert issues[0]["code"] == "not-in-sources"
    assert "has author, title but no gathered locator." in issues[0]["reason"]

    kept, issues = gather_source(
        seq,
        {"origin": "upload", "locator": "docs/samples-study.md"},
        0,
    )
    assert kept is None
    assert issues[0]["code"] == "not-in-sources"
    assert "points at the samples study." in issues[0]["reason"]

    mismatch_cases = [
        (
            {"origin": "web", "locator": f"uploads/{ESSAY}/valid.md"},
            "origin must be upload, brief, or kb1.",
        ),
        (
            {"origin": "kb1", "locator": f"uploads/{ESSAY}/valid.md"},
            "origin kb1 does not match the locator",
        ),
        (
            {"origin": "upload", "locator": f"Essay-writer/{ESSAY}/brief.md"},
            "origin upload does not match the locator",
        ),
        (
            {"origin": "brief", "locator": f"uploads/{ESSAY}/valid.md"},
            "origin brief does not match the locator",
        ),
        (
            {"origin": "kb1", "locator": f"kb1/{ESSAY}/missing.md"},
            "KB1 note is not a file on disk:",
        ),
        (
            {"origin": "upload", "locator": f"uploads/{ESSAY}/missing.md"},
            "locator is not a file on disk:",
        ),
    ]
    for payload, expected in mismatch_cases:
        kept, issues = gather_source(seq, payload, 0)
        assert kept is None, payload
        assert issues and issues[0]["code"] == "not-in-sources", (payload, issues)
        assert expected in issues[0]["reason"], (expected, issues)

    kept, issues = gather_source(seq, {"origin": "kb1", "locator": "kb1/note-id"}, 0)
    assert kept is None
    assert issues[0]["code"] == "not-in-sources"
    assert "locator must start with uploads/, Essay-writer/, or kb1/" in issues[0]["reason"]

    # Integer year converts cleanly via _as_text while boolean is ignored as absent.
    kept_int, issues_int = gather_source(
        seq,
        {
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/valid.md",
            "author": "Smith, J.",
            "year": 2022,
            "title": True,
        },
        0,
    )
    assert issues_int == []
    assert kept_int is not None
    assert kept_int["year"] == "2022"
    assert "title" not in kept_int


def test_gather_source_id_conflicts_and_short_id_rules(workspace):
    from essay_writer.citations.not_in_sources import gather_source
    from essay_writer.workspace.paths import work_dir
    from essay_writer.workspace.state import load_state, save_state

    seq = open_sequence()
    write_upload(workspace, name="a.md", text="Alpha, A. (2020) First study.\n")
    write_upload(workspace, name="b.md", text="Beta, B. (2021) Second study.\n")
    loc_a = f"uploads/{ESSAY}/a.md"
    loc_b = f"uploads/{ESSAY}/b.md"

    # Saved sources.json written without short_id on loc_b rejects supplied short_id,
    # and saved id conflict on another locator is refused.
    (work_dir(seq) / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {"source_id": "src-a", "locator": loc_a, "short_id": "S1"},
                    {"source_id": "src-b", "locator": loc_b},
                ],
            }
        ),
        encoding="utf-8",
    )
    kept, issues = gather_source(
        seq,
        {"id": "src-b", "short_id": "S9", "origin": "upload", "locator": loc_b},
        0,
    )
    assert kept is None
    assert any("is not on saved sources.json." in item["reason"] for item in issues), issues

    kept, issues = gather_source(
        seq,
        {"id": "src-a", "origin": "upload", "locator": loc_b},
        0,
    )
    assert kept is None
    assert issues == [
        {
            "code": "not-in-sources",
            "reason": "sources[0] id 'src-a' belongs to another saved source.",
        }
    ]

    # Without sources.json, an id already owned by another locator in gathered research state is refused.
    (work_dir(seq) / "sources.json").unlink()
    for depth in ("summary", "full"):
        state = load_state(seq)
        state["research"] = {
            "summary": None,
            "full": None,
            depth: {"sources": [{"id": "src-gathered", "locator": loc_a}]},
        }
        save_state(seq, state)
        kept, issues = gather_source(
            seq,
            {"id": "src-gathered", "origin": "upload", "locator": loc_b},
            0,
        )
        assert kept is None, depth
        assert issues == [
            {
                "code": "not-in-sources",
                "reason": "sources[0] id 'src-gathered' belongs to another gathered source.",
            }
        ]
        # Re-gathering the owner locator with its own id succeeds.
        kept_owner, owner_issues = gather_source(
            seq,
            {"id": "src-gathered", "origin": "upload", "locator": loc_a},
            0,
        )
        assert owner_issues == []
        assert kept_owner is not None
        assert kept_owner["id"] == "src-gathered"


def test_gather_source_article_number_doi_author_and_bv_publisher(workspace):
    from essay_writer.citations.not_in_sources import gather_source
    from essay_writer.workspace.paths import work_dir
    from essay_writer.workspace.state import load_state, save_state

    seq = open_sequence()
    folder = workspace / "uploads" / ESSAY
    folder.mkdir(parents=True, exist_ok=True)

    # Opened PDF with article number: matching or omitted keeps it; invented article number refuses.
    pdf_art = folder / "article-num.pdf"
    pdf_art.write_bytes(
        _pdf(
            [
                "Journal of Flows 18 (2023) Article 104567",
                "Jan van der Berg",
                "Published by Elsevier B. V.",
                "Corridor transit remained steady.",
            ]
        )
    )
    art_loc = f"uploads/{ESSAY}/article-num.pdf"

    kept_art, issues_art = gather_source(
        seq,
        {
            "id": "src-art",
            "origin": "upload",
            "locator": art_loc,
            "author": "van der Berg, J.",
            "publisher": "Elsevier BV",
        },
        0,
    )
    assert issues_art == [], issues_art
    assert kept_art is not None
    assert kept_art["article_number"] == "104567"
    assert kept_art["publisher"] == "Elsevier BV"

    bad_art, bad_art_issues = gather_source(
        seq,
        {
            "id": "src-art-bad",
            "origin": "upload",
            "locator": art_loc,
            "article_number": "999999",
        },
        0,
    )
    assert bad_art is None
    assert bad_art_issues and bad_art_issues[0]["code"] == "not-in-sources"
    assert "article number '999999' is not in the gathered text." in bad_art_issues[0]["reason"]

    # Lookup pages holding an article number promote to article_number when raw supplies matching pages.
    md_art = folder / "lookup-art.md"
    md_art.write_text("Smith, J. (2023) Maritime article.\n", encoding="utf-8")
    md_art_loc = f"uploads/{ESSAY}/lookup-art.md"
    state = load_state(seq)
    state["research"] = {
        "summary": {
            "sources": [
                {
                    "id": "src-lookup-art",
                    "origin": "upload",
                    "locator": md_art_loc,
                    "pages": "e104567",
                    "field_sources": {"pages": "lookup"},
                }
            ]
        },
        "full": None,
    }
    save_state(seq, state)
    kept_lart, lart_issues = gather_source(
        seq,
        {
            "id": "src-lookup-art",
            "origin": "upload",
            "locator": md_art_loc,
            "pages": "e104567",
        },
        0,
    )
    assert lart_issues == [], lart_issues
    assert kept_lart is not None
    assert kept_lart["article_number"] == "e104567"
    assert kept_lart["field_sources"]["article_number"] == "lookup"

    # Verified DOI lookup author reconciles matching personal author and refuses mismatch.
    doi_md = folder / "doi-author.md"
    doi_md.write_text(
        "Corridor resilience analysis.\nDOI: 10.1016/j.marpol.2023.105001\n",
        encoding="utf-8",
    )
    doi_loc = f"uploads/{ESSAY}/doi-author.md"
    (work_dir(seq) / "search-results.json").write_text(
        json.dumps(
            {
                "pdf_files": [
                    {
                        "doi": "10.1016/j.marpol.2023.105001",
                        "author": "Segura, Ricard",
                        "title": "Corridor resilience analysis",
                        "year": "2023",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    kept_doi, doi_issues = gather_source(
        seq,
        {
            "id": "src-doi-ok",
            "origin": "upload",
            "locator": doi_loc,
            "doi": "10.1016/j.marpol.2023.105001",
            "author": "Segura, R.",
        },
        0,
    )
    assert doi_issues == [], doi_issues
    assert kept_doi is not None
    assert kept_doi["author"] == "Segura, Ricard"
    assert kept_doi["field_sources"]["author"] == "lookup"

    bad_doi_auth, bad_doi_auth_issues = gather_source(
        seq,
        {
            "id": "src-doi-bad",
            "origin": "upload",
            "locator": doi_loc,
            "doi": "10.1016/j.marpol.2023.105001",
            "author": "Jones, A.",
        },
        0,
    )
    assert bad_doi_auth is None
    assert bad_doi_auth_issues and bad_doi_auth_issues[0]["code"] == "not-in-sources"
    assert (
        "does not match the looked-up value 'Segura, Ricard'." in bad_doi_auth_issues[0]["reason"]
    )


def test_gather_sources_and_check_claims_edge_cases(workspace):
    from essay_writer.citations.not_in_sources import gather_sources

    seq = open_sequence()
    text = "Corridors carry crude on page 42.\n"
    write_upload(workspace, name="smith.md", text=text)
    loc = f"uploads/{ESSAY}/smith.md"

    assert gather_sources(seq, None) == ([], [])
    assert gather_sources(seq, "not-a-list") == (
        [],
        [{"code": "not-in-sources", "reason": "sources must be a list"}],
    )

    # Duplicate unsupplied-id sources deduplicate silently; duplicate supplied ids refuse.
    kept_dedup, dedup_issues = gather_sources(
        seq,
        [
            {"origin": "upload", "locator": loc},
            {"origin": "upload", "locator": loc},
        ],
    )
    assert dedup_issues == []
    assert len(kept_dedup) == 1

    kept_dup, dup_issues = gather_sources(
        seq,
        [
            {"id": "src-dup", "origin": "upload", "locator": loc},
            {"id": "src-dup", "origin": "upload", "locator": loc},
        ],
    )
    assert len(kept_dup) == 1
    assert dup_issues == [{"code": "not-in-sources", "reason": "duplicate source id src-dup"}]

    # check_claims input-shape and page/origin edge cases.
    src = {"id": "src-1", "origin": "upload", "locator": loc}
    assert check_claims([src], None, {loc: text}, seq) == []
    assert check_claims([src], "not-a-list", {loc: text}, seq) == [
        {"code": "not-in-sources", "reason": "claims must be a list"}
    ]
    bad_shape = check_claims([src], ["bad-claim"], {loc: text}, seq)
    assert bad_shape == [
        {
            "code": "not-in-sources",
            "reason": "Part of the gathered source was not sent in a form I can read.",
        }
    ]
    unknown_src = check_claims(
        [src], [{"source_id": "missing", "quote": "Corridors"}], {loc: text}, seq
    )
    assert unknown_src == [
        {"code": "not-in-sources", "reason": "claims[0] cites a source that was not gathered."}
    ]

    assert (
        check_claims(
            [src],
            [{"source_id": "src-1", "quote": "Corridors carry crude on page 42.", "page": "42"}],
            {loc: text},
            seq,
        )
        == []
    )
    missing_page = check_claims(
        [src],
        [{"source_id": "src-1", "quote": "Corridors carry crude on page 42.", "page": "99"}],
        {loc: text},
        seq,
    )
    assert missing_page == [
        {
            "code": "not-in-sources",
            "reason": "claims[0] page is not in the gathered text. Omit the page.",
        }
    ]

    # _ungathered_reason branches via check_claims: short locator, bad origin, brief/kb1 mismatch.
    ungathered_cases = [
        ({"id": "short", "origin": "upload", "locator": "uploads"}, "has no gathered locator."),
        (
            {"id": "bad-orig", "origin": "web", "locator": loc},
            "origin must be upload, brief, or kb1.",
        ),
        (
            {"id": "brief-mis", "origin": "brief", "locator": loc},
            "origin brief does not match the locator.",
        ),
        (
            {"id": "kb1-mis", "origin": "kb1", "locator": loc},
            "origin kb1 does not match the locator.",
        ),
    ]
    for bad_src, expected in ungathered_cases:
        res = check_claims([bad_src], [{"source_id": bad_src["id"], "quote": "x"}], {}, seq)
        assert res and res[0]["code"] == "not-in-sources", (bad_src, res)
        assert expected in res[0]["reason"], (expected, res)
