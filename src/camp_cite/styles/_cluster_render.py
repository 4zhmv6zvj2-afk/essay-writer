"""Shared author-date citation-cluster group-mention recording helper."""

from __future__ import annotations

from collections.abc import Callable

from camp_cite.model import CitationCluster, CitationItem, Contributor, SourceCard
from camp_cite.styles._style_common import sole_group_org_key


def make_group_mention_recorder(
    group_first_mention: dict[str, str],
    *,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    verified_group_abbreviation_fn: Callable[[Contributor], str],
    group_in_text_name_fn: Callable[[Contributor], str],
) -> Callable[[CitationCluster, CitationItem, SourceCard], None]:
    """Build an ``on_item`` callback for ``collect_cited_cards`` recording first group mentions."""

    def _record(cluster: CitationCluster, _item: CitationItem, card: SourceCard) -> None:
        if cluster.suppress_author:
            return
        org_info = sole_group_org_key(
            card,
            primary_creators_fn=primary_creators_fn,
            verified_group_abbreviation_fn=verified_group_abbreviation_fn,
            group_in_text_name_fn=group_in_text_name_fn,
        )
        if org_info is not None and org_info[0] not in group_first_mention:
            group_first_mention[org_info[0]] = cluster.occurrence_id

    return _record
