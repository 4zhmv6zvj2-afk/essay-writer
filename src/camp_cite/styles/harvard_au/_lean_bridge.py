"""Lean 4 execution bridge for ``HarvardAuPlugin``."""

from __future__ import annotations

from collections.abc import Sequence

from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    DocumentCitationPlan,
    RenderedCitation,
    SourceCard,
)
from camp_cite.styles._author_common import verified_group_abbreviation
from camp_cite.styles._cluster_render import make_group_mention_recorder
from camp_cite.styles._lean_ondemand import (
    MAX_ONDEMAND_CLI_CALLS as MAX_ONDEMAND_CLI_CALLS,
)
from camp_cite.styles._lean_ondemand import (
    render_style_cluster_lean,
)
from camp_cite.styles._shared_helpers import group_in_text_name
from camp_cite.styles._style_common import collect_cited_cards
from camp_cite.styles.harvard_au._lean_decode import (
    decode_harvard_au_lean_plan,
    harvard_au_lean_diagnostics_to_missing_fields,
)
from camp_cite.styles.harvard_au._lean_sections import harvard_au_lean_primary_creators
from camp_cite.styles.harvard_au._lean_wire import (
    encode_harvard_au_cluster_for_lean,
    encode_harvard_au_document_for_lean,
)
from camp_cite.styles.harvard_ctr._lean_locator import run_camp_cite_cli_json

__all__ = [
    "MAX_ONDEMAND_CLI_CALLS",
    "check_missing_fields_harvard_au_lean",
    "plan_document_harvard_au_lean",
    "render_cluster_harvard_au_lean",
]


def plan_document_harvard_au_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    style_id: str = "harvard_au",
) -> DocumentCitationPlan:
    """Encode, invoke ``camp-cite-cli`` with ``style='harvard_au'``, and decode a plan."""
    group_first_mention: dict[str, str] = {}
    card_map, _cited_ids = collect_cited_cards(
        cards,
        clusters,
        on_item=make_group_mention_recorder(
            group_first_mention,
            primary_creators_fn=harvard_au_lean_primary_creators,
            verified_group_abbreviation_fn=verified_group_abbreviation,
            group_in_text_name_fn=group_in_text_name,
        ),
    )
    encoded = encode_harvard_au_document_for_lean(cards, clusters)
    reply = run_camp_cite_cli_json(encoded.document)
    return decode_harvard_au_lean_plan(
        reply,
        encoded,
        card_map,
        style_id=style_id,
        group_first_mention=group_first_mention,
    )


def render_cluster_harvard_au_lean(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
) -> RenderedCitation:
    """Render one UNSW cluster from cache or via one bounded ``style='harvard_au'`` CLI call."""
    return render_style_cluster_lean(
        cluster,
        plan,
        wire_style="harvard_au",
        style_label="UNSW Harvard",
        encode_cluster_fn=encode_harvard_au_cluster_for_lean,
        run_cli_fn=run_camp_cite_cli_json,
    )


def check_missing_fields_harvard_au_lean(
    card: SourceCard,
    *,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Run UNSW Harvard Lean kernel diagnostics for one card."""
    plan = plan_document_harvard_au_lean((card,), ())
    raw_diags = plan.extra.get("lean_diagnostics", ())
    diags: tuple[CheckIssue, ...] = tuple(raw_diags) if isinstance(raw_diags, Sequence) else ()
    return harvard_au_lean_diagnostics_to_missing_fields(
        card,
        diags,
        was_bare_offline=was_bare_offline,
        ignore_explicit_no_date=ignore_explicit_no_date,
    )
