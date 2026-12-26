"""Stream CSV records, applying types, constraints and uniqueness checks."""

from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, TextIO

from .contract import Contract, Field

_INTEGER = re.compile(r"^[+-]?[0-9]+$")
_NUMBER = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


@dataclass
class Report:
    rows_checked: int = 0
    rows_valid: int = 0
    rows_invalid: int = 0
    header_errors: list[str] = field(default_factory=list)
    violations: Counter[str] = field(default_factory=Counter)
    samples: list[dict[str, Any]] = field(default_factory=list)
    max_samples: int = 20

    @property
    def passed(self) -> bool:
        return not self.header_errors and self.rows_invalid == 0

    def add_error(self, record: int, code: str, columns: tuple[str, ...] = ()) -> None:
        self.violations[code] += 1
        if len(self.samples) < self.max_samples:
            self.samples.append({"record": record, "code": code, "columns": list(columns)})

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": "pass" if self.passed else "fail",
            "rows_checked": self.rows_checked,
            "rows_valid": self.rows_valid,
            "rows_invalid": self.rows_invalid,
            "header_errors": self.header_errors,
            "violation_counts": dict(sorted(self.violations.items())),
            "error_samples": self.samples,
            "samples_truncated": sum(self.violations.values()) > len(self.samples),
        }


def _parse(field: Field, raw: str) -> tuple[Any, list[str]]:
    value = raw.strip()
    if not value:
        return (None, []) if field.nullable else (None, ["required_value"])

    parsed: Any
    errors: list[str] = []
    try:
        if field.type == "integer":
            if not _INTEGER.fullmatch(value):
                return None, ["invalid_integer"]
            # Decimal preserves exact keys and avoids int-string length limits.
            parsed = Decimal(value)
        elif field.type == "number":
            if not _NUMBER.fullmatch(value):
                return None, ["invalid_number"]
            parsed = Decimal(value)
            if not parsed.is_finite():
                return None, ["invalid_number"]
        elif field.type == "boolean":
            if value.lower() not in {"true", "false"}:
                return None, ["invalid_boolean"]
            parsed = value.lower() == "true"
        elif field.type == "date":
            if not _DATE.fullmatch(value):
                return None, ["invalid_date"]
            parsed = date.fromisoformat(value)
        else:
            parsed = value
    except (ValueError, InvalidOperation, OverflowError):
        return None, [f"invalid_{field.type}"]

    if field.minimum is not None and parsed < field.minimum:
        errors.append("below_minimum")
    if field.maximum is not None and parsed > field.maximum:
        errors.append("above_maximum")
    if field.enum is not None and parsed not in field.enum:
        errors.append("invalid_enum")
    if field.max_length is not None and len(parsed) > field.max_length:
        errors.append("max_length_exceeded")
    return parsed, errors


def validate_csv(stream: TextIO, contract: Contract, max_samples: int = 20) -> Report:
    """Validate a UTF-8 CSV opened with newline=''.

    Data rows are scanned exactly once. Record indices are one-based and
    exclude the header. Raw cell values never appear in the report.
    """
    if type(max_samples) is not int or max_samples < 0:
        raise ValueError("max_samples must be a nonnegative integer")
    report = Report(max_samples=max_samples)
    reader = csv.reader(stream, strict=True)
    header = next(reader, None)
    if not header:
        report.header_errors.append("missing_header")
        return report
    if any(not name for name in header):
        report.header_errors.append("empty_column_name")
    if len(set(header)) != len(header):
        report.header_errors.append("duplicate_column_name")
    expected_names = {f.name for f in contract.fields}
    actual_names = set(header)
    # Only contract-defined names are reported; unknown headers may contain sensitive text.
    for name in sorted(expected_names - actual_names):
        report.header_errors.append(f"missing_column:{name}")
    if not contract.allow_extra_columns and actual_names - expected_names:
        report.header_errors.append("unexpected_columns")
    if report.header_errors:
        return report

    index = {name: i for i, name in enumerate(header)}
    seen: list[set[tuple[Any, ...]]] = [set() for _ in contract.unique_keys]
    for record, row in enumerate(reader, 1):
        report.rows_checked += 1
        if len(row) != len(header):
            report.add_error(record, "wrong_column_count")
            report.rows_invalid += 1
            continue
        errors_found = False
        values: dict[str, Any] = {}
        for spec in contract.fields:
            parsed, errors = _parse(spec, row[index[spec.name]])
            values[spec.name] = parsed
            for error in errors:
                errors_found = True
                report.add_error(record, error, (spec.name,))

        # Invalid records never reserve a unique key.
        if not errors_found:
            candidate = [tuple(values[n] for n in key) for key in contract.unique_keys]
            for i, key in enumerate(candidate):
                if key in seen[i]:
                    errors_found = True
                    report.add_error(record, "duplicate_key", contract.unique_keys[i])
            if not errors_found:
                for i, key in enumerate(candidate):
                    seen[i].add(key)

        if errors_found:
            report.rows_invalid += 1
        else:
            report.rows_valid += 1
    return report
