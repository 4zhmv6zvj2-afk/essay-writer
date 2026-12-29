"""Contract insurance tests: fake numeric and note plugins proving the two-pass StylePlugin API."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from camp_cite.model import (
    BibliographyLayout,
    CitationCluster,
    CitationItem,
    Contributor,
    DocumentCitationPlan,
    Locator,
    PartialDate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StyleCapabilities,
    StyleMetadata,
    TextRun,
)
from camp_cite.pages import format_locator
from camp_cite.styles.base import BaseStylePlugin, StylePlugin


def _collapse_numbers(nums: Sequence[int]) -> str:
    """Collapse sorted integer runs of length >= 3 into en-dash ranges (e.g. [1, 2, 3, 5] -> '1–3, 5')."""
    ordered = sorted(dict.fromkeys(nums))
    if not ordered:
        return ""
    parts: list[str] = []
    start = prev = ordered[0]
    for num in ordered[1:]:
        if num == prev + 1:
            prev = num
            continue
        if prev - start >= 2:
            parts.append(f"{start}\u2013{prev}")
        elif prev == start + 1:
            parts.append(f"{start}, {prev}")
        else:
            parts.append(str(start))
        start = prev = num
    if prev - start >= 2:
        parts.append(f"{start}\u2013{prev}")
    elif prev == start + 1:
        parts.append(f"{start}, {prev}")
    else:
        parts.append(str(start))
    return ", ".join(parts)


class _FakeNumericPlugin(BaseStylePlugin):
    """Minimal numeric plugin ([1], [1–3], appearance-ordered bibliography) testing Pass 1 -> Pass 2."""

    @property
    def metadata(self) -> StyleMetadata:
        return StyleMetadata(
            style_id="fake_numeric",
            display_name="Fake Numeric Style",
            family="numeric",
            aliases=("fake-num",),
            default_heading="References",
            bibliography_layout=BibliographyLayout(hanging_indent_inches=0.0),
            capabilities=StyleCapabilities(
                supports_parse=False,
                supports_check=False,
                supports_disambiguation_letters=False,
            ),
        )

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        card_map = {card.source_id: card for card in cards}
        appearance: dict[str, int] = {}
        order: list[str] = []
        next_num = 1
        for cluster in sorted(clusters, key=lambda c: c.position_index):
            for item in cluster.items:
                if item.source_id not in card_map:
                    raise ValueError(f"{item.source_id} is not in the list.")
                if item.source_id not in appearance:
                    appearance[item.source_id] = next_num
                    order.append(item.source_id)
                    next_num += 1
        if not clusters:
            for card in cards:
                appearance[card.source_id] = next_num
                order.append(card.source_id)
                next_num += 1
        return DocumentCitationPlan(
            style_id=self.metadata.style_id,
            cards=card_map,
            bibliography_order=tuple(order),
            appearance_numbers=appearance,
        )

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        nums = [plan.appearance_numbers[item.source_id] for item in cluster.items]
        label = f"[{_collapse_numbers(nums)}]"
        return RenderedCitation(
            inline_runs=(TextRun(label),),
            note_runs=(),
            placement="inline",
            replaces_sentence_author=(cluster.form == "narrative"),
        )

    def render_bibliography(self, plan: DocumentCitationPlan) -> tuple[ReferenceEntry, ...]:
        entries: list[ReferenceEntry] = []
        for sid in plan.bibliography_order:
            card = plan.cards[sid]
            num = plan.appearance_numbers[sid]
            lead = card.authors[0].family if card.authors else "Anon"
            year = (
                str(card.published_date.year)
                if card.published_date and card.published_date.year
                else "n.d."
            )
            runs = (
                TextRun(f"[{num}] {lead}. "),
                TextRun(card.title, italic=True),
                TextRun(f". {year}."),
            )
            entries.append(
                ReferenceEntry(
                    source_id=sid,
                    text="".join(r.text for r in runs),
                    runs=runs,
                    year_display=year,
                    label=f"[{num}]",
                )
            )
        return tuple(entries)


class _FakeNotePlugin(BaseStylePlugin):
    """Minimal footnote plugin (first full note, subsequent short note, Ibid. / Ibid. with locator)."""

    @property
    def metadata(self) -> StyleMetadata:
        return StyleMetadata(
            style_id="fake_note",
            display_name="Fake Note Style",
            family="note",
            aliases=("fake-fn",),
            default_heading="Bibliography",
            capabilities=StyleCapabilities(
                supports_parse=False,
                supports_check=False,
                supports_disambiguation_letters=False,
            ),
        )

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        card_map = {card.source_id: card for card in cards}
        seen_first_note: dict[str, int] = {}
        cluster_state: dict[str, dict[str, object]] = {}
        prev_sid: str | None = None
        for note_num, cluster in enumerate(
            sorted(clusters, key=lambda c: c.position_index), start=1
        ):
            if len(cluster.items) != 1:
                raise ValueError("Fake note plugin handles single-item clusters.")
            item = cluster.items[0]
            if item.source_id not in card_map:
                raise ValueError(f"{item.source_id} is not in the list.")
            is_ibid = prev_sid == item.source_id
            is_subsequent = item.source_id in seen_first_note and not is_ibid
            first_note = seen_first_note.setdefault(item.source_id, note_num)
            cluster_state[cluster.occurrence_id] = {
                "note_number": note_num,
                "is_ibid": is_ibid,
                "is_subsequent": is_subsequent,
                "first_note_number": first_note,
            }
            prev_sid = item.source_id

        ordered = sorted(
            seen_first_note or card_map,
            key=lambda sid: (
                card_map[sid].authors[0].family.casefold() if card_map[sid].authors else "",
                card_map[sid].title.casefold(),
            ),
        )
        return DocumentCitationPlan(
            style_id=self.metadata.style_id,
            cards=card_map,
            bibliography_order=tuple(ordered),
            cluster_note_state=cluster_state,
        )

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        state = plan.cluster_note_state[cluster.occurrence_id]
        note_num = int(state["note_number"])
        item = cluster.items[0]
        card = plan.cards[item.source_id]
        loc = format_locator(item.locator) if item.locator is not None else ""
        loc_suffix = f", {loc}" if loc else ""
        if state["is_ibid"]:
            if loc_suffix:
                note_runs: tuple[TextRun, ...] = (
                    TextRun("Ibid.", italic=True),
                    TextRun(f"{loc_suffix}."),
                )
            else:
                note_runs = (TextRun("Ibid.", italic=True),)
        elif state["is_subsequent"]:
            lead = card.authors[0].family if card.authors else "Anon"
            short = card.short_title or card.title
            note_runs = (
                TextRun(f"{lead}, "),
                TextRun(short, italic=True),
                TextRun(f"{loc_suffix}."),
            )
        else:
            author = card.authors[0]
            full_name = f"{author.given} {author.family}".strip()
            year = (
                str(card.published_date.year)
                if card.published_date and card.published_date.year
                else "n.d."
            )
            note_runs = (
                TextRun(f"{full_name}, "),
                TextRun(card.title, italic=True),
                TextRun(f" ({card.publisher_place}: {card.publisher}, {year}){loc_suffix}."),
            )
        return RenderedCitation(
            inline_runs=(TextRun(str(note_num), superscript=True),),
            note_runs=note_runs,
            placement="footnote",
            replaces_sentence_author=False,
        )

    def render_bibliography(self, plan: DocumentCitationPlan) -> tuple[ReferenceEntry, ...]:
        entries: list[ReferenceEntry] = []
        for sid in plan.bibliography_order:
            card = plan.cards[sid]
            author = card.authors[0]
            year = (
                str(card.published_date.year)
                if card.published_date and card.published_date.year
                else "n.d."
            )
            runs = (
                TextRun(f"{author.family}, {author.given}. "),
                TextRun(card.title, italic=True),
                TextRun(f". {card.publisher_place}: {card.publisher}, {year}."),
            )
            entries.append(
                ReferenceEntry(
                    source_id=sid,
                    text="".join(r.text for r in runs),
                    runs=runs,
                    year_display=year,
                )
            )
        return tuple(entries)


def _sample_cards() -> tuple[SourceCard, SourceCard, SourceCard]:
    return (
        SourceCard(
            source_id="zhao",
            source_type="book",
            authors=(Contributor(family="Zhao", given="Lin"),),
            published_date=PartialDate(year=2022),
            title="Systems Governance in Modern Cities",
            short_title="Systems Governance",
            publisher_place="Oxford",
            publisher="Oxford University Press",
        ),
        SourceCard(
            source_id="adams",
            source_type="book",
            authors=(Contributor(family="Adams", given="Claire"),),
            published_date=PartialDate(year=2020),
            title="Public Finance Principles",
            short_title="Public Finance",
            publisher_place="London",
            publisher="Routledge",
        ),
        SourceCard(
            source_id="patel",
            source_type="book",
            authors=(Contributor(family="Patel", given="Raj"),),
            published_date=PartialDate(year=2021),
            title="Climate Metrics",
            short_title="Climate Metrics",
            publisher_place="Cambridge",
            publisher="Cambridge University Press",
        ),
    )


def test_fake_numeric_plugin_exercises_two_pass_contract() -> None:
    plugin = _FakeNumericPlugin()
    assert isinstance(plugin, StylePlugin)

    cards = _sample_cards()
    c1 = CitationCluster("occ-1", "parenthetical", (CitationItem("zhao"),), position_index=0)
    c2 = CitationCluster(
        "occ-2",
        "parenthetical",
        (CitationItem("zhao"), CitationItem("adams"), CitationItem("patel")),
        position_index=1,
    )
    c3 = CitationCluster("occ-3", "narrative", (CitationItem("adams"),), position_index=2)

    plan = plugin.plan_document(cards, (c1, c2, c3))
    assert plan.bibliography_order == ("zhao", "adams", "patel")
    assert plan.appearance_numbers == {"zhao": 1, "adams": 2, "patel": 3}

    r1 = plugin.render_cluster(c1, plan)
    assert r1.inline_text == "[1]"
    assert r1.placement == "inline"
    assert r1.replaces_sentence_author is False

    r2 = plugin.render_cluster(c2, plan)
    assert r2.inline_text == "[1\u20133]"

    r3 = plugin.render_cluster(c3, plan)
    assert r3.inline_text == "[2]"
    assert r3.replaces_sentence_author is True

    bib = plugin.render_bibliography(plan)
    assert [entry.source_id for entry in bib] == ["zhao", "adams", "patel"]
    assert [entry.label for entry in bib] == ["[1]", "[2]", "[3]"]
    assert bib[0].text.startswith("[1] Zhao. Systems Governance in Modern Cities.")


def test_fake_note_plugin_exercises_footnote_first_subsequent_and_ibid() -> None:
    plugin = _FakeNotePlugin()
    assert isinstance(plugin, StylePlugin)

    cards = _sample_cards()
    c1 = CitationCluster(
        "n1", "note", (CitationItem("zhao", Locator("page", "12")),), position_index=0
    )
    c2 = CitationCluster("n2", "note", (CitationItem("zhao"),), position_index=1)
    c3 = CitationCluster(
        "n3", "note", (CitationItem("zhao", Locator("page", "44")),), position_index=2
    )
    c4 = CitationCluster(
        "n4", "note", (CitationItem("adams", Locator("page", "7")),), position_index=3
    )
    c5 = CitationCluster(
        "n5", "note", (CitationItem("zhao", Locator("page", "90")),), position_index=4
    )

    plan = plugin.plan_document(cards, (c1, c2, c3, c4, c5))
    assert plan.bibliography_order == ("adams", "zhao")

    r1 = plugin.render_cluster(c1, plan)
    assert r1.placement == "footnote"
    assert r1.inline_runs == (TextRun("1", superscript=True),)
    assert (
        r1.note_text
        == "Lin Zhao, Systems Governance in Modern Cities (Oxford: Oxford University Press, 2022), p. 12."
    )

    r2 = plugin.render_cluster(c2, plan)
    assert r2.inline_runs == (TextRun("2", superscript=True),)
    assert r2.note_text == "Ibid."
    assert r2.note_runs == (TextRun("Ibid.", italic=True),)

    r3 = plugin.render_cluster(c3, plan)
    assert r3.inline_runs == (TextRun("3", superscript=True),)
    assert r3.note_text == "Ibid., p. 44."
    assert r3.note_runs[0] == TextRun("Ibid.", italic=True)

    r4 = plugin.render_cluster(c4, plan)
    assert r4.inline_runs == (TextRun("4", superscript=True),)
    assert "Claire Adams" in r4.note_text

    r5 = plugin.render_cluster(c5, plan)
    assert r5.inline_runs == (TextRun("5", superscript=True),)
    assert r5.note_text == "Zhao, Systems Governance, p. 90."
    assert any(run.italic and run.text == "Systems Governance" for run in r5.note_runs)

    with pytest.raises(NotImplementedError):
        plugin.parse_citations("some text")
    with pytest.raises(NotImplementedError):
        plugin.parse_references("some ref")


def test_builtin_plugins_satisfy_deepened_style_plugin_contract() -> None:
    """All built-in styles implement the deepened StylePlugin hooks cleanly."""
    from camp_cite.registry import get_style, list_styles
    from camp_cite.styles.base import (
        ExtractedCitationInfo,
        InTextCheckContext,
        ParsedReferenceInfo,
        StyleDetectionSignals,
    )

    builtin_ids = [meta.style_id for meta in list_styles()]
    assert {"apa7", "harvard_au", "harvard_ctr"} <= set(builtin_ids)

    sample_card = _sample_cards()[0]
    sample_cit = ExtractedCitationInfo(
        raw="(Zhao, 2022)",
        form="parenthetical",
        author_text="Zhao",
        lead_key="zhao",
        year_norm="2022",
        year_raw="2022",
        locator_raw="",
        location="Body paragraph 1",
        has_author_year_comma=True,
    )
    sample_ref = ParsedReferenceInfo(
        index=0,
        raw="Zhao, L. (2022). Systems governance. Oxford University Press.",
        author_slot="Zhao, L.",
        after_date="Systems governance. Oxford University Press.",
        lead_key="zhao",
        org_acronym="",
        year_raw="2022",
        year_norm="2022",
        date_status="dated",
        date_year_int=2022,
        has_italics=True,
        location="References entry #1",
        has_paren_year=True,
    )

    for sid in ("apa7", "harvard_au", "harvard_ctr"):
        plugin = get_style(sid)
        assert isinstance(plugin, StylePlugin)
        assert plugin.metadata.capabilities.supports_convert is True
        assert plugin.metadata.capabilities.in_text_et_al_from in {3, 4}

        missing, notes = plugin.check_missing_fields(sample_card)
        assert isinstance(missing, tuple)
        assert isinstance(notes, tuple)

        split = plugin.split_reference_author_year(sample_ref.raw)
        assert split is not None
        assert split.year_raw == "2022"

        author_key = plugin.reference_sort_author_key(sample_ref.author_slot)
        assert isinstance(author_key, tuple)
        sort_key = plugin.reference_sort_key(sample_ref)
        assert isinstance(sort_key, tuple)

        cit_issues = plugin.check_in_text_citation(sample_cit, context=InTextCheckContext())
        assert isinstance(cit_issues, tuple)

        exempt = plugin.is_reference_italic_exempt(sample_ref)
        assert isinstance(exempt, bool)

        ref_issues = plugin.check_reference_entry(sample_ref)
        assert isinstance(ref_issues, tuple)

        det_score = plugin.score_style_detection(StyleDetectionSignals())
        assert det_score.body_compatible is True

        prepped = plugin.prepare_converted_card(sample_card)
        assert isinstance(prepped, SourceCard)

        conv_issues, conv_notes = plugin.check_conversion_warnings(
            sample_card,
            source_style=plugin.metadata,
        )
        assert isinstance(conv_issues, tuple)
        assert isinstance(conv_notes, tuple)


def test_synthetic_fourth_style_plugin_dispatched_polymorphically_by_engine() -> None:
    """Registering a synthetic 4th StylePlugin works across generate, check, convert, and auto-detect without editing engine.py."""
    import re

    from camp_cite.engine import TextDraftInput, check, convert, generate
    from camp_cite.model import CheckIssue, ParseCandidate
    from camp_cite.registry import get_style, register_style, unregister_style
    from camp_cite.styles._parse_common import parse_author_date_citations
    from camp_cite.styles.base import (
        ExtractedCitationInfo,
        InTextCheckContext,
        ParsedReferenceInfo,
        ReferenceAuthorYearSplit,
        StyleDetectionScore,
        StyleDetectionSignals,
    )

    _SYNTH_REF_RE = re.compile(
        r"^([A-Z][A-Za-z-]+),\s+([A-Z])\.\s+\[(\d{4})\]\s+(.+?)\.\s+SYNTH-PUB\.$"
    )
    _SYNTH_SPLIT_RE = re.compile(r"^(.+?)\s+\[(\d{4})\]\s+(.+)$")

    class _SyntheticFourthPlugin(BaseStylePlugin):
        """Synthetic 4th author-date style using bracketed year refs '[YYYY]' and 'SYNTH-PUB.'."""

        @property
        def metadata(self) -> StyleMetadata:
            return StyleMetadata(
                style_id="synthetic_fourth",
                display_name="Synthetic Fourth Style",
                family="author_date",
                aliases=("synth4",),
                default_heading="Synthetic References",
                capabilities=StyleCapabilities(
                    supports_parse=True,
                    supports_check=True,
                    supports_convert=True,
                    supports_secondary_citations=True,
                    supports_disambiguation_letters=True,
                    supports_group_abbreviations=False,
                    supports_original_date=False,
                    supports_elided_authors=False,
                    in_text_et_al_from=5,
                ),
            )

        def plan_document(
            self,
            cards: Sequence[SourceCard],
            clusters: Sequence[CitationCluster] = (),
        ) -> DocumentCitationPlan:
            del clusters
            card_map = {c.source_id: c for c in cards}
            ordered = sorted(
                card_map,
                key=lambda sid: (
                    card_map[sid].authors[0].family.casefold() if card_map[sid].authors else "",
                    card_map[sid].title.casefold(),
                ),
            )
            return DocumentCitationPlan(
                style_id=self.metadata.style_id,
                cards=card_map,
                bibliography_order=tuple(ordered),
            )

        def render_cluster(
            self,
            cluster: CitationCluster,
            plan: DocumentCitationPlan,
        ) -> RenderedCitation:
            parts: list[str] = []
            for item in cluster.items:
                card = plan.cards[item.source_id]
                lead = card.authors[0].family if card.authors else "Anon"
                yr = (
                    str(card.published_date.year)
                    if card.published_date and card.published_date.year
                    else "n.d."
                )
                parts.append(f"{lead}, {yr}")
            if cluster.form == "narrative" and len(cluster.items) == 1:
                card = plan.cards[cluster.items[0].source_id]
                lead = card.authors[0].family if card.authors else "Anon"
                yr = (
                    str(card.published_date.year)
                    if card.published_date and card.published_date.year
                    else "n.d."
                )
                return RenderedCitation(inline_runs=(TextRun(f"{lead} ({yr})"),))
            return RenderedCitation(inline_runs=(TextRun(f"({'; '.join(parts)})"),))

        def render_bibliography(self, plan: DocumentCitationPlan) -> tuple[ReferenceEntry, ...]:
            out: list[ReferenceEntry] = []
            for sid in plan.bibliography_order:
                card = plan.cards[sid]
                author = card.authors[0]
                initial = author.given[0].upper() if author.given else "A"
                yr = (
                    str(card.published_date.year)
                    if card.published_date and card.published_date.year
                    else "n.d."
                )
                runs = (
                    TextRun(f"{author.family}, {initial}. [{yr}] "),
                    TextRun(card.title, italic=True),
                    TextRun(". SYNTH-PUB."),
                )
                out.append(
                    ReferenceEntry(
                        source_id=sid,
                        text="".join(r.text for r in runs),
                        runs=runs,
                        year_display=yr,
                    )
                )
            return tuple(out)

        def check_missing_fields(
            self,
            card: SourceCard,
            *,
            was_bare_offline: bool = False,
            ignore_explicit_no_date: bool = False,
        ) -> tuple[tuple[str, ...], tuple[str, ...]]:
            missing, notes = super().check_missing_fields(
                card,
                was_bare_offline=was_bare_offline,
                ignore_explicit_no_date=ignore_explicit_no_date,
            )
            m_list = list(missing)
            n_list = list(notes)
            if not card.isbn.strip():
                m_list.append("isbn")
                n_list.append(f"{card.source_id}: Synthetic Fourth Style requires an ISBN.")
            return tuple(m_list), tuple(n_list)

        def split_reference_author_year(self, raw: str) -> ReferenceAuthorYearSplit | None:
            m = _SYNTH_SPLIT_RE.match(raw)
            if m is not None:
                return ReferenceAuthorYearSplit(
                    author_slot=m.group(1).strip(),
                    year_raw=m.group(2),
                    after_date=m.group(3).strip(),
                    has_unparen_year=True,
                )
            return super().split_reference_author_year(raw)

        def check_in_text_citation(
            self,
            citation: ExtractedCitationInfo,
            *,
            context: InTextCheckContext,
        ) -> tuple[CheckIssue, ...]:
            del context
            if "FORBIDDEN" in citation.raw:
                return (
                    CheckIssue(
                        code="synth4-forbidden-intext",
                        severity="error",
                        message="Forbidden marker in synthetic fourth citation.",
                        location=citation.location,
                    ),
                )
            return ()

        def check_reference_entry(
            self,
            ref: ParsedReferenceInfo,
            *,
            from_docx: bool = False,
        ) -> tuple[CheckIssue, ...]:
            del from_docx
            if "SYNTH-PUB." not in ref.raw:
                return (
                    CheckIssue(
                        code="synth4-missing-marker",
                        severity="error",
                        message=f"{ref.location} is missing 'SYNTH-PUB.' marker.",
                        location=ref.location,
                    ),
                )
            return ()

        def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
            hits = sum(1 for line in signals.reference_lines if "SYNTH-PUB." in line)
            return StyleDetectionScore(
                body_compatible=not (signals.cit_amp > 0 and signals.cit_and > 0),
                body_score=0,
                has_body_signal=False,
                ref_strong=hits,
                ref_soft=hits,
            )

        def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
            return parse_author_date_citations(text, style_id=self.metadata.style_id)

        def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
            lines = [text] if isinstance(text, str) else list(text)
            out: list[ParseCandidate] = []
            for idx, line in enumerate(lines, 1):
                m = _SYNTH_REF_RE.match(line.strip())
                if m is None:
                    out.append(ParseCandidate(raw_text=line, kind="reference", confidence="low"))
                    continue
                card = SourceCard(
                    source_id=f"S{idx}",
                    source_type="book",
                    authors=(Contributor(family=m.group(1), given=m.group(2)),),
                    published_date=PartialDate(year=int(m.group(3))),
                    title=m.group(4),
                    publisher="Synth Press",
                    publisher_place="London",
                    isbn="978-0-00-000000-0",
                )
                out.append(
                    ParseCandidate(
                        raw_text=line,
                        kind="reference",
                        confidence="high",
                        card=card,
                        extra={"year_norm": m.group(3), "year_suffix": ""},
                    )
                )
            return tuple(out)

        def check_conversion_warnings(
            self,
            card: SourceCard,
            *,
            source_style: StyleMetadata,
            has_elided_authors: bool = False,
            elided_source_label: str = "",
        ) -> tuple[tuple[CheckIssue, ...], tuple[str, ...]]:
            issues, notes = super().check_conversion_warnings(
                card,
                source_style=source_style,
                has_elided_authors=has_elided_authors,
                elided_source_label=elided_source_label,
            )
            extra_note = (
                f"{card.source_id}: Verified synthetic conversion from {source_style.display_name}."
            )
            extra_issue = CheckIssue(
                code="synth4-conversion-note",
                severity="info",
                message=extra_note,
                source_id=card.source_id,
            )
            return (*issues, extra_issue), notes

    plugin = _SyntheticFourthPlugin()
    register_style(plugin)
    try:
        assert get_style("synth4") is plugin

        # 1. generate() dispatches check_missing_fields polymorphically
        gen_res = generate((_sample_cards()[0],), style_id="synthetic_fourth")
        assert gen_res.style_id == "synthetic_fourth"
        assert "isbn" in gen_res.citations[0].missing_fields
        assert any("requires an ISBN" in item for item in gen_res.before_you_submit)
        assert "SYNTH-PUB." in gen_res.entries[0].text

        # 2. check() dispatches split_reference_author_year, check_reference_entry, and sort key
        chk_ok = check(
            TextDraftInput(
                body="Results hold (Zhao, 2022).",
                references="Zhao, L. [2022] Systems Governance. SYNTH-PUB.",
            ),
            style_id="synthetic_fourth",
        )
        assert chk_ok.verdict == "ready", chk_ok.issues

        chk_bad = check(
            TextDraftInput(
                body="Results hold (Zhao, 2022) and (FORBIDDEN, 2022).",
                references=(
                    "Zhao, L. [2022] Systems Governance. WRONG-PUB.\n"
                    "Adams, C. [2020] Public Finance. SYNTH-PUB."
                ),
            ),
            style_id="synthetic_fourth",
        )
        assert chk_bad.verdict == "needs_input"
        bad_codes = {i.code for i in chk_bad.issues}
        assert "synth4-missing-marker" in bad_codes
        assert "synth4-forbidden-intext" in bad_codes
        assert "ref-alphabetical-order" in bad_codes

        # 3. convert() auto-detects synthetic_fourth via score_style_detection and converts to apa7
        conv_from = convert(
            TextDraftInput(
                body="Results hold (Zhao, 2022).",
                references="Zhao, L. [2022] Systems Governance. SYNTH-PUB.",
            ),
            target_style="apa7",
            source_style="auto",
        )
        assert conv_from.verdict != "refused", (conv_from.summary, conv_from.issues)
        assert conv_from.source_style_id == "synthetic_fourth"
        assert conv_from.target_style_id == "apa7"
        assert conv_from.citations_converted == 1
        assert conv_from.references_converted == 1

        # 4. convert() to synthetic_fourth dispatches check_conversion_warnings polymorphically
        conv_to = convert(
            TextDraftInput(
                body="Results hold (Zhao, 2022).",
                references="Zhao, L. (2022). Systems governance. Oxford University Press.",
            ),
            target_style="synthetic_fourth",
            source_style="apa7",
        )
        assert conv_to.verdict != "refused", (conv_to.summary, conv_to.issues)
        assert "SYNTH-PUB." in conv_to.converted_text
        assert "synth4-conversion-note" in {i.code for i in conv_to.issues}
    finally:
        unregister_style("synthetic_fourth")

    # Verify unregister_style cleaned up both canonical id and alias, and refuses unknown names
    with pytest.raises(KeyError):
        get_style("synthetic_fourth")
    with pytest.raises(KeyError):
        get_style("synth4")
    with pytest.raises(KeyError):
        unregister_style("synthetic_fourth")

    # Verify non-convertible registered plugin is refused cleanly by convert()
    numeric_plugin = _FakeNumericPlugin()
    register_style(numeric_plugin)
    try:
        ref_tgt = convert(
            TextDraftInput(
                body="See (Zhao, 2022).",
                references="Zhao, L. (2022). Systems governance. Oxford University Press.",
            ),
            target_style="fake_numeric",
            source_style="apa7",
        )
        assert ref_tgt.verdict == "refused"
        assert ref_tgt.issues[0].code == "unsupported-style"

        ref_src = convert(
            TextDraftInput(body="See [1].", references="[1] Zhao. Systems Governance. 2022."),
            target_style="apa7",
            source_style="fake_numeric",
        )
        assert ref_src.verdict == "refused"
        assert ref_src.issues[0].code == "unsupported-style"
    finally:
        unregister_style("fake_numeric")


def test_harvard_au_direct_check_shares_single_owner_rules_with_engine() -> None:
    """HarvardAuPlugin.check() delegates to the exact same UNSW reference-check rules as engine.check()."""
    from camp_cite.engine import TextDraftInput, check
    from camp_cite.styles.harvard_au import HarvardAuPlugin

    plugin = HarvardAuPlugin()
    bad_refs = (
        "Smith, A. and Jones, B. (no date) Bad ref. Available at: https://example.org (Accessed: 1 May 2024)",
    )
    direct_rep = plugin.check((), references=bad_refs)
    engine_rep = check(
        TextDraftInput(body="", references="\n".join(bad_refs)),
        style_id="harvard_au",
    )

    direct_ref_codes = {i.code for i in direct_rep.issues if i.code.startswith("ref-")}
    engine_ref_codes = {
        i.code
        for i in engine_rep.issues
        if i.code.startswith("ref-") and i.code != "ref-alphabetical-order"
    }
    assert direct_ref_codes == engine_ref_codes
    assert {
        "ref-parenthesized-year-harvard-au",
        "ref-nodate-format-harvard-au",
        "ref-and-in-harvard-au",
        "ref-available-at-in-harvard-au",
        "ref-paren-accessed-in-harvard-au",
        "ref-missing-terminal-period-harvard-au",
    } <= direct_ref_codes


def test_rematch_parity_unsw_nodate_missing_field_order_and_conversion_wording() -> None:
    """Verify exact parity on UNSW unparsed no-date lines, missing_fields ordering, and conversion warning text."""
    from camp_cite.engine import TextDraftInput, check, convert, generate

    # 1. Unparsed UNSW "no date," line and legal case with trailing decision year must not emit extra ref-nodate-format-harvard-au
    rep_unparsed = check(
        TextDraftInput(body="", references="Jones, B no date, Old ref."),
        style_id="harvard_au",
    )
    assert "ref-nodate-format-harvard-au" not in {i.code for i in rep_unparsed.issues}

    rep_case_trailing = check(
        TextDraftInput(
            body="",
            references="Brown v. Board of Education (no date) (Supreme Court 1954).",
        ),
        style_id="harvard_au",
    )
    assert "ref-nodate-format-harvard-au" not in {i.code for i in rep_case_trailing.issues}

    # 2. missing_fields ordering: publisher_place precedes publisher for CTR and UNSW books & chapters
    book_missing = SourceCard(
        source_id="B1",
        source_type="book",
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2022),
        title="Testing Order",
    )
    chapter_missing = SourceCard(
        source_id="C1",
        source_type="book_chapter",
        authors=(Contributor(family="Smith", given="Ada"),),
        editors=(Contributor(family="Jones", given="Ben"),),
        published_date=PartialDate(year=2022),
        title="Chapter One",
        container_title="Edited Collection",
        pages="1-10",
    )
    gen_ctr_book = generate((book_missing,), style_id="harvard_ctr")
    assert gen_ctr_book.citations[0].missing_fields == ("publisher",)
    assert "publisher name" in gen_ctr_book.before_you_submit[0].casefold()

    gen_ctr_ch = generate((chapter_missing,), style_id="harvard_ctr")
    assert gen_ctr_ch.citations[0].missing_fields == ("publisher",)
    assert "publisher name" in gen_ctr_ch.before_you_submit[0].casefold()

    gen_au_book = generate((book_missing,), style_id="harvard_au")
    assert gen_au_book.citations[0].missing_fields == ("publisher_place", "publisher")
    assert "city or place" in gen_au_book.before_you_submit[0].casefold()
    assert "publisher name" in gen_au_book.before_you_submit[1].casefold()

    gen_au_ch = generate((chapter_missing,), style_id="harvard_au")
    assert gen_au_ch.citations[0].missing_fields == ("publisher_place", "publisher")
    assert "city or place" in gen_au_ch.before_you_submit[0].casefold()
    assert "publisher name" in gen_au_ch.before_you_submit[1].casefold()

    # 3. Conversion warning wording parity for ambiguous-et-al-expansion and elided-author-list
    apa_et_al = TextDraftInput(
        body="See (Adams et al., 2021).",
        references="Adams, A., et al. (2021). Short study. Nature, 500(1), 1\u201310.",
    )
    apa_elided = TextDraftInput(
        body="See (Adams et al., 2021).",
        references="Adams, A., Baker, B., ... Zeller, Z. (2021). Big study. Nature, 500(1), 1\u201310.",
    )
    for tgt, tgt_name in (
        ("harvard_ctr", "Harvard (Cite Them Right, UK)"),
        ("harvard_au", "Harvard (Australian / UNSW)"),
    ):
        rep_et = convert(apa_et_al, target_style=tgt, source_style="apa7")
        et_issues = [i for i in rep_et.issues if i.code == "ambiguous-et-al-expansion"]
        assert len(et_issues) == 1
        assert et_issues[0].message == (
            "Left (Adams et al., 2021) untouched at Body paragraph 1: APA 'et al.' cannot be "
            f"safely expanded to {tgt_name} without knowing whether "
            "the source has 3 authors (list all 3) or 4+ authors ('et al.')."
        )

        rep_el = convert(apa_elided, target_style=tgt, source_style="apa7")
        el_issues = [i for i in rep_el.issues if i.code == "elided-author-list"]
        assert len(el_issues) == 1
        assert el_issues[0].message == (
            f"{el_issues[0].source_id}: Source APA 7th reference elides middle authors "
            f"('...' / '. . .') which cannot be reconstructed offline for {tgt_name}."
        )
