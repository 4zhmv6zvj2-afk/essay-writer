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
    """The student tour names the stages, the stage 5 save, and only real folders."""
    student = " ".join(
        _read("README.md").split("## Using Essay Bot (students)", 1)[1].split("## ", 1)[0].split()
    )
    assert "docs/workflow.md" in student
    assert "docs/academic-writing-helpers.md" in student
    assert "docs/GLOSSARY.md" not in student
    assert "The first full draft is saved when it is written, then shown." in student
    assert "Finish the Word file" in student
    assert "Write an essay plan" in student
    assert "Write a report plan" in student
    assert "Write a diary plan" in student
    assert "does not invent a Documents path" in student
    assert "Documents/Essay Bot/<module>/<essay id>/" in student
    assert "Documents/<module>-10/" in student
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
        "FIRST-RUN.txt",
    ):
        assert (ROOT / name).is_file(), name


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
        "FIRST-RUN.txt",
        "src/essay_writer/FIRST-RUN.txt",
        "README.md",
        "tools/doc_templates/workflow.md",
        "docs/workflow.md",
        "tools/doc_templates/bot.md",
        "docs/templates/bot.md",
        "docs/templates/mid-status.md",
        "src/essay_writer/runtime/mid-status.md",
        "src/essay_writer/prompts/status/working.md",
        "src/essay_writer/prompts/install/operator.md",
        "src/essay_writer/prompts/chat/briefing.md",
        "SECURITY.md",
        ".cursor/skills/verify-essay-writer/SKILL.md",
    )
    for rel in targets:
        text = _read(rel)
        assert "https://cursor.com/install" not in text, rel
        assert "agent login" not in text, rel
        assert "mid_office_shell" not in text, rel

    first_run = _read("FIRST-RUN.txt")
    assert first_run == _read("src/essay_writer/FIRST-RUN.txt")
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

    for rel in ("FIRST-RUN.txt", "src/essay_writer/FIRST-RUN.txt", "README.md", "SECURITY.md"):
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
    assert "grok --model" in workflow
    assert "--effort" in workflow
    assert "cursor_stage_launch" not in workflow
    assert "agent --model" not in workflow

    architecture = _read("ARCHITECTURE.md")
    assert "`stages/stage_launch.py`" in architecture
    collapsed_arch = " ".join(architecture.split())
    assert "Grok Build installer" in collapsed_arch
    assert "Grok Build config attach" in collapsed_arch
    assert "Cursor installer" not in collapsed_arch
    assert "Cursor/Grok config attach" not in collapsed_arch

    mid_status = _read("docs/templates/mid-status.md")
    assert mid_status == _read("src/essay_writer/runtime/mid-status.md")
    assert "Cursor CLI or Grok Build" not in mid_status

    skill = _read(".cursor/skills/verify-essay-writer/SKILL.md")
    assert "The Build shell mounts" in skill
    assert "Cursor and the Build shell" not in skill
    assert ".cursor/mcp.json" not in skill

    features_readme = _read(".cursor/skills/verify-essay-writer/features/README.md")
    assert "Cursor and the Build shell" not in features_readme
    assert "Cursor" not in features_readme

    assert not (ROOT / "features" / "README.md").exists()
    assert not (ROOT / "features" / "stage-10-word.md").exists()


def test_short_cite_docs_and_stage6_prompt_match_stage_save() -> None:
    """Workflow docs and the stage 6 prompt match stage-save behavior."""
    for rel in ("tools/doc_templates/workflow.md", "docs/workflow.md"):
        text = _read(rel)
        assert "each later save cuts a cited point" not in text, rel
        assert "may be lifted" not in text, rel
        assert "word-band stretch" not in text, rel
        assert "Each woven cite stays to one or two sentences." not in text, rel
        assert "With no student outline the earlier path is unchanged." not in text, rel
        assert (
            "A stage save keeps the student's sentences, does not shorten a cited stretch, "
            "and does not store a shorten limit."
        ) in text, rel
        assert (
            "A revision of a proposed draft still shortens a cited stretch when the student asks, "
            "keeps that limit at `Essay-writer/<module>/versions/<n>/short-cites.json`, "
            "cuts a sentence only when every paper it cites is still cited in the sentences "
            "that stay, leaves quoted text uncut, and the reply says how many stretches "
            "were cut."
        ) in text, rel
        assert (
            "Its headings keep the student's order, and a section the outline does not name "
            "is reported rather than dropped."
        ) in text, rel
        assert (
            "The Word file keeps the submitted sentences: it does not shorten a cited stretch, "
            "does not lift a section from the brief, and does not stretch the body, "
            "including when the student supplied no outline."
        ) in text, rel

    for rel in ("src/essay_writer/prompts/stages/06.md", "docs/academic-writing-helpers.md"):
        text = _read(rel)
        assert "answered on this save" not in text, rel
        assert (
            "When the student supplied an outline or base prose, the structure stays theirs, "
            "and this save keeps those sentences and does not shorten a cited stretch."
        ) in text, rel

    contract = _read("docs/model-contract.md")
    assert "cite_look" not in contract
    assert "On a revision of a proposed draft" in contract
    assert "stage saves and Word output keep submitted sentences untouched" in contract


def test_readme_reports_27_tools_antigravity_and_handoff() -> None:
    """README reports 27 writer tools, links Antigravity setup, and documents handoff, voice profile, and writing sheet."""
    readme = _read("README.md")
    assert "27 tools" in readme
    assert "25 tools" not in readme
    assert "24 tools" not in readme
    assert "docs/antigravity-setup.md" in readme
    assert (ROOT / "docs/antigravity-setup.md").is_file()
    assert "essay_handoff" in readme
    assert "essay_voice_profile" in readme
    assert "essay_writing_sheet" in readme


def test_workflow_docs_cover_handoff_and_antigravity() -> None:
    """Workflow template and generated doc cover essay_handoff and Antigravity App."""
    for rel in ("tools/doc_templates/workflow.md", "docs/workflow.md"):
        text = _read(rel)
        assert "essay_handoff" in text, rel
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


def test_architecture_docs_keep_gather_floor_download_filter_and_next_step() -> None:
    """ARCHITECTURE keeps the gather-floor rule, download-set filter, and write_stage_next."""
    arch = " ".join(_read("ARCHITECTURE.md").split())
    lowered = arch.casefold()
    assert "write_stage_next" in arch
    assert "min_sources.py" in arch
    assert "gather floor" in lowered
    assert "eight works per 1,000 words" in lowered
    assert "rounded up" in lowered
    assert "papers_to_download.py" in arch
    assert "saved plan" in lowered
    assert "do not fit the" in lowered


def test_antigravity_docs_describe_on_demand_skill_and_ux_rules() -> None:
    """Antigravity docs describe skills/essay-writer/SKILL.md, legacy cleanup, and UX speed rules."""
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

    for name, content in (
        ("docs/antigravity-setup.md", setup_doc),
        ("ARCHITECTURE.md", arch_doc),
    ):
        assert "(Recommended)" in content, name
        assert "flash" in content.casefold(), name
        assert "stage 6" in content.casefold() and "stage 9" in content.casefold(), name
        assert "inherit" in content.casefold(), name


def test_threat_model_records_n9_plugin_ux_tradeoff() -> None:
    threat_model = (ROOT / "THREAT-MODEL.md").read_text(encoding="utf-8")
    assert "- N9 " in threat_model
    assert "essay-reviewer" in threat_model


def test_workflow_stage6_vs_stage9_top_band_mid_status_and_tools_schema() -> None:
    """Workflow docs, mid-status, and tools.json agree with live stage/schema behavior."""
    import json

    for rel in ("tools/doc_templates/workflow.md", "docs/workflow.md"):
        wf = _read(rel)
        stage6_line = next(line for line in wf.splitlines() if "**Stage 6 review:**" in line)
        stage9_line = next(line for line in wf.splitlines() if "**Stage 9 review:**" in line)
        assert "does not mark top-band mark-scheme rows" in stage6_line, rel
        assert "Stage 9 marks that row at the top band" in stage9_line, rel
        assert "omitting `critical_reviews` when Stage 4b notes are already saved on disk" in wf, (
            rel
        )

    mid_status = _read("src/essay_writer/runtime/mid-status.md")
    assert mid_status == _read("docs/templates/mid-status.md")
    draft_section = mid_status.split("## draft", 1)[1].split("## quality", 1)[0]
    assert "Open the Confirm card" not in draft_section

    tools_data = json.loads(_read("src/essay_writer/prompts/chat/tools.json"))
    by_tool = {entry["tool"]: entry for entry in tools_data}
    render_word = by_tool["essay_draft_render_word"]
    assert "stage" in render_word["requires"]
    assert "stage" not in render_word.get("optional", [])

    voice_desc = by_tool["essay_voice_profile"]["description"]
    for token in ("mode", "preset", "sample", "esl_plain", "standard"):
        assert token in voice_desc, token

    sheet_desc = by_tool["essay_writing_sheet"]["description"]
    for token in ("create", "title", "sections", "heading"):
        assert token in sheet_desc, token
