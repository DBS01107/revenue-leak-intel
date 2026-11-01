"""Minimal OpenAPI-subset validator: check responses against api/openapi.yaml schemas.

Supports the keywords the Atlas spec uses: $ref, type (incl. lists), properties, required,
items, enum, oneOf. No third-party dependency, so it runs anywhere the tests run.
"""

from __future__ import annotations

from pathlib import Path

import yaml

SPEC_PATH = Path(__file__).resolve().parents[3] / "api" / "openapi.yaml"

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


def load_spec(path: Path = SPEC_PATH) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _resolve(ref: str, spec: dict) -> dict:
    node = spec
    for part in ref.removeprefix("#/").split("/"):
        node = node[part]
    return node


def _type_ok(value: object, name: str) -> bool:
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    return isinstance(value, _TYPES[name])


def check(value: object, schema: dict, spec: dict, where: str = "$") -> list[str]:
    """Return a list of violations (empty = valid)."""
    if "$ref" in schema:
        return check(value, _resolve(schema["$ref"], spec), spec, where)
    errors: list[str] = []
    if "oneOf" in schema:
        matches = [not check(value, sub, spec, where) for sub in schema["oneOf"]]
        if sum(matches) != 1:
            errors.append(f"{where}: matches {sum(matches)} of the oneOf branches, expected 1")
        return errors
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, n) for n in names):
            return [f"{where}: expected type {names}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {value!r} not in {schema['enum']}")
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{where}: missing required property {name!r}")
        for name, sub in schema.get("properties", {}).items():
            if name in value:
                errors.extend(check(value[name], sub, spec, f"{where}.{name}"))
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors.extend(check(item, schema["items"], spec, f"{where}[{i}]"))
    return errors


def response_schema(spec: dict, path: str, status: str = "200", method: str = "get") -> dict:
    """The JSON schema of a response (path as written in the spec, e.g. with {dataset_id})."""
    resp = spec["paths"][path][method]["responses"][status]
    if "$ref" in resp:
        resp = _resolve(resp["$ref"], spec)
    return resp["content"]["application/json"]["schema"]
