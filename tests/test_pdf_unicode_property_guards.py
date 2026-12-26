from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from camp_cite.casing import to_sentence_case
from essay_writer.citations.pdf_folio_extract import extract_raw_page_folios
from essay_writer.domain.manuscript_codec import quote_appears_in_text

_NON_ASCII_UPPER = st.sampled_from(tuple("ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÑÒÓÔÕÖØÙÚÛÜÝŁŠŽĐĆČŚŹŻ"))
_UNICODE_LOWER = st.sampled_from(
    tuple("abcdefghijklmnopqrstuvwxyzàáâãäåæçèéêëñòóôõöøùúûüłšžđćčśźż")
)
_SURNAME = st.builds(
    lambda head, tail: head + "".join(tail),
    _NON_ASCII_UPPER,
    st.lists(_UNICODE_LOWER, min_size=2, max_size=10),
)
_WORD = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=3, max_size=10)
_DEGREE_LOOKALIKE = st.sampled_from(("\u25e6", "\u00ba", "\u02da"))
_GEO_PROPER_NOUN = st.sampled_from(
    (
        "Canada",
        "Malaysia",
        "Australia",
        "Mediterranean",
        "Hong Kong",
        "New Zealand",
        "United Kingdom",
    )
)
_TITLE_WORD = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzàéöüñçłšž",
    min_size=2,
    max_size=8,
).filter(lambda w: w.islower() and w.isalpha())
_TOKEN_RE = re.compile(r"\S+")


@settings(max_examples=40, deadline=None)
@given(
    initial=_NON_ASCII_UPPER,
    surname=_SURNAME,
    page_num=st.integers(min_value=1, max_value=999),
    total_pages=st.integers(min_value=2, max_value=40),
    leading=st.booleans(),
)
def test_extract_raw_page_folios_unicode_running_header(
    initial: str,
    surname: str,
    page_num: int,
    total_pages: int,
    leading: bool,
) -> None:
    expected = str(page_num)
    if leading:
        header = f"{expected} {initial}. {surname}"
    else:
        header = f"{initial}. {surname} {expected}"
    page_text = (
        f"{header}\n"
        "Empirical results across multiple cohorts confirm a clear downward trend.\n"
        "Further methodology details appear in the appendix section.\n"
        "Conclusions remain robust under alternative model specifications."
    )
    folios = extract_raw_page_folios(page_text, page_idx=0, total_pages=total_pages)
    assert expected in folios.edge_hits


@settings(max_examples=40, deadline=None)
@given(
    words=st.lists(_WORD, min_size=3, max_size=6),
    temp=st.integers(min_value=0, max_value=99),
    open_bracket=st.sampled_from(("(", "[")),
    close_punct=st.sampled_from((")", "]", ".", ",", ";", ":", "!", "?")),
    lookalike=_DEGREE_LOOKALIKE,
)
def test_quote_appears_in_text_with_linebreak_punct_and_degree_lookalikes(
    words: list[str],
    temp: int,
    open_bracket: str,
    close_punct: str,
    lookalike: str,
) -> None:
    close_bracket = ")" if open_bracket == "(" else "]"
    lead = " ".join(words[:2])
    tail = " ".join(words[2:])
    clean_quote = f"{lead} {open_bracket}{temp}°C{close_bracket} {tail}{close_punct}"
    mangled_tail = f"{tail}\n{close_punct}"
    mangled_source = (
        f"Introductory context.\n"
        f"{lead} {open_bracket}\n{temp}{lookalike}C\n{close_bracket} {mangled_tail}\n"
        f"Concluding context."
    )
    assert quote_appears_in_text(clean_quote, mangled_source) is True


@settings(max_examples=40, deadline=None)
@given(
    lead_words=st.lists(_TITLE_WORD, min_size=1, max_size=3),
    geo=_GEO_PROPER_NOUN,
    tail_words=st.lists(_TITLE_WORD, min_size=1, max_size=3),
    sep=st.sampled_from((" ", ": ", ", ")),
)
def test_to_sentence_case_preserves_geographic_proper_nouns_and_tokens(
    lead_words: list[str],
    geo: str,
    tail_words: list[str],
    sep: str,
) -> None:
    titled_lead = " ".join(w[:1].upper() + w[1:] for w in lead_words)
    titled_tail = " ".join(w[:1].upper() + w[1:] for w in tail_words)
    title = f"{titled_lead} in {geo}{sep}{titled_tail}"
    converted = to_sentence_case(title)
    assert geo in converted
    assert len(_TOKEN_RE.findall(converted)) == len(_TOKEN_RE.findall(title))
    assert converted.casefold() == title.casefold()
