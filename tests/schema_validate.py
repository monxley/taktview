"""Minimal JSON Schema Draft 2020-12 checker using only the standard library."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


class SchemaError(ValueError):
    """Raised when a payload does not match its JSON Schema."""


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate(instance: Any, schema: dict[str, Any], path: str = "$") -> None:
    if "const" in schema and instance != schema["const"]:
        raise SchemaError(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        raise SchemaError(f"{path}: {instance!r} is not in enum")
    expected = schema.get("type")
    if expected is not None and not _matches_type(instance, expected):
        raise SchemaError(f"{path}: expected type {expected!r}, got {type(instance).__name__}")
    if isinstance(instance, str):
        _validate_string(instance, schema, path)
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        _validate_number(instance, schema, path)
    if isinstance(instance, list):
        _validate_array(instance, schema, path)
    if isinstance(instance, dict):
        _validate_object(instance, schema, path)


def _matches_type(instance: Any, expected: str | list[str]) -> bool:
    names = [expected] if isinstance(expected, str) else list(expected)
    return any(_is_type(instance, name) for name in names)


def _is_type(instance: Any, name: str) -> bool:
    if name == "object":
        return isinstance(instance, dict)
    if name == "array":
        return isinstance(instance, list)
    if name == "string":
        return isinstance(instance, str)
    if name == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if name == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    if name == "boolean":
        return isinstance(instance, bool)
    if name == "null":
        return instance is None
    raise SchemaError(f"unsupported schema type {name!r}")


def _validate_string(instance: str, schema: dict[str, Any], path: str) -> None:
    min_length = schema.get("minLength")
    if isinstance(min_length, int) and len(instance) < min_length:
        raise SchemaError(f"{path}: shorter than minLength {min_length}")
    max_length = schema.get("maxLength")
    if isinstance(max_length, int) and len(instance) > max_length:
        raise SchemaError(f"{path}: longer than maxLength {max_length}")
    pattern = schema.get("pattern")
    if isinstance(pattern, str) and re.search(pattern, instance) is None:
        raise SchemaError(f"{path}: does not match pattern {pattern!r}")
    if schema.get("format") == "date-time":
        if DATE_TIME.match(instance) is None:
            raise SchemaError(f"{path}: not an RFC 3339 date-time")
        try:
            datetime.fromisoformat(instance.replace("Z", "+00:00"))
        except ValueError as exc:
            raise SchemaError(f"{path}: not an RFC 3339 date-time") from exc


def _validate_number(instance: float, schema: dict[str, Any], path: str) -> None:
    minimum = schema.get("minimum")
    if isinstance(minimum, (int, float)) and instance < minimum:
        raise SchemaError(f"{path}: {instance} < minimum {minimum}")
    maximum = schema.get("maximum")
    if isinstance(maximum, (int, float)) and instance > maximum:
        raise SchemaError(f"{path}: {instance} > maximum {maximum}")


def _validate_array(instance: list[Any], schema: dict[str, Any], path: str) -> None:
    min_items = schema.get("minItems")
    if isinstance(min_items, int) and len(instance) < min_items:
        raise SchemaError(f"{path}: fewer than minItems {min_items}")
    item_schema = schema.get("items")
    if isinstance(item_schema, dict):
        for index, item in enumerate(instance):
            validate(item, item_schema, f"{path}[{index}]")


def _validate_object(instance: dict[str, Any], schema: dict[str, Any], path: str) -> None:
    required = schema.get("required", [])
    if isinstance(required, list):
        for key in required:
            if key not in instance:
                raise SchemaError(f"{path}: missing required property {key!r}")
    properties = schema.get("properties", {})
    additional = schema.get("additionalProperties", True)
    if isinstance(properties, dict):
        for key, value in instance.items():
            child = f"{path}.{key}"
            if key in properties:
                validate(value, properties[key], child)
            elif additional is False:
                raise SchemaError(f"{child}: additional property is not allowed")
            elif isinstance(additional, dict):
                validate(value, additional, child)
