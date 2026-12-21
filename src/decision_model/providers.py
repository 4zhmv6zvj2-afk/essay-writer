"""Provider wire builders, response validation, ADC reader, and OAuth token cache."""

from __future__ import annotations

import base64
import json
import math
import os
import stat
import threading
import urllib.parse
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from decision_model.types import (
    DEFAULT_DEADLINE_SECONDS,
    DEFAULT_GOOGLE_MODEL,
    DEFAULT_OPENROUTER_MODEL,
    DEFAULT_PROVIDER_MODELS,
    DEFAULT_TYPESAFE_MODEL,
    GEMINI_PROVIDERS,
    MAX_ADC_FILE_BYTES,
    MAX_MULTIMODAL_PAGES,
    MAX_MULTIMODAL_PART_BYTES,
    MAX_MULTIMODAL_POST_BODY_BYTES,
    MAX_MULTIMODAL_RAW_BYTES,
    MAX_POST_BODY_BYTES,
    MAX_RESPONSE_BYTES,
    NOUL_CRITERIA_PROVIDERS,
    OAUTH_ALLOWED_HOSTS,
    OAUTH_TOKEN_URL,
    PDF_MAGIC,
    PNG_MAGIC,
    AdcAuthorizedUser,
    Clock,
    CredentialBroker,
    DecisionAnswer,
    DecisionQuestion,
    HttpErrorOutcome,
    SystemClock,
    Transport,
    TransportError,
    TransportRequest,
    classify_http_status_detailed,
    valid_header_secret,
)

_PROVIDER_PRIORITY_ORDER: Final[tuple[str, ...]] = (
    "google_ai_studio",
    "typesafe",
    "openrouter",
    "google_cloud",
)


def read_adc_authorized_user_file(
    adc_path: Path,
    *,
    max_bytes: int = MAX_ADC_FILE_BYTES,
) -> AdcAuthorizedUser | None:
    """Read and validate local gcloud ``authorized_user`` ADC JSON without following symlinks."""
    try:
        st = adc_path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > max_bytes:
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(adc_path, flags)
    except OSError:
        return None
    try:
        fstat = os.fstat(fd)
        if not stat.S_ISREG(fstat.st_mode) or fstat.st_size <= 0 or fstat.st_size > max_bytes:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("type") != "authorized_user":
        return None
    client_id = payload.get("client_id")
    client_secret = payload.get("client_secret")
    refresh_token = payload.get("refresh_token")
    if not (
        isinstance(client_id, str)
        and client_id.strip()
        and isinstance(client_secret, str)
        and client_secret.strip()
        and isinstance(refresh_token, str)
        and refresh_token.strip()
    ):
        return None
    return AdcAuthorizedUser(
        client_id=client_id.strip(),
        client_secret=client_secret.strip(),
        refresh_token=refresh_token.strip(),
        source_id=str(adc_path),
        mtime_ns=fstat.st_mtime_ns,
    )


def normalize_criteria(raw: Mapping[str, str] | Sequence[str] | None) -> dict[str, str]:
    """Normalize ``choice`` criteria into a ``{label: description}`` dict."""
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return {
            str(k).strip(): str(v).strip()
            for k, v in raw.items()
            if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        }
    out: dict[str, str] = {}
    for item in raw:
        if isinstance(item, str) and item.strip():
            key = item.strip()
            out[key] = key
    return out


def normalize_score_criteria(raw: Mapping[str, str] | Sequence[str] | None) -> list[str]:
    """Normalize ``score`` criteria into an ordered list of level descriptions."""
    if raw is None or isinstance(raw, (str, bytes)):
        return []
    if isinstance(raw, Mapping):
        return [
            v.strip()
            for k, v in raw.items()
            if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        ]
    return [item.strip() for item in raw if isinstance(item, str) and item.strip()]


def _normalize_noul_criteria(
    raw: Mapping[str, str] | Sequence[str] | None,
) -> dict[str, str]:
    """Normalize ``noul`` criteria into ``{\"true\": ..., \"false\": ...}`` when present."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for key, val in raw.items():
        if not isinstance(val, str) or not val.strip():
            continue
        raw_key: object = key
        if isinstance(raw_key, str):
            norm_key = raw_key.strip().casefold()
            if norm_key in {"true", "false"}:
                out[norm_key] = val.strip()
        elif type(raw_key) is bool:
            out["true" if raw_key else "false"] = val.strip()
    return out


def _append_noul_contrastive_instructions(
    instructions: str, noul_criteria: Mapping[str, str]
) -> str:
    """Fold ``noul`` criteria into contrastive instructions for providers without native support."""
    lines: list[str] = []
    true_text = noul_criteria.get("true")
    false_text = noul_criteria.get("false")
    if true_text:
        lines.append(f"Yes: {true_text}")
    if false_text:
        lines.append(f"No (do not flag): {false_text}")
    if not lines:
        return instructions
    return f"{instructions}\n" + "\n".join(lines)


def build_questions_map(
    questions: Sequence[DecisionQuestion],
    *,
    provider: str | None = None,
) -> dict[str, dict[str, Any]] | None:
    """Serialize ``DecisionQuestion`` items into the Decisions API ``questions`` object."""
    if not questions:
        return None
    q_map: dict[str, dict[str, Any]] = {}
    for q in questions:
        if not isinstance(q, DecisionQuestion) or q.question_id in q_map:
            return None
        instructions = q.instructions
        spec: dict[str, Any] = {
            "type": q.kind,
            "instructions": instructions,
        }
        if q.kind == "noul":
            noul_criteria = _normalize_noul_criteria(q.criteria)
            if noul_criteria:
                if provider in NOUL_CRITERIA_PROVIDERS:
                    spec["criteria"] = noul_criteria
                else:
                    spec["instructions"] = _append_noul_contrastive_instructions(
                        instructions, noul_criteria
                    )
        elif q.kind == "choice":
            criteria = normalize_criteria(q.criteria)
            if not criteria:
                return None
            spec["criteria"] = criteria
        elif q.kind == "score":
            score_criteria = normalize_score_criteria(q.criteria)
            if not (2 <= len(score_criteria) <= 255):
                return None
            spec["criteria"] = score_criteria
        q_map[q.question_id] = spec
    return q_map


def validate_multimodal_image_parts(
    image_parts: Sequence[tuple[str, bytes]],
) -> list[tuple[str, bytes]] | None:
    """Validate multimodal PNG/PDF attachments against magic bytes and byte/page caps."""
    raw_parts: object = image_parts
    if isinstance(raw_parts, (str, bytes)) or not isinstance(raw_parts, Sequence):
        return None
    if not (1 <= len(raw_parts) <= MAX_MULTIMODAL_PAGES):
        return None
    validated: list[tuple[str, bytes]] = []
    total_raw = 0
    for raw_item in raw_parts:
        if not isinstance(raw_item, tuple) or len(raw_item) != 2:
            return None
        mime_type, raw_bytes = raw_item
        if not isinstance(raw_bytes, bytes) or len(raw_bytes) > MAX_MULTIMODAL_PART_BYTES:
            return None
        if mime_type == "image/png":
            if len(raw_bytes) <= len(PNG_MAGIC) or not raw_bytes.startswith(PNG_MAGIC):
                return None
        elif mime_type == "application/pdf":
            if len(raw_bytes) <= len(PDF_MAGIC) or not raw_bytes.startswith(PDF_MAGIC):
                return None
        else:
            return None
        total_raw += len(raw_bytes)
        if total_raw > MAX_MULTIMODAL_RAW_BYTES:
            return None
        validated.append((mime_type, raw_bytes))
    return validated


def estimate_decision_tokens(body: bytes) -> int:
    """Conservative UTF-8 byte-based token estimator (``ceil(len(body) / 3)``)."""
    return (len(body) + 2) // 3


def build_request_body(
    model: str,
    input_text: str,
    questions: Sequence[DecisionQuestion],
    *,
    input_field: str = "input",
    provider: str | None = None,
    max_post_bytes: int = MAX_POST_BODY_BYTES,
    max_estimated_tokens: int | None = None,
) -> bytes | None:
    """Serialize one text Decisions API payload and enforce byte and optional token caps."""
    q_map = build_questions_map(questions, provider=provider)
    if q_map is None:
        return None
    payload: dict[str, Any] = {
        "model": model,
        input_field: input_text,
        "questions": q_map,
    }
    if provider == "openrouter":
        payload["provider"] = {"zdr": True, "data_collection": "deny"}
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > max_post_bytes:
        return None
    if (
        max_estimated_tokens is not None
        and estimate_decision_tokens(encoded) > max_estimated_tokens
    ):
        return None
    return encoded


def build_multimodal_request_body(
    model: str,
    input_text: str,
    image_parts: Sequence[tuple[str, bytes]],
    questions: Sequence[DecisionQuestion],
    *,
    provider: str | None = None,
    max_post_bytes: int = MAX_MULTIMODAL_POST_BODY_BYTES,
) -> bytes | None:
    """Serialize one Gemini multimodal Decisions API payload under ``max_post_bytes``."""
    if not isinstance(model, str) or not model.strip():
        return None
    if not isinstance(input_text, str) or not input_text.strip():
        return None
    validated_images = validate_multimodal_image_parts(image_parts)
    if validated_images is None:
        return None
    q_map = build_questions_map(questions, provider=provider)
    if q_map is None:
        return None
    input_items: list[dict[str, str]] = [{"type": "text", "text": input_text}]
    for mime_type, raw_bytes in validated_images:
        b64_data = base64.b64encode(raw_bytes).decode("ascii")
        if mime_type == "application/pdf":
            input_items.append(
                {
                    "type": "document",
                    "mime_type": "application/pdf",
                    "data": b64_data,
                    "resolution": "high",
                }
            )
        else:
            input_items.append(
                {
                    "type": "image",
                    "mime_type": mime_type,
                    "data": b64_data,
                }
            )
    payload = {
        "model": model,
        "input": input_items,
        "questions": q_map,
    }
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > max_post_bytes:
        return None
    return encoded


def finite_float(
    value: object, *, lo: float | None = None, hi: float | None = None
) -> float | None:
    """Return ``float(value)`` when finite and inside ``[lo, hi]``, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        num = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    if lo is not None and num < lo:
        return None
    if hi is not None and num > hi:
        return None
    return num


def extract_raw_answers_map(payload: object) -> dict[str, Any] | None:
    """Extract the ``{question_id: raw_answer}`` mapping from supported response envelopes."""
    if not isinstance(payload, dict):
        return None
    for envelope_key in ("answers", "results", "decisions"):
        container = payload.get(envelope_key)
        if isinstance(container, dict):
            if all(isinstance(k, str) for k in container):
                return dict(container)
            return None
        if isinstance(container, list):
            mapped: dict[str, Any] = {}
            for item in container:
                if not isinstance(item, dict):
                    return None
                qid: str | None = None
                for id_key in ("question_id", "questionId", "id"):
                    cand_id = item.get(id_key)
                    if cand_id is None:
                        continue
                    if isinstance(cand_id, str) and cand_id:
                        qid = cand_id
                        break
                    return None
                if qid is None or qid in mapped:
                    return None
                mapped[qid] = item
            return mapped
    return dict(payload)


def parse_probabilities(
    raw_probs: object,
    *,
    allowed_keys: Collection[str] | None = None,
) -> dict[str, float] | None:
    """Validate a probability distribution summing within ``[0.98, 1.02]``."""
    if not isinstance(raw_probs, dict) or not raw_probs:
        return None
    allowed_set = set(allowed_keys) if allowed_keys else None
    parsed: dict[str, float] = {}
    for k, v in raw_probs.items():
        if not isinstance(k, str) or not k:
            return None
        if allowed_set is not None and k not in allowed_set:
            return None
        prob = finite_float(v, lo=0.0, hi=1.0)
        if prob is None:
            return None
        parsed[k] = prob
    if abs(sum(parsed.values()) - 1.0) > 0.02:
        return None
    if allowed_keys:
        for key in allowed_keys:
            parsed.setdefault(key, 0.0)
    return parsed


def parse_single_answer(question: DecisionQuestion, raw: object) -> DecisionAnswer | None:
    """Parse and validate a single raw answer entry for ``question``."""
    qid = question.question_id
    if question.kind == "noul":
        prob: float | None = None
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            prob = finite_float(raw, lo=0.0, hi=1.0)
            if prob is None:
                return None
            return DecisionAnswer(question_id=qid, kind="noul", probability=prob)
        if not isinstance(raw, dict):
            return None
        for key in ("noul", "probability", "yes_probability", "prob", "value", "score", "yes"):
            val = raw.get(key)
            if val is None:
                continue
            if key == "noul" and isinstance(val, dict):
                for nkey in ("probability", "yes_probability", "prob", "value", "yes"):
                    nval = val.get(nkey)
                    if nval is None:
                        continue
                    prob = finite_float(nval, lo=0.0, hi=1.0)
                    break
                break
            prob = finite_float(val, lo=0.0, hi=1.0)
            break
        if prob is None:
            return None
        raw_conf = raw.get("confidence")
        conf = finite_float(raw_conf, lo=0.0, hi=1.0) if raw_conf is not None else None
        if raw_conf is not None and conf is None:
            return None
        return DecisionAnswer(question_id=qid, kind="noul", probability=prob, confidence=conf)

    if question.kind == "choice":
        allowed_keys = list(normalize_criteria(question.criteria).keys())
        allowed = set(allowed_keys)
        if isinstance(raw, str):
            winner = raw.strip()
            if not winner or (allowed and winner not in allowed):
                return None
            return DecisionAnswer(question_id=qid, kind="choice", choice=winner)
        if not isinstance(raw, dict):
            return None
        probs: dict[str, float] | None = None
        raw_probs = raw.get("probabilities")
        if raw_probs is not None:
            probs = parse_probabilities(raw_probs, allowed_keys=allowed_keys or None)
            if probs is None:
                return None
        winner_str: str | None = None
        for key in ("choice", "selected", "winner", "label", "value"):
            val = raw.get(key)
            if val is None:
                continue
            if isinstance(val, str):
                stripped = val.strip()
                if stripped:
                    winner_str = stripped
                    break
                continue
            if key != "value":
                return None
        if winner_str is None and probs:
            winner_str = max(probs.items(), key=lambda item: item[1])[0]
        if winner_str is None or (allowed and winner_str not in allowed):
            return None
        raw_conf = raw.get("confidence")
        conf = finite_float(raw_conf, lo=0.0, hi=1.0) if raw_conf is not None else None
        if raw_conf is not None and conf is None:
            return None
        return DecisionAnswer(
            question_id=qid,
            kind="choice",
            choice=winner_str,
            probabilities=probs,
            confidence=conf,
        )

    score_criteria = normalize_score_criteria(question.criteria)
    score_lo: float | None = -1e-6 if len(score_criteria) >= 2 else None
    score_hi: float | None = (len(score_criteria) - 1 + 1e-6) if len(score_criteria) >= 2 else None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        score_val = finite_float(raw, lo=score_lo, hi=score_hi)
        if score_val is None:
            return None
        return DecisionAnswer(question_id=qid, kind="score", score=score_val)
    if not isinstance(raw, dict):
        return None
    score_val = None
    for key in ("score", "value"):
        val = raw.get(key)
        if val is None:
            continue
        score_val = finite_float(val, lo=score_lo, hi=score_hi)
        break
    if score_val is None:
        return None
    probs = None
    raw_probs = raw.get("probabilities")
    if raw_probs is not None:
        score_allowed = (
            [str(i) for i in range(len(score_criteria))] if len(score_criteria) >= 2 else None
        )
        probs = parse_probabilities(raw_probs, allowed_keys=score_allowed)
        if probs is None:
            return None
    raw_conf = raw.get("confidence")
    conf = finite_float(raw_conf, lo=0.0, hi=1.0) if raw_conf is not None else None
    if raw_conf is not None and conf is None:
        return None
    return DecisionAnswer(
        question_id=qid, kind="score", score=score_val, probabilities=probs, confidence=conf
    )


def is_refusal_answer(raw: object) -> bool:
    """True when a single question answer marks a refusal, safety block, or error."""
    if not isinstance(raw, dict):
        return False
    if raw.get("refused") is True or bool(raw.get("refusal")) or bool(raw.get("blocked")):
        return True
    status = raw.get("status")
    if isinstance(status, str) and status.strip().casefold() in {
        "refused",
        "blocked",
        "safety_blocked",
    }:
        return True
    return raw.get("error") is not None


def payload_has_safety_block(payload: object) -> bool:
    """True when the top-level response payload reports a prompt safety block."""
    if not isinstance(payload, dict):
        return False
    feedback = payload.get("prompt_feedback") or payload.get("promptFeedback")
    if isinstance(feedback, dict):
        return bool(feedback.get("blockReason") or feedback.get("block_reason"))
    return False


def parse_decision_response(
    payload: object,
    questions: Sequence[DecisionQuestion],
    *,
    allow_partial: bool = False,
    skipped_out: dict[str, str] | None = None,
) -> dict[str, DecisionAnswer] | None:
    """Validate and parse a full or partial Decisions API response payload."""
    raw_map = extract_raw_answers_map(payload)
    if raw_map is None:
        return None
    expected_ids = [q.question_id for q in questions]
    if len(set(expected_ids)) != len(expected_ids):
        return None
    if not allow_partial:
        if set(raw_map.keys()) != set(expected_ids):
            return None
        parsed: dict[str, DecisionAnswer] = {}
        for q in questions:
            raw_val = raw_map[q.question_id]
            if is_refusal_answer(raw_val):
                return None
            ans = parse_single_answer(q, raw_val)
            if ans is None:
                return None
            parsed[q.question_id] = ans
        return parsed

    safety_blocked = payload_has_safety_block(payload)
    parsed_partial: dict[str, DecisionAnswer] = {}
    local_skipped: dict[str, str] = {}
    for q in questions:
        qid = q.question_id
        if qid not in raw_map:
            local_skipped[qid] = "refusal" if safety_blocked else "missing"
            continue
        raw_val = raw_map[qid]
        if is_refusal_answer(raw_val):
            local_skipped[qid] = "refusal"
            continue
        ans = parse_single_answer(q, raw_val)
        if ans is None:
            local_skipped[qid] = "invalid"
            continue
        parsed_partial[qid] = ans
    if not parsed_partial:
        if skipped_out is not None:
            skipped_out.update(local_skipped)
        return None
    if skipped_out is not None:
        skipped_out.update(local_skipped)
    return parsed_partial


def model_for_provider(provider: str, model_override: str | None) -> str | None:
    """Resolve the primary model name for ``provider``, skipping mismatched provider families."""
    if provider in GEMINI_PROVIDERS:
        if model_override is None:
            return DEFAULT_GOOGLE_MODEL
        if "/" in model_override:
            return None
        return model_override
    if provider == "typesafe":
        if model_override is None:
            return DEFAULT_TYPESAFE_MODEL
        if "/" in model_override:
            return None
        return model_override
    if provider == "openrouter":
        if model_override is None:
            return DEFAULT_OPENROUTER_MODEL
        if "/" in model_override:
            return model_override
        return DEFAULT_OPENROUTER_MODEL
    return None


def models_for_provider(provider: str, model_override: str | None) -> tuple[str, ...]:
    """Return ordered candidate models for ``provider`` (single model when explicitly overridden)."""
    if provider == "openrouter":
        if model_override is not None and "/" in model_override:
            return (model_override,)
        return DEFAULT_PROVIDER_MODELS["openrouter"]
    single = model_for_provider(provider, model_override)
    return (single,) if single is not None else ()


def configured_providers(broker: CredentialBroker) -> tuple[str, ...]:
    """Return configured providers in priority order without session auth filtering."""
    pref = broker.provider_preference()
    if pref in {"local", "invalid"}:
        return ()
    has_gcp = broker.gcp_project_id() is not None and broker.adc_state() is not None
    has_gemini = broker.api_key("google_ai_studio") is not None
    has_typesafe = broker.api_key("typesafe") is not None
    has_openrouter = broker.api_key("openrouter") is not None

    if pref == "google_cloud":
        return ("google_cloud",) if has_gcp else ()
    if pref == "gemini":
        return ("google_ai_studio",) if has_gemini else ()
    if pref == "typesafe":
        return ("typesafe",) if has_typesafe else ()
    if pref == "openrouter":
        return ("openrouter",) if has_openrouter else ()
    if pref != "auto":
        return ()

    providers: list[str] = []
    if has_gemini:
        providers.append("google_ai_studio")
    if has_typesafe:
        providers.append("typesafe")
    if has_openrouter:
        providers.append("openrouter")
    if has_gcp:
        providers.append("google_cloud")
    return tuple(providers)


def provider_priority_order() -> tuple[str, ...]:
    """Return the default provider priority order."""
    return _PROVIDER_PRIORITY_ORDER


class GoogleOAuthTokenCache:
    """Thread-safe Google Cloud OAuth access-token cache routed strictly through ``Transport``."""

    def __init__(self, *, clock: Clock | None = None) -> None:
        self._lock = threading.Lock()
        self._clock: Clock = clock or SystemClock()
        # Keyed by (tenant, source_id, mtime_ns, project) -> (access_token, expires_monotonic)
        self._cache: dict[tuple[str, str, int, str], tuple[str, float]] = {}
        self._refresh_locks: dict[tuple[str, str, int, str], threading.Lock] = {}

    def _get_refresh_lock(self, cache_key: tuple[str, str, int, str]) -> threading.Lock:
        with self._lock:
            lock = self._refresh_locks.get(cache_key)
            if lock is None:
                lock = threading.Lock()
                self._refresh_locks[cache_key] = lock
            return lock

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def invalidate(
        self,
        cache_key: tuple[str, str, int, str],
        *,
        token: str | None = None,
    ) -> None:
        with self._lock:
            if token is None:
                self._cache.pop(cache_key, None)
                return
            cached = self._cache.get(cache_key)
            if cached is not None and cached[0] == token:
                self._cache.pop(cache_key, None)

    def get_access_token(
        self,
        *,
        adc: AdcAuthorizedUser,
        project: str,
        tenant: str,
        transport: Transport,
        force_refresh: bool = False,
        stale_token: str | None = None,
        deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
        on_auth_failed: Callable[[], None] | None = None,
    ) -> tuple[str, tuple[str, str, int, str], bool] | None:
        cache_key = (tenant or "default", adc.source_id, adc.mtime_ns, project)
        now = self._clock.monotonic()

        if not force_refresh:
            with self._lock:
                cached = self._cache.get(cache_key)
                if cached is not None and cached[1] > now:
                    return cached[0], cache_key, True
                if cached is not None:
                    self._cache.pop(cache_key, None)

        if not (deadline_seconds > 0.0):
            return None

        finite_deadline = math.isfinite(deadline_seconds)
        deadline_at = now + deadline_seconds if finite_deadline else math.inf
        refresh_lock = self._get_refresh_lock(cache_key)
        if finite_deadline:
            wait_seconds = deadline_at - self._clock.monotonic()
            if not (wait_seconds > 0.0):
                return None
            wait_seconds = min(wait_seconds, threading.TIMEOUT_MAX)
            try:
                acquired = refresh_lock.acquire(timeout=wait_seconds)
            except (OverflowError, ValueError):
                return None
            if not acquired:
                return None
        else:
            refresh_lock.acquire()

        try:
            now_locked = self._clock.monotonic()
            with self._lock:
                cached = self._cache.get(cache_key)
                if cached is not None and cached[1] > now_locked:
                    if not force_refresh or (stale_token is not None and cached[0] != stale_token):
                        return cached[0], cache_key, True
                elif cached is not None:
                    self._cache.pop(cache_key, None)

            remaining = (deadline_at - now_locked) if finite_deadline else deadline_seconds
            if not (remaining > 0.0):
                return None

            form = urllib.parse.urlencode(
                {
                    "client_id": adc.client_id,
                    "client_secret": adc.client_secret,
                    "refresh_token": adc.refresh_token,
                    "grant_type": "refresh_token",
                }
            ).encode("utf-8")

            req = TransportRequest(
                url=OAUTH_TOKEN_URL,
                method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                body=form,
                allowed_hosts=OAUTH_ALLOWED_HOSTS,
                deadline_seconds=remaining,
                max_request_bytes=MAX_ADC_FILE_BYTES,
                max_response_bytes=MAX_ADC_FILE_BYTES,
                allow_redirects=False,
            )
            try:
                resp = transport.send(req)
            except TransportError as exc:
                if exc.status in {400, 401, 403} and on_auth_failed is not None:
                    on_auth_failed()
                return None
            except (OSError, ValueError, RuntimeError):
                return None

            status = int(resp.status)
            if status < 200 or status >= 300:
                if status in {400, 401, 403} and on_auth_failed is not None:
                    on_auth_failed()
                return None
            try:
                token_payload = json.loads(resp.body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
            if not isinstance(token_payload, dict):
                return None
            access_token = valid_header_secret(token_payload.get("access_token"))
            if access_token is None:
                return None
            raw_expires = token_payload.get("expires_in", 3600)
            if raw_expires is None:
                raw_expires = 3600
            ttl: float | None = None
            expires_num = finite_float(raw_expires)
            if expires_num is not None and expires_num > 60.0:
                ttl = min(expires_num, 7200.0) - 60.0

            with self._lock:
                if ttl is not None and ttl > 0.0:
                    self._cache[cache_key] = (access_token, self._clock.monotonic() + ttl)
                else:
                    self._cache.pop(cache_key, None)
            return access_token, cache_key, False
        finally:
            refresh_lock.release()


def post_decision_json(
    transport: Transport,
    url: str,
    *,
    headers: Mapping[str, str],
    body: bytes,
    allowed_hosts: frozenset[str],
    deadline_seconds: float,
    max_post_bytes: int | None = None,
    strict_403_auth: bool = True,
    error_body_out: list[bytes] | None = None,
) -> tuple[dict[str, Any] | None, int | None, HttpErrorOutcome]:
    """POST one decision payload strictly through ``Transport.send``."""
    if deadline_seconds <= 0.0:
        return (
            None,
            None,
            HttpErrorOutcome(kind="timeout", legacy_outcome="timeout"),
        )
    req = TransportRequest(
        url=url,
        method="POST",
        headers=dict(headers),
        body=body,
        allowed_hosts=allowed_hosts,
        deadline_seconds=deadline_seconds,
        max_request_bytes=max_post_bytes if max_post_bytes is not None else MAX_POST_BODY_BYTES,
        max_response_bytes=MAX_RESPONSE_BYTES,
        allow_redirects=False,
    )
    try:
        resp = transport.send(req)
    except TransportError as exc:
        if exc.status is not None:
            if error_body_out is not None and exc.body:
                error_body_out.append(exc.body)
            return (
                None,
                exc.status,
                classify_http_status_detailed(
                    exc.status,
                    body=exc.body,
                    headers=exc.headers,
                    strict_403_auth=strict_403_auth,
                ),
            )
        if exc.kind == "timeout":
            return None, None, HttpErrorOutcome(kind="timeout", legacy_outcome="timeout")
        if exc.kind == "too_large":
            return (
                None,
                None,
                HttpErrorOutcome(kind="payload_too_large", legacy_outcome="payload_too_large"),
            )
        return None, None, HttpErrorOutcome(kind="network_error", legacy_outcome="network_error")
    except TimeoutError:
        return None, None, HttpErrorOutcome(kind="timeout", legacy_outcome="timeout")
    except (OSError, ValueError):
        return None, None, HttpErrorOutcome(kind="network_error", legacy_outcome="network_error")

    status = int(resp.status)
    if status < 200 or status >= 300:
        if error_body_out is not None and resp.body:
            error_body_out.append(resp.body)
        return (
            None,
            status,
            classify_http_status_detailed(
                status,
                body=resp.body,
                headers=resp.headers,
                strict_403_auth=strict_403_auth,
            ),
        )
    try:
        parsed = json.loads(resp.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return (
            None,
            status,
            HttpErrorOutcome(
                kind="invalid_response", legacy_outcome="invalid_response", status=status
            ),
        )
    if not isinstance(parsed, dict):
        return (
            None,
            status,
            HttpErrorOutcome(
                kind="invalid_response", legacy_outcome="invalid_response", status=status
            ),
        )
    return (
        parsed,
        status,
        HttpErrorOutcome(kind="http_client_error", legacy_outcome="ok", status=status),
    )
