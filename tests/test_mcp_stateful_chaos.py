"""Hypothesis RuleBasedStateMachine chaos tests through the public MCP front door."""

from __future__ import annotations

import functools
import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from essay_writer.engine.sequence_eval import load_sequence_snapshot
from essay_writer.mcp.server_vnext import (
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
)
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import (
    module_code,
    sequence_dir,
    sequence_number,
    workspace_root,
)

_CHAT_CAPS: dict[str, Any] = {}
_ELICIT_CAPS: dict[str, Any] = {"elicitation": {"form": {}}}
_CHAT_FALLBACK_DIR = ".pending-chat-fallback"
_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
_SECTIONS: tuple[tuple[str, str], ...] = (
    ("sec-intro", "Introduction"),
    ("sec-analysis", "Equity Analysis"),
    ("sec-conclusion", "Conclusion"),
)
_BODIES: dict[str, tuple[str, str]] = {
    "sec-intro": (
        "City road charges cut peak car queues fast after launch [@S1, p. 12]. "
        "Drivers in central zones shifted away from rush-hour trips within months.",
        "City road charges cut peak car queues fast in central districts [@S1, p. 12]. "
        "Commuters adjusted schedules across inner streets during morning rush hours.",
    ),
    "sec-analysis": (
        "The policy makes rural shift workers pay more when bus lines stay scarce [@S2, p. 5]. "
        "Households living outside rail corridors absorb a larger share of daily travel costs.",
        "Rural shift workers still pay more when early bus lines stay scarce [@S2, p. 5]. "
        "Limited transit coverage leaves outer households carrying steeper daily travel expenses.",
    ),
    "sec-conclusion": (
        "Reinvesting toll income into rural buses makes the road charge fairer [@S1, p. 14; @S2, p. 6]. "
        "Clear revenue ring-fencing keeps emission cuts intact while easing pressure on outer workers.",
        "Reinvesting toll income into rural buses makes the road charge fairer overall [@S1, p. 14; @S2, p. 6]. "
        "Pairing inner charges with targeted outer transit discounts balances both policy goals.",
    ),
}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seq_folder(seq_id: str) -> Path:
    mod = module_code(seq_id)
    num = sequence_number(seq_id)
    assert num is not None
    return sequence_dir(mod, num)


def _db_path(seq_id: str) -> Path:
    return _seq_folder(seq_id) / SEQUENCE_DB_NAME


def _fallback_marker_path(tx_id: str) -> Path:
    return workspace_root() / _CHAT_FALLBACK_DIR / f"{tx_id}.json"


@functools.lru_cache(maxsize=1)
def _cached_pdf_blobs() -> tuple[bytes, bytes]:
    smith = make_standard_pdf(
        [
            [
                "12",
                "Urban Congestion Pricing in Practice",
                "Peak traffic dropped by 18 percent.",
            ],
            ["13", "Bus lane travel times improved across all monitored corridors."],
            ["14", "Dedicated cordon receipts funded regional bus expansion."],
        ]
    )
    jones = make_standard_pdf(
        [
            ["4", "Rural Commuter Equity Impacts", "Household survey across outer districts."],
            ["5", "Rural shift workers lacked viable early-morning bus alternatives."],
            ["6", "Targeted fare discounts reduced commuter cost burdens."],
        ]
    )
    return smith, jones


def _plant_pdfs(folder: Path) -> None:
    sources = folder / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    smith_pdf, jones_pdf = _cached_pdf_blobs()
    (sources / "smith-2023.pdf").write_bytes(smith_pdf)
    (sources / "jones-2024.pdf").write_bytes(jones_pdf)


def _contract_args(seq_id: str, variant: int) -> dict[str, Any]:
    question = (
        "Does urban congestion pricing reduce emissions without harming rural commuters?"
        if variant == 0
        else "How do urban congestion charges balance emission cuts and rural commuter equity?"
    )
    return {
        "action": "save_contract",
        "essay_id": seq_id,
        "question": question,
        "genre": "essay",
        "referencing_style": "harvard_ctr",
        "min_words": 40,
        "max_words": 2500,
        "target_words": 2000,
        "gather_floor": 2,
        "required_headings": ["Introduction", "Equity Analysis", "Conclusion"],
        "rubric_criteria": [
            {
                "criterion": "Critical synthesis",
                "weight_percent": 50.0,
                "top_band_description": "Integrates empirical studies clearly.",
            },
            {
                "criterion": "Evidence & referencing",
                "weight_percent": 50.0,
                "top_band_description": "Accurate Harvard citations with pages.",
            },
        ],
    }


def _evidence_args(seq_id: str, variant: int) -> dict[str, Any]:
    tag = "" if variant == 0 else " (rev)"
    return {
        "action": "save_evidence",
        "essay_id": seq_id,
        "records": [
            {
                "source_id": "S1",
                "title": "Urban Congestion Pricing in Practice",
                "authors": ["Smith, A."],
                "year": "2023",
                "doi": "10.1000/example.s1",
                "locator": "sources/smith-2023.pdf",
                "printed_pages": ["12", "13", "14"],
                "quotes": ["Peak traffic dropped by 18 percent."],
                "key_findings": [f"Peak car trips fell 18 percent{tag}."],
                "journal": "Transport Policy",
                "volume": "128",
                "issue": "2",
                "pages": "12-14",
            },
            {
                "source_id": "S2",
                "title": "Rural Commuter Equity Impacts",
                "authors": ["Jones, B.", "Lee, C."],
                "year": "2024",
                "doi": "10.1000/example.s2",
                "locator": "sources/jones-2024.pdf",
                "printed_pages": ["4", "5", "6"],
                "quotes": ["Rural shift workers lacked viable early-morning bus alternatives."],
                "key_findings": [f"Outer commuters paid a higher share{tag}."],
                "journal": "Journal of Transport Geography",
                "volume": "114",
                "issue": "1",
                "pages": "4-6",
            },
        ],
    }


def _claim_graph_args(seq_id: str, variant: int, *, revision_tag: str = "") -> dict[str, Any]:
    thesis = (
        "Cordon tolls cut traffic, while rural transit rebates protect equity."
        if variant == 0
        else "Ring-fenced cordon revenue balances peak cuts with rural equity."
    )
    thesis = f"{thesis}{revision_tag}"
    return {
        "action": "save_claim_graph",
        "essay_id": seq_id,
        "thesis_or_purpose": thesis,
        "nodes": [
            {
                "claim_id": "c1",
                "section_id": "sec-intro",
                "claim_text": "Tolls lower peak volume.",
                "rhetorical_move": "argument",
                "evidence_refs": [{"source_id": "S1", "page": "12"}],
            },
            {
                "claim_id": "c2",
                "section_id": "sec-analysis",
                "claim_text": "Outer commuters face costs.",
                "rhetorical_move": "counter_evidence",
                "evidence_refs": [{"source_id": "S2", "page": "5"}],
            },
            {
                "claim_id": "c3",
                "section_id": "sec-conclusion",
                "claim_text": "Rebates balance both goals.",
                "rhetorical_move": "synthesis",
                "evidence_refs": [
                    {"source_id": "S1", "page": "14"},
                    {"source_id": "S2", "page": "6"},
                ],
            },
        ],
    }


def _data(res: Any) -> Mapping[str, Any]:
    sc = res.structured_content
    if not isinstance(sc, Mapping):
        return {}
    raw = sc.get("data")
    return raw if isinstance(raw, Mapping) else {}


def _error_code(res: Any) -> str:
    sc = res.structured_content
    if not isinstance(sc, Mapping):
        return ""
    return str(sc.get("error_code") or "")


class _FailingElicitationSession:
    async def elicit_form(self, **_kwargs: Any) -> Any:
        raise RuntimeError("popup unavailable")


class _MCPChaosMachine(RuleBasedStateMachine):
    _base_tmp: Path
    _run_counter: int = 0

    def __init__(self) -> None:
        super().__init__()
        type(self)._run_counter += 1
        self._run_dir = self._base_tmp / f"run-{self._run_counter}"
        self._ws_root = self._run_dir / "ws"
        self._home_dir = self._run_dir / "home"
        self._cfg_dir = self._run_dir / "config"
        self._ws_root.mkdir(parents=True, exist_ok=True)
        self._home_dir.mkdir(parents=True, exist_ok=True)
        self._cfg_dir.mkdir(parents=True, exist_ok=True)

        self._env_backup: dict[str, str | None] = {}
        env_updates = {
            "HOME": str(self._home_dir),
            "USERPROFILE": str(self._home_dir),
            "ESSAY_WRITER_ROOT": str(self._ws_root),
            "ESSAY_WRITER_CONFIG_HOME": str(self._cfg_dir),
            "CLOUDSDK_CONFIG": str(self._home_dir / ".config" / "gcloud"),
            "ESSAY_WRITER_RESOLVERS": "off",
        }
        for key, val in env_updates.items():
            self._env_backup[key] = os.environ.get(key)
            os.environ[key] = val

        self._mod_seq = 0
        self._mutation_seq = 0
        self.sequences: dict[str, str] = {}
        self.archived_modules: set[str] = set()
        self.frozen_db_digests: dict[str, str] = {}
        self.compiled_versions: set[str] = set()
        self.superseded_versions: set[str] = set()
        self.staged_txs: dict[str, dict[str, Any]] = {}
        self.resolved_txs: set[str] = set()
        self.backups: dict[str, list[str]] = {}
        self.plan_variants: dict[str, int] = {}
        self.draft_variants: dict[str, int] = {}
        self.active_seq: str | None = None

    def teardown(self) -> None:
        for key, old in self._env_backup.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        super().teardown()

    def _is_archived_seq(self, seq_id: str) -> bool:
        mod = self.sequences.get(seq_id) or module_code(seq_id)
        if mod in self.archived_modules:
            return True
        return seq_id in self.compiled_versions or seq_id in self.superseded_versions

    def _writable_seqs(self) -> list[str]:
        return [sid for sid in self.sequences if not self._is_archived_seq(sid)]

    def _archived_seqs(self) -> list[str]:
        return [sid for sid in self.sequences if self._is_archived_seq(sid)]

    def _caps(self, elicit: bool) -> dict[str, Any]:
        return _ELICIT_CAPS if elicit else _CHAT_CAPS

    def _freeze_digest(self, seq_id: str) -> None:
        path = _db_path(seq_id)
        if path.is_file():
            self.frozen_db_digests.setdefault(seq_id, _sha256_file(path))

    def _record_staged(
        self,
        res: Any,
        *,
        seq_id: str,
        kind: str,
        elicit: bool,
        fallback_forced: bool = False,
    ) -> str | None:
        if res.is_error:
            return None
        payload = _data(res)
        if payload.get("staged") is not True:
            return None
        tx_id = str(payload.get("tx_id") or "")
        if not tx_id:
            return None
        conf = payload.get("confirmation")
        mode = str(conf.get("mode") or "") if isinstance(conf, Mapping) else ""
        self.resolved_txs.discard(tx_id)
        self.staged_txs[tx_id] = {
            "essay_id": seq_id,
            "kind": kind,
            "elicit": elicit,
            "mode": mode,
            "fallback_forced": fallback_forced,
        }
        return tx_id

    def _seed_contract_and_research(self, seq_id: str, *, variant: int = 0) -> None:
        r_con = dispatch_writer_tool("essay_intake", _contract_args(seq_id, variant))
        assert r_con.is_error is False, r_con
        r_ev = dispatch_writer_tool("essay_research", _evidence_args(seq_id, variant))
        assert r_ev.is_error is False, r_ev
        r_cg = dispatch_writer_tool("essay_research", _claim_graph_args(seq_id, variant))
        assert r_cg.is_error is False, r_cg

    def _create_project(self) -> str:
        self._mod_seq += 1
        module = f"CHAOS{1000 + self._mod_seq}"
        res = dispatch_writer_tool("essay_project", {"action": "create", "module": module})
        assert res.is_error is False, res
        seq_id = str(res.structured_content["essay_id"])  # type: ignore[index]
        _plant_pdfs(_seq_folder(seq_id))
        self.sequences[seq_id] = module
        self.plan_variants[seq_id] = 0
        self.draft_variants[seq_id] = 0
        self.active_seq = seq_id
        self._seed_contract_and_research(seq_id, variant=0)
        return seq_id

    @rule()
    def create_project(self) -> None:
        if len(self.sequences) >= 3:
            return
        self._create_project()

    @rule(elicit=st.booleans(), use_async_fallback=st.booleans())
    @precondition(lambda self: bool(self._writable_seqs()))
    def stage_stop1_approve_plan(self, elicit: bool, use_async_fallback: bool) -> None:
        seq_id = self._writable_seqs()[0]
        args = {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True}
        if elicit and use_async_fallback:
            res = anyio.run(
                lambda: dispatch_writer_tool_async(
                    "essay_research",
                    args,
                    client_capabilities=_ELICIT_CAPS,
                    session=_FailingElicitationSession(),
                )
            )
            assert res.is_error is False, res
            assert _data(res).get("confirmation", {}).get("mode") == "chat_fallback"
            self._record_staged(
                res, seq_id=seq_id, kind="approve_plan", elicit=True, fallback_forced=True
            )
            return
        res = dispatch_writer_tool("essay_research", args, client_capabilities=self._caps(elicit))
        assert res.is_error is False, res
        self._record_staged(res, seq_id=seq_id, kind="approve_plan", elicit=elicit)

    @rule(elicit=st.booleans(), via_ui=st.booleans())
    @precondition(lambda self: bool(self._writable_seqs()))
    def stage_stop3_skip_sheet(self, elicit: bool, via_ui: bool) -> None:
        seq_id = self._writable_seqs()[0]
        if via_ui:
            res = dispatch_writer_tool(
                "essay_ui_writing_sheet",
                {"action": "skip", "essay_id": seq_id, "reason": "Student ready"},
                client_capabilities=self._caps(elicit),
            )
            if not res.is_error and _data(res).get("staged") is True:
                self._record_staged(res, seq_id=seq_id, kind="writing_sheet_skip", elicit=elicit)
            return
        res = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "writing_sheet_skip",
                "essay_id": seq_id,
                "reason": "Direct draft",
                "stage_preview": True,
            },
            client_capabilities=self._caps(elicit),
        )
        if not res.is_error:
            self._record_staged(res, seq_id=seq_id, kind="writing_sheet_skip", elicit=elicit)

    @rule()
    @precondition(lambda self: bool(self._writable_seqs()))
    def ui_writing_sheet_save(self) -> None:
        seq_id = self._writable_seqs()[0]
        ro = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
        if not ro.is_plan_approved():
            res = dispatch_writer_tool(
                "essay_ui_writing_sheet",
                {
                    "action": "save",
                    "essay_id": seq_id,
                    "notes": [{"section_id": "sec-intro", "text": "Rough student note."}],
                },
            )
            assert res.is_error is True
            return
        res = dispatch_writer_tool(
            "essay_ui_writing_sheet",
            {
                "action": "save",
                "essay_id": seq_id,
                "notes": [
                    {
                        "section_id": "sec-intro",
                        "text": "City charges cut peak traffic quickly [@S1, p. 12].",
                    }
                ],
            },
        )
        if res.is_error:
            assert _error_code(res) != ""

    @rule(data=st.data())
    @precondition(lambda self: bool(self._writable_seqs()))
    def draft_sections_or_mutate(self, data: st.DataObject) -> None:
        seq_id = data.draw(st.sampled_from(self._writable_seqs()))
        ro = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
        if not ro.is_plan_approved():
            r_ap = dispatch_writer_tool(
                "essay_research",
                {"action": "approve_plan", "essay_id": seq_id},
                client_capabilities=_CHAT_CAPS,
            )
            assert r_ap.is_error is False, r_ap
        if ro.get_writing_sheet_status() == "pending":
            r_sk = dispatch_writer_tool(
                "essay_draft",
                {"action": "writing_sheet_skip", "essay_id": seq_id},
                client_capabilities=_CHAT_CAPS,
            )
            assert r_sk.is_error is False, r_sk
        variant = self.draft_variants.get(seq_id, 0)
        for sec_id, heading in _SECTIONS:
            res = dispatch_writer_tool(
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": sec_id,
                    "heading": heading,
                    "body_markdown": _BODIES[sec_id][variant],
                },
            )
            assert res.is_error is False, res
        self.draft_variants[seq_id] = 1 - variant

    @rule(data=st.data())
    @precondition(lambda self: bool(self._writable_seqs()))
    def mutate_plan(self, data: st.DataObject) -> None:
        seq_id = data.draw(st.sampled_from(self._writable_seqs()))
        next_var = 1 - self.plan_variants.get(seq_id, 0)
        self.plan_variants[seq_id] = next_var
        res = dispatch_writer_tool("essay_research", _claim_graph_args(seq_id, next_var))
        assert res.is_error is False, res

    @rule(data=st.data(), mode=st.sampled_from(["edit_sentence", "save_section"]))
    @precondition(lambda self: bool(self._writable_seqs()))
    def ui_draft_mutate(self, data: st.DataObject, mode: str) -> None:
        seq_id = data.draw(st.sampled_from(self._writable_seqs()))
        state_res = dispatch_writer_tool(
            "essay_ui_draft_state", {"essay_id": seq_id, "section_id": "sec-intro"}
        )
        if state_res.is_error:
            return
        payload = _data(state_res)
        draft_version = str(payload.get("draft_version") or "")
        sections = payload.get("sections") or []
        if not draft_version or not sections:
            return
        if mode == "save_section":
            variant = self.draft_variants.get(seq_id, 0)
            res = dispatch_writer_tool(
                "essay_ui_draft_save_section",
                {
                    "essay_id": seq_id,
                    "section_id": "sec-intro",
                    "expected_ir_sha256": draft_version,
                    "markdown": _BODIES["sec-intro"][variant],
                },
            )
            assert res.is_error is False, res
            self.draft_variants[seq_id] = 1 - variant
            return
        first_para = sections[0].get("paragraphs") or []
        if not first_para:
            return
        sents = first_para[0].get("sentences") or []
        if not sents:
            return
        sent_id = str(sents[0].get("sentence_id") or "")
        if not sent_id:
            return
        res = dispatch_writer_tool(
            "essay_ui_draft_edit_sentence",
            {
                "essay_id": seq_id,
                "section_id": "sec-intro",
                "sentence_id": sent_id,
                "expected_ir_sha256": draft_version,
                "text": "City road charges cut peak car congestion quickly after launch.",
            },
        )
        if res.is_error:
            assert _error_code(res) != ""

    @rule(data=st.data(), elicit=st.booleans())
    @precondition(lambda self: bool(self._writable_seqs()))
    def review_and_stage_stop4(self, data: st.DataObject, elicit: bool) -> None:
        seq_id = data.draw(st.sampled_from(self._writable_seqs()))
        ro = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
        if ro.load_latest_manuscript() is None:
            return
        insp = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
        assert insp.is_error is False, insp
        insp_data = _data(insp)
        ir_sha = str(insp_data.get("ir_sha256") or "")
        can_pass = bool(insp_data.get("can_pass"))
        checklist = insp_data.get("review_context", {}).get("rubric_audit_checklist", ())
        rubric_rows = [
            {
                "criterion": str(item["criterion"]),
                "feedback": "Addressed qualitatively against the opened sources.",
            }
            for item in checklist
            if isinstance(item, Mapping) and item.get("criterion")
        ]
        claim_notes = [
            {
                "section_id": str(target["section_id"]),
                "sentence_id": str(target["sentence_id"]),
                "source_id": str(target["source_id"]),
                "essay_claim": "Cited claim reviewed in stateful test.",
                "source_says": "Checked against the opened source excerpt.",
                "severity": "supported",
            }
            for target in insp_data.get("required_disposition_targets", ())
            if isinstance(target, Mapping)
        ]
        verdict_res = dispatch_reviewer_tool(
            "essay_review",
            {
                "action": "record_verdict",
                "essay_id": seq_id,
                "ir_sha256": ir_sha,
                "passed": can_pass,
                "rubric_rows": rubric_rows,
                "claim_support_notes": claim_notes,
                "examiner_summary": "Qualitative assessment based on the verified sources.",
            },
        )
        assert verdict_res.is_error is False, verdict_res
        if not can_pass:
            return
        prev_res = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
        assert prev_res.is_error is False, prev_res
        ap_res = dispatch_writer_tool(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
            client_capabilities=self._caps(elicit),
        )
        ro_after = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
        snapshot = load_sequence_snapshot(ro_after)
        ms = snapshot.manuscript
        if snapshot.contract_reopen_required or (
            snapshot.contract is not None
            and snapshot.claim_graph is not None
            and not snapshot.plan_approved
        ):
            assert ap_res.is_error is True, ap_res
            assert _error_code(ap_res) == "plan-approval-required", ap_res
            return
        if (
            snapshot.drafting_reopen_required
            or (
                ms is not None
                and snapshot.contract is not None
                and ms.contract_sha256
                and ms.contract_sha256 != snapshot.contract.content_sha256()
            )
            or (
                ms is not None
                and snapshot.evidence is not None
                and ms.evidence_sha256
                and ms.evidence_sha256 != snapshot.evidence.catalog_sha256
            )
        ):
            assert ap_res.is_error is True, ap_res
            assert _error_code(ap_res) == "unreviewed-manuscript", ap_res
            return
        assert ap_res.is_error is False, ap_res
        self._record_staged(ap_res, seq_id=seq_id, kind="approve_draft", elicit=elicit)

    @rule(data=st.data())
    @precondition(lambda self: bool(self._writable_seqs()))
    def compile_if_ready(self, data: st.DataObject) -> None:
        seq_id = data.draw(st.sampled_from(self._writable_seqs()))
        res = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
        if res.is_error:
            return
        self.compiled_versions.add(seq_id)
        self._freeze_digest(seq_id)

    @rule(data=st.data(), decision=st.sampled_from(["confirm_action", "discard_action"]))
    @precondition(lambda self: bool(self.staged_txs))
    def resolve_staged(self, data: st.DataObject, decision: str) -> None:
        tx_id = data.draw(st.sampled_from(sorted(self.staged_txs)))
        info = self.staged_txs[tx_id]
        seq_id = info["essay_id"]
        elicit = bool(info["elicit"])
        mode = info["mode"]
        res = dispatch_writer_tool(
            "essay_draft",
            {"action": decision, "essay_id": seq_id, "tx_id": tx_id},
            client_capabilities=self._caps(elicit),
        )
        if decision == "confirm_action" and elicit and mode != "chat_fallback":
            assert res.is_error is True, res
            assert _error_code(res) == "elicitation-required"
            return
        self.staged_txs.pop(tx_id, None)
        self.resolved_txs.add(tx_id)
        if self._is_archived_seq(seq_id):
            assert res.is_error is True, res

    @rule(data=st.data())
    @precondition(lambda self: bool(self.staged_txs))
    def mutate_then_confirm_stale_tx(self, data: st.DataObject) -> None:
        tx_id = data.draw(st.sampled_from(sorted(self.staged_txs)))
        info = self.staged_txs[tx_id]
        seq_id = info["essay_id"]
        if self._is_archived_seq(seq_id) or info["kind"] not in {"approve_plan", "approve_draft"}:
            return
        if info["elicit"] and info["mode"] != "chat_fallback":
            return
        ro_before = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
        pending = ro_before.load_pending_tx(tx_id)
        if pending is None:
            return
        if info["kind"] == "approve_plan":
            bound_hash = str(pending.payload.get("plan_sha256") or "")
            self._mutation_seq += 1
            chosen_var = 1 - self.plan_variants.get(seq_id, 0)
            mut_res = dispatch_writer_tool(
                "essay_research",
                _claim_graph_args(seq_id, chosen_var, revision_tag=f" (rev {self._mutation_seq})"),
            )
            assert mut_res.is_error is False, mut_res
            current_hash = SequenceStore.open_readonly(
                seq_id, db_path=_db_path(seq_id)
            ).current_plan_sha256()
            assert bound_hash and current_hash != bound_hash
            self.plan_variants[seq_id] = chosen_var
        else:
            before_ms = ro_before.load_latest_manuscript()
            if before_ms is None or not ro_before.is_plan_approved():
                return
            bound_hash = str(pending.payload.get("ir_sha256") or pending.base_ir_sha256 or "")
            self._mutation_seq += 1
            chosen_var = 1 - self.draft_variants.get(seq_id, 0)
            mut_res = dispatch_writer_tool(
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-intro",
                    "heading": "Introduction",
                    "body_markdown": (
                        f"{_BODIES['sec-intro'][chosen_var]} Revision {self._mutation_seq}."
                    ),
                },
            )
            assert mut_res.is_error is False, mut_res
            after_ms = SequenceStore.open_readonly(
                seq_id, db_path=_db_path(seq_id)
            ).load_latest_manuscript()
            assert after_ms is not None and bound_hash and after_ms.ir_sha256 != bound_hash
            self.draft_variants[seq_id] = chosen_var
        res = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
            client_capabilities=self._caps(bool(info["elicit"])),
        )
        assert res.is_error is True, (
            f"Stale tx {tx_id} ({info['kind']}) unexpectedly succeeded: {res}"
        )
        self.staged_txs.pop(tx_id, None)
        self.resolved_txs.add(tx_id)

    @rule(data=st.data())
    @precondition(lambda self: bool(self._writable_seqs()))
    def reviewer_seat_and_stale_verdict_probes(self, data: st.DataObject) -> None:
        seq_id = data.draw(st.sampled_from(self._writable_seqs()))
        wrong_seat = dispatch_writer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
        assert wrong_seat.is_error is True
        assert _error_code(wrong_seat) == "reviewer-seat-required"

        ro = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
        if ro.load_latest_manuscript() is not None:
            stale_res = dispatch_reviewer_tool(
                "essay_review",
                {
                    "action": "record_verdict",
                    "essay_id": seq_id,
                    "ir_sha256": "f" * 64,
                    "passed": True,
                },
            )
            assert stale_res.is_error is True
            assert _error_code(stale_res) == "review-stale-draft"

    @rule(data=st.data())
    @precondition(lambda self: bool(self._writable_seqs()))
    def create_backup(self, data: st.DataObject) -> None:
        seq_id = data.draw(st.sampled_from(self._writable_seqs()))
        res = dispatch_writer_tool(
            "essay_system",
            {"action": "backups", "mode": "create", "essay_id": seq_id, "reason": "chaos"},
        )
        assert res.is_error is False, res
        snap_id = str(_data(res).get("snapshot_id") or "")
        assert snap_id
        self.backups.setdefault(seq_id, []).append(snap_id)

    @rule(data=st.data())
    @precondition(
        lambda self: any(
            not self._is_archived_seq(s) and snaps for s, snaps in self.backups.items()
        )
    )
    def restore_backup_mid_workflow(self, data: st.DataObject) -> None:
        candidates = [
            s for s, snaps in self.backups.items() if snaps and not self._is_archived_seq(s)
        ]
        seq_id = data.draw(st.sampled_from(candidates))
        snap_id = data.draw(st.sampled_from(self.backups[seq_id]))
        list_res = dispatch_writer_tool(
            "essay_system", {"action": "backups", "mode": "list", "essay_id": seq_id}
        )
        assert list_res.is_error is False, list_res
        staged = dispatch_writer_tool(
            "essay_system",
            {"action": "backups", "mode": "restore", "essay_id": seq_id, "snapshot": snap_id},
            client_capabilities=_CHAT_CAPS,
        )
        assert staged.is_error is False, staged
        tx_id = str(_data(staged).get("tx_id") or "")
        assert tx_id
        confirmed = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
            client_capabilities=_CHAT_CAPS,
        )
        assert confirmed.is_error is False, confirmed
        self.resolved_txs.add(tx_id)
        for old_tx, info in list(self.staged_txs.items()):
            if info["essay_id"] == seq_id:
                self.staged_txs.pop(old_tx, None)
                self.resolved_txs.add(old_tx)
        restored = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
        assert restored.exists()
        assert restored.is_draft_approved_for_compile() is False

    @rule(data=st.data())
    @precondition(lambda self: any(m not in self.archived_modules for m in self.sequences.values()))
    def archive_module(self, data: st.DataObject) -> None:
        mods = sorted({m for m in self.sequences.values() if m not in self.archived_modules})
        mod = data.draw(st.sampled_from(mods))
        for sid, smod in self.sequences.items():
            if smod == mod:
                self._freeze_digest(sid)
        res = dispatch_writer_tool("essay_project", {"action": "archive", "module": mod})
        assert res.is_error is False, res
        self.archived_modules.add(mod)

    @rule(data=st.data())
    @precondition(lambda self: bool(self.archived_modules))
    def unarchive_module(self, data: st.DataObject) -> None:
        mod = data.draw(st.sampled_from(sorted(self.archived_modules)))
        res = dispatch_writer_tool("essay_project", {"action": "unarchive", "module": mod})
        assert res.is_error is False, res
        self.archived_modules.discard(mod)
        for sid, smod in self.sequences.items():
            if (
                smod == mod
                and sid not in self.compiled_versions
                and sid not in self.superseded_versions
            ):
                self.frozen_db_digests.pop(sid, None)

    @rule(data=st.data())
    @precondition(lambda self: bool(self._archived_seqs()))
    def probe_archived_mutations_fail_closed(self, data: st.DataObject) -> None:
        seq_id = data.draw(st.sampled_from(self._archived_seqs()))
        mod = self.sequences[seq_id]
        for target_id in (seq_id, mod):
            r_draft = dispatch_writer_tool(
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": target_id,
                    "section_id": "sec-intro",
                    "heading": "Introduction",
                    "body_markdown": _BODIES["sec-intro"][0],
                },
            )
            assert r_draft.is_error is True, (target_id, r_draft)
            r_cg = dispatch_writer_tool("essay_research", _claim_graph_args(target_id, 0))
            assert r_cg.is_error is True, (target_id, r_cg)
        r_comp = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
        assert r_comp.is_error is True, r_comp
        r_rev = dispatch_reviewer_tool(
            "essay_review",
            {
                "action": "record_verdict",
                "essay_id": seq_id,
                "ir_sha256": "0" * 64,
                "passed": True,
            },
        )
        assert r_rev.is_error is True, r_rev

    @rule(data=st.data())
    @precondition(lambda self: bool(self.sequences))
    def clone_roll_forward(self, data: st.DataObject) -> None:
        if len(self.sequences) >= 5:
            return
        candidates = [
            sid for sid, mod in self.sequences.items() if mod not in self.archived_modules
        ]
        if not candidates:
            return
        parent_id = data.draw(st.sampled_from(candidates))
        ro = SequenceStore.open_readonly(parent_id, db_path=_db_path(parent_id))
        if ro.load_latest_manuscript() is None:
            return
        mod = self.sequences[parent_id]
        previously_archived = {
            sid
            for sid, smod in self.sequences.items()
            if smod == mod and self._is_archived_seq(sid)
        }
        before_shas = {sid: _sha256_file(_db_path(sid)) for sid in previously_archived}
        res = dispatch_writer_tool(
            "essay_project",
            {
                "action": "clone",
                "module": mod,
                "parent": parent_id,
                "start_stage": 3,
            },
            client_capabilities=_CHAT_CAPS,
        )
        if res.is_error:
            return
        child_id = str(_data(res).get("roll_forward", {}).get("essay_id") or "")
        if not child_id:
            tx_id = _data(res).get("tx_id")
            if isinstance(tx_id, str) and tx_id:
                conf = dispatch_writer_tool(
                    "essay_draft",
                    {"action": "confirm_action", "essay_id": parent_id, "tx_id": tx_id},
                    client_capabilities=_CHAT_CAPS,
                )
                assert conf.is_error is False, conf
                self.resolved_txs.add(tx_id)
                child_id = str(
                    _data(conf)
                    .get("resolution", {})
                    .get("result", {})
                    .get("roll_forward", {})
                    .get("essay_id")
                    or _data(conf).get("roll_forward", {}).get("essay_id")
                    or ""
                )
        if child_id:
            self.sequences[child_id] = mod
            self.plan_variants[child_id] = self.plan_variants.get(parent_id, 0)
            self.draft_variants[child_id] = self.draft_variants.get(parent_id, 0)
            for sid in previously_archived:
                assert _sha256_file(_db_path(sid)) == before_shas[sid]
                self.frozen_db_digests.setdefault(sid, before_shas[sid])
            for sid, smod in list(self.sequences.items()):
                if smod != mod or sid == child_id or sid in previously_archived:
                    continue
                ro_sib = SequenceStore.open_readonly(sid, db_path=_db_path(sid))
                assert ro_sib.is_version_archived() is True
                assert ro_sib.version_archived_info()["reason"] == "superseded"
                self.superseded_versions.add(sid)
                self.frozen_db_digests[sid] = _sha256_file(_db_path(sid))
            active_in_mod = [
                sid
                for sid, smod in self.sequences.items()
                if smod == mod
                and not SequenceStore.open_readonly(
                    sid, db_path=_db_path(sid)
                ).is_version_archived()
            ]
            assert active_in_mod == [child_id]

    @invariant()
    def inv_archived_db_digests_immutable(self) -> None:
        for seq_id, expected in self.frozen_db_digests.items():
            path = _db_path(seq_id)
            assert path.is_file(), f"Missing frozen sequence.db for {seq_id}"
            assert _sha256_file(path) == expected, f"Frozen sequence.db changed for {seq_id}"

    @invariant()
    def inv_no_sqlite_sidecars(self) -> None:
        for seq_id in self.sequences:
            folder = _seq_folder(seq_id)
            if not folder.is_dir():
                continue
            for entry in folder.iterdir():
                assert not any(entry.name.endswith(suffix) for suffix in _SIDECAR_SUFFIXES), (
                    f"Lingering SQLite sidecar {entry.name} in {seq_id}"
                )

    @invariant()
    def inv_compiled_deliverables_require_gates(self) -> None:
        for seq_id, mod in self.sequences.items():
            docx_path = _seq_folder(seq_id) / f"{mod}-final.docx"
            if not docx_path.is_file():
                continue
            ro = SequenceStore.open_readonly(seq_id, db_path=_db_path(seq_id))
            latest = ro.load_latest_manuscript()
            assert latest is not None, f"Compiled {docx_path.name} missing manuscript in {seq_id}"
            assert ro.is_plan_approved(), (
                f"Compiled {docx_path.name} without approved plan in {seq_id}"
            )
            verdict = ro.load_passing_verdict_for(latest.ir_sha256)
            assert (
                verdict is not None and verdict.passed and verdict.ir_sha256 == latest.ir_sha256
            ), f"Compiled {docx_path.name} without matching PASS verdict in {seq_id}"
            assert ro.is_draft_approved_for_compile(latest.ir_sha256), (
                f"Compiled {docx_path.name} without draft approval in {seq_id}"
            )

    @invariant()
    def inv_no_lingering_resolved_chat_fallback_markers(self) -> None:
        for tx_id in self.resolved_txs:
            marker = _fallback_marker_path(tx_id)
            assert not marker.exists(), f"Lingering .pending-chat-fallback marker for {tx_id}"

    @invariant()
    def inv_open_readonly_does_not_alter_db(self) -> None:
        for seq_id in self.sequences:
            path = _db_path(seq_id)
            if not path.is_file():
                continue
            before = _sha256_file(path)
            ro = SequenceStore.open_readonly(seq_id, db_path=path)
            _ = ro.load_latest_manuscript()
            _ = ro.is_plan_approved()
            _ = ro.is_version_archived()
            after = _sha256_file(path)
            assert after == before, f"open_readonly altered sequence.db for {seq_id}"


@pytest.mark.parametrize("shard", (0, 1, 2, 3))
def test_mcp_stateful_chaos_invariants(tmp_path: Path, shard: int) -> None:
    shard_machine = type(
        f"_MCPChaosMachineShard{shard}",
        (_MCPChaosMachine,),
        {"_base_tmp": tmp_path, "_run_counter": 0},
    )
    run_state_machine_as_test(
        shard_machine,
        settings=settings(
            max_examples=5,
            stateful_step_count=15,
            deadline=None,
            database=None,
            derandomize=True,
        ),
    )


def test_chaos_invariant_compiled_deliverables_require_gates(tmp_path: Path) -> None:
    _MCPChaosMachine._base_tmp = tmp_path
    _MCPChaosMachine._run_counter = 0
    machine = _MCPChaosMachine()
    try:
        seq_id = machine._create_project()
        mod = machine.sequences[seq_id]

        def _draw_value(val: str) -> Any:
            return type("_Draw", (), {"draw": lambda self, _s: val})()

        machine.draft_sections_or_mutate(data=_draw_value(seq_id))
        machine.review_and_stage_stop4(data=_draw_value(seq_id), elicit=False)
        tx_id = next(iter(machine.staged_txs))
        machine.resolve_staged(data=_draw_value(tx_id), decision="confirm_action")
        machine.compile_if_ready(data=_draw_value(seq_id))

        docx_path = _seq_folder(seq_id) / f"{mod}-final.docx"
        assert seq_id in machine.compiled_versions
        assert docx_path.is_file()
        machine.inv_compiled_deliverables_require_gates()
        machine.inv_archived_db_digests_immutable()
        machine.inv_no_sqlite_sidecars()
        machine.inv_no_lingering_resolved_chat_fallback_markers()
        machine.inv_open_readonly_does_not_alter_db()

        unapproved_id = machine._create_project()
        unapproved_mod = machine.sequences[unapproved_id]
        fake_docx = _seq_folder(unapproved_id) / f"{unapproved_mod}-final.docx"
        fake_docx.write_bytes(b"fake")
        with pytest.raises(AssertionError):
            machine.inv_compiled_deliverables_require_gates()
    finally:
        machine.teardown()
