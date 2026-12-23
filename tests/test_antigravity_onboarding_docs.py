"""Contract tests for the zero-GitHub Antigravity App onboarding docs."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/4zhmv6zvj2-afk/essay-writer"
LATEST_API_URL = "https://api.github.com/repos/4zhmv6zvj2-afk/essay-writer/releases/latest"
RELEASES_FEED_URL = "https://github.com/4zhmv6zvj2-afk/essay-writer/releases.atom"


def _section(text: str, heading: str, next_heading: str) -> str:
    start = text.index(heading)
    end = text.index(next_heading, start + len(heading))
    return text[start:end]


def test_student_quick_start_leads_with_zero_github_single_paste_prompt() -> None:
    doc = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    quick_start = _section(
        doc,
        "## Student Quick Start",
        "## Operator Instructions (For Antigravity)",
    )

    prompts = re.findall(r"(?m)^> (.+)$", quick_start)
    assert len(prompts) >= 2, "expected primary zero-GitHub prompt plus offline archive fallback"

    primary_prompt = prompts[0]
    assert REPO_URL in primary_prompt
    assert "Antigravity App" in primary_prompt
    assert "terminal" in primary_prompt.casefold()
    assert "attached release archive" not in primary_prompt.casefold()

    lead_text = quick_start[: quick_start.index(f"> {primary_prompt}")].casefold()
    assert "github releases" in lead_text
    assert ".tar.gz" in lead_text
    assert "terminal" in lead_text

    fallback_prompt = prompts[1]
    assert "attached release archive" in fallback_prompt.casefold()
    fallback_pos = quick_start.index(f"> {fallback_prompt}")
    primary_pos = quick_start.index(f"> {primary_prompt}")
    assert primary_pos < fallback_pos
    assert "essay_writer-<version>.tar.gz" in quick_start[primary_pos:fallback_pos]
    assert "release zip" in quick_start[primary_pos:fallback_pos].casefold()


def test_operator_instructions_fetch_verify_sha256_before_unpack_and_forbid_source_zip() -> None:
    doc = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    operator = _section(
        doc,
        "## Operator Instructions (For Antigravity)",
        "## Updating Essay Writer (Zero-Terminal)",
    )

    assert LATEST_API_URL in operator
    assert "public releases feed" in operator.casefold()
    assert RELEASES_FEED_URL in operator
    assert "essay_writer-<version>.tar.gz" in operator
    assert "SHA256SUMS" in operator

    # Must explicitly refuse GitHub's Source code (zip) archive.
    source_zip_lines = [line for line in operator.splitlines() if "Source code (zip)" in line]
    assert source_zip_lines, "expected explicit rule refusing GitHub's Source code (zip)"
    assert any(
        "never" in line.casefold() or "do not" in line.casefold() for line in source_zip_lines
    )

    # SHA-256 verification against SHA256SUMS must happen before unpacking and before attach.
    verify_match = re.search(
        r"SHA-256[^\n]*SHA256SUMS[^\n]*before unpacking",
        operator,
        re.IGNORECASE,
    )
    assert verify_match is not None, (
        "expected SHA-256 verification against SHA256SUMS before unpacking"
    )

    fetch_pos = operator.index(LATEST_API_URL)
    verify_pos = verify_match.start()
    xcode_pos = operator.index("Brand-New Mac No-Xcode-Popup Check")
    unpack_pos = operator.index("Unpack and Attach the Antigravity Plugin")
    attach_pos = operator.index("--attach-antigravity")
    assert fetch_pos < verify_pos < xcode_pos < unpack_pos < attach_pos


def test_operator_instructions_reload_antigravity_after_attach_and_streamline_step_4() -> None:
    doc = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    step3 = _section(
        doc,
        "### 3. Unpack and Attach the Antigravity Plugin",
        "### 4. Shared Folders and Optional Search Keys",
    )
    step3_lower = step3.casefold()
    attach_pos = step3.rindex("--attach-antigravity")
    reload_pos = step3_lower.index("quit and reopen antigravity")
    assert attach_pos < reload_pos
    assert "toggle `[Essay Writer](customization://essay-writer)`" in step3
    assert "start a new chat" in step3_lower
    assert "mcp server loads" in step3_lower
    assert "without ever skipping confirm" not in step3_lower
    assert 'essay_research(action="approve_plan")' in step3
    assert 'essay_compile(action="approve_draft")' in step3
    assert 'essay_project(action="list", view="continue")' in step3
    assert 'essay_system(action="health")' in step3
    assert 'essay_project(action="resume", essay_id=' in step3
    assert "download leftovers first" in step3_lower
    assert 'essay_research(action="download_remaining")' in step3

    step4 = _section(
        doc,
        "### 4. Shared Folders and Optional Search Keys",
        "## Updating Essay Writer (Zero-Terminal)",
    )
    step4_lower = step4.casefold()
    assert "quick start" in step4_lower
    assert "openalex-only" in step4_lower
    assert "acknowledge_skipped_searches=true" in step4
    assert "initial setup confirmation" in step4_lower
    assert "right before phase 3 drafting" in step4_lower
    assert "whenever the student asks" in step4_lower
    assert "lightweight" in step4_lower


def test_readme_antigravity_section_has_copy_ready_zero_github_prompt() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "**Antigravity App (Mac)**" not in readme
    assert "**Antigravity App (Windows)**" not in readme
    quick_start = _section(
        readme,
        "**Antigravity App**",
        "**DeepSeek Harness**",
    )
    under_hood = _section(
        readme,
        "## Under the hood (operators, security reviewers, and developers)",
        "## Manual setup and updates",
    )

    assert "docs/antigravity-setup.md" in quick_start
    assert "--attach-antigravity" in under_hood
    assert "~/.essay-writer/setup.json" in under_hood
    assert "~/Documents/Essay Bot" in under_hood
    assert 'essay_project(action="export" | "import")' in under_hood

    blocks = re.findall(r"```text\n(.*?)\n```", quick_start, flags=re.DOTALL)
    assert len(blocks) == 1, (
        "expected a single OS-agnostic copy-ready ```text prompt block in README.md"
    )
    prompt = blocks[0]
    assert REPO_URL in prompt
    assert "Antigravity App" in prompt
    assert "terminal" in prompt.casefold()
    assert "attached release archive" not in prompt.casefold()


def test_decision_reranker_setup_doc_links_traps_and_skill_pointer() -> None:
    guide_path = REPO / "docs" / "decision-reranker-setup.md"
    assert guide_path.is_file(), "expected docs/decision-reranker-setup.md"
    guide = guide_path.read_text(encoding="utf-8")
    lowered = guide.casefold()

    for required in (
        "gemini-decision-2",
        "microsoft/microsoft-decision-1.1",
        "developers.google.com/program/my-benefits",
        "aistudio.google.com/docs/available-regions",
        "aiplatform.googleapis.com",
        "agent platform api",
        "vision api",
        "service-account",
        "authorized_user",
        "cloud.google.com/sdk/docs/install",
        "$5",
        "essay-writer --set-keys",
        "essay-writer --test-keys",
        "essay-writer --clear-key",
        "essay-writer --set-provider",
        "essay_writer_decision_rerank",
        "essay_writer_decision_model",
        "essay_writer_decision_provider",
        "switch providers without deleting keys",
        "linux",
        "windows",
    ):
        assert required in lowered, f"missing {required!r} in docs/decision-reranker-setup.md"

    # Keep docs plan-neutral and region-neutral (no Hong Kong / HK or specific consumer tier names).
    assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", guide, re.IGNORECASE)
    antigravity_doc = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    decision_lines = [
        line
        for line in antigravity_doc.splitlines()
        if "decision-reranker-setup.md" in line or "Decision Reranker" in line
    ]
    assert decision_lines
    for line in decision_lines:
        assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", line, re.IGNORECASE), line

    # Never recommend curl | bash anywhere in the onboarding docs or skill.
    pipe_shell_re = re.compile(r"\bcurl\b[^\n|]*\|\s*(?:ba)?sh\b", re.IGNORECASE)
    for rel in (
        "docs/decision-reranker-setup.md",
        "docs/antigravity-setup.md",
        "tools/doc_templates/workflow.md",
        "docs/workflow.md",
        "src/essay_writer/prompts/vnext/antigravity_skill.md",
    ):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert not pipe_shell_re.search(text), f"forbidden curl-to-shell pattern in {rel}"

    # Linked cleanly from workflow template, generated workflow, antigravity setup, and skill.
    for rel in (
        "tools/doc_templates/workflow.md",
        "docs/workflow.md",
        "docs/antigravity-setup.md",
        "src/essay_writer/prompts/vnext/antigravity_skill.md",
    ):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "docs/decision-reranker-setup.md" in text, rel

    skill = (REPO / "src/essay_writer/prompts/vnext/antigravity_skill.md").read_text(
        encoding="utf-8"
    )
    assert "essay-writer --set-keys" in skill
    assert "essay-writer --test-keys" in skill
    assert "essay-writer --clear-key" in skill
    assert "essay-writer --set-provider" in skill
    assert "smarter paper filtering" in skill.casefold()


def test_decision_reranker_skill_and_guide_hardening_details() -> None:
    installed_bin = "~/Library/Application Support/EssayWriter/install/.venv/bin/essay-writer"
    installed_doc = (
        "~/Library/Application Support/EssayWriter/install/docs/decision-reranker-setup.md"
    )

    skill = (REPO / "src/essay_writer/prompts/vnext/antigravity_skill.md").read_text(
        encoding="utf-8"
    )
    decision_lines = [
        line for line in skill.splitlines() if "Optional smarter paper filtering" in line
    ]
    assert len(decision_lines) == 1
    decision_line = decision_lines[0]
    for required in (
        "docs/decision-reranker-setup.md",
        installed_doc,
        installed_bin,
        "essay-writer --set-keys --key <google_cloud|gemini|typesafe|openrouter>",
        "essay-writer --test-keys --key <",
        "essay-writer --clear-key <google_cloud|gemini|typesafe|openrouter>",
        "essay-writer --set-provider <google_cloud|gemini|typesafe|openrouter|local|auto>",
        "gcloud auth application-default login",
        "gcloud auth application-default set-quota-project",
    ):
        assert required in decision_line, f"missing {required!r} in antigravity_skill.md line 20"
    assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", decision_line, re.IGNORECASE)

    guide = (REPO / "docs" / "decision-reranker-setup.md").read_text(encoding="utf-8")
    assert installed_bin in guide
    assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", guide, re.IGNORECASE)

    switch_section = _section(
        guide,
        "## Switch Providers Without Deleting Keys",
        "## Checking Status, Turning Off, or Clearing Saved Keys",
    )
    assert "globally" in switch_section.casefold()
    assert "--set-provider auto" in switch_section
    assert 'essay_system(action="health")' in switch_section
    assert "essay-writer --health" in switch_section

    status_section = _section(
        guide,
        "## Checking Status, Turning Off, or Clearing Saved Keys",
        "## Troubleshooting & Health Codes",
    )
    assert "pin" in status_section.casefold()
    assert "local" in status_section.casefold()

    troubleshoot_section = _section(
        guide,
        "## Troubleshooting & Health Codes",
        "## Linux and Windows (Non-macOS Environment Variables)",
    )
    for code in (
        "adc_missing",
        "adc_ready: false",
        "adc_present: false",
        "adc_authorized_user: false",
        'status: "error"',
        "~/.config/gcloud/application_default_credentials.json",
        "CLOUDSDK_CONFIG",
        "gcloud auth application-default revoke",
        "essay-writer --test-keys --key google_cloud",
        "unauthorized",
        "auth_failed",
        "HTTP 401",
        "HTTP 403",
        "forbidden_policy",
        "ESSAY_WRITER_DECISION_RERANK=0",
        "ESSAY_WRITER_DECISION_PROVIDER",
    ):
        assert code in troubleshoot_section, f"missing {code!r} in Troubleshooting & Health Codes"

    linux_win_section = guide[
        guide.index("## Linux and Windows (Non-macOS Environment Variables)") :
    ]
    assert '"env"' in linux_win_section
    assert "YOUR_OPENROUTER_API_KEY" in linux_win_section
    assert "YOUR_PROJECT_ID" in linux_win_section
    assert "never paste" in linux_win_section.casefold()
    assert "restart or reload" in linux_win_section.casefold()
    assert 'essay_system(action="health")' in linux_win_section
    assert "essay-writer --health" in linux_win_section
    assert "essay-writer --test-keys" in linux_win_section
    assert "setup.secrets.json" in linux_win_section


def test_antigravity_skill_documents_parallel_pdf_screening_and_body_section_drafting() -> None:
    skill = (
        REPO / "src" / "essay_writer" / "prompts" / "vnext" / "antigravity_skill.md"
    ).read_text(encoding="utf-8")
    phase2 = _section(
        skill,
        "### Phase 2 — Evidence & Non-Templated Plan (`essay_research`)",
        "### Phase 3 — Micro Writing Sheet & Fresh-Context Section Drafting (`essay_draft`)",
    )
    phase2_low = phase2.casefold()
    assert "parallel" in phase2_low
    assert "flash_lite" in phase2
    assert "flash" in phase2
    assert "subagent" in phase2_low
    assert "without naming any model to the student" in phase2_low

    phase3 = _section(
        skill,
        "### Phase 3 — Micro Writing Sheet & Fresh-Context Section Drafting (`essay_draft`)",
        "### Phase 4 — Isolated Independent Review (`essay_review`)",
    )
    phase3_low = phase3.casefold()
    assert 'model="inherit"' in phase3_low
    assert "zero hardcoded model codenames" in phase3_low
    assert "body sections in parallel" in phase3_low
    assert 'essay_draft(action="next_section", section_id=...)' in phase3
    assert 'essay_draft(action="commit_section")' in phase3
    assert "concurrent write races" in phase3_low
    assert "introduction and conclusion" in phase3_low


def test_antigravity_skill_calm_fallback_notices_zero_terminal() -> None:
    skill = (
        REPO / "src" / "essay_writer" / "prompts" / "vnext" / "antigravity_skill.md"
    ).read_text(encoding="utf-8")
    low = skill.casefold()
    assert "calm fallback notices" in low
    assert "decision_fallback" in skill
    assert "backup_used" in skill
    assert "fallback_to_local" in skill
    assert "stay completely silent" in low
    assert "1–2 calm sentences in the student's language" in low
    assert "ask_question" in skill
    assert "essay-writer --set-keys --key" in skill
    assert "essay-writer --clear-key" in skill
    assert "essay-writer --set-provider local" in skill
    assert "gcloud auth application-default login" in skill
    assert "never ask the student to open terminal" in low
    # Keep plan-tier terms banned across the entire skill and keep regional
    # wording out of the setup/reranker/fallback section (while allowing the
    # zh-HK BCP-47 code and Hong Kong Cantonese chat-language guidance above).
    maintenance = _section(
        skill,
        "### Zero-Terminal Maintenance and First-Time Setup (`essay_system`)",
        "### Seamless Resume, Uploads, and Phase 1 — Brief & Voice",
    )
    assert not re.search(r"\b(?:pro|ultra)\b", skill, re.IGNORECASE)
    assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", maintenance, re.IGNORECASE)


def test_windows_support_classifiers_and_public_docs_are_consistent() -> None:
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    classifiers = pyproject["classifiers"]
    assert "Operating System :: POSIX" in classifiers
    assert "Operating System :: Microsoft :: Windows" in classifiers

    stale_phrases = ("windows is not supported", "native windows is not supported")
    for rel in (
        "README.md",
        "docs/antigravity-setup.md",
        "docs/dsh-setup.md",
        "docs/decision-reranker-setup.md",
        "src/essay_writer/FIRST-RUN.txt",
        "SECURITY.md",
        "THREAT-MODEL.md",
        "ARCHITECTURE.md",
        "docs/operator-log.md",
        "docs/runbook.md",
    ):
        text = (REPO / rel).read_text(encoding="utf-8").casefold()
        for phrase in stale_phrases:
            assert phrase not in text, f"stale phrase {phrase!r} in {rel}"

    threat_model = (REPO / "THREAT-MODEL.md").read_text(encoding="utf-8")
    threat_model_low = threat_model.casefold()
    assert "keys_dialog_win.py" in threat_model
    assert "windows-latest" in threat_model
    assert "physical windows desktop" in threat_model_low
    assert "click-through" in threat_model_low
    assert "desktop click-through" in (REPO / "README.md").read_text(encoding="utf-8").casefold()
    assert (
        "desktop click-through"
        in (REPO / "docs" / "dsh-setup.md").read_text(encoding="utf-8").casefold()
    )
    for rel in ("THREAT-MODEL.md", "SECURITY.md"):
        lowered = (REPO / rel).read_text(encoding="utf-8").casefold()
        assert "fat32" in lowered and "exfat" in lowered, rel
