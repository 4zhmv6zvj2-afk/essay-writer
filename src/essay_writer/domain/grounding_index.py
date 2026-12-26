"""Pure, zero-I/O lazy index over opened source texts for quote matching and claim grounding."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from essay_writer.domain.ir import CitationAnchor
from essay_writer.domain.manuscript_codec import (
    MARGIN_LINE_NUM_RE,
    format_roman_page,
    is_non_page_locator,
    normalize_quote_text,
    normalize_quote_text_with_hyphen_wraps,
    parse_roman_page,
    quote_appears_in_normalized,
    quote_appears_in_text,
    quote_crosses_page_seam,
    strip_page_seam_boilerplate,
    strip_punctuation_footnote_superscripts,
)
from essay_writer.domain.numeric_grounding import unwrap_line_hyphens
from essay_writer.domain.page_map_lookup import lookup_page_map_text
from essay_writer.domain.passage_extract import (
    assess_claim_grounding,
    extract_key_numeric_facts,
)
from essay_writer.domain.relevance_models import (
    ClaimGroundingResult,
    tokenize_academic_terms,
)
from essay_writer.domain.source_page_extract import (
    PAGE_RANGE_SEP_RE,
    extract_full_page_text_raw,
    parse_page_targets,
)


class SourceGroundingIndex:
    """Pure zero-I/O per-pass lazy index over opened source texts for quotes and claim grounding.

    Owns internal lazy caches for normalized source text (plain, margin-line-number-stripped,
    hyphen-wrap-collapsed, edge-stripped, and punctuation-attached footnote-superscript-stripped),
    numeric facts, and academic content tokens.
    """

    def __init__(
        self,
        source_texts_by_id: Mapping[str, str] | None = None,
        *,
        edge_stripped_source_texts_by_id: Mapping[str, str] | None = None,
        page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None = None,
    ) -> None:
        self._texts: dict[str, str] = {
            sid: text
            for sid, text in (source_texts_by_id or {}).items()
            if isinstance(sid, str) and isinstance(text, str) and text.strip()
        }
        self._edge_texts: dict[str, str] = {
            sid: text
            for sid, text in (edge_stripped_source_texts_by_id or {}).items()
            if isinstance(sid, str) and isinstance(text, str) and text.strip()
        }
        self._page_maps: dict[str, Mapping[str, str]] = {
            sid: pmap
            for sid, pmap in (page_maps_by_source_id or {}).items()
            if isinstance(sid, str) and isinstance(pmap, Mapping) and pmap
        }
        self._primary_quote_cache: dict[str, tuple[str, str | None]] = {}
        self._secondary_quote_cache: dict[str, tuple[str, ...]] = {}
        self._numeric_cache: dict[str, frozenset[str]] = {}
        self._token_cache: dict[str, frozenset[str]] = {}

    def __bool__(self) -> bool:
        return bool(self._texts)

    def has_source(self, source_id: str) -> bool:
        """Return True when non-empty opened text is indexed for ``source_id``."""
        return source_id in self._texts

    def raw_text(self, source_id: str) -> str | None:
        """Return the raw opened source text for ``source_id``, or None if absent."""
        return self._texts.get(source_id)

    def numeric_facts(self, source_id: str) -> frozenset[str]:
        """Return cached normalized key numeric facts for ``source_id``."""
        cached = self._numeric_cache.get(source_id)
        if cached is not None:
            return cached
        text = self._texts.get(source_id)
        if text is None:
            return frozenset()
        nums = frozenset(extract_key_numeric_facts(text))
        self._numeric_cache[source_id] = nums
        return nums

    def content_tokens(self, source_id: str) -> frozenset[str]:
        """Return cached normalized academic content tokens for ``source_id``."""
        cached = self._token_cache.get(source_id)
        if cached is not None:
            return cached
        text = self._texts.get(source_id)
        if text is None:
            return frozenset()
        tokens = frozenset(tokenize_academic_terms(unwrap_line_hyphens(text)))
        self._token_cache[source_id] = tokens
        return tokens

    def _primary_quote_haystacks(self, source_id: str) -> tuple[str, str | None] | None:
        cached = self._primary_quote_cache.get(source_id)
        if cached is not None:
            return cached
        src_text = self._texts.get(source_id)
        if src_text is None:
            return None
        norm_src = normalize_quote_text(src_text)
        stripped_margin = MARGIN_LINE_NUM_RE.sub("", src_text)
        norm_margin = normalize_quote_text(stripped_margin) if stripped_margin != src_text else None
        cached = (norm_src, norm_margin)
        self._primary_quote_cache[source_id] = cached
        return cached

    def _secondary_quote_haystacks(self, source_id: str) -> tuple[str, ...]:
        cached = self._secondary_quote_cache.get(source_id)
        if cached is not None:
            return cached
        primary = self._primary_quote_haystacks(source_id)
        if primary is None:
            return ()
        src_text = self._texts[source_id]
        norm_src, norm_margin = primary
        edge_stripped_text = self._edge_texts.get(source_id, "")
        seen: set[str] = {norm_src}
        if norm_margin is not None:
            seen.add(norm_margin)
        out: list[str] = []

        def _add(candidate: str) -> None:
            if candidate and candidate not in seen:
                seen.add(candidate)
                out.append(candidate)

        def _add_with_footnotes(raw: str) -> None:
            stripped_fn = strip_punctuation_footnote_superscripts(raw)
            if stripped_fn != raw:
                _add(normalize_quote_text(stripped_fn))
                _add(normalize_quote_text_with_hyphen_wraps(stripped_fn))

        _add(normalize_quote_text_with_hyphen_wraps(src_text))
        seam_stripped = strip_page_seam_boilerplate(src_text)
        if seam_stripped != src_text:
            _add(normalize_quote_text(seam_stripped))
            _add(normalize_quote_text_with_hyphen_wraps(seam_stripped))
            _add_with_footnotes(seam_stripped)
        _add_with_footnotes(src_text)
        if norm_margin is not None:
            stripped_margin = MARGIN_LINE_NUM_RE.sub("", src_text)
            _add(normalize_quote_text_with_hyphen_wraps(stripped_margin))
            _add_with_footnotes(stripped_margin)
        if edge_stripped_text:
            _add(normalize_quote_text(edge_stripped_text))
            _add(normalize_quote_text_with_hyphen_wraps(edge_stripped_text))
            _add_with_footnotes(edge_stripped_text)
            edge_margin = MARGIN_LINE_NUM_RE.sub("", edge_stripped_text)
            if edge_margin != edge_stripped_text:
                _add(normalize_quote_text(edge_margin))
                _add(normalize_quote_text_with_hyphen_wraps(edge_margin))
                _add_with_footnotes(edge_margin)
        secondary = tuple(out)
        self._secondary_quote_cache[source_id] = secondary
        return secondary

    def contains_quote(
        self,
        source_id: str,
        quote: str,
        *,
        normalized: bool = False,
    ) -> bool:
        """Return True when ``quote`` matches the indexed source text for ``source_id``."""
        norm_quote = quote if normalized else normalize_quote_text(quote)
        if not norm_quote:
            return False
        primary = self._primary_quote_haystacks(source_id)
        if primary is None:
            return False
        if quote_appears_in_normalized(norm_quote, primary[0], primary[1]):
            return True
        secondary = self._secondary_quote_haystacks(source_id)
        return bool(
            secondary and quote_appears_in_normalized(norm_quote, "", extra_norm_sources=secondary)
        )

    def _edge_page_has_quote(self, source_id: str, page: str, norm_quote: str) -> bool:
        edge_text = self._edge_texts.get(source_id)
        if not edge_text:
            return False
        edge_page, _tok, _clipped, _explicit = extract_full_page_text_raw(
            edge_text, page, max_page_chars=12_000
        )
        return edge_page is not None and quote_appears_in_text(norm_quote, edge_page)

    def _page_text(self, source_id: str, page: str) -> tuple[str | None, bool]:
        mapped = lookup_page_map_text(self._page_maps.get(source_id), page)
        if mapped is not None:
            return mapped, True
        src_text = self._texts.get(source_id)
        if src_text is None:
            return None, False
        extracted, _tok, _clipped, _explicit = extract_full_page_text_raw(
            src_text, page, max_page_chars=12_000
        )
        return extracted, False

    def contains_quote_on_page(
        self,
        source_id: str,
        page: str,
        quote: str,
        *,
        normalized: bool = False,
    ) -> bool | None:
        """Check ``quote`` within a resolved cited page/range; return None if page is unresolved."""
        if not page.strip() or is_non_page_locator(page):
            return None
        page_text, from_map = self._page_text(source_id, page)
        if page_text is None:
            return None
        norm_quote = quote if normalized else normalize_quote_text(quote)
        if not norm_quote:
            return False
        first_tok, allowed = parse_page_targets(page)
        is_range = PAGE_RANGE_SEP_RE.search(page) is not None
        if is_range and 2 <= len(allowed) <= 11:
            numeric_pairs = sorted(
                (num, tok)
                for tok in allowed
                if (num := int(tok) if (tok.isascii() and tok.isdigit()) else parse_roman_page(tok))
                is not None
            )
            contiguous = len(numeric_pairs) == len(allowed) and (
                numeric_pairs[-1][0] - numeric_pairs[0][0] + 1
            ) == len(numeric_pairs)
            page_chunks: list[str] = []
            all_present = contiguous
            if contiguous:
                for _num, tok in numeric_pairs:
                    chunk, _c_from_map = self._page_text(source_id, tok)
                    if chunk is None:
                        all_present = False
                        break
                    page_chunks.append(chunk)
            if not all_present:
                return False
            if quote_appears_in_text(norm_quote, page_text) or (
                not from_map and self._edge_page_has_quote(source_id, page, norm_quote)
            ):
                return True
            return any(
                quote_crosses_page_seam(
                    norm_quote, page_chunks[i], page_chunks[i + 1], normalized=True
                )
                for i in range(len(page_chunks) - 1)
            )

        if quote_appears_in_text(norm_quote, page_text) or (
            not from_map and self._edge_page_has_quote(source_id, page, norm_quote)
        ):
            return True
        if not is_range and first_tok is not None and len(allowed) == 1:
            if first_tok.isascii() and first_tok.isdigit():
                next_tok: str | None = str(int(first_tok) + 1)
            else:
                r_val = parse_roman_page(first_tok)
                next_tok = format_roman_page(r_val + 1) if r_val is not None else None
            if next_tok is not None:
                next_page, _n_from_map = self._page_text(source_id, next_tok)
                if next_page is not None and quote_crosses_page_seam(
                    norm_quote, page_text, next_page, normalized=True
                ):
                    return True
        return False

    def ground_sentence_anchors(
        self,
        sentence_text: str,
        anchors: Sequence[CitationAnchor],
        *,
        include_excerpt: bool = True,
        max_excerpt_chars: int = 600,
        skip_source_ids: Collection[str] = (),
        only_present_sources: bool = False,
    ) -> list[tuple[CitationAnchor, ClaimGroundingResult]]:
        """Deduplicate sentence anchors by ``(source_id, page)`` and ground each with peers."""
        if max_excerpt_chars <= 0:
            raise ValueError("max_excerpt_chars must be positive")
        unique_anchors: list[CitationAnchor] = []
        seen_pairs: set[tuple[str, str | None]] = set()
        for anchor in anchors:
            pair = (anchor.source_id, anchor.page)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            unique_anchors.append(anchor)

        skip_set = frozenset(skip_source_ids) if skip_source_ids else frozenset()
        results: list[tuple[CitationAnchor, ClaimGroundingResult]] = []
        for anchor in unique_anchors:
            sid = anchor.source_id
            if sid in skip_set:
                continue
            src_text = self._texts.get(sid)
            if only_present_sources and src_text is None:
                continue
            peer_texts = tuple(
                (other_sid, self._texts.get(other_sid))
                for other_sid in dict.fromkeys(
                    other.source_id for other in unique_anchors if other.source_id != sid
                )
            )
            grounding = assess_claim_grounding(
                sentence_text,
                src_text,
                page=anchor.page,
                page_map=self._page_maps.get(sid),
                secondary_primary_author=anchor.primary_author,
                peer_source_texts=peer_texts,
                max_excerpt_chars=max_excerpt_chars,
                include_excerpt=include_excerpt,
                source_id=sid,
                source_numeric_cache=self._numeric_cache,
                source_token_cache=self._token_cache,
            )
            results.append((anchor, grounding))
        return results
