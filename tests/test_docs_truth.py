"""Guards that the human docs match the tree they describe.

The review that prompted these checks found the README, SECURITY, CONTRIBUTING,
and docs/testing pages carrying stale test counts, a stale support table, a
broken glossary link, and confirm-gate claims stronger than the code. These
tests fail on the next version bump until the docs are updated with it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from essay_writer import __version__

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[1]


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_security_supported_versions_lists_the_current_line() -> None:
    security = _read("SECURITY.md")
    supported = security.split("## Supported versions", 1)[1].split("##", 1)[0]
    line = ".".join(__version__.split(".")[:2])
    assert f"| {line}.x |" in supported
    assert "yes" in supported


def test_readme_verify_example_matches_the_current_version() -> None:
    verify = _read("README.md").split("## Verify a release", 1)[1]
    assert f"essay_writer-{__version__}-py3-none-any.whl" in verify
    assert f"essay_writer-{__version__}.tar.gz" in verify
    assert f"v{__version__}" in verify


def test_readme_verify_section_names_the_checks() -> None:
    verify = _read("README.md").split("## Verify a release", 1)[1]
    assert "shasum -a 256 -c SHA256SUMS" in verify
    assert "cosign verify-blob" in verify
    assert "gh attestation verify" in verify


def test_docs_have_no_stale_test_counts() -> None:
    for name in ("README.md", "CONTRIBUTING.md", "docs/testing.md"):
        assert "1078" not in _read(name), name
    testing = _read("docs/testing.md")
    for stale in ("~65s", "22,220", "2,917", "213 calls", "51 files", "437 KB"):
        assert stale not in testing, stale


def test_architecture_glossary_link_resolves() -> None:
    assert not (ROOT / "docs/GLOSSARY.md").exists()
    architecture = _read("ARCHITECTURE.md")
    assert "docs/GLOSSARY.md" not in architecture
    assert "docs/GLOSSARY.md" not in _read("README.md")
    assert "docs/GLOSSARY.md" not in _read("CONTRIBUTING.md")
    assert "are not being renamed" not in architecture


def test_glossary_student_section_is_linked() -> None:
    """The glossary is removed and neither README nor ARCHITECTURE links to it."""
    assert not (ROOT / "docs/GLOSSARY.md").exists()
    anchor = "docs/GLOSSARY.md#student-facing-terms"
    assert anchor not in _read("README.md")
    assert anchor not in _read("ARCHITECTURE.md")


def test_student_readme_tour_names_the_run_and_the_real_word_places() -> None:
    """The student tour keeps plain English and real folders; the 5 phases live under the hood."""
    readme = _read("README.md")
    student = " ".join(
        readme.split("## Using Essay Writer (students)", 1)[1].split("\n## ", 1)[0].split()
    )
    assert "docs/workflow.md" in student
    assert "docs/academic-writing-helpers.md" in student
    assert "docs/GLOSSARY.md" not in student
    assert "does not invent a Documents path" in student
    assert "Documents/Essay Bot/<module>/<essay id>/" in student
    under_hood = " ".join(readme.split("## How it works", 1)[1].split("\n## ", 1)[0].split())
    assert "INGEST_CONTRACT" in under_hood
    assert "EVIDENCE_GRAPH" in under_hood
    assert "MICRO_SHEET_AND_DRAFTING" in under_hood
    assert "VERIFY_AND_REVISE" in under_hood
    assert "COMPILE" in under_hood
    for name in (
        "docs/workflow.md",
        "docs/academic-writing-helpers.md",
        "docs/referencing-harvard.md",
    ):
        assert (ROOT / name).is_file(), name


def test_the_runbook_is_linked_and_names_the_commands() -> None:
    """The five-minute check, the support bundle, and the hotfix are copy-paste commands."""
    runbook = _read("docs/runbook.md")
    assert f"uv run python tools/check_release_version.py --tag v{__version__}" in runbook
    assert "uv run essay-writer --health" in runbook
    assert "essay-writer --support-bundle" in runbook
    assert "essay-writer --debug-export" in runbook
    assert "superseded" in runbook
    assert "Do not replace" in runbook
    assert "Do not move or delete the tag." in runbook
    assert "docs/runbook.md" in _read("README.md")
    assert "docs/runbook.md" in _read("CONTRIBUTING.md")
    assert (ROOT / "docs/runbook.md").is_file()


def test_confirm_gate_overclaims_are_gone() -> None:
    readme = _read("README.md")
    assert "Nothing is saved until the Confirm" not in readme
    assert "bound to the exact arguments" not in readme
    security = _read("SECURITY.md")
    assert "must pass before any file is changed" not in security


def test_the_package_module_list_matches_the_tree() -> None:
    """Every product module is named under Package modules.

    `__init__.py` is the package marker. `__main__.py` is the `python -m`
    entry. Those two are the allowlist: the list omits them on purpose, and
    the section names them so the omission stays visible. `specialists/` is a
    package, not a top-level module file. A module missing from the list
    fails. A name in the list that is not a file fails.
    """
    section = _read("ARCHITECTURE.md").split("## Package modules", 1)[1].split("\n## ", 1)[0]
    bullets = set(re.findall(r"^- `([a-z0-9_]+\.py)`$", section, re.MULTILINE))
    allow = {"__init__.py", "__main__.py"}
    assert allow <= set(re.findall(r"`([a-z0-9_]+\.py)`", section))
    files = {path.name for path in (ROOT / "src" / "essay_writer").glob("*.py")}
    assert bullets == files - allow


def test_glossary_paths_exist_and_the_student_words_stay() -> None:
    """The glossary is deleted while the core docs and first-run guide remain."""
    assert not (ROOT / "docs/GLOSSARY.md").exists()
    assert "docs/GLOSSARY.md" not in _read("CONTRIBUTING.md")
    for name in (
        "docs/workflow.md",
        "docs/academic-writing-helpers.md",
        "docs/referencing-harvard.md",
        "src/essay_writer/FIRST-RUN.txt",
    ):
        assert (ROOT / name).is_file(), name
    assert not (ROOT / "FIRST-RUN.txt").exists()
    assert not (ROOT / "Essay-writer" / "README.md").exists()
    assert not (ROOT / "uploads" / "README.md").exists()
    assert not (ROOT / "placeholders" / "mcp.config.json").exists()
    assert not (ROOT / ".grok" / "config.toml").exists()


def test_the_mark_column_is_the_rule_and_the_one_ask_is_best_effort() -> None:
    """Parsing the smaller questions is code. The shell asking once is the host."""
    text = _read("docs/model-contract.md")
    assert "The Mark column applies to the hard rule" in text
    assert "a row marked safe unvalidated can still carry a code-enforced" in text
    enforcement = text.split("## Enforcement", 1)[1].split("## Payloads", 1)[0]
    ask = [line for line in enforcement.splitlines() if line.startswith("| The shell asks once.")]
    assert len(ask) == 1
    assert "intentionally best-effort" in ask[0]
    assert "code-enforced" not in ask[0]
    limit = [line for line in enforcement.splitlines() if "at most three smaller questions" in line]
    assert len(limit) == 1
    assert "code-enforced" in limit[0]


def test_the_docs_cover_a_checksum_file_that_omits_the_zip() -> None:
    """AC3. Both docs explain a present checksum file that does not list the zip."""
    for name in ("README.md", "SECURITY.md"):
        text = _read(name)
        paragraph = " ".join(text.split())
        assert "present but" in paragraph, name
        assert "no entry for the zip" in paragraph, name
        assert "unverified" in paragraph, name
        # A missing entry is not the same as a missing file.
        assert "rather than" in paragraph or "not the same as no" in paragraph, name


def test_one_host_words_describe_grok_build_only() -> None:
    """Setup and workflow prose describe Grok Build only and stop offering Cursor."""
    targets = (
        "src/essay_writer/FIRST-RUN.txt",
        "README.md",
        "tools/doc_templates/workflow.md",
        "docs/workflow.md",
        "tools/doc_templates/bot.md",
        "docs/templates/bot.md",
        "docs/templates/mid-status.md",
        "src/essay_writer/runtime/mid-status.md",
        "src/essay_writer/prompts/install/operator.md",
        "src/essay_writer/prompts/vnext/instructions.md",
        "src/essay_writer/prompts/vnext/antigravity_skill.md",
        "SECURITY.md",
    )
    for rel in targets:
        text = _read(rel)
        assert "https://cursor.com/install" not in text, rel
        assert "agent login" not in text, rel
        assert "mid_office_shell" not in text, rel

    first_run = _read("src/essay_writer/FIRST-RUN.txt")
    for required in (
        "grok --version",
        "grok 2.",
        "[unified]",
        "https://x.ai/cli/unified/install.sh",
        "cursor-agent update --channel grok",
        "grok login",
        "grok whoami",
        "grok mcp enable essay-writer",
        "grok mcp enable essay-reviewer",
        "Never install grok on the Mac.",
        "Do not put a login URL in chat.",
        "Open computer → Take over → I'm done",
        "--install-grok",
        "--grok-sha256",
        "ESSAY_WRITER_ALLOW_GROK_INSTALL=1",
        "ESSAY_WRITER_GROK_INSTALL_SHA256",
        "grok-install-needs-consent",
        "grok-install-needs-hash",
        "grok-install-hash-mismatch",
    ):
        assert required in first_run, required

    readme = " ".join(_read("README.md").split())
    for required in (
        "https://x.ai/cli/unified/install.sh",
        "cursor-agent update --channel grok",
        "grok login",
        "grok --version",
        "Never install grok on the Mac.",
        "--install-grok",
        "--grok-sha256",
        "ESSAY_WRITER_GROK_INSTALL_SHA256",
        "grok-install-needs-hash",
        "grok-install-hash-mismatch",
    ):
        assert required in readme, required

    security = " ".join(_read("SECURITY.md").split())
    for required in (
        "https://x.ai/cli/unified/install.sh",
        "--install-grok",
        "--grok-sha256",
        "ESSAY_WRITER_ALLOW_GROK_INSTALL=1",
        "ESSAY_WRITER_GROK_INSTALL_SHA256",
        "grok-install-needs-hash",
        "grok-install-hash-mismatch",
    ):
        assert required in security, required

    for rel in ("src/essay_writer/FIRST-RUN.txt", "README.md", "SECURITY.md"):
        doc = _read(rel)
        for old in (
            "--install-cursor",
            "--no-install-cursor",
            "--cursor-sha256",
            "ESSAY_WRITER_ALLOW_CURSOR_INSTALL",
            "ESSAY_WRITER_CURSOR_INSTALL_SHA256",
            "cursor-install-",
        ):
            assert old not in doc, (rel, old)

    workflow = _read("docs/workflow.md")
    assert "cursor_stage_launch" not in workflow
    assert "agent --model" not in workflow

    architecture = _read("ARCHITECTURE.md")
    collapsed_arch = " ".join(architecture.split())
    assert "Grok Build installer" in collapsed_arch
    assert "Grok Build config attach" in collapsed_arch
    assert "Cursor installer" not in collapsed_arch
    assert "Cursor/Grok config attach" not in collapsed_arch

    mid_status = _read("docs/templates/mid-status.md")
    assert mid_status == _read("src/essay_writer/runtime/mid-status.md")
    assert "Cursor CLI or Grok Build" not in mid_status

    assert not (ROOT / ".cursor" / "mcp.json").exists()
    assert not (ROOT / ".cursor" / "skills").exists()
    assert not (ROOT / "features" / "README.md").exists()
    assert not (ROOT / "features" / "stage-10-word.md").exists()


def test_readme_reports_7_tools_antigravity_and_handoff() -> None:
    """README reports the sole 7-tool server, links Antigravity setup, and documents single-DB & handoff."""
    readme = _read("README.md")
    assert "7-tool" in readme
    assert "27 tools" not in readme
    assert "docs/antigravity-setup.md" in readme
    assert (ROOT / "docs/antigravity-setup.md").is_file()
    assert "sequence.db" in readme
    assert "writing-sheet.docx" in readme
    assert "essay_project" in readme
    assert "essay_review" in readme


def test_workflow_docs_cover_handoff_and_antigravity() -> None:
    """Workflow template and generated doc cover handoff, 7 tools, and Antigravity App."""
    for rel in ("tools/doc_templates/workflow.md", "docs/workflow.md"):
        text = _read(rel)
        assert "essay_project" in text, rel
        assert "essay_review" in text, rel
        assert "Antigravity App" in text, rel
        assert "Grok Bot" in text and "Grok Build" in text, rel


def test_security_docs_cover_antigravity_and_handoff_verification() -> None:
    """SECURITY documents Antigravity local attach, egress limits, and essay_handoff verification."""
    security = " ".join(_read("SECURITY.md").split())
    assert "--attach-antigravity" in security
    assert "essay_handoff" in security
    assert "lstat" in security
    assert "symlink" in security.casefold()
    assert "SHA-256" in security
    assert "512 MiB" in security
    assert "2,000" in security
    assert "format_version" in security
    for reserved in ("versions", "archived.json", "last-saved.json"):
        assert reserved in security
    assert "1:1" in security
    assert "stages validated files atomically" in security.casefold()
    assert "kept_existing" in security
    assert "198.16.0.0/12" in security
    assert "proxy or DNS is trusted" in security
    assert "connects to that proxy for any host" in security


def test_architecture_docs_keep_gather_floor_and_download_filter() -> None:
    """ARCHITECTURE keeps the gather-floor rule, download-set filter, and 5-phase vNext core."""
    arch = " ".join(_read("ARCHITECTURE.md").split())
    lowered = arch.casefold()
    assert "min_sources.py" in arch
    assert "gather floor" in lowered
    assert "eight works per 1,000 words" in lowered
    assert "rounded up" in lowered
    assert "papers_to_download.py" in arch
    assert "saved plan" in lowered
    assert "do not fit the" in lowered


def test_antigravity_docs_describe_on_demand_skill_and_ux_rules() -> None:
    """Antigravity docs describe skills/essay-writer/SKILL.md and legacy cleanup."""
    setup_doc = _read("docs/antigravity-setup.md")
    security_doc = _read("SECURITY.md")
    arch_doc = _read("ARCHITECTURE.md")

    for name, content in (
        ("docs/antigravity-setup.md", setup_doc),
        ("SECURITY.md", security_doc),
        ("ARCHITECTURE.md", arch_doc),
    ):
        assert "skills/essay-writer/SKILL.md" in content, name
        assert "and `rules/AGENTS.md`" not in content, name
        assert "on demand" in content.casefold(), name
        assert "rules/AGENTS.md" in content, name

    for name, content in (
        ("SECURITY.md", security_doc),
        ("ARCHITECTURE.md", arch_doc),
    ):
        lowered = content.casefold()
        assert "essay, report, or reflective diary" in lowered, name
        assert "never coding or unrelated chats" in lowered, name
        assert "essay-writing chats" not in lowered, name


def test_threat_model_records_n9_plugin_ux_tradeoff() -> None:
    threat_model = (ROOT / "THREAT-MODEL.md").read_text(encoding="utf-8")
    assert "- N9 " in threat_model
    assert "essay-reviewer" in threat_model


def test_workflow_7_tool_table_and_mid_status_stay_synced() -> None:
    """Workflow docs list all 7 live MCP tools and mid-status matches packaged runtime."""
    from essay_writer.mcp.server_vnext import REVIEWER_TOOL_NAMES, WRITER_TOOL_NAMES

    for rel in ("tools/doc_templates/workflow.md", "docs/workflow.md"):
        wf = _read(rel)
        assert "sequence.db" in wf, rel

    generated_wf = _read("docs/workflow.md")
    for tool_name in (*WRITER_TOOL_NAMES, *REVIEWER_TOOL_NAMES):
        assert f"`{tool_name}`" in generated_wf, tool_name

    mid_status = _read("src/essay_writer/runtime/mid-status.md")
    assert mid_status == _read("docs/templates/mid-status.md")
    draft_section = mid_status.split("## draft", 1)[1].split("## quality", 1)[0]
    assert "Open the Confirm card" not in draft_section


_DOC_FRESHNESS_EXCLUDED_FILES = frozenset({"CHANGELOG.md", "HISTORY.md"})
_DOC_FRESHNESS_EXCLUDED_PREFIXES = ("tests/fixtures/", ".git/", ".venv/")
_ACTIVE_DOC_PREFIXES = (
    "docs/",
    "tools/doc_templates/",
    "src/essay_writer/prompts/",
    "src/essay_writer/runtime/",
    "src/decision_model/",
    ".github/",
)
_RUNTIME_MIRROR_LINK_BASES = {
    "src/essay_writer/runtime/referencing-harvard.md": ROOT / "docs",
    "src/essay_writer/runtime/mid-status.md": ROOT / "docs" / "templates",
}
_MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_EXTERNAL_LINK_PREFIXES = ("http://", "https://", "mailto:", "#", "file://", "customization://")
_RETIRED_DOC_PATHS = (
    "tests/conversations/",
    "essay_writer/first_run.py",
    "docs/pilot.md",
    "tools/pilot_simulation.py",
    "tools/pilot_schema.py",
    "tools/incident_triage.py",
    "tools/inspect_run.py",
    "docs/memo-how-it-works-note.md",
    "docs/writing-type-checklist.md",
    "docs/samples-study.md",
    ".cursor/skills/verify-essay-writer",
    "Essay-writer/README.md",
    "uploads/README.md",
    "placeholders/mcp.config.json",
)
_CITED_TEST_FILE_RE = re.compile(r"\btest_[A-Za-z0-9_]+\.py\b")
_STALE_DOC_PHRASES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "not APA",
        re.compile(r"\bnot\s+apa\b", re.IGNORECASE),
        "Essay Writer supports UK Harvard, Australian Harvard, and APA 7th Edition.",
    ),
    (
        "Harvard Referencing only",
        re.compile(r"\bharvard referencing only\b", re.IGNORECASE),
        "Cover all three supported referencing styles instead of claiming Harvard only.",
    ),
    (
        "first-draft Word file",
        re.compile(r"\bfirst-draft word file\b", re.IGNORECASE),
        "Describe the vNext Phase 3-5 draft and final Word compile flow instead of Stage 6 first-draft Word files.",
    ),
)
_STANDALONE_ESSAY_SETUP_RE = re.compile(
    r"\b(?:call|pass\b[^.\n]{0,40}\bto|wait\b[^.\n]{0,40}\bbefore)\s+`?essay_setup`?\b"
    r"|\b`?essay_setup`?\s+(?:confirm|still\s+refuses|arguments|with\s+step)\b",
    re.IGNORECASE,
)
_NEGATED_DEBUG_WIPE_RE = re.compile(r"\bno\s+`?(?:essay-writer\s+)?--debug-wipe`?", re.IGNORECASE)


def _iter_active_markdown_files() -> list[Path]:
    """Return tracked active Markdown docs and prompt files, excluding historical archives."""
    found: list[Path] = []
    for path in sorted(ROOT.rglob("*.md")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in _DOC_FRESHNESS_EXCLUDED_FILES or rel.startswith(_DOC_FRESHNESS_EXCLUDED_PREFIXES):
            continue
        if "/" not in rel or rel.startswith(_ACTIVE_DOC_PREFIXES):
            found.append(path)
    return found


def _iter_active_student_operator_docs() -> list[Path]:
    """Return active student/operator docs and prompts (`.md` and `.txt`), excluding archives."""
    docs = list(_iter_active_markdown_files())
    for rel in ("src/essay_writer/FIRST-RUN.txt",):
        path = ROOT / rel
        if path.is_file():
            docs.append(path)
    return docs


def test_architecture_names_every_src_package_and_subpackage() -> None:
    """ARCHITECTURE.md names every top-level src/ package and every src/essay_writer/ subpackage."""
    architecture = _read("ARCHITECTURE.md")
    src_dir = ROOT / "src"
    top_packages = sorted(
        path.name
        for path in src_dir.iterdir()
        if path.is_dir()
        and path.name != "__pycache__"
        and any(child.suffix == ".py" for child in path.iterdir())
    )
    ew_dir = src_dir / "essay_writer"
    subpackages = sorted(
        path.name
        for path in ew_dir.iterdir()
        if path.is_dir() and path.name != "__pycache__" and any(path.rglob("*.py"))
    )
    missing_top = [name for name in top_packages if name not in architecture]
    missing_sub = [name for name in subpackages if name not in architecture]
    assert not missing_top and not missing_sub, (
        "ARCHITECTURE.md is missing package entries — "
        f"top-level src/ packages: {missing_top}; "
        f"src/essay_writer/ subpackages: {missing_sub}. "
        "Document each package directory in ARCHITECTURE.md."
    )


def test_active_docs_links_resolve_and_omit_retired_paths() -> None:
    """Every relative Markdown link in active docs resolves, and zero active docs cite retired paths."""
    live_test_files = {p.name for p in (ROOT / "tests").rglob("test_*.py")}
    broken_links: list[str] = []
    retired_hits: list[str] = []
    for path in _iter_active_markdown_files():
        rel = path.relative_to(ROOT).as_posix()
        base_dir = _RUNTIME_MIRROR_LINK_BASES.get(rel, path.parent)
        in_fence = False
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for match in _MD_LINK_RE.finditer(line):
                raw_target = match.group(1).strip()
                if not raw_target or raw_target.startswith(_EXTERNAL_LINK_PREFIXES):
                    continue
                target_path = raw_target.split("#", 1)[0].split(" ", 1)[0]
                if not target_path:
                    continue
                if not (base_dir / target_path).resolve().exists():
                    broken_links.append(
                        f"{rel}:{lineno}: broken link '{raw_target}' "
                        f"(expected at '{(base_dir / target_path).as_posix()}'). "
                        "Update or remove the dead link."
                    )
            for retired in _RETIRED_DOC_PATHS:
                if retired in line:
                    retired_hits.append(
                        f"{rel}:{lineno}: cites retired path '{retired}'. "
                        "Replace with the live v0.16.x path or remove the stale reference."
                    )
            for test_match in _CITED_TEST_FILE_RE.finditer(line):
                name = test_match.group(0)
                if name not in live_test_files:
                    retired_hits.append(
                        f"{rel}:{lineno}: cites missing test file '{name}' "
                        "(not found under tests/). Update or remove the stale test path."
                    )
    assert not broken_links and not retired_hits, "\n".join([*broken_links, *retired_hits])


def test_active_docs_and_prompts_have_no_stale_vnext_claims() -> None:
    """Active student/operator docs and prompts omit retired claims, CLI flags, and standalone MCP names."""
    violations: list[str] = []
    for path in _iter_active_student_operator_docs():
        rel = path.relative_to(ROOT).as_posix()
        if rel == "tests/test_docs_truth.py":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for label, pattern, fix in _STALE_DOC_PHRASES:
                if pattern.search(line):
                    violations.append(f"{rel}:{lineno}: contains stale phrase '{label}'. {fix}")
            if "--debug-wipe" in line and not _NEGATED_DEBUG_WIPE_RE.search(line):
                violations.append(
                    f"{rel}:{lineno}: claims non-existent '--debug-wipe' CLI flag. "
                    "Point operators to essay_writer.diagnostics.debug_log.essay_debug_wipe "
                    "or manual log-file deletion instead."
                )
            if _STANDALONE_ESSAY_SETUP_RE.search(line):
                violations.append(
                    f"{rel}:{lineno}: directs a standalone MCP 'essay_setup' call. "
                    'Use essay_system(action="setup", step="preview"|"save") instead.'
                )
    assert not violations, "\n".join(violations)


def test_readme_and_workflow_cover_all_referencing_guides_and_genres() -> None:
    """README.md and docs/workflow.md both cover all 3 referencing guides and all 3 genres."""
    guides = ("referencing-harvard.md", "referencing-harvard-au.md", "referencing-apa.md")
    missing: list[str] = []
    for rel in ("README.md", "docs/workflow.md"):
        text = _read(rel)
        lowered = text.casefold()
        for guide in guides:
            if guide not in text:
                missing.append(
                    f"{rel}: missing referencing guide '{guide}'. "
                    "List all three supported guides (UK Harvard, Australian Harvard, APA 7th)."
                )
        for genre in ("essay", "report"):
            if genre not in lowered:
                missing.append(
                    f"{rel}: missing genre '{genre}'. "
                    "Document all three valid genres (essay, report, reflective_diary)."
                )
        if rel == "docs/workflow.md":
            if "reflective_diary" not in text:
                missing.append(
                    f"{rel}: missing genre token 'reflective_diary'. "
                    "Include the exact genre enum value in docs/workflow.md."
                )
        elif "reflective_diary" not in text and "reflective diary" not in lowered:
            missing.append(
                f"{rel}: missing genre 'reflective diary' / 'reflective_diary'. "
                "Document all three valid genres (essay, report, reflective diary)."
            )
    assert not missing, "\n".join(missing)


def test_readme_and_architecture_cover_dsh_1click_and_setup() -> None:
    """README and ARCHITECTURE cover DeepSeek Harness 1-click install, setup guide, and OA links."""
    readme = _read("README.md")
    for token in ("dsh-essay-writer", "dsh-market-index.json", "docs/dsh-setup.md"):
        assert token in readme, f"README.md missing {token}"
    assert (ROOT / "docs/dsh-setup.md").is_file()

    architecture = _read("ARCHITECTURE.md")
    for token in ("launcher.mjs", "oa_links.py", "docs/dsh-setup.md"):
        assert token in architecture, f"ARCHITECTURE.md missing {token}"


def test_clarity_methodology_and_calibration_docs_match_live_rules() -> None:
    """Clarity methodology Appendix A.5 and calibration report match live stylometry_rules."""
    from essay_writer.domain.stylometry_rules import (
        MAX_AI_PARAGRAPH_WORDS,
        MAX_AI_SENTENCE_WORDS,
        MIN_PASSIVE_CLUSTER_LEN,
        POLISH_PRIORITY,
        STANDARD_PROFILE_METRICS,
    )

    m = STANDARD_PROFILE_METRICS
    methodology = _read("docs/verification-methodology.md")
    appendix_a5 = methodology.split("### A.5 Active Production Constants", 1)[1]
    for token in (
        f"mean = {m.sentence_len_mean:.1f}w",
        f"std = {m.sentence_len_std:.1f}",
        f"clause_depth = {m.clause_depth_mean:.2f}",
        f"nominalization = {m.nominalization_rate:.1f}%",
        f"passive = {round(m.passive_voice_ratio * 100)}%",
        f"long_words = {m.long_word_rate:.1f}%",
        f"MAX_AI_SENTENCE_WORDS = {MAX_AI_SENTENCE_WORDS}",
        f"max({MAX_AI_SENTENCE_WORDS}, round(mean * 1.8))",
        f"MAX_AI_PARAGRAPH_WORDS = {MAX_AI_PARAGRAPH_WORDS}",
        f"MIN_PASSIVE_CLUSTER_LEN = {MIN_PASSIVE_CLUSTER_LEN}",
        "stylometry-clause-overload",
        "stylometry-dense-prose-drift",
        "TRUE_CLAUSE_SUBORDINATORS",
    ):
        assert token in appendix_a5, f"docs/verification-methodology.md A.5 missing {token!r}"

    report = _read("docs/writing-clarity-calibration-report.md")
    for token in (
        f"mean = {m.sentence_len_mean:.1f}",
        f"std = {m.sentence_len_std:.1f}",
        f"max({MAX_AI_SENTENCE_WORDS}, round(profile.sentence_len_mean * 1.8))",
        "stylometry-clause-overload",
        "stylometry-uniform-cadence",
        "TRUE_CLAUSE_SUBORDINATORS",
    ):
        assert token in report, f"docs/writing-clarity-calibration-report.md missing {token!r}"
    assert "monotone-cadence" not in report

    cited_codes = set(re.findall(r"\bstylometry-[a-z0-9-]+\b", report))
    assert cited_codes
    assert cited_codes <= set(POLISH_PRIORITY), sorted(cited_codes - set(POLISH_PRIORITY))
