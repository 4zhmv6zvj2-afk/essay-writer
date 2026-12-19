"""Hypothesis property tests for parsers, SSRF guards, sources, .docx opening, and handoff paths."""

from __future__ import annotations

import io
import ipaddress
import os
import zipfile

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from camp_cite import page_value_kind
from camp_cite.styles.harvard_ctr import normalize_author
from essay_writer.citations.writer_markers import parse_markers
from essay_writer.research import safe_url
from essay_writer.research.sources import (
    canonical_doi,
    distinct_works,
    doi_key,
    mint_source_id,
    same_source,
)
from essay_writer.word.docx_primitives import open_docx_safe
from essay_writer.workspace.sequence_handoff import _embedded_path_error, _validate_arcname

_FAST = settings(database=None, max_examples=60, deadline=None)

_NON_PUBLIC_V4 = st.one_of(
    st.integers(min_value=0, max_value=255).map(lambda b: f"10.0.0.{b}"),
    st.integers(min_value=0, max_value=255).map(lambda b: f"127.0.0.{b}"),
    st.integers(min_value=0, max_value=255).map(lambda b: f"169.254.169.{b}"),
    st.integers(min_value=16, max_value=31).map(lambda b: f"172.{b}.0.1"),
    st.integers(min_value=0, max_value=255).map(lambda b: f"192.168.1.{b}"),
    st.integers(min_value=0, max_value=255).map(lambda b: f"198.18.0.{b}"),
    st.integers(min_value=0, max_value=255).map(lambda b: f"100.64.0.{b}"),
    st.just(str(ipaddress.IPv4Address(0))),
    st.just("224.0.0.1"),
    st.just("255.255.255.255"),
)


@_FAST
@given(ip=_NON_PUBLIC_V4)
def test_safe_url_blocks_non_public_v4_mapped_v6_and_nat64(ip: str) -> None:
    v4 = ipaddress.IPv4Address(ip)
    assert safe_url._public_address(str(v4), trusted=()) is False
    assert safe_url._public_address(f"::ffff:{v4}", trusted=()) is False
    nat64 = ipaddress.IPv6Address((0x0064FF9B << 96) | int(v4))
    assert safe_url._public_address(str(nat64), trusted=()) is False


@_FAST
@given(
    raw=st.text(
        alphabet=st.characters(blacklist_characters="\x00", blacklist_categories=("Cs",)),
        max_size=120,
    )
)
def test_safe_url_trusted_networks_never_widens_outside_fake_ip_range(raw: str) -> None:
    fake_range = ipaddress.IPv4Network("198.18.0.0/15")
    previous = os.environ.get(safe_url.TRUSTED_EGRESS_ENV)
    try:
        os.environ[safe_url.TRUSTED_EGRESS_ENV] = raw
        nets = safe_url._trusted_networks()
        for net in nets:
            assert isinstance(net, ipaddress.IPv4Network)
            assert net.subnet_of(fake_range)
    finally:
        if previous is None:
            os.environ.pop(safe_url.TRUSTED_EGRESS_ENV, None)
        else:
            os.environ[safe_url.TRUSTED_EGRESS_ENV] = previous


@_FAST
@given(
    scheme=st.sampled_from(["file", "ftp", "gopher", "javascript", "data", "ssh", ""]),
    tail=st.text(
        alphabet=st.characters(blacklist_categories=("Cs",)),
        min_size=1,
        max_size=80,
    ),
)
def test_safe_url_rejects_non_http_schemes(scheme: str, tail: str) -> None:
    url = f"{scheme}://{tail}" if scheme else tail
    assume(not url.strip().casefold().startswith(("http:", "https:")))
    with pytest.raises(safe_url.BlockedURL):
        safe_url.validate_url(url)


@_FAST
@given(text=st.text(max_size=120))
def test_cite_open_surname_and_author_normalizers_never_crash(text: str) -> None:
    surname = normalize_author(text, surname_only=True)
    assert isinstance(surname, str)
    assert normalize_author(surname, surname_only=True) == surname
    author = normalize_author(text)
    assert isinstance(author, str)
    org = normalize_author(text, organisation=True)
    assert isinstance(org, str)


@_FAST
@given(text=st.text(max_size=80))
def test_cite_open_page_value_kind_always_returns_valid_kind(text: str) -> None:
    assert page_value_kind(text) in {"range", "article", "page"}


@_FAST
@given(
    text=st.text(
        alphabet=st.sampled_from(list("abcS0123456789@[];,.-–—p \t\n()")),
        max_size=160,
    )
)
def test_writer_markers_parse_markers_produces_valid_non_overlapping_1_based_spans(
    text: str,
) -> None:
    scan = parse_markers(text)
    assert isinstance(scan.broken, tuple)
    last_end = 0
    for span in scan.spans:
        assert 0 <= span.start < span.end <= len(text)
        assert span.start >= last_end
        assert span.raw == text[span.start : span.end]
        last_end = span.end
        assert len(span.items) >= 1
        for item in span.items:
            assert item.source_id.startswith("S")
            assert item.source_id[1:].isdigit()
            assert not item.source_id[1:].startswith("0")


@_FAST
@given(raw=st.binary(max_size=4096))
def test_open_docx_safe_handles_arbitrary_bytes_without_leaking_errors(raw: bytes) -> None:
    with pytest.raises(ValueError):
        open_docx_safe(raw)


@_FAST
@given(
    entries=st.lists(
        st.tuples(
            st.text(
                alphabet=st.sampled_from(list("abc/_.-0123456789xml")),
                min_size=1,
                max_size=40,
            ),
            st.binary(max_size=512),
        ),
        min_size=1,
        max_size=6,
        unique_by=lambda item: item[0],
    )
)
def test_open_docx_safe_rejects_malformed_zip_archives_cleanly(
    entries: list[tuple[str, bytes]],
) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    with pytest.raises(ValueError):
        open_docx_safe(buf.getvalue())


@_FAST
@given(
    prefix=st.sampled_from(["sequence", "module", "uploads", "kb1", "other", "..", ""]),
    segment=st.text(
        alphabet=st.sampled_from(list("abc./\\~:\x00_0123456789")),
        min_size=1,
        max_size=40,
    ),
    is_dir=st.booleans(),
)
def test_sequence_handoff_validate_arcname_blocks_unsafe_paths(
    prefix: str, segment: str, is_dir: bool
) -> None:
    raw = f"{prefix}/{segment}" if prefix else segment
    error = _validate_arcname(raw, is_dir=is_dir)
    if (
        "\x00" in raw
        or "\\" in raw
        or raw.startswith(("/", "~"))
        or (len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":")
        or ".." in raw.split("/")
        or any(part.startswith(".") for part in raw.rstrip("/").split("/") if part)
        or (prefix not in {"sequence", "module", "uploads", "kb1"} and raw != "manifest.json")
    ):
        assert error is not None


@_FAST
@given(
    bad_path=st.one_of(
        st.text(min_size=1, max_size=30).map(lambda s: f"/{s}"),
        st.text(min_size=1, max_size=30).map(lambda s: f"~/{s}"),
        st.text(min_size=1, max_size=30).map(lambda s: f"C:/{s}"),
        st.text(min_size=1, max_size=30).map(lambda s: f"uploads/MOD1004AA/../../{s}"),
        st.text(min_size=1, max_size=30).map(lambda s: f"uploads\\MOD1004AA\\{s}"),
        st.just("uploads/OTHER999/file.pdf"),
    )
)
def test_sequence_handoff_embedded_path_error_blocks_escapes_and_cross_module(
    bad_path: str,
) -> None:
    assert _embedded_path_error(bad_path, "MOD1004AA") is not None


_DOI_PREFIX = st.sampled_from(
    ["", "https://doi.org/", "http://dx.doi.org/", "doi.org/", "doi:", "DOI: "]
)
_DOI_BODY = st.sampled_from(["", "10.1000/xyz", "10.1000/XYZ", "10.1000/other"])
_DOI_SUFFIX = st.sampled_from(["", ".", "..", " "])
_DOI_STRING = st.one_of(
    st.tuples(_DOI_PREFIX, _DOI_PREFIX, _DOI_BODY, _DOI_SUFFIX).map("".join),
    st.text(max_size=80),
)
_SOURCE_RECORD = st.fixed_dictionaries(
    {
        "source_id": st.one_of(st.just(""), st.text(max_size=24)),
        "id": st.one_of(st.just(""), st.text(max_size=24)),
        "doi": _DOI_STRING,
        "title": st.one_of(st.just(""), st.text(max_size=40)),
        "author": st.one_of(st.just(""), st.text(max_size=30)),
        "year": st.one_of(st.just(""), st.integers(1900, 2030).map(str)),
        "locator": st.one_of(st.just(""), st.text(max_size=30)),
    }
)


@_FAST
@example(raw="DOI: https://doi.org/10.1016/j.jclepro.2022.130001")
@example(raw="doi:doi:10.1000/xyz.")
@example(raw="https://doi.org/https://doi.org/10.1000/xyz")
@given(raw=_DOI_STRING)
def test_sources_canonical_doi_is_idempotent_and_matches_doi_key(raw: str) -> None:
    cleaned = canonical_doi(raw)
    assert canonical_doi(cleaned) == cleaned
    assert doi_key(raw) == cleaned


def test_sources_canonical_doi_strips_labeled_doi_url() -> None:
    assert (
        canonical_doi("DOI: https://doi.org/10.1016/j.jclepro.2022.130001.")
        == "10.1016/j.jclepro.2022.130001"
    )
    assert doi_key(12345) == ""


@_FAST
@example(doi1="10.1000/xyz", doi2="doi:10.1000/xyz")
@example(doi1="10.1000/xyz", doi2="10.1000/xyz.")
@example(doi1="10.1000/xyz", doi2="DOI: https://doi.org/10.1000/xyz.")
@given(
    doi1=st.tuples(_DOI_PREFIX, _DOI_PREFIX, _DOI_BODY, _DOI_SUFFIX).map("".join),
    doi2=st.tuples(_DOI_PREFIX, _DOI_PREFIX, _DOI_BODY, _DOI_SUFFIX).map("".join),
)
def test_sources_distinct_works_agrees_with_same_source_on_doi_variants(
    doi1: str, doi2: str
) -> None:
    left = {"title": "Supply Chain", "author": "Smith, J.", "year": "2022", "doi": doi1}
    right = {"title": "Supply Chain", "author": "Smith, J.", "year": "2022", "doi": doi2}
    c1, c2 = canonical_doi(doi1), canonical_doi(doi2)
    if c1 and c2 and c1 != c2:
        assert not same_source(left, right)
        assert len(distinct_works([left, right])) == 2
    else:
        assert same_source(left, right)
        assert len(distinct_works([left, right])) == 1


@_FAST
@given(left=_SOURCE_RECORD, right=_SOURCE_RECORD)
def test_sources_same_source_is_symmetric_and_mint_source_id_is_stable(
    left: dict[str, str], right: dict[str, str]
) -> None:
    assert same_source(left, right) == same_source(right, left)
    minted = mint_source_id(left)
    if minted:
        assert mint_source_id({**left, "source_id": minted}) == minted
