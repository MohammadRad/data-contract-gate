"""Load and validate a small, explicit JSON data contract."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any


class ContractError(ValueError):
    """The contract is malformed or contains an unsupported constraint."""


TYPES = frozenset({"string", "integer", "number", "boolean", "date"})
_COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _object(value: Any, context: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError(f"{context} must be an object")
    return value


def _keys(value: dict[str, Any], allowed: set[str], context: str) -> None:
    if set(value) - allowed:
        raise ContractError(f"{context} contains unsupported properties")


def _boolean(value: Any, context: str) -> bool:
    if type(value) is not bool:
        raise ContractError(f"{context} must be a boolean")
    return value


def _decimal(value: Any, context: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ContractError(f"{context} must be a JSON number")
    result = Decimal(str(value))
    if not result.is_finite():
        raise ContractError(f"{context} must be finite")
    return result


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("JSON object contains duplicate properties")
        result[key] = value
    return result


@dataclass(frozen=True)
class Field:
    name: str
    type: str
    nullable: bool = False
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    enum: tuple[str, ...] | None = None
    max_length: int | None = None

    @classmethod
    def from_dict(cls, name: str, raw: Any) -> Field:
        data = _object(raw, f"field {name}")
        _keys(data, {"type", "nullable", "minimum", "maximum", "enum", "max_length"}, f"field {name}")
        kind = data.get("type")
        if not isinstance(kind, str) or kind not in TYPES:
            raise ContractError(f"field {name}: invalid or missing type")
        nullable = _boolean(data.get("nullable", False), f"field {name}.nullable")
        minimum = _decimal(data["minimum"], f"field {name}.minimum") if "minimum" in data else None
        maximum = _decimal(data["maximum"], f"field {name}.maximum") if "maximum" in data else None
        if (minimum is not None or maximum is not None) and kind not in {"integer", "number"}:
            raise ContractError(f"field {name}: bounds require a numeric type")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ContractError(f"field {name}: minimum exceeds maximum")

        enum = None
        if "enum" in data:
            values = data["enum"]
            if kind != "string" or not isinstance(values, list) or not values:
                raise ContractError(f"field {name}: enum requires a nonempty string list")
            if any(not isinstance(v, str) or not v or v != v.strip() for v in values):
                raise ContractError(f"field {name}: enum entries must be nonempty trimmed strings")
            if len(set(values)) != len(values):
                raise ContractError(f"field {name}: duplicate enum entry")
            enum = tuple(values)
        max_length = data.get("max_length")
        if "max_length" in data and (
            kind != "string" or type(max_length) is not int or max_length < 1
        ):
            raise ContractError(f"field {name}: max_length requires a positive integer and string type")
        return cls(name, kind, nullable, minimum, maximum, enum, max_length)


@dataclass(frozen=True)
class Contract:
    fields: tuple[Field, ...]
    unique_keys: tuple[tuple[str, ...], ...] = ()
    allow_extra_columns: bool = False

    @classmethod
    def from_dict(cls, raw: Any) -> Contract:
        data = _object(raw, "contract")
        _keys(data, {"version", "fields", "unique_keys", "allow_extra_columns"}, "contract")
        if type(data.get("version")) is not int or data["version"] != 1:
            raise ContractError("contract version must be 1")
        field_data = _object(data.get("fields"), "fields")
        if not field_data:
            raise ContractError("fields must not be empty")
        if any(not isinstance(name, str) or not _COLUMN.fullmatch(name) for name in field_data):
            raise ContractError("field names must be identifier-like ASCII strings")
        fields = tuple(Field.from_dict(name, spec) for name, spec in field_data.items())
        by_name = {field.name: field for field in fields}
        keys = data.get("unique_keys", [])
        if not isinstance(keys, list):
            raise ContractError("unique_keys must be a list of column lists")
        unique_keys: list[tuple[str, ...]] = []
        seen_key_sets: set[frozenset[str]] = set()
        for key in keys:
            if not isinstance(key, list) or not key or any(not isinstance(n, str) for n in key):
                raise ContractError("each unique key must contain at least one field name")
            if len(set(key)) != len(key) or any(n not in by_name for n in key):
                raise ContractError("unique key has duplicate or unknown field names")
            if any(by_name[n].nullable for n in key):
                raise ContractError("unique key fields cannot be nullable")
            key_set = frozenset(key)
            if key_set in seen_key_sets:
                raise ContractError("duplicate unique key constraint")
            seen_key_sets.add(key_set)
            unique_keys.append(tuple(key))
        allow_extra = _boolean(data.get("allow_extra_columns", False), "allow_extra_columns")
        return cls(fields, tuple(unique_keys), allow_extra)

    @classmethod
    def load(cls, path: str | Path) -> Contract:
        text = Path(path).read_text(encoding="utf-8-sig")
        try:
            raw = json.loads(text, parse_float=Decimal, object_pairs_hook=_reject_duplicate_keys)
        except json.JSONDecodeError as exc:
            raise ContractError(f"invalid JSON at line {exc.lineno}, column {exc.colno}") from exc
        return cls.from_dict(raw)
