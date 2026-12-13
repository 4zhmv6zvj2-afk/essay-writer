"""Layer 5. Stages call Grok Bot and Researcher. There is not a second dig."""

from essay_writer.diagnostics import health as diagnostics_health
from essay_writer.diagnostics.build_status import HEARTBEAT_SECONDS
from essay_writer.research.search import essay_dig
from essay_writer.server import HANDLERS
from essay_writer.shells import front_office_call
from essay_writer.specialists.grok_bot import sequence_delete_speech
from essay_writer.stages.next_step import confirm_line
from essay_writer.stages.stage_llm import advances_without_confirm, stage_uses_confirm_card
from essay_writer.tool_reply import invoke_tool
from essay_writer.word.essay_draft import deliver_bibliography, deliver_saved_sources
from essay_writer.workspace.setup_store import consensus_status


def test_stage_save_speech_comes_from_grok_bot():
    assert confirm_line("1", None).startswith(
        "Confirm to save your sentence for this stage and go to **Establish the focus**"
    )
    assert (
        confirm_line("10", None)
        == "Confirm to save your sentence for this stage. The tool does not submit."
    )
    assert callable(front_office_call) and callable(invoke_tool)
    assert "This deletes only" in sequence_delete_speech("MOD1004AA-2", computer=False)


def test_stored_sources_have_one_researcher_writer():
    assert HANDLERS["essay_search"] is essay_dig
    assert diagnostics_health.setup_store.consensus_status is consensus_status
    assert deliver_bibliography.__module__ == "essay_writer.word.essay_draft"
    assert deliver_saved_sources.__module__ == "essay_writer.word.essay_draft"


def test_held_runner_is_not_in_this_layer():
    assert advances_without_confirm("5") == "6"
    assert advances_without_confirm("1") is None
    assert stage_uses_confirm_card("5") is False
    assert stage_uses_confirm_card("1") is True
    assert HEARTBEAT_SECONDS == 90
    assert callable(front_office_call) and callable(invoke_tool)
