"""Generate ``docs/templates/bot.md`` and ``docs/workflow.md`` from live prompt & tool sources.

Zero imports from retired 10-stage modules. Run with ``--write`` to regenerate
and ``--check`` in CI to guard against drift.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from essay_writer.mcp.server_vnext import REVIEWER_TOOL_SPECS, WRITER_TOOL_SPECS
from essay_writer.prompt_loader import text

BOT = Path("docs/templates/bot.md")
BOT_SHELL = Path("tools/doc_templates/bot.md")
WORKFLOW = Path("docs/workflow.md")
WORKFLOW_SHELL = Path("tools/doc_templates/workflow.md")

BOT_BLOCKS = {
    "standing_heading": ("chat/chat.md", "standing_heading"),
    "stage_confirm_each": ("chat/confirm.md", "stage_confirm_each"),
    "stage7_after_answers": ("chat/confirm.md", "stage7_after_answers"),
    "stage9_own_words": ("chat/chat.md", "stage9_own_words"),
    "first_turn_card": ("chat/chat.md", "first_turn_card"),
    "opening_new": ("chat/chat.md", "opening_new"),
    "opening_continue": ("chat/chat.md", "opening_continue"),
    "opening_roll": ("chat/chat.md", "opening_roll"),
    "redirect_whole": ("chat/chat.md", "redirect_whole"),
    "redirect_order": ("chat/chat.md", "redirect_order"),
    "redirect_voice": ("chat/chat.md", "redirect_voice"),
    "redirect_close": ("chat/chat.md", "redirect_close"),
    "stage6_lead_in": ("chat/chat.md", "stage6_lead_in"),
    "stage7_line": ("chat/chat.md", "stage7_line"),
}


def render_workflow() -> str:
    shell = WORKFLOW_SHELL.read_text(encoding="utf-8")
    lines = [
        "| Tool | Seat | Purpose |",
        "| --- | --- | --- |",
    ]
    for spec in WRITER_TOOL_SPECS:
        desc = " ".join((spec.description or "").split())
        lines.append(f"| `{spec.name}` | Writer (`essay-writer`) | {desc} |")
    for spec in REVIEWER_TOOL_SPECS:
        desc = " ".join((spec.description or "").split())
        lines.append(
            f"| `{spec.name}` | Reviewer (`essay-writer --reviewer`, read-only inspect / verdict-only writes) | {desc} |"
        )
    return shell.replace("<!-- generated:vnext_tools -->", "\n".join(lines))


def render_bot() -> str:
    shell = BOT_SHELL.read_text(encoding="utf-8")
    for key, (relative, section) in BOT_BLOCKS.items():
        shell = shell.replace(f"<!-- generated:{key} -->", text(relative, section))
    return shell


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if not args.check and not args.write:
        parser.error("use --check or --write")

    bot_current = BOT.read_text(encoding="utf-8")
    bot_generated = render_bot()
    if args.write:
        if bot_generated != bot_current:
            BOT.write_text(bot_generated, encoding="utf-8", newline="\n")
    elif bot_generated != bot_current:
        print("docs/templates/bot.md is stale; run with --write", file=sys.stderr)
        return 1

    workflow_current = WORKFLOW.read_text(encoding="utf-8")
    workflow_generated = render_workflow()
    if args.write:
        if workflow_generated != workflow_current:
            WORKFLOW.write_text(workflow_generated, encoding="utf-8", newline="\n")
        print("wrote docs/templates/bot.md and docs/workflow.md")
        return 0
    if workflow_generated != workflow_current:
        print("docs/workflow.md is stale; run with --write", file=sys.stderr)
        return 1
    print("generated docs are current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
