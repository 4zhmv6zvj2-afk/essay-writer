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
        note_num = 0

        for cluster in sorted(clusters, key=lambda c: c.position_index):
            note_num += 1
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
