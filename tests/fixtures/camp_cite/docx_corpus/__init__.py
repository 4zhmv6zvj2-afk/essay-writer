"""Reusable style-agnostic messy ``.docx`` torture corpus for Camp Cite and Word import."""

from __future__ import annotations

from .builder import (
    CORPUS_CASES_PATH,
    BuiltCorpusDocx,
    build_case_docx,
    load_corpus_manifest,
)

__all__ = [
    "CORPUS_CASES_PATH",
    "BuiltCorpusDocx",
    "build_case_docx",
    "load_corpus_manifest",
]
