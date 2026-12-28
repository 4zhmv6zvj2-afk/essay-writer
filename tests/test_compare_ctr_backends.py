"""Unit and end-to-end tests for ``tools/compare_ctr_backends.py`` and its messy fixture."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlparse

import pytest
from lxml import etree
from openxml_audit import OpenXmlValidator

from camp_cite import CitationCluster, SourceCard, SourceType, TextRun
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin
from essay_writer.word.docx_ooxml import W_NS, validate_docx_archive

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "camp_cite" / "messy_essay_bibliography.json"
ALLOWED_URL_HOSTS = frozenset({"example.org", "example.com", "www.example.org", "www.example.com"})
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
MACHINE_PATH_RE = re.compile(r"/(?:Users|Volumes|home)/|[A-Za-z]:\\Users\\")


def _load_tool() -> ModuleType:
    path = ROOT / "tools" / "compare_ctr_backends.py"
    name = "_essay_writer_compare_ctr_backends"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_fixture_schema_coverage_and_ip_hygiene() -> None:
    tool = _load_tool()
    assert FIXTURE_PATH.is_file()
    raw_text = FIXTURE_PATH.read_text(encoding="utf-8")
    assert "\u00b7" not in raw_text
    assert MACHINE_PATH_RE.search(raw_text) is None
    for match in EMAIL_RE.finditer(raw_text):
        assert match.group(1).casefold() in ALLOWED_URL_HOSTS, match.group(0)

    raw_data = json.loads(raw_text)
    assert isinstance(raw_data, dict)

    loaded = tool.load_fixture_cases(FIXTURE_PATH)
    assert len(loaded) >= 3
    main_case = next(case for case in loaded if case.case_id == "messy_essay_main")
    edge_cases = [case for case in loaded if case.case_id != "messy_essay_main"]

    all_cards: list[SourceCard] = list(main_case.cards)
    for case in edge_cases:
        all_cards.extend(case.cards)

    assert 25 <= len(all_cards) <= 45
    assert all(isinstance(card, SourceCard) for card in all_cards)
    assert all(isinstance(cluster, CitationCluster) for cluster in main_case.clusters)

    present_types = {card.source_type for card in all_cards}
    assert present_types == set(SourceType)

    for card in all_cards:
        if card.url:
            host = (urlparse(card.url).hostname or "").casefold()
            assert host in ALLOWED_URL_HOSTS, f"{card.source_id}: non-RFC URL {card.url}"
        if card.doi:
            cleaned = card.doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/")
            assert cleaned.startswith("10.5555/example."), f"{card.source_id}: bad DOI {card.doi}"

    assert any(card.has_et_al and len(card.authors) < 4 for card in all_cards)
    assert any(card.extra.get("ctr_section") == "G19.18" for card in all_cards)
    assert any(
        card.published_date and card.published_date.status == "no_date" for card in all_cards
    )
    assert any(
        card.published_date and card.published_date.status == "in_press" for card in all_cards
    )
    assert any(card.url.endswith(".") for card in all_cards)
    assert any(card.publisher_place for card in all_cards)
    assert any(any(a.organisation_abbreviation for a in card.authors) for card in all_cards)
    assert any(any(a.non_dropping_particle for a in card.authors) for card in all_cards)
    assert any(card.translators for card in all_cards)
    assert any(card.article_number for card in all_cards)

    all_clusters = list(main_case.clusters)
    assert any(c.suppress_author for c in all_clusters)
    assert any(item.secondary_of is not None for c in all_clusters for item in c.items)
    assert any(
        c.form == "narrative" and any(item.secondary_of is not None for item in c.items)
        for c in all_clusters
    )
    assert any(item.prefix and item.suffix for c in all_clusters for item in c.items)
    locator_kinds = {
        item.locator.kind for c in all_clusters for item in c.items if item.locator is not None
    }
    assert {"page", "page_range", "paragraph", "chapter", "timestamp", "statute_section"} <= (
        locator_kinds
    )

    plugin = HarvardCtrPlugin()
    plan = plugin.plan_document(main_case.cards, main_case.clusters)
    entries = plugin.render_bibliography(plan)
    assert len(entries) == len(main_case.cards)
    for cluster in main_case.clusters:
        rendered = plugin.render_cluster(cluster, plan)
        assert rendered.inline_text


def test_classifier_buckets_and_italic_run_sensitivity() -> None:
    tool = _load_tool()

    plain_book = tool.RenderedOutput(
        text="Moreau, É. (2022) Coastal rail planning. 2nd edn. Northgate Press.",
        runs=(
            TextRun("Moreau, É. (2022) "),
            TextRun("Coastal rail planning", italic=True),
            TextRun(". 2nd edn. Northgate Press."),
        ),
    )
    assert tool.classify_diff("ref:b1", plain_book, plain_book).bucket == "match"

    missing_italic = tool.RenderedOutput(
        text=plain_book.text,
        runs=(TextRun(plain_book.text),),
    )
    italic_gap = tool.classify_diff("ref:b1", plain_book, missing_italic)
    assert italic_gap.bucket == "adapter_gap"
    assert "italic" in italic_gap.reason.casefold()

    et_al_roman = tool.RenderedOutput(
        text="(van der Meer et al., 2023)",
        runs=(TextRun("(van der Meer et al., 2023)"),),
    )
    et_al_italic = tool.RenderedOutput(
        text="(van der Meer et al., 2023)",
        runs=(
            TextRun("(van der Meer "),
            TextRun("et al.", italic=True),
            TextRun(", 2023)"),
        ),
    )
    et_al_diff = tool.classify_diff("cite:c1", et_al_roman, et_al_italic)
    assert et_al_diff.bucket == "intentional_ctr13_rule"

    suffix_a = tool.RenderedOutput(text="(Méndez, 2024a)", runs=(TextRun("(Méndez, 2024a)"),))
    suffix_c = tool.RenderedOutput(text="(Méndez, 2024c)", runs=(TextRun("(Méndez, 2024c)"),))
    assert tool.classify_diff("cite:c2", suffix_a, suffix_c).bucket == "intentional_ctr13_rule"

    py_with_city = tool.RenderedOutput(
        text="Moreau, É. (2022) Coastal rail planning. London: Northgate Press.",
        runs=(
            TextRun("Moreau, É. (2022) "),
            TextRun("Coastal rail planning", italic=True),
            TextRun(". London: Northgate Press."),
        ),
    )
    lean_no_city = tool.RenderedOutput(
        text="Moreau, É. (2022) Coastal rail planning. Northgate Press.",
        runs=(
            TextRun("Moreau, É. (2022) "),
            TextRun("Coastal rail planning", italic=True),
            TextRun(". Northgate Press."),
        ),
    )
    assert tool.classify_diff("ref:b2", py_with_city, lean_no_city).bucket == "old_python_bug"

    py_doi_dot = tool.RenderedOutput(
        text="Smith, A. (2024) 'Title', Journal, 1(2), pp. 1\u20135. Available at: https://doi.org/10.5555/example.1.",
        runs=(
            TextRun("Smith, A. (2024) 'Title', "),
            TextRun("Journal", italic=True),
            TextRun(", 1(2), pp. 1\u20135. Available at: https://doi.org/10.5555/example.1."),
        ),
    )
    lean_doi_clean = tool.RenderedOutput(
        text="Smith, A. (2024) 'Title', Journal, 1(2), pp. 1\u20135. Available at: https://doi.org/10.5555/example.1",
        runs=(
            TextRun("Smith, A. (2024) 'Title', "),
            TextRun("Journal", italic=True),
            TextRun(", 1(2), pp. 1\u20135. Available at: https://doi.org/10.5555/example.1"),
        ),
    )
    assert tool.classify_diff("ref:j1", py_doi_dot, lean_doi_clean).bucket == "old_python_bug"

    py_hyphen = tool.RenderedOutput(
        text="(Smith, 2024, pp. 10-15)", runs=(TextRun("(Smith, 2024, pp. 10-15)"),)
    )
    lean_endash = tool.RenderedOutput(
        text="(Smith, 2024, pp. 10\u201315)", runs=(TextRun("(Smith, 2024, pp. 10\u201315)"),)
    )
    assert tool.classify_diff("cite:p1", py_hyphen, lean_endash).bucket == "old_python_bug"

    py_art = tool.RenderedOutput(
        text="Boateng, S. (2024) 'Ferries', Maritime Letters, 9(1), article number e2048.",
        runs=(
            TextRun("Boateng, S. (2024) 'Ferries', "),
            TextRun("Maritime Letters", italic=True),
            TextRun(", 9(1), article number e2048."),
        ),
    )
    lean_art = tool.RenderedOutput(
        text="Boateng, S. (2024) 'Ferries', Maritime Letters, 9(1), article e2048.",
        runs=(
            TextRun("Boateng, S. (2024) 'Ferries', "),
            TextRun("Maritime Letters", italic=True),
            TextRun(", 9(1), article e2048."),
        ),
    )
    assert tool.classify_diff("ref:j2", py_art, lean_art).bucket == "old_python_bug"

    py_doi_acc = tool.RenderedOutput(
        text="Lee, M. (2024) 'Grid', Energy Policy, 1(2). Available at: https://doi.org/10.5555/example.1 (Accessed: 1 May 2024).",
        runs=(
            TextRun("Lee, M. (2024) 'Grid', "),
            TextRun("Energy Policy", italic=True),
            TextRun(
                ", 1(2). Available at: https://doi.org/10.5555/example.1 (Accessed: 1 May 2024)."
            ),
        ),
    )
    lean_doi_no_acc = tool.RenderedOutput(
        text="Lee, M. (2024) 'Grid', Energy Policy, 1(2). Available at: https://doi.org/10.5555/example.1",
        runs=(
            TextRun("Lee, M. (2024) 'Grid', "),
            TextRun("Energy Policy", italic=True),
            TextRun(", 1(2). Available at: https://doi.org/10.5555/example.1"),
        ),
    )
    assert tool.classify_diff("ref:j3", py_doi_acc, lean_doi_no_acc).bucket == "old_python_bug"

    assert tool.classify_diff("ref:missing", plain_book, None).bucket == "adapter_gap"

    refusal_cls = tool.classify_diff(
        "case:unsupported",
        plain_book,
        None,
        expected_refusal=True,
        lean_error="Unsupported CTR section G19.18",
    )
    assert refusal_cls.bucket == "expected_refusal_or_needs_input"

    missed_refusal = tool.classify_diff(
        "case:unsupported",
        plain_book,
        tool.RenderedOutput(text="Unexpected text", runs=(TextRun("Unexpected text"),)),
        expected_refusal=True,
    )
    assert missed_refusal.bucket == "adapter_gap"

    unexplained = tool.classify_diff(
        "ref:x1",
        tool.RenderedOutput(text="Alpha (2024) Foo.", runs=(TextRun("Alpha (2024) Foo."),)),
        tool.RenderedOutput(text="Beta (2024) Bar.", runs=(TextRun("Beta (2024) Bar."),)),
    )
    assert unexplained.bucket == "adapter_gap"

    unexpected_err = tool.classify_diff(
        "ref:x2",
        plain_book,
        None,
        expected_refusal=False,
        lean_error="Internal parser failure",
    )
    assert unexpected_err.bucket == "adapter_gap"


def test_fail_on_adapter_gap_exit_codes_and_report_outputs(tmp_path: Path) -> None:
    tool = _load_tool()
    py_runner = tool.build_python_runner()

    def _lean_matching_runner(
        cards: tuple[SourceCard, ...],
        clusters: tuple[CitationCluster, ...],
    ) -> Any:
        if any(
            c.extra.get("ctr_section") == "G19.18" or (c.has_et_al and len(c.authors) < 4)
            for c in cards
        ):
            return tool.BackendRunResult(
                backend_name="lean",
                available=True,
                error="Needs input / unsupported CTR section",
                error_code="needs_input",
            )
        base = py_runner(cards, clusters)
        return tool.BackendRunResult(
            backend_name="lean",
            available=True,
            bibliography_order=base.bibliography_order,
            year_suffixes=dict(base.year_suffixes),
            entries=dict(base.entries),
            citations=dict(base.citations),
        )

    out_json = tmp_path / "report-clean.json"
    out_md = tmp_path / "report-clean.md"
    code_ok = tool.main(
        [
            "--suite",
            "fixture",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
            "--fail-on-adapter-gap",
        ],
        python_runner=py_runner,
        lean_runner=_lean_matching_runner,
    )
    assert code_ok == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["summary"]["adapter_gap"] == 0
    assert payload["summary"]["match"] > 0
    assert payload["summary"]["expected_refusal_or_needs_input"] >= 2
    md_text = out_md.read_text(encoding="utf-8")
    assert "adapter_gap" in md_text
    assert "expected_refusal_or_needs_input" in md_text

    def _lean_italic_gap_runner(
        cards: tuple[SourceCard, ...],
        clusters: tuple[CitationCluster, ...],
    ) -> Any:
        res = _lean_matching_runner(cards, clusters)
        if res.error is not None:
            return res
        mutated_entries = dict(res.entries)
        if "book_1a" in mutated_entries:
            orig = mutated_entries["book_1a"]
            mutated_entries["book_1a"] = tool.RenderedOutput(
                text=orig.text,
                runs=(TextRun(orig.text),),
            )
        return tool.BackendRunResult(
            backend_name="lean",
            available=True,
            bibliography_order=res.bibliography_order,
            year_suffixes=res.year_suffixes,
            entries=mutated_entries,
            citations=res.citations,
        )

    out_json_gap = tmp_path / "report-gap.json"
    code_fail = tool.main(
        [
            "--suite",
            "fixture",
            "--out-json",
            str(out_json_gap),
            "--fail-on-adapter-gap",
        ],
        python_runner=py_runner,
        lean_runner=_lean_italic_gap_runner,
    )
    assert code_fail == 1
    gap_payload = json.loads(out_json_gap.read_text(encoding="utf-8"))
    assert gap_payload["summary"]["adapter_gap"] == 1

    def _lean_order_gap_runner(
        cards: tuple[SourceCard, ...],
        clusters: tuple[CitationCluster, ...],
    ) -> Any:
        res = _lean_matching_runner(cards, clusters)
        if res.error is not None or len(res.bibliography_order) < 2:
            return res
        return tool.BackendRunResult(
            backend_name="lean",
            available=True,
            bibliography_order=tuple(reversed(res.bibliography_order)),
            year_suffixes=res.year_suffixes,
            entries=res.entries,
            citations=res.citations,
        )

    code_order_fail = tool.main(
        ["--suite", "core", "--fail-on-adapter-gap"],
        python_runner=py_runner,
        lean_runner=_lean_order_gap_runner,
    )
    assert code_order_fail == 1

    all_report = tool.run_comparison(
        suite="all",
        python_runner=py_runner,
        lean_runner=_lean_matching_runner,
    )
    assert all_report.summary["adapter_gap"] == 0
    assert {item.suite for item in all_report.items} == {"core", "fixture"}


def test_graceful_lean_unavailable_and_env_flag_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.delenv("CAMP_CITE_ALLOW_UNPINNED_CLI", raising=False)

    runner = tool.build_lean_runner(cli_path="/tmp/fake-camp-cite-cli", allow_unpinned=True)
    case = tool.build_core_cases()[0]
    res = runner(case.cards, case.clusters)
    assert res.backend_name == "lean"
    if not tool.is_lean_backend_wired():
        assert res.available is False
        assert res.unavailable_reason
        assert (
            tool.main(
                ["--suite", "core", "--fail-on-adapter-gap"],
                python_runner=tool.build_python_runner(),
                lean_runner=runner,
            )
            == 2
        )
    assert "CAMP_CITE_CLI_PATH" not in os.environ
    assert "CAMP_CITE_ALLOW_UNPINNED_CLI" not in os.environ


def test_validate_ooxml_file_fails_closed_when_validator_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    tool = _load_tool()
    monkeypatch.setitem(sys.modules, "openxml_audit", None)
    valid, errors = tool._validate_ooxml_file(tmp_path / "missing.docx")
    assert valid is False
    assert errors == ("openxml-audit is not installed",)


def test_end_to_end_docx_generation_and_ooxml_audit(tmp_path: Path) -> None:
    tool = _load_tool()
    docx_path = tmp_path / "messy-ctr-sample.docx"
    out_md = tmp_path / "messy-ctr-report.md"

    py_runner = tool.build_python_runner()
    code = tool.main(
        [
            "--suite",
            "fixture",
            "--docx-out",
            str(docx_path),
            "--out-md",
            str(out_md),
        ],
        python_runner=py_runner,
        lean_runner=py_runner,
    )
    assert code == 0
    assert docx_path.is_file()

    raw_bytes = docx_path.read_bytes()
    validate_docx_archive(raw_bytes)
    validation = OpenXmlValidator().validate(str(docx_path))
    assert validation.is_valid, [str(err) for err in validation.errors]

    with zipfile.ZipFile(docx_path, "r") as zf:
        assert "word/document.xml" in zf.namelist()
        doc_xml = zf.read("word/document.xml")

    root = etree.fromstring(doc_xml)
    all_text = "".join(root.itertext())
    assert "References" in all_text
    assert "Moreau" in all_text
    assert "et al." in all_text
    assert "cited in" in all_text

    italic_els = root.findall(f".//{{{W_NS}}}i")
    assert len(italic_els) >= 10

    md_text = out_md.read_text(encoding="utf-8")
    assert "DOCX Audit" in md_text
    assert "valid" in md_text.casefold()
    assert "`ready`" in md_text


def test_pr2c_narrow_classifiers_and_mutation_guards() -> None:
    from camp_cite import CitationItem, Contributor, PartialDate

    tool = _load_tool()

    anon_book = SourceCard(
        source_id="core_b5",
        source_type=SourceType.BOOK,
        published_date=PartialDate(year=1998),
        title="Atlas of coastal estuaries",
        publisher="Maritime Archive Ltd",
    )
    anon_cluster = CitationCluster("cb5", "parenthetical", (CitationItem("core_b5"),), 0)
    authored_book = SourceCard(
        source_id="auth_b1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=1998),
        title="Estuary guide",
        publisher="Maritime Archive Ltd",
    )
    authored_cluster = CitationCluster("ca1", "parenthetical", (CitationItem("auth_b1"),), 0)
    org_card = SourceCard(
        source_id="org_1",
        source_type=SourceType.REPORT,
        authors=(
            Contributor(
                literal="National Transport Commission",
                is_organisation=True,
                organisation_abbreviation="NTC",
            ),
        ),
        published_date=PartialDate(year=2024),
        title="Annual rail reliability assessment",
    )
    org_cluster = CitationCluster("co1", "parenthetical", (CitationItem("org_1"),), 0)
    cards_map = {c.source_id: c for c in (anon_book, authored_book, org_card)}

    py_cb5 = tool.RenderedOutput(
        text="(Atlas of coastal estuaries, 1998)",
        runs=(TextRun("(Atlas of coastal estuaries, 1998)"),),
    )
    ln_cb5 = tool.RenderedOutput(
        text="(Atlas of coastal estuaries, 1998)",
        runs=(
            TextRun("("),
            TextRun("Atlas of coastal estuaries", italic=True),
            TextRun(", 1998)"),
        ),
    )
    assert (
        tool.classify_diff(
            "cite:cb5",
            py_cb5,
            ln_cb5,
            cards_by_id=cards_map,
            cluster=anon_cluster,
        ).bucket
        == "old_python_bug"
    )

    py_auth_it = tool.RenderedOutput(text="(Smith, 1998)", runs=(TextRun("(Smith, 1998)"),))
    ln_auth_it = tool.RenderedOutput(
        text="(Smith, 1998)",
        runs=(TextRun("("), TextRun("Smith", italic=True), TextRun(", 1998)")),
    )
    assert (
        tool.classify_diff(
            "cite:ca1",
            py_auth_it,
            ln_auth_it,
            cards_by_id=cards_map,
            cluster=authored_cluster,
        ).bucket
        == "adapter_gap"
    )

    py_auth_q = tool.RenderedOutput(text="(Smith, 2020)", runs=(TextRun("(Smith, 2020)"),))
    ln_auth_q = tool.RenderedOutput(text="('Smith', 2020)", runs=(TextRun("('Smith', 2020)"),))
    assert (
        tool.classify_diff(
            "cite:ca1",
            py_auth_q,
            ln_auth_q,
            cards_by_id=cards_map,
            cluster=authored_cluster,
        ).bucket
        == "adapter_gap"
    )

    py_org = tool.RenderedOutput(
        text="(National Transport Commission, 2024)",
        runs=(TextRun("(National Transport Commission, 2024)"),),
    )
    ln_org_ok = tool.RenderedOutput(
        text="(National Transport Commission (NTC), 2024)",
        runs=(TextRun("(National Transport Commission (NTC), 2024)"),),
    )
    ln_org_bogus = tool.RenderedOutput(
        text="(National Transport Commission (XYZ), 2024)",
        runs=(TextRun("(National Transport Commission (XYZ), 2024)"),),
    )
    assert (
        tool.classify_diff(
            "cite:co1",
            py_org,
            ln_org_ok,
            cards_by_id=cards_map,
            cluster=org_cluster,
        ).bucket
        == "intentional_ctr13_rule"
    )
    assert (
        tool.classify_diff(
            "cite:co1",
            py_org,
            ln_org_bogus,
            cards_by_id=cards_map,
            cluster=org_cluster,
        ).bucket
        == "adapter_gap"
    )

    py_scotland = tool.RenderedOutput(
        text="Transit Lab (2024) Rail Reform in Scotland.",
        runs=(
            TextRun("Transit Lab (2024) "),
            TextRun("Rail Reform in Scotland", italic=True),
            TextRun("."),
        ),
    )
    ln_scotland_bug = tool.RenderedOutput(
        text="Transit Lab (2024) Rail reform in scotland.",
        runs=(
            TextRun("Transit Lab (2024) "),
            TextRun("Rail reform in scotland", italic=True),
            TextRun("."),
        ),
    )
    assert tool.classify_diff("ref:geo", py_scotland, ln_scotland_bug).bucket == "adapter_gap"

    py_acronym = tool.RenderedOutput(
        text="Transit Lab (2024) NASA and WHO Standards.",
        runs=(
            TextRun("Transit Lab (2024) "),
            TextRun("NASA and WHO Standards", italic=True),
            TextRun("."),
        ),
    )
    ln_acronym_bug = tool.RenderedOutput(
        text="Transit Lab (2024) Nasa and Who standards.",
        runs=(
            TextRun("Transit Lab (2024) "),
            TextRun("Nasa and Who standards", italic=True),
            TextRun("."),
        ),
    )
    assert tool.classify_diff("ref:acr", py_acronym, ln_acronym_bug).bucket == "adapter_gap"

    py_url_dot = tool.RenderedOutput(
        text="Forum (no date) Guidance. Available at: https://example.org/p. (Accessed: 1 May 2025).",
        runs=(
            TextRun(
                "Forum (no date) Guidance. Available at: https://example.org/p. (Accessed: 1 May 2025)."
            ),
        ),
    )
    ln_url_clean = tool.RenderedOutput(
        text="Forum (no date) Guidance. Available at: https://example.org/p (Accessed: 1 May 2025).",
        runs=(
            TextRun(
                "Forum (no date) Guidance. Available at: https://example.org/p (Accessed: 1 May 2025)."
            ),
        ),
    )
    assert tool.classify_diff("ref:web_nd", py_url_dot, ln_url_clean).bucket == "old_python_bug"

    py_sm = tool.RenderedOutput(
        text="Civic Transit Lab [@CivicTransitLab] (2024) 'Update' [X] 21 November.",
        runs=(TextRun("Civic Transit Lab [@CivicTransitLab] (2024) 'Update' [X] 21 November."),),
    )
    ln_sm = tool.RenderedOutput(
        text="Civic Transit Lab (2024) 'Update' [X] 21 November.",
        runs=(TextRun("Civic Transit Lab (2024) 'Update' [X] 21 November."),),
    )
    assert tool.classify_diff("ref:social_1", py_sm, ln_sm).bucket == "old_python_bug"

    py_eu = tool.RenderedOutput(
        text="Regulation (EU) 2023/999. Available at: https://example.org/eu/1",
        runs=(
            TextRun("Regulation (EU) 2023/999", italic=True),
            TextRun(". Available at: https://example.org/eu/1"),
        ),
    )
    ln_eu = tool.RenderedOutput(
        text="'Regulation (EU) 2023/999' (2023). Available at: https://example.org/eu/1",
        runs=(
            TextRun("'Regulation (EU) 2023/999' (2023). Available at: https://example.org/eu/1"),
        ),
    )
    assert tool.classify_diff("ref:leg_eu", py_eu, ln_eu).bucket == "old_python_bug"

    py_bce = tool.RenderedOutput(
        text="(Socrates, 380 BCE, cited in Plato, no date, p. 42)",
        runs=(TextRun("(Socrates, 380 BCE, cited in Plato, no date, p. 42)"),),
    )
    ln_bce = tool.RenderedOutput(
        text="(Socrates, no date, cited in Plato, no date, p. 42)",
        runs=(TextRun("(Socrates, no date, cited in Plato, no date, p. 42)"),),
    )
    assert (
        tool.classify_diff("cite:cd3", py_bce, ln_bce).bucket == "expected_refusal_or_needs_input"
    )

    py_hyphen_ok = tool.RenderedOutput(
        text="Zhou, M.-L. (2023) 'Commuter equity in post-industrial cities'.",
        runs=(TextRun("Zhou, M.-L. (2023) 'Commuter equity in post-industrial cities'."),),
    )
    ln_hyphen_bug = tool.RenderedOutput(
        text="Zhou, M.-L. (2023) 'Commuter equity in Post-Industrial cities'.",
        runs=(TextRun("Zhou, M.-L. (2023) 'Commuter equity in Post-Industrial cities'."),),
    )
    assert tool.classify_diff("ref:jour_url", py_hyphen_ok, ln_hyphen_bug).bucket == "adapter_gap"

    py_act_ok = tool.RenderedOutput(
        text="Climate Action Act 2008, c. 27.",
        runs=(TextRun("Climate Action Act 2008, c. 27", italic=True), TextRun(".")),
    )
    ln_act_bug = tool.RenderedOutput(
        text="Climate action act 2008, c. 27.",
        runs=(TextRun("Climate action act 2008, c. 27", italic=True), TextRun(".")),
    )
    assert tool.classify_diff("ref:leg", py_act_ok, ln_act_bug).bucket == "adapter_gap"

    py_eu_cluster = tool.RenderedOutput(
        text="(Clean Transport Act 2022, s. 12; Regulation (EU) 2023/999)",
        runs=(
            TextRun("("),
            TextRun("Clean Transport Act 2022", italic=True),
            TextRun(", s. 12; "),
            TextRun("Regulation (EU) 2023/999", italic=True),
            TextRun(")"),
        ),
    )
    ln_eu_missing_act_italic = tool.RenderedOutput(
        text="(Clean Transport Act 2022, s. 12; 'Regulation (EU) 2023/999', 2023)",
        runs=(TextRun("(Clean Transport Act 2022, s. 12; 'Regulation (EU) 2023/999', 2023)"),),
    )
    assert (
        tool.classify_diff("cite:occ_12", py_eu_cluster, ln_eu_missing_act_italic).bucket
        == "adapter_gap"
    )

    py_film = tool.RenderedOutput(
        text="Moving Cities (2022) Directed by Z. Khan [Film]. Metro Films.",
        runs=(
            TextRun("Moving Cities", italic=True),
            TextRun(" (2022) Directed by Z. Khan [Film]. Metro Films."),
        ),
    )
    ln_film_bad_director = tool.RenderedOutput(
        text="Moving cities (2022) Directed by z. khan. [Feature film]. Metro Films.",
        runs=(
            TextRun("Moving cities", italic=True),
            TextRun(" (2022) Directed by z. khan. [Feature film]. Metro Films."),
        ),
    )
    assert tool.classify_diff("ref:film", py_film, ln_film_bad_director).bucket == "adapter_gap"

    ndp_card = SourceCard(
        source_id="NDP",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Meer", given="Hendrik", non_dropping_particle="van der"),),
        published_date=PartialDate(year=2023),
        title="Networks",
    )
    adams_card = SourceCard(
        source_id="ADAMS",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Adams", given="Ada"),),
        published_date=PartialDate(year=2023),
        title="Transit",
    )
    zhou_card = SourceCard(
        source_id="ZHOU",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Zhou", given="Mei"),),
        published_date=PartialDate(year=2023),
        title="Cities",
    )
    order_case = tool.ComparisonCase(
        case_id="ndp_order_test",
        suite="core",
        description="NDP sort position validation",
        cards=(ndp_card, adams_card, zhou_card),
        clusters=(),
    )
    py_order_res = tool.BackendRunResult(
        backend_name="python",
        bibliography_order=("ADAMS", "NDP", "ZHOU"),
    )
    ln_order_misplaced = tool.BackendRunResult(
        backend_name="lean",
        bibliography_order=("NDP", "ADAMS", "ZHOU"),
    )
    assert (
        tool._classify_bibliography_order_diff(order_case, py_order_res, ln_order_misplaced).bucket
        == "adapter_gap"
    )
    uk_card = SourceCard(
        source_id="UK",
        source_type=SourceType.REPORT,
        authors=(Contributor(literal="UK Rail Archive", is_organisation=True),),
        published_date=PartialDate(year=2023),
        title="Metrics",
    )
    order_case_4 = tool.ComparisonCase(
        case_id="ndp_order_valid",
        suite="core",
        description="Valid NDP literal position between U and Z",
        cards=(ndp_card, adams_card, uk_card, zhou_card),
        clusters=(),
    )
    py_order_4 = tool.BackendRunResult(
        backend_name="python",
        bibliography_order=("ADAMS", "NDP", "UK", "ZHOU"),
    )
    ln_order_4 = tool.BackendRunResult(
        backend_name="lean",
        bibliography_order=("ADAMS", "UK", "NDP", "ZHOU"),
    )
    assert (
        tool._classify_bibliography_order_diff(order_case_4, py_order_4, ln_order_4).bucket
        == "intentional_ctr13_rule"
    )


def test_execute_plugin_handles_refused_and_needs_input_without_marking_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = _load_tool()
    from camp_cite.model import CheckIssue, DocumentCitationPlan
    from camp_cite.styles.harvard_ctr import HarvardCtrPlugin as RealPlugin

    loaded = tool.load_fixture_cases(FIXTURE_PATH)
    edge_refused = next(c for c in loaded if c.case_id == "edge_unsupported_section_g19_18")
    edge_partial = next(c for c in loaded if c.case_id == "edge_partial_et_al_under_four")

    render_cluster_called = False

    def fake_plan_refused(self: Any, cards: Any, clusters: Any = ()) -> DocumentCitationPlan:
        return DocumentCitationPlan(
            style_id="harvard_ctr",
            cards={c.source_id: c for c in cards},
            bibliography_order=(),
            extra={
                "lean_backend": "lean",
                "lean_verdict": "refused",
                "lean_diagnostics": (
                    CheckIssue(
                        code="UNSUPPORTED_SECTION",
                        severity="error",
                        message="Unsupported CTR section G19.18.",
                        source_id=cards[0].source_id,
                    ),
                ),
            },
        )

    def fail_render_cluster(self: Any, cluster: Any, plan: Any) -> Any:
        nonlocal render_cluster_called
        render_cluster_called = True
        raise AssertionError("render_cluster must not be called on refused Lean plans")

    monkeypatch.setattr(RealPlugin, "plan_document", fake_plan_refused)
    monkeypatch.setattr(RealPlugin, "render_cluster", fail_render_cluster)
    res_refused = tool._execute_plugin("lean", edge_refused.cards, edge_refused.clusters)
    assert res_refused.available is True
    assert res_refused.verdict == "refused"
    assert res_refused.error_code == "UNSUPPORTED_SECTION"
    assert render_cluster_called is False

    def fake_plan_needs_input(self: Any, cards: Any, clusters: Any = ()) -> DocumentCitationPlan:
        return DocumentCitationPlan(
            style_id="harvard_ctr",
            cards={c.source_id: c for c in cards},
            bibliography_order=(),
            extra={
                "lean_backend": "lean",
                "lean_verdict": "needs_input",
                "lean_diagnostics": (
                    CheckIssue(
                        code="PARTIAL_AUTHOR_LIST_ET_AL",
                        severity="error",
                        message="Partial author list.",
                        source_id=cards[0].source_id,
                    ),
                ),
            },
        )

    def fake_render_cluster(self: Any, cluster: Any, plan: Any) -> Any:
        from camp_cite.model import RenderedCitation

        return RenderedCitation(inline_runs=(TextRun("(Berg and Holm, 2023)"),))

    monkeypatch.setattr(RealPlugin, "plan_document", fake_plan_needs_input)
    monkeypatch.setattr(RealPlugin, "render_cluster", fake_render_cluster)
    res_partial = tool._execute_plugin("lean", edge_partial.cards, edge_partial.clusters)
    assert res_partial.available is True
    assert res_partial.verdict == "needs_input"
    assert res_partial.error_code == "PARTIAL_AUTHOR_LIST_ET_AL"
