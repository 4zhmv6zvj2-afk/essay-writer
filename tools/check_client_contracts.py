"""Validate Core-owned cross-platform client contracts under ``contracts/``."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
JSON_SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
ALLOWED_ENVELOPES = frozenset({"data", "data.result", "data.health", "data.resume"})
ALLOWED_FIELD_KINDS = frozenset({"text", "list", "url", "boolean"})
CAMP_CITE_TOP_KEYS = frozenset(
    {"schemaVersion", "styles", "sourceTypeKey", "sourceTypes", "fields", "sourceTypeFields"}
)
FORBIDDEN_CAMP_CITE_FIELDS = frozenset(
    {"source_id", "raw_source_type", "field_provenance", "extra", "retracted", "retraction_doi"}
)
REFUSALS_TOP_KEYS = frozenset({"schemaVersion", "supportedLangs", "categories", "refusals"})
REFUSALS_ENTRY_KEYS = frozenset({"category", "retryable", "messages"})
REFUSALS_SUPPORTED_LANGS: tuple[str, ...] = ("en", "zh-HK", "zh-CN")
REFUSALS_CATEGORIES = frozenset(
    {"blocked", "stale", "validation", "archived", "busy", "io", "internal"}
)
REFUSAL_CODE_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
FORBIDDEN_TOOL_NAME_RE = re.compile(r"\b(?:essay_[a-z0-9_]+|camp_cite)\b", re.IGNORECASE)
TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "null": lambda value: value is None,
    "object": lambda value: isinstance(value, Mapping),
    "array": lambda value: isinstance(value, list),
}


def _is_str_list(value: Any, *, nonempty: bool = False) -> bool:
    if not isinstance(value, list) or (nonempty and not value):
        return False
    return all(isinstance(item, str) and bool(item) for item in value)


def _check_root(
    name: str, contract: Any, raw_text: str | None, *, expected_version: int = 1
) -> list[str]:
    text = raw_text if raw_text is not None else json.dumps(contract, ensure_ascii=False)
    if "\u00b7" in text:
        return [f"{name}: contains literal U+00B7 middle dot"]
    if not isinstance(contract, Mapping):
        return [f"{name}: root must be a JSON object"]
    version = contract.get("schemaVersion")
    if not TYPE_CHECKS["integer"](version) or version != expected_version:
        return [f"{name}: schemaVersion must be integer {expected_version}"]
    return []


def _collect_refs(node: Any) -> set[str]:
    if isinstance(node, list):
        return {name for item in node for name in _collect_refs(item)}
    if not isinstance(node, Mapping):
        return set()
    ref = node.get("$ref")
    names = {ref[8:]} if isinstance(ref, str) and ref.startswith("#/$defs/") else set()
    for child in node.values():
        names.update(_collect_refs(child))
    return names


def _check_ref_cycles(defs: Mapping[str, Any]) -> list[str]:
    state: dict[str, int] = {}
    errors: list[str] = []

    def _visit(name: str, trail: list[str]) -> None:
        state[name] = 1
        for nxt in sorted(_collect_refs(defs.get(name))):
            if nxt in defs and state.get(nxt) == 1:
                errors.append(f"cyclic $ref in $defs: {' -> '.join([*trail, nxt])}")
            elif nxt in defs and state.get(nxt, 0) == 0:
                _visit(nxt, [*trail, nxt])
        state[name] = 2

    for name in sorted(defs):
        if state.get(name, 0) == 0:
            _visit(name, [name])
    return errors


class _SchemaValidator:
    def __init__(self, defs: Mapping[str, Any]) -> None:
        self.defs = defs

    def resolve_ref(self, ref: str) -> tuple[Mapping[str, Any] | None, str | None]:
        if not ref.startswith("#/$defs/"):
            return None, f"unsupported $ref {ref!r}"
        target = self.defs.get(ref[8:])
        return (target, None) if isinstance(target, Mapping) else (None, f"dangling $ref {ref!r}")

    def check_schema(self, node: Any, path: str) -> list[str]:
        if not isinstance(node, Mapping):
            return [f"{path}: schema must be a JSON object"]
        errors: list[str] = []
        if "$ref" in node:
            ref = node["$ref"]
            err = "must be a string" if not isinstance(ref, str) else self.resolve_ref(ref)[1]
            if err is not None:
                errors.append(f"{path}.$ref: {err}")
        if "type" in node:
            types = [node["type"]] if isinstance(node["type"], str) else node["type"]
            if not _is_str_list(types, nonempty=True):
                errors.append(f"{path}.type: invalid type declaration")
            else:
                errors.extend(f"{path}.type: invalid {t!r}" for t in types if t not in TYPE_CHECKS)
        for key in ("required", "x-aliases"):
            if key in node and not _is_str_list(node[key]):
                errors.append(f"{path}.{key}: must be a list of non-empty strings")
        if "x-sensitive-path" in node and not isinstance(node["x-sensitive-path"], bool):
            errors.append(f"{path}.x-sensitive-path: must be a boolean")
        return [*errors, *self._check_children(node, path)]

    def _check_children(self, node: Mapping[str, Any], path: str) -> list[str]:
        errors: list[str] = []
        if "properties" in node:
            props = node["properties"]
            if not isinstance(props, Mapping):
                errors.append(f"{path}.properties: must be an object")
            else:
                for key, sub in props.items():
                    errors.extend(self.check_schema(sub, f"{path}.properties.{key}"))
        ap = node.get("additionalProperties")
        if ap is not None and not isinstance(ap, bool):
            errors.extend(self.check_schema(ap, f"{path}.additionalProperties"))
        if "items" in node:
            errors.extend(self.check_schema(node["items"], f"{path}.items"))
        for comb in ("oneOf", "anyOf"):
            if comb in node:
                branches = node[comb]
                if not isinstance(branches, list) or not branches:
                    errors.append(f"{path}.{comb}: must be a non-empty list")
                else:
                    for idx, sub in enumerate(branches):
                        errors.extend(self.check_schema(sub, f"{path}.{comb}[{idx}]"))
        return errors

    def check_value(
        self, schema: Mapping[str, Any], value: Any, path: str, seen: frozenset[str]
    ) -> list[str]:
        errors: list[str] = []
        if "$ref" in schema:
            ref = str(schema["$ref"])
            if ref in seen:
                return [f"{path}: cyclic $ref {ref!r}"]
            target, err = self.resolve_ref(ref)
            if err is not None or target is None:
                return [f"{path}: {err}"]
            errors.extend(self.check_value(target, value, path, seen | {ref}))
        if "type" in schema:
            allowed = [schema["type"]] if isinstance(schema["type"], str) else list(schema["type"])
            if not any(TYPE_CHECKS.get(t, lambda _v: False)(value) for t in allowed):
                return [*errors, f"{path}: expected {schema['type']!r}, got {type(value).__name__}"]
        errors.extend(self._check_constraints(schema, value, path, seen))
        if isinstance(value, Mapping):
            errors.extend(self._check_object(schema, value, path, seen))
        if isinstance(value, list) and isinstance(schema.get("items"), Mapping):
            for idx, item in enumerate(value):
                errors.extend(self.check_value(schema["items"], item, f"{path}[{idx}]", seen))
        return errors

    def _check_constraints(
        self, schema: Mapping[str, Any], value: Any, path: str, seen: frozenset[str]
    ) -> list[str]:
        errors: list[str] = []
        if "const" in schema:
            expected = schema["const"]
            if type(value) is not type(expected) or value != expected:
                errors.append(f"{path}: expected const {expected!r}, got {value!r}")
        if "enum" in schema:
            opts = schema["enum"]
            if not any(type(value) is type(opt) and value == opt for opt in opts):
                errors.append(f"{path}: value {value!r} not in enum {opts!r}")
        if "oneOf" in schema:
            hits = sum(not self.check_value(sub, value, path, seen) for sub in schema["oneOf"])
            if hits != 1:
                errors.append(f"{path}: expected 1 oneOf match, got {hits}")
        if "anyOf" in schema:
            if not any(not self.check_value(sub, value, path, seen) for sub in schema["anyOf"]):
                errors.append(f"{path}: value did not match any anyOf branch")
        return errors

    def _check_object(
        self, schema: Mapping[str, Any], value: Mapping[str, Any], path: str, seen: frozenset[str]
    ) -> list[str]:
        errors = [f"{path}: missing {k!r}" for k in schema.get("required", ()) if k not in value]
        props = schema["properties"] if isinstance(schema.get("properties"), Mapping) else {}
        ap = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                errors.extend(self.check_value(props[key], item, f"{path}.{key}", seen))
            elif ap is False:
                errors.append(f"{path}: unexpected property {key!r}")
            elif isinstance(ap, Mapping):
                errors.extend(self.check_value(ap, item, f"{path}.{key}", seen))
        return errors


def _check_source_type_field_refs(
    fields: Mapping[str, Any], st_fields: Mapping[str, Any], source_type_key: str
) -> list[str]:
    errors: list[str] = []
    used: set[str] = set()
    for st, keys in st_fields.items():
        if not _is_str_list(keys, nonempty=True):
            errors.append(f"camp-cite-schema.json: sourceTypeFields[{st!r}] must be non-empty")
            continue
        if len(set(keys)) != len(keys):
            errors.append(f"camp-cite-schema.json: sourceTypeFields[{st!r}] has duplicate keys")
        for key in keys:
            if key in FORBIDDEN_CAMP_CITE_FIELDS or key == source_type_key:
                errors.append(f"camp-cite-schema.json: {st!r} forbidden field {key!r}")
            elif key not in fields:
                errors.append(f"camp-cite-schema.json: {st!r} unknown {key!r}")
            else:
                used.add(key)
    if unused := sorted(set(fields) - used):
        errors.append(f"camp-cite-schema.json: unused fields {unused}")
    return errors


def _check_camp_cite_fields(
    fields: Mapping[str, Any], st_fields: Mapping[str, Any], source_types: Any, source_type_key: str
) -> list[str]:
    errors = [
        f"camp-cite-schema.json: invalid field spec for {key!r}"
        for key, spec in fields.items()
        if not isinstance(spec, Mapping)
        or set(spec) != {"kind"}
        or spec.get("kind") not in ALLOWED_FIELD_KINDS
    ]
    if source_type_key in fields:
        errors.append("camp-cite-schema.json: sourceTypeKey must not be repeated inside fields")
    forbidden_fields = sorted(set(fields) & FORBIDDEN_CAMP_CITE_FIELDS)
    if forbidden_fields:
        errors.append(f"camp-cite-schema.json: forbidden internal fields {forbidden_fields}")
    if isinstance(source_types, list) and set(st_fields) != set(source_types):
        errors.append("camp-cite-schema.json: sourceTypeFields keys must match sourceTypes")
    return [*errors, *_check_source_type_field_refs(fields, st_fields, source_type_key)]


def validate_camp_cite_contract(contract: Any, *, raw_text: str | None = None) -> list[str]:
    """Validate ``contracts/camp-cite-schema.json`` structure and consistency."""
    errors = _check_root("camp-cite-schema.json", contract, raw_text, expected_version=2)
    if errors:
        return errors
    if set(contract) != CAMP_CITE_TOP_KEYS:
        errors.append(f"camp-cite-schema.json: unexpected top-level keys {sorted(contract)}")
    source_type_key = contract.get("sourceTypeKey")
    if source_type_key != "source_type":
        errors.append("camp-cite-schema.json: sourceTypeKey must be 'source_type'")
    for key in ("styles", "sourceTypes"):
        val = contract.get(key)
        if not _is_str_list(val, nonempty=True) or len(set(val)) != len(val):
            errors.append(f"camp-cite-schema.json: {key} must be a unique non-empty list")
    fields, st_fields = contract.get("fields"), contract.get("sourceTypeFields")
    if not isinstance(fields, Mapping) or not fields or not isinstance(st_fields, Mapping):
        return [*errors, "camp-cite-schema.json: fields and sourceTypeFields must be objects"]
    return [
        *errors,
        *_check_camp_cite_fields(
            fields, st_fields, contract.get("sourceTypes"), str(source_type_key)
        ),
    ]


def validate_client_responses_contract(contract: Any, *, raw_text: str | None = None) -> list[str]:
    """Validate ``contracts/client-responses.json`` schema definitions and annotations."""
    errors = _check_root("client-responses.json", contract, raw_text)
    if errors:
        return errors
    if contract.get("$schema") != JSON_SCHEMA_DRAFT:
        errors.append(f"client-responses.json: $schema must be {JSON_SCHEMA_DRAFT!r}")
    defs, responses = contract.get("$defs"), contract.get("responses")
    if (
        not isinstance(defs, Mapping)
        or not defs
        or not isinstance(responses, Mapping)
        or not responses
    ):
        return [*errors, "client-responses.json: $defs and responses must be non-empty objects"]
    validator = _SchemaValidator(defs)
    for name, schema in defs.items():
        errors.extend(validator.check_schema(schema, f"$defs.{name}"))
    errors.extend(_check_ref_cycles(defs))
    for key, entry in responses.items():
        if not isinstance(entry, Mapping):
            errors.append(f"responses[{key!r}]: schema must be a JSON object")
            continue
        if entry.get("x-envelope") not in ALLOWED_ENVELOPES:
            errors.append(f"responses[{key!r}]: invalid x-envelope {entry.get('x-envelope')!r}")
        if "x-extra-keys" in entry and not _is_str_list(entry["x-extra-keys"]):
            errors.append(f"responses[{key!r}]: x-extra-keys must be a list of strings")
        errors.extend(validator.check_schema(entry, f"responses[{key!r}]"))
    return errors


def validate_instance(
    schema: Mapping[str, Any], value: Any, defs: Mapping[str, Any], *, path: str = "$"
) -> list[str]:
    """Validate a JSON value against a Draft 2020-12 subset schema."""
    return _SchemaValidator(defs).check_value(schema, value, path, frozenset())


def validate_response_envelope(
    contract: Mapping[str, Any], response_key: str, raw_response: Any
) -> list[str]:
    """Validate an MCP ``structured_content`` envelope against a declared response contract."""
    defs, responses = contract.get("$defs"), contract.get("responses")
    if not isinstance(defs, Mapping) or not isinstance(responses, Mapping):
        return ["invalid client-responses contract: missing $defs or responses"]
    resp_schema = responses.get(response_key)
    if not isinstance(resp_schema, Mapping):
        return [f"unknown response contract key {response_key!r}"]
    validator = _SchemaValidator(defs)
    env = defs.get("Envelope")
    errors = (
        validator.check_value(env, raw_response, "$", frozenset())
        if isinstance(env, Mapping)
        else []
    )
    if not isinstance(raw_response, Mapping):
        return errors or ["$: envelope must be a JSON object"]
    errors.extend(
        f"$: missing x-extra-keys {k!r}"
        for k in resp_schema.get("x-extra-keys", ())
        if k not in raw_response
    )
    loc = str(resp_schema.get("x-envelope") or "data")
    cursor: Any = raw_response
    for part in loc.split("."):
        if not isinstance(cursor, Mapping) or part not in cursor:
            return [*errors, f"$: missing envelope target {loc!r} (stopped at {part!r})"]
        cursor = cursor[part]
    return [*errors, *validator.check_value(resp_schema, cursor, f"$.{loc}", frozenset())]


def _check_refusal_messages(code: str, messages: Any) -> list[str]:
    if not isinstance(messages, Mapping) or set(messages) != set(REFUSALS_SUPPORTED_LANGS):
        return [
            f"refusals.json: refusals[{code!r}].messages must define {list(REFUSALS_SUPPORTED_LANGS)}"
        ]
    errors: list[str] = []
    for lang in REFUSALS_SUPPORTED_LANGS:
        val = messages.get(lang)
        if not isinstance(val, str) or not val or val != val.strip():
            errors.append(
                f"refusals.json: refusals[{code!r}].messages[{lang!r}] must be a non-empty trimmed string"
            )
            continue
        if "\u00b7" in val:
            errors.append(
                f"refusals.json: refusals[{code!r}].messages[{lang!r}] contains literal U+00B7"
            )
        if FORBIDDEN_TOOL_NAME_RE.search(val) is not None:
            errors.append(
                f"refusals.json: refusals[{code!r}].messages[{lang!r}] contains internal tool name"
            )
    return errors


def _check_refusal_entry(code: Any, entry: Any, categories: frozenset[str]) -> list[str]:
    if not isinstance(code, str) or REFUSAL_CODE_RE.fullmatch(code) is None:
        return [f"refusals.json: invalid kebab-case refusal code {code!r}"]
    if not isinstance(entry, Mapping) or set(entry) != REFUSALS_ENTRY_KEYS:
        return [f"refusals.json: refusals[{code!r}] must have keys {sorted(REFUSALS_ENTRY_KEYS)}"]
    errors: list[str] = []
    category = entry.get("category")
    if not isinstance(category, str) or category not in categories:
        errors.append(f"refusals.json: refusals[{code!r}].category {category!r} is invalid")
    if not isinstance(entry.get("retryable"), bool):
        errors.append(f"refusals.json: refusals[{code!r}].retryable must be a boolean")
    errors.extend(_check_refusal_messages(code, entry.get("messages")))
    return errors


def validate_refusals_contract(contract: Any, *, raw_text: str | None = None) -> list[str]:
    """Validate ``contracts/refusals.json`` structure, categories, and localized copy."""
    errors = _check_root("refusals.json", contract, raw_text)
    if errors:
        return errors
    if set(contract) != REFUSALS_TOP_KEYS:
        errors.append(f"refusals.json: unexpected top-level keys {sorted(contract)}")
    if contract.get("supportedLangs") != list(REFUSALS_SUPPORTED_LANGS):
        errors.append(f"refusals.json: supportedLangs must be {list(REFUSALS_SUPPORTED_LANGS)}")
    categories = contract.get("categories")
    if (
        not _is_str_list(categories, nonempty=True)
        or len(set(categories)) != len(categories)
        or set(categories) != REFUSALS_CATEGORIES
    ):
        errors.append(
            f"refusals.json: categories must be a unique list matching {sorted(REFUSALS_CATEGORIES)}"
        )
    refusals = contract.get("refusals")
    if not isinstance(refusals, Mapping) or not refusals:
        return [*errors, "refusals.json: refusals must be a non-empty object"]
    allowed_cats = (
        frozenset(categories)
        if _is_str_list(categories, nonempty=True) and set(categories) == REFUSALS_CATEGORIES
        else REFUSALS_CATEGORIES
    )
    for code, entry in refusals.items():
        errors.extend(_check_refusal_entry(code, entry, allowed_cats))
    return errors


def check_contracts(root: Path = REPO) -> list[str]:
    """Validate all client contracts under ``root/contracts/``."""
    errors: list[str] = []
    for rel, validator in (
        ("contracts/camp-cite-schema.json", validate_camp_cite_contract),
        ("contracts/client-responses.json", validate_client_responses_contract),
        ("contracts/refusals.json", validate_refusals_contract),
    ):
        path = root / rel
        if not path.is_file():
            errors.append(f"missing contract file: {path}")
            continue
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"failed to read/parse {path}: {exc}")
            continue
        errors.extend(validator(data, raw_text=raw))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO, help="Repository root.")
    args = parser.parse_args(argv)
    errors = check_contracts(args.root)
    if errors:
        for err in errors:
            print(f"CLIENT CONTRACT ERROR: {err}", file=sys.stderr)
        return 1
    cr_data = json.loads(
        (args.root / "contracts" / "client-responses.json").read_text(encoding="utf-8")
    )
    ref_data = json.loads((args.root / "contracts" / "refusals.json").read_text(encoding="utf-8"))
    print(
        f"client contracts ok (camp-cite-schema + {len(cr_data['responses'])} response contracts"
        f" + {len(ref_data['refusals'])} refusals)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
