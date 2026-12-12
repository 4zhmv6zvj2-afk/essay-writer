"""Tests for compact, deduplicated MCP tool replies across search, Word, review, and stage 10."""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from docx import Document
from helpers import (
    ESSAY,
    SAMPLE_REFERENCE_LINE,
    TOPIC,
    append_sample_references,
    card_digest_for,
    confirm_download_words,
    mark_stage7_edited,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_review_word_hash,
    plant_reviewed_word,
    plant_stage6_pass,
    plant_stage9_pass,
)

from essay_writer.brief.assignment_handoff import attach_word_chat
from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.brief.brief_contract import remember_registration
from essay_writer.research import downloads, search
from essay_writer.research.research import essay_research_summary
from essay_writer.research.search import essay_dig
from essay_writer.stages.late_chain import finish_stage_reply, write_stage10
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import STAGE_ORDER, load_pointer
from essay_writer.word.review import essay_review, write_findings_note
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.workspace.confirm import card_digest
from essay_writer.workspace.paths import essay_dir, module_code, work_dir
from essay_writer.workspace.state import load_state, save_state

QUESTION = "How do maritime chokepoints shape global energy security?"
SMALLER_QUESTIONS = [
    "How do strait closures affect crude oil freight rates?",
    "What strategic reserves mitigate maritime corridor disruption?",
    "How does LNG rerouting alter European import vulnerability?",
]
CONSTITUTION = (
    "This essay answers: How do maritime chokepoints shape global energy security? "
    "Chokepoints constrain tanker routing and increase freight risk."
)


def _find_docx_base64_paths(obj: Any) -> dict[str, list[str]]:
    """Map each non-empty docx_base64 payload in a JSON structure to every path holding it."""
    found: dict[str, list[str]] = {}

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                child_path = f"{path}.{key}" if path else str(key)
                if key == "docx_base64" and isinstance(value, str) and value:
                    found.setdefault(value, []).append(child_path)
                else:
                    _walk(value, child_path)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                _walk(item, f"{path}[{index}]")

    _walk(obj, "")
    return found


def _json_bytes(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _assert_single_docx_base64_per_payload(reply: dict[str, Any]) -> dict[str, list[str]]:
    found = _find_docx_base64_paths(reply)
    duplicates = {val[:24]: paths for val, paths in found.items() if len(paths) > 1}
    assert duplicates == {}, f"Duplicate docx_base64 values serialized in one reply: {duplicates}"
    return found


def _inverted_index(text: str) -> dict[str, list[int]]:
    index: dict[str, list[int]] = {}
    for pos, word in enumerate(text.split()):
        index.setdefault(word, []).append(pos)
    return index


def _minimal_pdf(page_text: str) -> bytes:
    escaped = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>",
        4: b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    }
    chunks = [b"%PDF-1.4\n"]
    for number in sorted(objects):
        chunks.append(f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n")
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


def _write_brief(module: str = ESSAY, question: str = QUESTION) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: essay\n"
        f"Question: {question}\n"
        f"Module code: {module}\n"
        f"Module title: Maritime Energy Policy\n",
        encoding="utf-8",
    )


def _park_at_stage10(seq: str) -> None:
    pointer = load_pointer(seq)
    pointer["saved"] = [stage for stage in STAGE_ORDER if stage != "10"]
    pointer["current"] = "10"
    pointer["closed"] = False
    pointer["waiting_stage"] = None
    pointer["waiting_digest"] = None
    path = work_dir(seq) / "tracking" / "stage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")


def _store_stage10_pack(seq: str) -> dict[str, Any]:
    state = load_state(seq)
    pack = {
        "essay_id": seq,
        "title": "Maritime Chokepoints and Energy Security",
        "assessment": "Maritime Chokepoints and Energy Security",
        "referencing": "harvard",
        "registration_number": "12345678",
        "sections": [
            {
                "heading": "Introduction",
                "body": f"{CONSTITUTION} Maritime chokepoints raise freight insurance costs [@S1].",
            }
        ],
        "references_markdown": SAMPLE_REFERENCE_LINE,
    }
    state["saved_pack"] = pack
    save_state(seq, state)
    return pack


def _plant_student_word(seq: str) -> Path:
    path = work_dir(seq) / "output" / f"{seq}.docx"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph(f"{CONSTITUTION} [@S1].")
    append_sample_references(document, seq)
    document.save(str(path))
    return path


def test_essay_search_deduplicates_questions_and_save_reply_while_preserving_disk_and_fingerprint(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "reader@example.com")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", "test-consensus-key")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS_PAID", "0")

    seq = open_sequence()
    confirm_download_words(seq, QUESTION)

    abstract_text = (
        "Empirical maritime logistics analysis demonstrates how chokepoint disruptions raise "
        "freight insurance premiums, extend tanker voyage distances, and reshape strategic "
        "energy security buffers across interconnected shipping corridors. " * 10
    ).strip()
    inv_idx = _inverted_index(abstract_text)
    all_questions = [*SMALLER_QUESTIONS, QUESTION]
    q_to_idx = {text: idx for idx, text in enumerate(all_questions)}

    def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        del headers
        parsed = urlparse(url)
        host = (parsed.hostname or "").casefold()
        if host == "api.openalex.org":
            q = parse_qs(parsed.query).get("search", [""])[0]
            slot = q_to_idx.get(q, 0)
            return {
                "results": [
                    {
                        "title": f"Maritime Chokepoint Study OA-{slot}-{i}",
                        "publication_year": 2020 + (i % 5),
                        "doi": f"https://doi.org/10.1000/oa-{slot}-{i}",
                        "authorships": [
                            {"author": {"display_name": f"Author One {slot}-{i}"}},
                            {"author": {"display_name": f"Author Two {slot}-{i}"}},
                        ],
                        "abstract_inverted_index": inv_idx,
                        "open_access": {"oa_url": f"https://repo.example.org/oa/{slot}/{i}.html"},
                        "best_oa_location": {
                            "pdf_url": f"https://repo.example.org/pdf/{slot}/{i}.pdf"
                        },
                        "primary_location": {
                            "source": {"display_name": "Maritime Policy & Management"}
                        },
                        "biblio": {
                            "volume": "48",
                            "issue": str(i + 1),
                            "first_page": "10",
                            "last_page": "28",
                        },
                    }
                    for i in range(5)
                ]
            }
        if host == "api.consensus.app":
            q = parse_qs(parsed.query).get("query", [""])[0]
            slot = q_to_idx.get(q, 0)
            return {
                "plan": "free",
                "results": [
                    {
                        "title": f"Maritime Chokepoint Study CS-{slot}-{i}",
                        "publish_year": 2019 + (i % 6),
                        "doi": f"10.1000/cs-{slot}-{i}",
                        "authors": [f"Researcher A{slot}-{i}", f"Researcher B{slot}-{i}"],
                        "abstract": abstract_text,
                        "journal_name": "Energy Policy",
                        "volume": "150",
                        "issue": "2",
                        "pages": "112-130",
                        "url": f"https://consensus.example.org/paper/{slot}/{i}",
                    }
                    for i in range(5)
                ],
            }
        if host == "api.unpaywall.org":
            doi = unquote(parsed.path.removeprefix("/v2/"))
            return {
                "title": f"Unpaywall Record for {doi}",
                "year": 2022,
                "best_oa_location": {"url_for_pdf": f"https://oa.example.org/{doi}.pdf"},
            }
        return {"results": []}

    pdf_bytes = _minimal_pdf("Maritime chokepoints raise freight insurance costs.")
    monkeypatch.setattr(search, "_get_json", fake_get_json)
    monkeypatch.setattr(downloads, "fetch_url", lambda url: (200, "application/pdf", pdf_bytes))

    preview = essay_dig(seq, QUESTION, "preview", smallerQuestions=SMALLER_QUESTIONS)
    assert preview["ok"] is True, preview
    assert preview["previewFingerprint"] == card_digest(
        {"essay_id": seq, "query": QUESTION}, preview["card"]
    )

    # Full hits and full Unpaywall rows remain on top-level card arrays.
    assert len(preview["card"]["openalex"]["hits"]) == 20
    assert len(preview["card"]["consensus"]["hits"]) == 20
    assert len(preview["card"]["unpaywall"]) == 40
    assert preview["card"]["openalex"]["hits"][0]["abstract"] == abstract_text
    assert preview["card"]["consensus"]["hits"][0]["abstract"] == abstract_text
    assert preview["card"]["unpaywall"][0]["oa_url"].startswith("https://oa.example.org/")

    # Per-question slots keep contract identity fields without duplicating abstracts or full rows.
    slots = preview["card"]["questions"]
    assert len(slots) == 4
    for slot in slots:
        assert slot["crossref"]["note"] == "Crossref was not used as a question search."
        for bucket in ("openalex", "consensus"):
            assert len(slot[bucket]["hits"]) == 5
            for hit in slot[bucket]["hits"]:
                assert "title" in hit
                assert "year" in hit
                assert "doi" in hit
                assert "authors" in hit
                assert "abstract" not in hit
                assert "oa_url" not in hit
                assert "pdf_url" not in hit
                assert "journal" not in hit
        assert "remind" not in slot["consensus"]
        assert "switch" not in slot["consensus"]
        for up_row in slot["unpaywall"]:
            assert "doi" in up_row
            assert "oa_url" not in up_row
            assert "title" not in up_row

    # Measure substantial shrinkage against a legacy duplicated preview card.
    legacy_preview = copy.deepcopy(preview)
    oa_hits = preview["card"]["openalex"]["hits"]
    cs_hits = preview["card"]["consensus"]["hits"]
    up_rows = preview["card"]["unpaywall"]
    for idx, slot in enumerate(legacy_preview["card"]["questions"]):
        slot["openalex"]["hits"] = oa_hits[idx * 5 : (idx + 1) * 5]
        slot["consensus"]["hits"] = cs_hits[idx * 5 : (idx + 1) * 5]
        slot["consensus"].update(preview["consensus"])
        slot["unpaywall"] = up_rows[idx * 10 : (idx + 1) * 10]
    preview_bytes = _json_bytes(preview)
    legacy_preview_bytes = _json_bytes(legacy_preview)
    assert preview_bytes < legacy_preview_bytes * 0.65, (
        f"Expected >35% preview shrinkage, got {preview_bytes} vs {legacy_preview_bytes}"
    )

    # Save replay remains deterministic, writes full raw card on disk, and compacts the reply.
    saved = essay_dig(seq, QUESTION, "save", previewFingerprint=preview["previewFingerprint"])
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert "downloads" not in saved["card"]
    assert "abstract_files" not in saved["card"]
    assert "pdf_files" not in saved["card"]
    if "links" in saved and isinstance(saved.get("downloads"), dict):
        assert "links" not in saved["downloads"]
    for bucket in ("openalex", "consensus"):
        for hit in saved["card"][bucket]["hits"]:
            assert "abstract" not in hit
    _assert_single_docx_base64_per_payload(saved)

    # Disk search-results.json keeps full raw abstracts, downloads, abstract_files, and pdf_files.
    disk_card = json.loads((work_dir(seq) / "search-results.json").read_text(encoding="utf-8"))
    assert disk_card["openalex"]["hits"][0]["abstract"] == abstract_text
    assert disk_card["consensus"]["hits"][0]["abstract"] == abstract_text
    assert disk_card["downloads"]["papers"]
    assert disk_card["abstract_files"]
    assert disk_card["pdf_files"]

    # Save reply is drastically smaller than the legacy uncompacted save reply.
    legacy_save = copy.deepcopy(saved)
    legacy_save["card"] = copy.deepcopy(disk_card)
    legacy_save["card"]["questions"] = legacy_preview["card"]["questions"]
    if "links" in saved and isinstance(legacy_save.get("downloads"), dict):
        legacy_save["downloads"]["links"] = copy.deepcopy(saved["links"])
    save_bytes = _json_bytes(saved)
    legacy_save_bytes = _json_bytes(legacy_save)
    assert save_bytes < legacy_save_bytes * 0.40, (
        f"Expected >60% save shrinkage, got {save_bytes} vs {legacy_save_bytes}"
    )


def test_render_word_serializes_docx_base64_once(workspace: Path) -> None:
    module = "MOD1012AA"
    render_question = "How do chokepoints constrain the corridor?"
    _write_brief(module, render_question)
    seq = open_sequence(module)
    pdf_path = workspace / "uploads" / module / "smith.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(_minimal_pdf("Smith, J. (2020) Chokepoints and crude.\n12\n"))
    research_sources = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "quote": "Chokepoints and crude.",
        }
    ]
    prev_sum = essay_research_summary(seq, TOPIC, "preview", research_sources)
    assert prev_sum["ok"] is True, prev_sum
    saved_sum = essay_research_summary(
        seq,
        TOPIC,
        "save",
        research_sources,
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert saved_sum["stored"] is True, saved_sum
    entries = [
        {
            "source_id": "doi:10.1000/strait",
            "short_id": "S1",
            "locator": f"uploads/{module}/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "container": "Maritime Policy",
            "volume": "12",
            "issue": "3",
            "pages": "10-18",
            "doi": "10.1000/strait",
            "in_text": "(Smith, 2020)",
            "reference": (
                "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(3), pp. 10-18. "
                "Available at: doi:10.1000/strait."
            ),
            "authors": [{"family": "Smith", "given": "J."}],
        }
    ]
    sources_path = work_dir(seq) / "sources.json"
    sources_path.parent.mkdir(parents=True, exist_ok=True)
    sources_path.write_text(json.dumps({"written": True, "entries": entries}, indent=2), "utf-8")

    pack = {
        "essay_id": seq,
        "title": "Corridor Constraints Analysis",
        "module_title": "Maritime Energy Policy",
        "referencing": "harvard",
        "assessment": "Individual essay",
        "conclusion": "open",
        "sections": [
            {
                "heading": "Introduction",
                "body": f"{render_question} Chokepoints constrain corridor throughput [@S1, p. 12].",
            }
        ],
        "sources": research_sources,
    }
    val_prev = essay_pack_validate(seq, pack, "preview")
    assert val_prev["ok"] is True, val_prev
    val_save = essay_pack_validate(seq, pack, "save")
    assert val_save["stored"] is True, val_save

    plant_stage6_pass(seq)
    mark_stage7_edited(seq)
    plant_review_word_hash(seq)

    word_prev = essay_pack_render_word(seq, pack, "preview", stage="7")
    assert word_prev["ok"] is True, word_prev
    word_save = essay_pack_render_word(seq, pack, "save", stage="7")
    assert word_save["wrote"] is True, word_save

    disk_bytes = (work_dir(seq) / "output" / f"{seq}.docx").read_bytes()
    assert base64.b64decode(word_save["delivery"]["word"]["docx_base64"]) == disk_bytes
    assert word_save["chat_docx"]["name"] == f"{seq}.docx"
    assert word_save["chat_docx"]["deliver"] == "chat"
    assert "docx_base64" not in word_save["chat_docx"]

    found = _assert_single_docx_base64_per_payload(word_save)
    assert len(found) == 1
    assert next(iter(found.values())) == ["delivery.word.docx_base64"]


def test_review_save_serializes_findings_docx_base64_once(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    documents = tmp_path / "Documents"
    documents.mkdir(parents=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _write_brief()
    seq = open_sequence()
    plant_gathered_source(seq)
    _plant_student_word(seq)

    preview = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert preview["ok"] is True, preview

    # Direct write_findings_note still returns full chat_docx with docx_base64.
    direct = write_findings_note(seq, str(preview["findings"]), documents=documents)
    assert direct["chat_docx"]["name"] == f"{ESSAY}-findings.docx"
    assert "docx_base64" in direct["chat_docx"]

    # essay_review save carries docx_base64 once on delivery.findings and metadata on findings_file.
    stored = essay_review(seq, "9", "PASS", "save", constitution=CONSTITUTION)
    assert stored["stored"] is True, stored
    findings_disk = (work_dir(seq) / "output" / f"{ESSAY}-findings.docx").read_bytes()
    assert base64.b64decode(stored["delivery"]["findings"]["docx_base64"]) == findings_disk
    assert stored["findings_file"]["chat_docx"]["name"] == f"{ESSAY}-findings.docx"
    assert stored["findings_file"]["chat_docx"]["deliver"] == "chat"
    assert "docx_base64" not in stored["findings_file"]["chat_docx"]

    found = _assert_single_docx_base64_per_payload(stored)
    assert len(found) == 1
    assert next(iter(found.values())) == ["delivery.findings.docx_base64"]


@pytest.mark.parametrize("mounted", [True, False], ids=["mounted", "unmounted"])
def test_stage10_write_and_save_serialize_each_docx_base64_once(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mounted: bool
) -> None:
    if mounted:
        documents = tmp_path / "Documents"
        documents.mkdir(parents=True)
        monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    else:
        monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)

    _write_brief()
    seq = open_sequence()
    remember_registration(seq, "12345678")
    plant_gathered_source(seq)
    pack = _store_stage10_pack(seq)
    _park_at_stage10(seq)
    plant_reviewed_word(seq, pack)
    plant_stage9_pass(seq)

    # 1. Direct write_stage10 delivers final Word once on delivery.word and metadata on chat_docx.
    direct = write_stage10(seq)
    assert direct["ok"] is True, direct
    final_disk = (
        work_dir(seq) / "output" / f"{module_code(seq)}-10" / f"{module_code(seq)}-final.docx"
    ).read_bytes()
    assert base64.b64decode(direct["delivery"]["word"]["docx_base64"]) == final_disk
    assert direct["chat_docx"]["name"] == f"{ESSAY}-final.docx"
    assert "docx_base64" not in direct["chat_docx"]
    _assert_single_docx_base64_per_payload(direct)

    # 2. Full essay_stage Stage 10 save carries each .docx payload at most once.
    seq2 = open_sequence()
    remember_registration(seq2, "12345678")
    plant_gathered_source(seq2)
    pack2 = _store_stage10_pack(seq2)
    _park_at_stage10(seq2)
    plant_reviewed_word(seq2, pack2)
    plant_stage9_pass(seq2)

    look = "\n".join(basics_pass_lines(seq2)) + "\nThe final file is ready."
    draft = essay_stage(seq2, "10", "preview", look)
    assert draft["ok"] is True, draft
    saved = essay_stage(seq2, "10", "save", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["stored"] is True

    final_disk2 = (
        work_dir(seq2) / "output" / f"{module_code(seq2)}-10" / f"{module_code(seq2)}-final.docx"
    ).read_bytes()
    found = _assert_single_docx_base64_per_payload(saved)
    expected_b64 = base64.b64encode(final_disk2).decode("ascii")
    assert expected_b64 in found
    assert len(found[expected_b64]) == 1

    if mounted:
        assert saved["final_word"]["chat_docx"]["name"] == f"{ESSAY}-final.docx"
        assert saved["final_word"]["chat_docx"]["docx_base64"] == expected_b64
        assert "delivery" not in saved["final_word"]
        assert saved["delivery"]["word"]["name"] == f"{ESSAY}-final.docx"
        assert "docx_base64" not in saved["delivery"]["word"]
    else:
        assert saved["delivery"]["word"]["name"] == f"{ESSAY}-final.docx"
        assert saved["delivery"]["word"]["docx_base64"] == expected_b64
        assert saved["final_word"]["delivery"] == "chat"
        assert "docx_base64" not in saved["final_word"]["chat_docx"]

    # 3. Re-running finish_stage_reply on the saved body is idempotent and stays single-copy.
    replayed = finish_stage_reply(copy.deepcopy(saved), seq2, "10")
    assert replayed["ok"] is True, replayed
    replayed_found = _assert_single_docx_base64_per_payload(replayed)
    assert replayed_found.get(expected_b64) == found[expected_b64]


def test_attach_word_chat_stores_base64_only_on_delivery(tmp_path: Path) -> None:
    doc_path = tmp_path / "sample.docx"
    document = Document()
    document.add_paragraph("Sample paragraph.")
    document.save(str(doc_path))

    body: dict[str, object] = {}
    returned = attach_word_chat(body, doc_path)
    assert "docx_base64" in returned
    delivery = body["delivery"]
    assert isinstance(delivery, dict)
    assert delivery["word"]["docx_base64"] == returned["docx_base64"]
    chat_meta = body["chat_docx"]
    assert isinstance(chat_meta, dict)
    assert chat_meta["name"] == "sample.docx"
    assert chat_meta["deliver"] == "chat"
    assert "docx_base64" not in chat_meta
    _assert_single_docx_base64_per_payload(body)
