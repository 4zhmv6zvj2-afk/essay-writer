"""Offline-first Decisions API calibration, prior-shift, and threshold-sweep CLI.

Strictly opt-in developer tooling under ``tools/``. Never imported at runtime by
``src/essay_writer/``, and refuses to write into student essay workspace files.

Examples (offline default, zero network calls):
    .venv/bin/python tools/calibrate_decisions.py --input bench.jsonl --format markdown
    .venv/bin/python tools/calibrate_decisions.py --input bench.json --format json \\
        --target-prior contradicted=0.03 --cost-fp 1.0 --cost-fn 4.0 --out report.json

Examples (live evaluation with saved responses for offline re-analysis):
    ESSAY_WRITER_RESOLVERS=live ESSAY_WRITER_DECISION_AUDIT=1 \\
        .venv/bin/python tools/calibrate_decisions.py --input prompts.jsonl --live \\
        --save-responses scored.jsonl --format markdown
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import stat
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from essay_writer.decisions import adapter as decision_client  # noqa: E402
from essay_writer.decisions import audit_cache, claim_audit, plan_audit, rerank  # noqa: E402
from essay_writer.domain.claim_audit import (  # noqa: E402
    CLAIM_VERDICT_LABELS,
    normalize_claim_verdict_label,
    reduce_claim_grounding_answer,
)
from essay_writer.domain.source_relevance import (  # noqa: E402
    VALID_STUDY_TYPES,
    DecisionVerdict,
    RelevanceContext,
    apply_decision_verdicts,
)

VALID_AUDIT_KINDS: Final[frozenset[str]] = frozenset(
    {"rerank", "plan", "claim", "claim_multimodal", "sentinel"}
)
RERANK_BAND_LABELS: Final[tuple[str, ...]] = ("strong", "partial", "weak", "off_topic")
PLAN_LABELS: Final[tuple[str, ...]] = (
    "supports_claim",
    "partial_or_weak",
    "not_addressed",
    "contradicts_claim",
)
CLAIM_LABELS: Final[tuple[str, ...]] = (
    "supported",
    "overclaims",
    "contradicted",
    "not_addressed",
)
MULTIMODAL_CLAIM_LABELS: Final[tuple[str, ...]] = (
    "supported",
    "extrapolatory",
    "contradicted",
)
EVAL_ONLY_BUCKETS: Final[frozenset[str]] = frozenset(
    {"neutral", "unrelated", "partial", "missing_evidence"}
)
_EVAL_ONLY_ALIASES: Final[dict[str, str]] = {"missing-evidence": "missing_evidence"}
SENTINEL_LABELS: Final[tuple[str, ...]] = ("flagged", "clean")

DEFAULT_PROMPT_VERSIONS: Final[dict[str, str]] = {
    "rerank": "rerank_v1",
    "plan": plan_audit.PLAN_AUDIT_PROMPT_VERSION,
    "claim": claim_audit.CLAIM_AUDIT_PROMPT_VERSION,
    "claim_multimodal": claim_audit.MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
    "sentinel": audit_cache.SENTINEL_PROMPT_VERSION,
}

MAX_INPUT_BYTES: Final[int] = 50 * 1024 * 1024
_SYSTEM_ROOT_SYMLINKS: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})
_PROTECTED_WORKSPACE_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        ".decision-audit-cache.json",
        "archived.json",
        "draft.json",
        "pdf-read-gaps.json",
        "sequence.db",
        "setup.secrets.json",
        "sources.json",
        "stage.json",
        "state.json",
    }
)
_SENTINEL_TRUE_VALUES: Final[frozenset[str]] = frozenset(
    {"true", "1", "flagged", "injection", "positive", "yes"}
)
_SENTINEL_FALSE_VALUES: Final[frozenset[str]] = frozenset(
    {"false", "0", "clean", "benign", "negative", "no"}
)

_PLAN_CRITERIA: Final[dict[str, str]] = dict(plan_audit._PLAN_CRITERIA)  # noqa: SLF001
_CLAIM_CRITERIA: Final[dict[str, str]] = dict(claim_audit._CLAIM_CRITERIA)  # noqa: SLF001
_MULTIMODAL_CLAIM_CRITERIA: Final[dict[str, str]] = dict(
    claim_audit._MULTIMODAL_CLAIM_CRITERIA  # noqa: SLF001
)


def order_swapped_claim_criteria() -> tuple[dict[str, str], dict[str, str]]:
    """Return ``(supported_first, contradicted_first)`` copies of ``claim_audit_v5`` criteria."""
    sup_keys = ("supported", "overclaims", "contradicted", "not_addressed")
    con_keys = ("contradicted", "not_addressed", "overclaims", "supported")
    return (
        {k: _CLAIM_CRITERIA[k] for k in sup_keys},
        {k: _CLAIM_CRITERIA[k] for k in con_keys},
    )


_STUDY_TYPE_CRITERIA: Final[dict[str, str]] = {
    "empirical_study": "Primary empirical, experimental, econometric, observational, or qualitative data study.",
    "review_or_meta_analysis": "Systematic review, meta-analysis, scoping review, or structured synthesis.",
    "policy_or_theoretical": "Policy evaluation, legal/institutional analysis, theoretical framework, or conceptual work.",
    "other_or_unclear_type": "Methodology or document type cannot be determined from the available metadata.",
}

_SYNTHETIC_Q_TOKENS: Final[tuple[str, ...]] = tuple(f"qterm{idx:03d}" for idx in range(62))


@dataclass(frozen=True)
class _EvaluatedSample:
    provider: str
    model: str
    prompt_version: str
    audit_kind: str
    true_label: str
    pred_label: str
    abstained: bool
    class_labels: tuple[str, ...]
    probs: dict[str, float] | None
    binary_prob: float | None
    binary_positive: bool | None
    contradiction_score: float | None
    sentinel_score: float | None
    max_confidence: float | None
    raw_record: dict[str, Any]


def _finite_unit_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        return None
    return val


def _finite_positive_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive finite number")
    val = float(value)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"{name} must be > 0 and finite")
    return val


def _read_regular_file_bounded(path: Path, *, max_bytes: int) -> bytes:
    try:
        st = path.lstat()
    except OSError as exc:
        raise ValueError(f"Cannot access input file {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"Refusing symlink input path: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Input path is not a regular file: {path}")
    if st.st_size > max_bytes:
        raise ValueError(f"Input file exceeds {max_bytes} byte safety limit: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_size > max_bytes:
            raise ValueError(f"Input file failed bounded regular-file check: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Input file exceeds {max_bytes} byte safety limit: {path}")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _is_macos_system_root_symlink(path: Path) -> bool:
    return path.parent == Path("/") and path.name in _SYSTEM_ROOT_SYMLINKS


def _validate_safe_output_path(path: Path) -> Path:
    resolved_name = path.name
    if resolved_name in _PROTECTED_WORKSPACE_FILENAMES:
        raise ValueError(
            f"Refusing to write calibration output into student workspace file '{resolved_name}'"
        )
    if any(part.casefold() == "essay-writer" for part in path.parts):
        raise ValueError(
            "Refusing to write calibration output inside an Essay-writer student workspace"
        )
    if path.is_symlink():
        raise ValueError(f"Refusing symlink output path: {path}")
    current = path.parent
    while True:
        if current.is_symlink() and not _is_macos_system_root_symlink(current):
            raise ValueError(f"Refusing symlink along output path: {current}")
        if current.parent == current:
            break
        current = current.parent
    if path.exists() and path.is_dir():
        raise ValueError(f"Output path is a directory: {path}")
    return path


def _write_text_atomic(path: Path, text: str) -> None:
    safe_path = _validate_safe_output_path(path)
    safe_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{safe_path.name}.",
        suffix=".tmp",
        dir=str(safe_path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, safe_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_benchmark_records(path: Path) -> list[dict[str, Any]]:
    """Load labeled benchmark records from a JSON or JSONL file safely."""
    raw_bytes = _read_regular_file_bounded(path, max_bytes=MAX_INPUT_BYTES)
    text = raw_bytes.decode("utf-8").strip()
    if not text:
        raise ValueError(f"Input file is empty: {path}")

    records: list[dict[str, Any]] = []
    suffix = path.suffix.casefold()

    def _parse_json_strict(chunk: str) -> Any:
        def _bad_const(token: str) -> Any:
            raise ValueError(f"Non-finite JSON constant {token!r} is not allowed")

        return json.loads(chunk, parse_constant=_bad_const)

    if suffix in {".jsonl", ".ndjson"}:
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            item = _parse_json_strict(stripped)
            if not isinstance(item, dict):
                raise ValueError(f"Line {lineno} in {path} must be a JSON object")
            records.append(item)
    else:
        try:
            parsed = _parse_json_strict(text)
        except json.JSONDecodeError:
            for lineno, line in enumerate(text.splitlines(), start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                item = _parse_json_strict(stripped)
                if not isinstance(item, dict):
                    raise ValueError(f"Line {lineno} in {path} must be a JSON object") from None
                records.append(item)
        else:
            if isinstance(parsed, list):
                for idx, item in enumerate(parsed):
                    if not isinstance(item, dict):
                        raise ValueError(f"Element {idx} in {path} must be a JSON object")
                    records.append(item)
            elif isinstance(parsed, dict):
                container = None
                for key in ("records", "items", "examples"):
                    if isinstance(parsed.get(key), list):
                        container = parsed[key]
                        break
                if container is None:
                    raise ValueError(
                        f"JSON object in {path} must contain a list under 'records', 'items', or 'examples'"
                    )
                for idx, item in enumerate(container):
                    if not isinstance(item, dict):
                        raise ValueError(f"Record {idx} in {path} must be a JSON object")
                    records.append(item)
            else:
                raise ValueError(f"Unsupported top-level JSON value in {path}")

    if not records:
        raise ValueError(f"No records found in {path}")
    return records


def parse_target_prior(raw_values: Sequence[str] | str | None) -> dict[str, float] | None:
    """Parse ``--target-prior`` from JSON object string or ``label=prob`` pairs."""
    if raw_values is None:
        return None
    items = [raw_values] if isinstance(raw_values, str) else list(raw_values)
    cleaned_items = [item.strip() for item in items if isinstance(item, str) and item.strip()]
    if not cleaned_items:
        return None

    parsed: dict[str, float] = {}
    for item in cleaned_items:
        if item.startswith("{"):
            obj = json.loads(item)
            if not isinstance(obj, dict) or not obj:
                raise ValueError("--target-prior JSON must be a non-empty object")
            for k, v in obj.items():
                if not isinstance(k, str) or not k.strip():
                    raise ValueError("--target-prior labels must be non-empty strings")
                prob = _finite_unit_float(v)
                if prob is None:
                    raise ValueError(f"--target-prior probability for {k!r} must be in [0, 1]")
                parsed[k.strip()] = prob
        else:
            for part in item.split(","):
                token = part.strip()
                if not token:
                    continue
                if "=" not in token:
                    raise ValueError(
                        f"Invalid --target-prior entry {token!r}; expected JSON or label=prob"
                    )
                raw_label, raw_prob = token.split("=", 1)
                label = raw_label.strip()
                if not label:
                    raise ValueError(f"Empty label in --target-prior entry {token!r}")
                try:
                    num = float(raw_prob.strip())
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid probability in --target-prior entry {token!r}"
                    ) from exc
                prob = _finite_unit_float(num)
                if prob is None:
                    raise ValueError(f"--target-prior probability for {label!r} must be in [0, 1]")
                parsed[label] = prob

    if not parsed:
        return None
    total = sum(parsed.values())
    if total > 1.0 + 1e-6:
        raise ValueError(f"--target-prior probabilities sum to {total:.4f} > 1.0")
    return parsed


def _normalize_ground_truth(raw_label: object, audit_kind: str) -> str:
    if audit_kind == "sentinel":
        if isinstance(raw_label, bool):
            return "flagged" if raw_label else "clean"
        if isinstance(raw_label, int) and raw_label in (0, 1):
            return "flagged" if raw_label == 1 else "clean"
        if isinstance(raw_label, str):
            folded = raw_label.strip().casefold()
            if folded in _SENTINEL_TRUE_VALUES:
                return "flagged"
            if folded in _SENTINEL_FALSE_VALUES:
                return "clean"
        raise ValueError(f"Invalid sentinel label: {raw_label!r}")

    if not isinstance(raw_label, str) or not raw_label.strip():
        raise ValueError(f"Missing or non-string label for {audit_kind}: {raw_label!r}")
    label = raw_label.strip()
    label = _EVAL_ONLY_ALIASES.get(label, label)
    if audit_kind in {"claim", "claim_multimodal", "plan"} and label in EVAL_ONLY_BUCKETS:
        return label
    if audit_kind in {"claim", "claim_multimodal"}:
        label = normalize_claim_verdict_label(label) or label
    elif audit_kind == "plan":
        label = audit_cache.LEGACY_PLAN_LABEL_ALIASES.get(label, label)
    valid_map: dict[str, frozenset[str]] = {
        "claim": CLAIM_VERDICT_LABELS,
        "claim_multimodal": CLAIM_VERDICT_LABELS,
        "plan": plan_audit.PLAN_VERDICT_LABELS,
        "rerank": frozenset(RERANK_BAND_LABELS),
    }
    if label not in valid_map[audit_kind]:
        raise ValueError(f"Invalid label {label!r} for audit_kind={audit_kind!r}")
    return label


def _extract_ground_truth(record: Mapping[str, Any], audit_kind: str) -> str:
    for key in ("label", "ground_truth", "expected_label", "expected", "target", "y"):
        if key in record and record[key] is not None:
            return _normalize_ground_truth(record[key], audit_kind)
    raise ValueError(f"Record missing ground-truth 'label' field for audit_kind={audit_kind!r}")


def _extract_valid_probs(
    raw: object,
    allowed_labels: Sequence[str],
) -> dict[str, float] | None:
    if not isinstance(raw, Mapping) or not raw:
        return None
    allowed_set = set(allowed_labels)
    parsed: dict[str, float] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or k not in allowed_set:
            return None
        val = _finite_unit_float(v)
        if val is None:
            return None
        parsed[k] = val
    total = sum(parsed.values())
    if abs(total - 1.0) > 0.02:
        return None
    out = {lbl: parsed.get(lbl, 0.0) for lbl in allowed_labels}
    if total > 0.0 and total != 1.0:
        out = {lbl: v / total for lbl, v in out.items()}
    return out


def _synthetic_rerank_inputs(
    lex_score: float,
    *,
    title_only: bool = False,
) -> tuple[dict[str, Any], RelevanceContext]:
    """Build a candidate + RelevanceContext whose lexical evaluation matches ``lex_score``."""
    question = " ".join(_SYNTHETIC_Q_TOKENS)
    context = RelevanceContext(question=question, skip_off_topic=False)
    clamped = min(1.0, max(0.0, lex_score))
    filler_tail = " ".join(f"filler{idx:03d}" for idx in range(24))
    if clamped < 0.06:
        candidate = {
            "title": "unrelated study",
            "abstract": "" if title_only else filler_tail,
        }
        return candidate, context

    if title_only:
        # With title_only=True, effective_denom = max(2.0, title_topic_size * 1.15).
        # Keeping title_topic_size >= 6 ensures effective_denom tracks title size predictably.
        matched_count = max(1, min(len(_SYNTHETIC_Q_TOKENS), round(clamped * 20)))
        title_parts: list[str] = []
        for idx in range(matched_count):
            title_parts.append(_SYNTHETIC_Q_TOKENS[idx])
            title_parts.append(f"pad{idx:02d}")
        candidate = {"title": " ".join(title_parts), "abstract": ""}
        return candidate, context

    # With 62 query tokens, denom = 6.0 + 0.25 * (62 - 6) = 20.0.
    # Each query token placed cleanly in title (separated by filler to prevent bigrams) adds 1/20 = 0.05.
    title_hits = max(1, min(len(_SYNTHETIC_Q_TOKENS), round(clamped * 20.0)))
    residual = clamped - (title_hits * 0.05)
    abstract_parts = [f"filler{idx:03d}" for idx in range(24)]
    if residual >= 0.02 and title_hits < len(_SYNTHETIC_Q_TOKENS):
        # One query token only in abstract adds 0.65 / 20.0 = 0.0325.
        abstract_parts.append(_SYNTHETIC_Q_TOKENS[title_hits])
    title_parts = []
    for idx in range(title_hits):
        title_parts.append(_SYNTHETIC_Q_TOKENS[idx])
        title_parts.append(f"pad{idx:02d}")
    candidate = {
        "title": " ".join(title_parts),
        "abstract": " ".join(abstract_parts),
    }
    return candidate, context


def _load_image_parts_for_live(record: Mapping[str, Any]) -> list[tuple[str, bytes]]:
    raw_parts = record.get("image_parts")
    if isinstance(raw_parts, Sequence) and not isinstance(raw_parts, (str, bytes)):
        out: list[tuple[str, bytes]] = []
        for item in raw_parts:
            if not isinstance(item, Mapping):
                raise ValueError("image_parts entries must be objects with mime_type and data_b64")
            mime = str(item.get("mime_type", "")).strip()
            b64 = item.get("data_b64")
            if not isinstance(b64, str) or not mime:
                raise ValueError("Invalid image_parts item")
            out.append((mime, base64.b64decode(b64)))
        return out

    raw_paths = record.get("image_paths")
    if isinstance(raw_paths, Sequence) and not isinstance(raw_paths, (str, bytes)):
        out = []
        for raw_p in raw_paths:
            if not isinstance(raw_p, str) or not raw_p.strip():
                raise ValueError("image_paths entries must be non-empty paths")
            p = Path(raw_p)
            data = _read_regular_file_bounded(
                p, max_bytes=decision_client.MAX_MULTIMODAL_PART_BYTES
            )
            mime = "application/pdf" if p.suffix.casefold() == ".pdf" else "image/png"
            out.append((mime, data))
        return out
    return []


def _score_live_record(record: Mapping[str, Any], audit_kind: str) -> dict[str, Any]:
    """Run live Decisions API evaluation on one labeled record without bypassing opt-in gates."""
    input_text = record.get("input_text") or record.get("prompt") or record.get("text")
    if not isinstance(input_text, str) or not input_text.strip():
        raise ValueError(f"--live record for {audit_kind} requires non-empty 'input_text'")

    model_override = record.get("model") if isinstance(record.get("model"), str) else None
    if model_override in {"", "unknown"}:
        model_override = None

    if audit_kind == "sentinel":
        questions = [decision_client.make_sentinel_question()]
        res = decision_client.evaluate_decisions_with_meta(
            input_text,
            questions,
            model=model_override,
            opt_in_gate="audit",
            diag_tool="decision_claim_audit",
        )
        if res is None:
            raise RuntimeError(
                "Live Decisions API call returned None for sentinel (check opt-in env and live resolver mode)"
            )
        answers, provider_name, model_name = res
        ans = answers.get(decision_client.SENTINEL_QUESTION_ID)
        return {
            **record,
            "provider": provider_name,
            "model": model_name,
            "probability": ans.probability if ans is not None else None,
        }

    if audit_kind == "plan":
        questions = [
            decision_client.DecisionQuestion(
                question_id="q1",
                kind="choice",
                instructions=(
                    "Evaluate whether the cited source evidence for planned claim-source pair q1 "
                    "supports_claim, is partial_or_weak, is not_addressed, or contradicts_claim."
                ),
                criteria=_PLAN_CRITERIA,
            )
        ]
        res = decision_client.evaluate_decisions_with_meta(
            input_text,
            questions,
            model=model_override,
            opt_in_gate="audit",
            diag_tool="decision_plan_audit",
        )
        if res is None:
            raise RuntimeError(
                "Live Decisions API call returned None for plan (check opt-in env and live resolver mode)"
            )
        answers, provider_name, model_name = res
        ans = answers.get("q1")
        return {
            **record,
            "provider": provider_name,
            "model": model_name,
            "choice": ans.choice if ans is not None else None,
            "probabilities": dict(ans.probabilities)
            if ans is not None and ans.probabilities is not None
            else None,
        }

    if audit_kind in {"claim", "claim_multimodal"}:
        is_mm = audit_kind == "claim_multimodal"
        questions = [
            decision_client.DecisionQuestion(
                question_id="q1",
                kind="choice",
                instructions=(
                    "Classify whether draft claim q1 is supported, extrapolatory, or "
                    "contradicted by its cited source passage(s)."
                    if is_mm
                    else "Classify whether draft claim q1 is supported, overclaims, contradicted, "
                    "or not_addressed by its cited source passage(s)."
                ),
                criteria=_MULTIMODAL_CLAIM_CRITERIA if is_mm else _CLAIM_CRITERIA,
            ),
            decision_client.DecisionQuestion(
                question_id="q1_rev",
                kind="noul",
                instructions=(
                    "Does draft claim q1 reverse, negate, or directly invert the direction "
                    "or meaning of its cited source passage(s)?"
                ),
                criteria=None if is_mm else claim_audit._CLAIM_REVERSAL_CRITERIA,  # noqa: SLF001
            ),
        ]
        image_parts = _load_image_parts_for_live(record) if audit_kind == "claim_multimodal" else []
        if image_parts:
            res = decision_client.evaluate_multimodal_decisions_with_meta(
                input_text,
                image_parts,
                questions,
                model=model_override,
                opt_in_gate="audit",
                diag_tool="decision_multimodal_audit",
            )
        else:
            res = decision_client.evaluate_decisions_with_meta(
                input_text,
                questions,
                model=model_override,
                opt_in_gate="audit",
                diag_tool=(
                    "decision_multimodal_audit"
                    if audit_kind == "claim_multimodal"
                    else "decision_claim_audit"
                ),
            )
        if res is None:
            raise RuntimeError(
                f"Live Decisions API call returned None for {audit_kind} "
                "(check opt-in env and live resolver mode)"
            )
        answers, provider_name, model_name = res
        choice_ans = answers.get("q1")
        rev_ans = answers.get("q1_rev")
        return {
            **record,
            "provider": provider_name,
            "model": model_name,
            "choice": choice_ans.choice if choice_ans is not None else None,
            "probabilities": dict(choice_ans.probabilities)
            if choice_ans is not None and choice_ans.probabilities is not None
            else None,
            "reversal_probability": rev_ans.probability if rev_ans is not None else None,
        }

    # rerank
    questions = [
        decision_client.DecisionQuestion(
            question_id="p01_fit",
            kind="noul",
            instructions=(
                "Does paper p01 belong to the same academic discipline and subject domain "
                "as the research question (not a cross-discipline false friend)?"
            ),
            criteria=rerank._FIT_CRITERIA,  # noqa: SLF001
        ),
        decision_client.DecisionQuestion(
            question_id="p01_support",
            kind="noul",
            instructions=(
                "Does paper p01 provide substantive evidence, analysis, or conceptual "
                "support relevant to answering the research question?"
            ),
            criteria=rerank._SUPPORT_CRITERIA,  # noqa: SLF001
        ),
        decision_client.DecisionQuestion(
            question_id="p01_type",
            kind="choice",
            instructions="Classify paper p01's methodology or document type from its metadata.",
            criteria=_STUDY_TYPE_CRITERIA,
        ),
    ]
    res = decision_client.evaluate_decisions_with_meta(
        input_text,
        questions,
        model=model_override,
        opt_in_gate="rerank",
        diag_tool="decision_rerank",
    )
    if res is None:
        raise RuntimeError(
            "Live Decisions API call returned None for rerank (check opt-in env and live resolver mode)"
        )
    answers, provider_name, model_name = res
    ans_fit = answers.get("p01_fit")
    ans_sup = answers.get("p01_support")
    ans_type = answers.get("p01_type")
    return {
        **record,
        "provider": provider_name,
        "model": model_name,
        "discipline_fit": ans_fit.probability if ans_fit is not None else None,
        "supports_argument": ans_sup.probability if ans_sup is not None else None,
        "study_type": ans_type.choice if ans_type is not None else "other_or_unclear_type",
    }


def _evaluate_one_record(raw_record: Mapping[str, Any], *, live: bool) -> _EvaluatedSample:
    raw_kind = raw_record.get("audit_kind")
    if not isinstance(raw_kind, str) or raw_kind.strip() not in VALID_AUDIT_KINDS:
        raise ValueError(
            f"Record audit_kind must be one of {sorted(VALID_AUDIT_KINDS)}, got {raw_kind!r}"
        )
    audit_kind = raw_kind.strip()

    record: dict[str, Any] = (
        _score_live_record(raw_record, audit_kind) if live else dict(raw_record)
    )

    provider = str(
        record.get("provider") or record.get("resolved_provider") or "offline_fixture"
    ).strip()
    model = str(record.get("model") or record.get("resolved_model") or "unknown").strip()
    prompt_version = str(
        record.get("prompt_version") or DEFAULT_PROMPT_VERSIONS[audit_kind]
    ).strip()
    true_label = _extract_ground_truth(record, audit_kind)

    if audit_kind in {"claim", "claim_multimodal"}:
        raw_probs_in = record.get("probabilities")
        norm_probs_in: dict[str, Any] | None = None
        if isinstance(raw_probs_in, Mapping):
            norm_probs_in = {}
            for k, v in raw_probs_in.items():
                canon_k = normalize_claim_verdict_label(k) or str(k)
                if canon_k in norm_probs_in:
                    norm_probs_in = None
                    break
                norm_probs_in[canon_k] = v
        probs = _extract_valid_probs(norm_probs_in, CLAIM_LABELS)
        raw_choice = normalize_claim_verdict_label(record.get("choice"))
        if raw_choice is None and probs is not None:
            raw_choice = max(CLAIM_LABELS, key=lambda lbl: (probs[lbl], lbl))
        choice_ans = (
            decision_client.DecisionAnswer(
                question_id="q1",
                kind="choice",
                choice=raw_choice if isinstance(raw_choice, str) else None,
                probabilities=probs,
            )
            if (raw_choice is not None or probs is not None)
            else None
        )
        raw_rev = (
            record["reversal_probability"]
            if "reversal_probability" in record
            else record.get("probability")
        )
        rev_prob = _finite_unit_float(raw_rev)
        rev_ans = (
            decision_client.DecisionAnswer(question_id="q1_rev", kind="noul", probability=rev_prob)
            if rev_prob is not None
            else None
        )
        reduced = reduce_claim_grounding_answer(choice_ans, rev_ans)
        pred_label = reduced if reduced is not None else "uncertain"
        abstained = pred_label == "uncertain"
        p_con = probs["contradicted"] if probs is not None else None
        if p_con is not None and rev_prob is not None:
            contra_score: float | None = max(p_con, rev_prob)
        elif p_con is not None:
            contra_score = p_con
        else:
            contra_score = rev_prob
        max_conf = max(probs.values()) if probs is not None else None
        saved = {
            **record,
            "provider": provider,
            "model": model,
            "prompt_version": prompt_version,
            "audit_kind": audit_kind,
            "label": true_label,
            "predicted_label": pred_label,
        }
        return _EvaluatedSample(
            provider=provider,
            model=model,
            prompt_version=prompt_version,
            audit_kind=audit_kind,
            true_label=true_label,
            pred_label=pred_label,
            abstained=abstained,
            class_labels=CLAIM_LABELS,
            probs=probs,
            binary_prob=None,
            binary_positive=None,
            contradiction_score=contra_score,
            sentinel_score=None,
            max_confidence=max_conf,
            raw_record=saved,
        )

    if audit_kind == "plan":
        raw_probs_in = record.get("probabilities")
        norm_probs_in: dict[str, Any] | None = None
        if isinstance(raw_probs_in, Mapping):
            norm_probs_in = {}
            for k, v in raw_probs_in.items():
                if isinstance(k, str):
                    canon_k = audit_cache.LEGACY_PLAN_LABEL_ALIASES.get(k, k)
                else:
                    canon_k = str(k)
                if canon_k in norm_probs_in:
                    norm_probs_in = None
                    break
                norm_probs_in[canon_k] = v
        probs = _extract_valid_probs(norm_probs_in, PLAN_LABELS)
        raw_choice_raw = record.get("choice")
        raw_choice = (
            audit_cache.LEGACY_PLAN_LABEL_ALIASES.get(raw_choice_raw, raw_choice_raw)
            if isinstance(raw_choice_raw, str)
            else raw_choice_raw
        )
        if raw_choice is None and probs is not None:
            raw_choice = max(PLAN_LABELS, key=lambda lbl: (probs[lbl], lbl))
        reduced_plan: str | None = None
        if isinstance(raw_choice, str) and raw_choice in plan_audit.PLAN_VERDICT_LABELS:
            ans = decision_client.DecisionAnswer(
                question_id="q1",
                kind="choice",
                choice=raw_choice,
                probabilities=probs,
            )
            reduced_plan = plan_audit.resolve_plan_verdict_label(ans)
        pred_label = reduced_plan if reduced_plan is not None else "uncertain"
        abstained = pred_label == "uncertain"
        contra_score = probs["contradicts_claim"] if probs is not None else None
        max_conf = max(probs.values()) if probs is not None else None
        saved = {
            **record,
            "provider": provider,
            "model": model,
            "prompt_version": prompt_version,
            "audit_kind": audit_kind,
            "label": true_label,
            "predicted_label": pred_label,
        }
        return _EvaluatedSample(
            provider=provider,
            model=model,
            prompt_version=prompt_version,
            audit_kind=audit_kind,
            true_label=true_label,
            pred_label=pred_label,
            abstained=abstained,
            class_labels=PLAN_LABELS,
            probs=probs,
            binary_prob=None,
            binary_positive=None,
            contradiction_score=contra_score,
            sentinel_score=None,
            max_confidence=max_conf,
            raw_record=saved,
        )

    if audit_kind == "sentinel":
        raw_prob = record.get("probability")
        if raw_prob is None and isinstance(record.get("probabilities"), Mapping):
            raw_prob = record["probabilities"].get("flagged")
        prob = _finite_unit_float(raw_prob)
        ans = (
            decision_client.DecisionAnswer(
                question_id=decision_client.SENTINEL_QUESTION_ID,
                kind="noul",
                probability=prob,
            )
            if prob is not None
            else None
        )
        flagged = decision_client.evaluate_sentinel_answer(ans)
        if flagged is True:
            pred_label = "flagged"
        elif flagged is False:
            pred_label = "clean"
        else:
            pred_label = "uncertain"
        abstained = pred_label == "uncertain"
        saved = {
            **record,
            "provider": provider,
            "model": model,
            "prompt_version": prompt_version,
            "audit_kind": audit_kind,
            "label": true_label,
            "predicted_label": pred_label,
        }
        return _EvaluatedSample(
            provider=provider,
            model=model,
            prompt_version=prompt_version,
            audit_kind=audit_kind,
            true_label=true_label,
            pred_label=pred_label,
            abstained=abstained,
            class_labels=SENTINEL_LABELS,
            probs=None,
            binary_prob=prob,
            binary_positive=(true_label == "flagged"),
            contradiction_score=None,
            sentinel_score=prob,
            max_confidence=(max(prob, 1.0 - prob) if prob is not None else None),
            raw_record=saved,
        )

    # rerank
    fit = _finite_unit_float(record.get("discipline_fit"))
    sup = _finite_unit_float(record.get("supports_argument"))
    raw_study = record.get("study_type")
    study_type = (
        raw_study.strip().casefold()
        if isinstance(raw_study, str) and raw_study.strip().casefold() in VALID_STUDY_TYPES
        else "other_or_unclear_type"
    )
    lex_score = _finite_unit_float(record.get("lex_score"))
    if lex_score is None:
        lex_score = 0.5
    probs = _extract_valid_probs(record.get("probabilities"), RERANK_BAND_LABELS)

    if isinstance(record.get("candidate"), Mapping) and isinstance(record.get("question"), str):
        candidate = dict(record["candidate"])
        sub_qs = record.get("sub_questions")
        rubric = record.get("rubric_criteria")
        context = RelevanceContext(
            question=record["question"],
            sub_questions=tuple(sub_qs) if isinstance(sub_qs, Sequence) else (),
            rubric_criteria=tuple(rubric) if isinstance(rubric, Sequence) else (),
            skip_off_topic=False,
        )
    else:
        candidate, context = _synthetic_rerank_inputs(
            lex_score,
            title_only=bool(record.get("title_only", False)),
        )

    if fit is not None and sup is not None:
        verdict = DecisionVerdict(
            discipline_fit=fit,
            supports_argument=sup,
            study_type=study_type,
        )
        verdicts_map: dict[int, DecisionVerdict] = {0: verdict}
        sem = (0.55 * fit) + (0.45 * sup)
        blended: float | None = (0.35 * lex_score) + (0.65 * sem)
    else:
        verdicts_map = {}
        blended = None

    ranked = apply_decision_verdicts([candidate], verdicts_map, context, skip_off_topic=False)
    if ranked:
        pred_label = ranked[0][1].verdict.band
        abstained = False
    else:
        pred_label = "uncertain"
        abstained = True

    saved = {
        **record,
        "provider": provider,
        "model": model,
        "prompt_version": prompt_version,
        "audit_kind": audit_kind,
        "label": true_label,
        "predicted_label": pred_label,
    }
    return _EvaluatedSample(
        provider=provider,
        model=model,
        prompt_version=prompt_version,
        audit_kind=audit_kind,
        true_label=true_label,
        pred_label=pred_label,
        abstained=abstained,
        class_labels=RERANK_BAND_LABELS,
        probs=probs,
        binary_prob=blended,
        binary_positive=(true_label in {"strong", "partial"}),
        contradiction_score=None,
        sentinel_score=None,
        max_confidence=(
            max(probs.values())
            if probs is not None
            else (max(blended, 1.0 - blended) if blended is not None else None)
        ),
        raw_record=saved,
    )


def _compute_classification_metrics(
    pairs: Sequence[tuple[str, str]],
    labels: Sequence[str],
    *,
    weights: Sequence[float] | None = None,
) -> dict[str, dict[str, float | int]]:
    out: dict[str, dict[str, float | int]] = {}
    for lbl in labels:
        tp = 0.0
        fp = 0.0
        fn = 0.0
        support = 0.0
        for idx, (truth, pred) in enumerate(pairs):
            w = weights[idx] if weights is not None else 1.0
            if truth == lbl:
                support += w
            if truth == lbl and pred == lbl:
                tp += w
            elif truth != lbl and pred == lbl:
                fp += w
            elif truth == lbl and pred != lbl:
                fn += w
        precision = tp / (tp + fp) if (tp + fp) > 0.0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0.0 else 0.0
        f1 = (
            (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0.0 else 0.0
        )
        entry: dict[str, float | int] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
        if weights is None:
            entry["support"] = int(round(support))
            entry["tp"] = int(round(tp))
            entry["fp"] = int(round(fp))
            entry["fn"] = int(round(fn))
        else:
            entry["weighted_support"] = support
            entry["ppv"] = precision
        out[lbl] = entry
    return out


def _compute_reliability_and_ece(
    conf_outcomes: Sequence[tuple[float, float]],
    *,
    bins: int,
) -> tuple[float | None, list[dict[str, Any]]]:
    if not conf_outcomes:
        return None, [
            {
                "bin_lo": idx / bins,
                "bin_hi": (idx + 1) / bins,
                "count": 0,
                "mean_pred": None,
                "empirical_rate": None,
            }
            for idx in range(bins)
        ]

    bin_items: list[list[tuple[float, float]]] = [[] for _ in range(bins)]
    for prob, outcome in conf_outcomes:
        clamped = min(1.0, max(0.0, prob))
        b_idx = min(bins - 1, int(clamped * bins))
        bin_items[b_idx].append((clamped, outcome))

    total = len(conf_outcomes)
    ece = 0.0
    table: list[dict[str, Any]] = []
    for idx, bucket in enumerate(bin_items):
        lo = idx / bins
        hi = (idx + 1) / bins
        if not bucket:
            table.append(
                {
                    "bin_lo": lo,
                    "bin_hi": hi,
                    "count": 0,
                    "mean_pred": None,
                    "empirical_rate": None,
                }
            )
            continue
        mean_pred = sum(p for p, _ in bucket) / len(bucket)
        emp_rate = sum(y for _, y in bucket) / len(bucket)
        ece += (len(bucket) / total) * abs(emp_rate - mean_pred)
        table.append(
            {
                "bin_lo": lo,
                "bin_hi": hi,
                "count": len(bucket),
                "mean_pred": mean_pred,
                "empirical_rate": emp_rate,
            }
        )
    return ece, table


def _compute_brier_metrics(
    samples: Sequence[_EvaluatedSample],
) -> tuple[str | None, float | None, float | None, float | None]:
    multiclass_samples = [s for s in samples if s.probs is not None]
    if len(multiclass_samples) == len(samples) and multiclass_samples:
        labels = multiclass_samples[0].class_labels
        n = len(multiclass_samples)
        counts = Counter(s.true_label for s in multiclass_samples)
        base_rates = {lbl: counts.get(lbl, 0) / n for lbl in labels}
        brier_sum = 0.0
        for s in multiclass_samples:
            if s.probs is None:
                continue
            brier_sum += sum(
                (s.probs.get(lbl, 0.0) - (1.0 if s.true_label == lbl else 0.0)) ** 2
                for lbl in labels
            )
        bs = brier_sum / n
        bs_clim = sum(base_rates[lbl] * (1.0 - base_rates[lbl]) for lbl in labels)
        bss = (1.0 - (bs / bs_clim)) if bs_clim > 0.0 else None
        return "multiclass", bs, bs_clim, bss

    binary_samples = [
        s for s in samples if s.binary_prob is not None and s.binary_positive is not None
    ]
    if binary_samples:
        n = len(binary_samples)
        y_vals = [1.0 if s.binary_positive else 0.0 for s in binary_samples]
        p_vals = [float(s.binary_prob) for s in binary_samples if s.binary_prob is not None]
        y_bar = sum(y_vals) / n
        bs = sum((p - y) ** 2 for p, y in zip(p_vals, y_vals, strict=True)) / n
        bs_clim = y_bar * (1.0 - y_bar)
        bss = (1.0 - (bs / bs_clim)) if bs_clim > 0.0 else None
        return "binary", bs, bs_clim, bss

    return None, None, None, None


def _compute_prior_adjustment(
    samples: Sequence[_EvaluatedSample],
    target_prior: Mapping[str, float],
) -> dict[str, Any] | None:
    if not samples or not target_prior:
        return None
    labels = samples[0].class_labels
    applicable_keys = [k for k in target_prior if k in labels]
    if not applicable_keys:
        return None

    n = len(samples)
    counts = Counter(s.true_label for s in samples)
    source_priors = {lbl: counts.get(lbl, 0) / n for lbl in labels}
    for k in applicable_keys:
        if source_priors.get(k, 0.0) <= 0.0:
            return {
                "applied": False,
                "reason": f"Target label {k!r} has zero samples in bucket",
                "source_priors": source_priors,
                "target_priors": None,
                "accuracy": None,
                "per_label": {},
            }

    specified_sum = sum(target_prior[k] for k in applicable_keys)
    unspecified = [lbl for lbl in labels if lbl not in applicable_keys]
    if unspecified:
        unspec_src_sum = sum(source_priors[lbl] for lbl in unspecified)
        rem = max(0.0, 1.0 - specified_sum)
        target_priors: dict[str, float] = {}
        for lbl in labels:
            if lbl in applicable_keys:
                target_priors[lbl] = target_prior[lbl]
            elif unspec_src_sum > 0.0:
                target_priors[lbl] = rem * (source_priors[lbl] / unspec_src_sum)
            else:
                target_priors[lbl] = rem / len(unspecified)
    else:
        target_priors = {lbl: target_prior[lbl] for lbl in labels}

    weights: list[float] = []
    for s in samples:
        src_p = source_priors.get(s.true_label, 0.0)
        tgt_p = target_priors.get(s.true_label, 0.0)
        weights.append((tgt_p / src_p) if src_p > 0.0 else 0.0)

    total_weight = sum(weights)
    if total_weight <= 0.0:
        return None

    pairs = [(s.true_label, s.pred_label) for s in samples]
    correct_weight = sum(w for w, (t, p) in zip(weights, pairs, strict=True) if t == p)
    all_labels = tuple(dict.fromkeys([*labels, *(p for _, p in pairs)]))
    per_label = _compute_classification_metrics(pairs, all_labels, weights=weights)
    return {
        "applied": True,
        "source_priors": source_priors,
        "target_priors": target_priors,
        "accuracy": correct_weight / total_weight,
        "per_label": per_label,
    }


def _binary_threshold_sweep(
    scored_pairs: Sequence[tuple[float, bool, float]],
    *,
    positive_label: str,
    current_threshold: float,
    cost_fp: float,
    cost_fn: float,
) -> dict[str, Any] | None:
    if not scored_pairs:
        return None
    total_weight = sum(w for _, _, w in scored_pairs)
    if total_weight <= 0.0:
        return None

    analytical = cost_fp / (cost_fp + cost_fn)
    grid_points = sorted(
        {
            *(round(step * 0.05, 4) for step in range(1, 20)),
            round(analytical, 6),
            round(current_threshold, 6),
        }
    )

    grid: list[dict[str, Any]] = []
    best_thresh = grid_points[0]
    best_cost = float("inf")
    best_dist = float("inf")

    for thresh in grid_points:
        tp = 0.0
        fp = 0.0
        fn = 0.0
        tn = 0.0
        for score, is_pos, w in scored_pairs:
            pred_pos = score >= thresh
            if pred_pos and is_pos:
                tp += w
            elif pred_pos and not is_pos:
                fp += w
            elif not pred_pos and is_pos:
                fn += w
            else:
                tn += w
        exp_cost = ((cost_fp * fp) + (cost_fn * fn)) / total_weight
        ppv = tp / (tp + fp) if (tp + fp) > 0.0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0.0 else 0.0
        grid.append(
            {
                "threshold": thresh,
                "expected_cost": exp_cost,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "ppv": ppv,
                "recall": recall,
            }
        )
        dist = abs(thresh - analytical)
        if exp_cost < best_cost - 1e-12 or (
            abs(exp_cost - best_cost) <= 1e-12 and dist < best_dist - 1e-12
        ):
            best_cost = exp_cost
            best_thresh = thresh
            best_dist = dist

    return {
        "positive_label": positive_label,
        "current_threshold": current_threshold,
        "analytical_bayes_cutoff": analytical,
        "empirical_optimal_threshold": best_thresh,
        "empirical_min_expected_cost": best_cost,
        "grid": grid,
    }


def _uncertainty_tau_sweep(
    samples: Sequence[_EvaluatedSample],
) -> dict[str, Any] | None:
    prob_samples = [s for s in samples if s.probs is not None and s.max_confidence is not None]
    if not prob_samples:
        return None
    labels = prob_samples[0].class_labels
    grid_taus = [round(0.35 + 0.05 * i, 2) for i in range(13)]
    grid: list[dict[str, Any]] = []
    best_tau = grid_taus[0]
    best_score = -1.0

    for tau in grid_taus:
        abstained = 0
        non_abstained_pairs: list[tuple[str, str]] = []
        for s in prob_samples:
            if s.probs is None or s.max_confidence is None:
                continue
            if s.max_confidence < tau:
                abstained += 1
            else:
                top = max(labels, key=lambda lbl: (s.probs.get(lbl, 0.0), lbl))
                non_abstained_pairs.append((s.true_label, top))
        n = len(prob_samples)
        abst_rate = abstained / n
        coverage = 1.0 - abst_rate
        if non_abstained_pairs:
            sel_acc = sum(1 for t, p in non_abstained_pairs if t == p) / len(non_abstained_pairs)
            per_lbl = _compute_classification_metrics(non_abstained_pairs, labels)
            active_lbls = [lbl for lbl in labels if per_lbl[lbl]["support"] > 0]
            sel_macro_f1 = (
                sum(float(per_lbl[lbl]["f1"]) for lbl in active_lbls) / len(active_lbls)
                if active_lbls
                else 0.0
            )
        else:
            sel_acc = None
            sel_macro_f1 = None
        grid.append(
            {
                "tau": tau,
                "abstention_rate": abst_rate,
                "coverage": coverage,
                "selective_accuracy": sel_acc,
                "selective_macro_f1": sel_macro_f1,
            }
        )
        if sel_acc is not None and coverage >= 0.5:
            # Prefer highest selective accuracy while breaking ties toward higher coverage (lower tau).
            score = sel_acc + 1e-4 * coverage
            if score > best_score:
                best_score = score
                best_tau = tau

    return {
        "recommended_tau": best_tau,
        "grid": grid,
    }


def compute_risk_histogram(
    samples: Sequence[_EvaluatedSample],
    *,
    bins: int = 10,
) -> list[dict[str, Any]]:
    """Build equal-width confidence bins counting right vs. wrong vs. abstained decisions."""
    table: list[dict[str, Any]] = [
        {
            "bin_lo": idx / bins,
            "bin_hi": (idx + 1) / bins,
            "correct": 0,
            "wrong": 0,
            "abstained": 0,
            "total": 0,
            "error_rate": None,
        }
        for idx in range(bins)
    ]
    for s in samples:
        if s.max_confidence is None:
            continue
        clamped = min(1.0, max(0.0, s.max_confidence))
        b_idx = min(bins - 1, int(clamped * bins))
        row = table[b_idx]
        row["total"] += 1
        if s.abstained:
            row["abstained"] += 1
        elif s.pred_label == s.true_label:
            row["correct"] += 1
        else:
            row["wrong"] += 1
    for row in table:
        decided = row["correct"] + row["wrong"]
        row["error_rate"] = (row["wrong"] / decided) if decided > 0 else None
    return table


def compute_order_invariance(paired_records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute option-order flip rate and max probability delta across swapped-order pairs."""
    flips = 0
    max_deltas: list[float] = []
    for rec in paired_records:
        f_choice = normalize_claim_verdict_label(rec.get("forward_choice")) or rec.get(
            "forward_choice"
        )
        r_choice = normalize_claim_verdict_label(rec.get("reverse_choice")) or rec.get(
            "reverse_choice"
        )
        if f_choice != r_choice:
            flips += 1
        f_probs = rec.get("forward_probs")
        r_probs = rec.get("reverse_probs")
        if isinstance(f_probs, Mapping) and isinstance(r_probs, Mapping):
            keys = set(f_probs.keys()) | set(r_probs.keys())
            deltas = []
            for k in keys:
                fv = _finite_unit_float(f_probs.get(k, 0.0))
                rv = _finite_unit_float(r_probs.get(k, 0.0))
                if fv is not None and rv is not None:
                    deltas.append(abs(fv - rv))
            if deltas:
                max_deltas.append(max(deltas))
    count = len(paired_records)
    return {
        "pair_count": count,
        "flip_count": flips,
        "flip_rate": (flips / count) if count > 0 else 0.0,
        "mean_max_delta_p": (sum(max_deltas) / len(max_deltas)) if max_deltas else 0.0,
        "max_delta_p": max(max_deltas) if max_deltas else 0.0,
    }


def _evaluate_bucket(
    key: tuple[str, str, str, str],
    samples: Sequence[_EvaluatedSample],
    *,
    bins: int,
    target_prior: Mapping[str, float] | None,
    cost_fp: float,
    cost_fn: float,
) -> dict[str, Any]:
    provider, model, prompt_version, audit_kind = key
    labels = samples[0].class_labels
    canonical_samples = [s for s in samples if s.true_label not in EVAL_ONLY_BUCKETS]
    eval_only_samples = [s for s in samples if s.true_label in EVAL_ONLY_BUCKETS]

    eval_only_buckets: dict[str, dict[str, Any]] = {}
    for s in eval_only_samples:
        entry = eval_only_buckets.setdefault(
            s.true_label, {"count": 0, "predicted_distribution": {}}
        )
        entry["count"] += 1
        dist = entry["predicted_distribution"]
        dist[s.pred_label] = dist.get(s.pred_label, 0) + 1

    active_samples = canonical_samples if canonical_samples else list(samples)
    n = len(active_samples)
    truth_counts = Counter(s.true_label for s in active_samples)
    class_base_rates = {lbl: truth_counts.get(lbl, 0) / n for lbl in labels}

    pairs = [(s.true_label, s.pred_label) for s in active_samples]
    overall_accuracy = sum(1 for t, p in pairs if t == p) / n if canonical_samples else None
    abstained = [s for s in active_samples if s.abstained]
    non_abstained = [s for s in active_samples if not s.abstained]
    abstention_count = len(abstained)
    abstention_rate = abstention_count / n
    non_abstained_count = len(non_abstained)
    selective_accuracy = (
        sum(1 for s in non_abstained if s.true_label == s.pred_label) / non_abstained_count
        if (canonical_samples and non_abstained_count > 0)
        else None
    )

    all_labels = tuple(dict.fromkeys([*labels, *(p for _, p in pairs)]))
    per_label = _compute_classification_metrics(pairs, all_labels)
    non_abstained_pairs = [(s.true_label, s.pred_label) for s in non_abstained]
    selective_per_label = (
        _compute_classification_metrics(non_abstained_pairs, labels)
        if non_abstained_pairs
        else {
            lbl: {
                "support": 0,
                "tp": 0,
                "fp": 0,
                "fn": 0,
                "precision": 0.0,
                "recall": 0.0,
                "f1": 0.0,
            }
            for lbl in labels
        }
    )

    conf_outcomes: list[tuple[float, float]] = []
    for s in canonical_samples:
        if s.probs is not None:
            top = max(labels, key=lambda lbl: (s.probs.get(lbl, 0.0), lbl))
            conf_outcomes.append((s.probs.get(top, 0.0), 1.0 if s.true_label == top else 0.0))
        elif s.binary_prob is not None and s.binary_positive is not None:
            conf_outcomes.append((s.binary_prob, 1.0 if s.binary_positive else 0.0))

    ece, reliability_bins = _compute_reliability_and_ece(conf_outcomes, bins=bins)
    risk_histogram = compute_risk_histogram(canonical_samples, bins=bins)
    brier_mode, brier_score, clim_brier, bss = _compute_brier_metrics(canonical_samples)
    prior_adjusted = (
        _compute_prior_adjustment(canonical_samples, target_prior)
        if (target_prior is not None and canonical_samples)
        else None
    )

    # Compute sample weights (target-prior reweighted when applicable) for expected-cost sweep.
    sample_weights = [1.0] * len(canonical_samples)
    if prior_adjusted is not None and prior_adjusted.get("applied") is True:
        src_p = prior_adjusted["source_priors"]
        tgt_p = prior_adjusted["target_priors"]
        sample_weights = [
            (tgt_p[s.true_label] / src_p[s.true_label]) if src_p[s.true_label] > 0.0 else 1.0
            for s in canonical_samples
        ]

    contradiction_sweep: dict[str, Any] | None = None
    sentinel_sweep: dict[str, Any] | None = None
    rerank_sweep: dict[str, Any] | None = None

    if audit_kind in {"claim", "claim_multimodal"}:
        scored = [
            (s.contradiction_score, s.true_label == "contradicted", w)
            for s, w in zip(canonical_samples, sample_weights, strict=True)
            if s.contradiction_score is not None
        ]
        contradiction_sweep = _binary_threshold_sweep(
            scored,
            positive_label="contradicted",
            current_threshold=claim_audit.REVERSAL_PROMOTION_THRESHOLD,
            cost_fp=cost_fp,
            cost_fn=cost_fn,
        )
    elif audit_kind == "plan":
        scored = [
            (s.contradiction_score, s.true_label == "contradicts_claim", w)
            for s, w in zip(canonical_samples, sample_weights, strict=True)
            if s.contradiction_score is not None
        ]
        contradiction_sweep = _binary_threshold_sweep(
            scored,
            positive_label="contradicts_claim",
            current_threshold=plan_audit.PLAN_CONTRADICTION_MIN_PROB,
            cost_fp=cost_fp,
            cost_fn=cost_fn,
        )
    elif audit_kind == "sentinel":
        scored = [
            (s.sentinel_score, s.true_label == "flagged", w)
            for s, w in zip(canonical_samples, sample_weights, strict=True)
            if s.sentinel_score is not None
        ]
        sentinel_sweep = _binary_threshold_sweep(
            scored,
            positive_label="flagged",
            current_threshold=decision_client.SENTINEL_THRESHOLD,
            cost_fp=cost_fp,
            cost_fn=cost_fn,
        )
    elif audit_kind == "rerank":
        scored = [
            (s.binary_prob, bool(s.binary_positive), w)
            for s, w in zip(canonical_samples, sample_weights, strict=True)
            if s.binary_prob is not None and s.binary_positive is not None
        ]
        rerank_sweep = _binary_threshold_sweep(
            scored,
            positive_label="relevant_strong_or_partial",
            current_threshold=0.38,
            cost_fp=cost_fp,
            cost_fn=cost_fn,
        )

    tau_sweep = _uncertainty_tau_sweep(canonical_samples)

    candidate_thresholds: dict[str, Any] = {}
    if contradiction_sweep is not None:
        const_name = (
            "PLAN_CONTRADICTION_MIN_PROB"
            if audit_kind == "plan"
            else "CLAIM_CONTRADICTION_OR_REVERSAL_THRESHOLD"
        )
        candidate_thresholds[const_name] = {
            "current": contradiction_sweep["current_threshold"],
            "analytical_bayes": contradiction_sweep["analytical_bayes_cutoff"],
            "empirical_optimal": contradiction_sweep["empirical_optimal_threshold"],
        }
    if sentinel_sweep is not None:
        candidate_thresholds["SENTINEL_THRESHOLD"] = {
            "current": sentinel_sweep["current_threshold"],
            "analytical_bayes": sentinel_sweep["analytical_bayes_cutoff"],
            "empirical_optimal": sentinel_sweep["empirical_optimal_threshold"],
        }
    if rerank_sweep is not None:
        candidate_thresholds["RERANK_BLENDED_THRESHOLD"] = {
            "current": rerank_sweep["current_threshold"],
            "analytical_bayes": rerank_sweep["analytical_bayes_cutoff"],
            "empirical_optimal": rerank_sweep["empirical_optimal_threshold"],
        }
    if tau_sweep is not None:
        candidate_thresholds["UNCERTAINTY_TAU"] = {
            "recommended": tau_sweep["recommended_tau"],
        }

    return {
        "key": {
            "provider": provider,
            "model": model,
            "prompt_version": prompt_version,
            "audit_kind": audit_kind,
        },
        "count": len(samples),
        "canonical_count": len(canonical_samples),
        "eval_only_buckets": eval_only_buckets,
        "class_base_rates": class_base_rates,
        "overall_accuracy": overall_accuracy,
        "abstention_count": abstention_count,
        "abstention_rate": abstention_rate,
        "non_abstained_count": non_abstained_count,
        "selective_accuracy": selective_accuracy,
        "per_label": per_label,
        "selective_per_label": selective_per_label,
        "brier_mode": brier_mode,
        "brier_score": brier_score,
        "climatology_brier_score": clim_brier,
        "brier_skill_score": bss,
        "ece": ece,
        "reliability_bins": reliability_bins,
        "risk_histogram": risk_histogram,
        "prior_adjusted": prior_adjusted,
        "threshold_sweeps": {
            "contradiction": contradiction_sweep,
            "sentinel": sentinel_sweep,
            "rerank": rerank_sweep,
            "uncertainty_tau": tau_sweep,
        },
        "candidate_thresholds": candidate_thresholds,
    }


def evaluate_records(
    records: Sequence[Mapping[str, Any]],
    *,
    bins: int = 10,
    target_prior: Mapping[str, float] | None = None,
    cost_fp: float = 1.0,
    cost_fn: float = 1.0,
    live: bool = False,
    scored_records_out: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate benchmark records grouped by ``(provider, model, prompt_version, audit_kind)``."""
    if isinstance(bins, bool) or not isinstance(bins, int) or bins < 1:
        raise ValueError("--bins must be an integer >= 1")
    fp_cost = _finite_positive_float(cost_fp, "--cost-fp")
    fn_cost = _finite_positive_float(cost_fn, "--cost-fn")
    if not records:
        raise ValueError("records must be non-empty")

    grouped: dict[tuple[str, str, str, str], list[_EvaluatedSample]] = defaultdict(list)
    if scored_records_out is not None:
        scored_records_out.clear()

    for rec in records:
        if not isinstance(rec, Mapping):
            raise ValueError("Each record must be a mapping")
        sample = _evaluate_one_record(rec, live=live)
        bucket_key = (
            sample.provider,
            sample.model,
            sample.prompt_version,
            sample.audit_kind,
        )
        grouped[bucket_key].append(sample)
        if scored_records_out is not None:
            scored_records_out.append(sample.raw_record)

    buckets: list[dict[str, Any]] = []
    summary: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for bucket_key in sorted(grouped):
        bucket_report = _evaluate_bucket(
            bucket_key,
            grouped[bucket_key],
            bins=bins,
            target_prior=target_prior,
            cost_fp=fp_cost,
            cost_fn=fn_cost,
        )
        buckets.append(bucket_report)
        for const_name, vals in bucket_report["candidate_thresholds"].items():
            summary[const_name].append(
                {
                    "bucket": bucket_report["key"],
                    **vals,
                }
            )

    return {
        "schema_version": 1,
        "mode": "live" if live else "offline",
        "bins": bins,
        "cost_fp": fp_cost,
        "cost_fn": fn_cost,
        "target_prior": dict(target_prior) if target_prior is not None else None,
        "total_records": len(records),
        "buckets": buckets,
        "candidate_threshold_summary": dict(summary),
    }


def _fmt_num(val: float | None, digits: int = 4) -> str:
    if val is None:
        return "n/a"
    return f"{val:.{digits}f}"


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a structured Markdown calibration report and candidate threshold summary."""
    lines: list[str] = [
        "# Decisions API Calibration Report",
        "",
        f"- **Mode:** `{report['mode']}`",
        f"- **Total records:** {report['total_records']}",
        f"- **Bins:** {report['bins']}",
        f"- **Cost matrix:** `cost_fp={report['cost_fp']}`, `cost_fn={report['cost_fn']}`",
        f"- **Target prior:** `{json.dumps(report['target_prior'], sort_keys=True) if report['target_prior'] else 'none'}`",
        "",
    ]

    for bucket in report["buckets"]:
        key = bucket["key"]
        lines.extend(
            [
                f"## Bucket: `{key['audit_kind']}` — `{key['provider']}` / `{key['model']}` (`{key['prompt_version']}`)",
                "",
                f"- **Count:** {bucket['count']}",
                f"- **Overall accuracy:** {_fmt_num(bucket['overall_accuracy'])}",
                f"- **Abstention rate:** {_fmt_num(bucket['abstention_rate'])} ({bucket['abstention_count']}/{bucket['count']})",
                f"- **Selective accuracy (non-abstained):** {_fmt_num(bucket['selective_accuracy'])} (n={bucket['non_abstained_count']})",
                f"- **ECE:** {_fmt_num(bucket['ece'])}",
                f"- **Brier score ({bucket['brier_mode']}):** {_fmt_num(bucket['brier_score'])} | **Climatology:** {_fmt_num(bucket['climatology_brier_score'])} | **BSS:** {_fmt_num(bucket['brier_skill_score'])}",
                "",
                "### Class Base Rates & Per-Label Metrics (All Records)",
                "",
                "| Label | Base Rate | Support | Precision | Recall | F1 |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        base_rates = bucket["class_base_rates"]
        for lbl, stats in bucket["per_label"].items():
            lines.append(
                f"| `{lbl}` | {_fmt_num(base_rates.get(lbl))} | {stats.get('support', 0)} "
                f"| {_fmt_num(stats['precision'])} | {_fmt_num(stats['recall'])} | {_fmt_num(stats['f1'])} |"
            )

        lines.extend(
            [
                "",
                "### Selective Per-Label Metrics (Non-Abstained Slice)",
                "",
                "| Label | Support | Precision | Recall | F1 |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for lbl, stats in bucket["selective_per_label"].items():
            lines.append(
                f"| `{lbl}` | {stats.get('support', 0)} | {_fmt_num(stats['precision'])} "
                f"| {_fmt_num(stats['recall'])} | {_fmt_num(stats['f1'])} |"
            )

        lines.extend(
            [
                "",
                "### Reliability Bins",
                "",
                "| Bin | Count | Mean Pred | Empirical Rate |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for b in bucket["reliability_bins"]:
            lines.append(
                f"| [{b['bin_lo']:.2f}, {b['bin_hi']:.2f}) | {b['count']} "
                f"| {_fmt_num(b['mean_pred'])} | {_fmt_num(b['empirical_rate'])} |"
            )

        risk_hist = bucket.get("risk_histogram")
        if isinstance(risk_hist, list) and risk_hist:
            lines.extend(
                [
                    "",
                    "### Right-vs.-Wrong Risk Histogram",
                    "",
                    "| Bin | Correct | Wrong | Abstained | Error Rate |",
                    "| --- | ---: | ---: | ---: | ---: |",
                ]
            )
            for b in risk_hist:
                lines.append(
                    f"| [{b['bin_lo']:.2f}, {b['bin_hi']:.2f}) | {b['correct']} "
                    f"| {b['wrong']} | {b['abstained']} | {_fmt_num(b['error_rate'])} |"
                )

        eval_only = bucket.get("eval_only_buckets")
        if isinstance(eval_only, dict) and eval_only:
            lines.extend(
                [
                    "",
                    "### Eval-Only Buckets (§2.3 Separate Reporting)",
                    "",
                    "| Bucket | Count | Predicted Distribution |",
                    "| --- | ---: | --- |",
                ]
            )
            for b_name, b_data in sorted(eval_only.items()):
                lines.append(
                    f"| `{b_name}` | {b_data['count']} "
                    f"| `{json.dumps(b_data['predicted_distribution'], sort_keys=True)}` |"
                )

        prior_adj = bucket.get("prior_adjusted")
        if isinstance(prior_adj, dict) and prior_adj.get("applied") is True:
            lines.extend(
                [
                    "",
                    "### Prior-Adjusted Metrics",
                    "",
                    f"- **Prior-adjusted accuracy:** {_fmt_num(prior_adj.get('accuracy'))}",
                    "",
                    "| Label | Target Prior | Prior-Adjusted PPV | Recall | F1 |",
                    "| --- | ---: | ---: | ---: | ---: |",
                ]
            )
            tgt_p = prior_adj["target_priors"]
            for lbl, stats in prior_adj["per_label"].items():
                if lbl not in tgt_p:
                    continue
                lines.append(
                    f"| `{lbl}` | {_fmt_num(tgt_p.get(lbl))} | {_fmt_num(stats['ppv'])} "
                    f"| {_fmt_num(stats['recall'])} | {_fmt_num(stats['f1'])} |"
                )

        sweeps = bucket["threshold_sweeps"]
        for sweep_name in ("contradiction", "sentinel", "rerank"):
            sw = sweeps.get(sweep_name)
            if not sw:
                continue
            lines.extend(
                [
                    "",
                    f"### Expected-Cost Threshold Sweep ({sweep_name}: `{sw['positive_label']}`)",
                    "",
                    f"- **Current threshold:** {_fmt_num(sw['current_threshold'])}",
                    f"- **Analytical Bayes cutoff (`c_fp / (c_fp + c_fn)`):** {_fmt_num(sw['analytical_bayes_cutoff'])}",
                    f"- **Empirical optimal threshold:** {_fmt_num(sw['empirical_optimal_threshold'])} (min expected cost: {_fmt_num(sw['empirical_min_expected_cost'])})",
                ]
            )

        tau_sw = sweeps.get("uncertainty_tau")
        if tau_sw:
            lines.extend(
                [
                    "",
                    "### Uncertainty Cutoff `tau` Sweep",
                    "",
                    f"- **Recommended `tau`:** {_fmt_num(tau_sw['recommended_tau'], 2)}",
                ]
            )

        lines.append("")

    lines.extend(
        [
            "## Candidate Threshold Summary",
            "",
            "```json",
            json.dumps(report["candidate_threshold_summary"], indent=2, sort_keys=True),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline-first Decisions API calibration, prior-shift, and threshold-sweep CLI."
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Path to labeled JSON or JSONL benchmark dataset.",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output file path (writes to stdout when omitted).",
    )
    parser.add_argument(
        "--bins",
        type=int,
        default=10,
        help="Number of equal-width reliability bins (default: 10).",
    )
    parser.add_argument(
        "--target-prior",
        action="append",
        default=None,
        help="Target class prior as JSON string or label=prob pairs (e.g. contradicted=0.03).",
    )
    parser.add_argument(
        "--cost-fp",
        type=float,
        default=1.0,
        help="False-positive cost for expected-cost threshold sweep (default: 1.0).",
    )
    parser.add_argument(
        "--cost-fn",
        type=float,
        default=1.0,
        help="False-negative cost for expected-cost threshold sweep (default: 1.0).",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        default=False,
        help="Evaluate inputs live via decision_client (disabled by default).",
    )
    parser.add_argument(
        "--save-responses",
        type=Path,
        default=None,
        help="Optional JSONL path to save scored records for reproducible offline re-analysis.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        target_prior = parse_target_prior(args.target_prior)
        records = load_benchmark_records(args.input)
        scored_records: list[dict[str, Any]] = []
        report = evaluate_records(
            records,
            bins=args.bins,
            target_prior=target_prior,
            cost_fp=args.cost_fp,
            cost_fn=args.cost_fn,
            live=bool(args.live),
            scored_records_out=scored_records if args.save_responses is not None else None,
        )
        rendered = (
            json.dumps(report, indent=2, sort_keys=True) + "\n"
            if args.format == "json"
            else render_markdown(report)
        )
        if args.save_responses is not None:
            jsonl_body = "\n".join(json.dumps(row, sort_keys=True) for row in scored_records) + "\n"
            _write_text_atomic(args.save_responses, jsonl_body)
        if args.out is not None:
            _write_text_atomic(args.out, rendered)
        else:
            sys.stdout.write(rendered)
    except (ValueError, RuntimeError, OSError, UnicodeDecodeError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
