"""Regressions for invent-forbid citation bugs.

A citation may name only a file that was gathered. A year, a page, a
quotation, and a download address come from that file, not from a look-up
miss, a file timestamp, or a shared topic.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime

from docx import Document
from helpers import ESSAY, open_sequence, write_upload

from essay_writer.citations.citation_limits import (
    apply_body_cites,
    same_idea,
    withhold_body_cites,
)
from essay_writer.citations.cite_open import citation_year, page_span_printed, publication_year
from essay_writer.citations.not_in_sources import check_claims
from essay_writer.research import safe_url
from essay_writer.research.downloads import classify_download, links_card
from essay_writer.research.resolvers import doi_org_lookup
from essay_writer.word.gates import _gathered_texts, unquoted_exact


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
    headers = {"Content-Type": "application/json"}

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


def test_same_idea_needs_most_claim_words_not_half():
    """Three of six claim words is not most of the claim. Four of six is."""
    sentence = "Maritime corridors reveal fragile routing stress."
    thin = "Maritime corridors reveal weather patterns offshore."
    supported = "Maritime corridors reveal fragile routing stress offshore."
    assert same_idea(sentence, thin) is False
    assert same_idea(sentence, supported) is True


def test_withheld_page_cite_stays_unchanged_in_the_returned_text(workspace):
    """apply_body_cites and withhold_body_cites leave draft prose untouched."""
    from essay_writer.citations.citation_limits import _write_record

    page_text = "The claim (Peng, 2018, p. 12) stands."
    et_al_text = "Peng et al. (2018) found the same."
    seq = open_sequence()
    _write_record(seq, {"ok": [], "rejected": [], "withheld": ["peng, 2018"]})
    applied = apply_body_cites(seq, "5", page_text)
    assert applied["text"] == page_text
    assert applied["applied"] is False
    applied_et_al = apply_body_cites(seq, "5", et_al_text)
    assert applied_et_al["text"] == et_al_text
    assert applied_et_al["applied"] is False
    assert applied_et_al["held"] == []
    marker_text = "The claim [@S9, p. 12] stands."
    applied_marker = apply_body_cites(seq, "5", marker_text)
    assert applied_marker["text"] == marker_text
    assert applied_marker["applied"] is True
    assert applied_marker["held"] == [{"token": "s9", "reason": "claim-fit", "label": "[@S9]"}]
    _kept, sections = withhold_body_cites(
        seq,
        [],
        [{"body": "The claim (Peng, 2018, p. 4; Yamoah, 2020) stands."}],
    )
    body = sections[0]["body"]
    assert body == "The claim (Peng, 2018, p. 4; Yamoah, 2020) stands."
    assert "Yamoah" in body
    idle = apply_body_cites(seq, "annotated-bibliography", "The claim (Peng, 2018, p. 12) stands.")
    assert "Peng" in idle["text"]
    assert idle["applied"] is False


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
    pdf_pack = {"sources": [{"locator": f"uploads/{ESSAY}/{pdf_path.name}"}]}
    docx_pack = {"sources": [{"locator": f"uploads/{ESSAY}/{docx_path.name}"}]}
    assert sentence in unquoted_exact(sentence, _gathered_texts(seq, pdf_pack))
    assert sentence in unquoted_exact(sentence, _gathered_texts(seq, docx_pack))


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
    from essay_writer.citations.cite_open import _printed_numbers
    from essay_writer.citations.not_in_sources import (
        _norm_personal_piece,
        check_claims,
        gather_source,
    )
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
