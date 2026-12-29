"""Pure data model and builder for extracted Microsoft Word margin comments."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TutorComment:
    """One sanitized Microsoft Word margin comment extracted from ``word/comments.xml``."""

    comment_id: str
    author: str
    date: str | None
    comment_text: str
    quoted_excerpt: str
    section_heading: str
    resolved: bool = False
    is_reply: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "comment_id": self.comment_id,
            "author": self.author,
            "date": self.date,
            "comment_text": self.comment_text,
            "quoted_excerpt": self.quoted_excerpt,
            "section_heading": self.section_heading,
            "resolved": self.resolved,
        }
        if self.is_reply:
            out["is_reply"] = True
        return out


def build_tutor_comment(
    idx: int,
    *,
    author: str,
    date: str | None,
    comment_text: str,
    quoted_excerpt: str,
    section_heading: str,
    resolved: bool,
    para_ids: Sequence[str],
    parent_by_para: Mapping[str, str],
) -> TutorComment:
    """Construct one ``TutorComment`` with reply detection from ``commentsExtended``."""
    return TutorComment(
        comment_id=f"tutor-comment-{idx}",
        author=author,
        date=date,
        comment_text=comment_text,
        quoted_excerpt=quoted_excerpt,
        section_heading=section_heading,
        resolved=resolved,
        is_reply=any(pid in parent_by_para for pid in para_ids),
    )
