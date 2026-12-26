"""The CLI returns stable exit codes suitable for CI and scheduled ETL jobs."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from .contract import Contract, ContractError
from .validator import validate_csv


def _nonnegative(text: str) -> int:
    try:
        number = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a nonnegative integer") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative integer")
    return number


def _write_report(path: Path, text: str) -> None:
    # Stage in the output directory so os.replace remains atomic on one filesystem.
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(text)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate CSV data against a JSON data contract.")
    parser.add_argument("contract", type=Path, help="contract JSON file")
    parser.add_argument("csv_file", type=Path, help="UTF-8 CSV file with a header")
    parser.add_argument("--report", type=Path, default=None, help="write JSON report to this file (default: stdout)")
    parser.add_argument("--max-samples", type=_nonnegative, default=20, help="maximum number of issue samples (default: 20)")
    args = parser.parse_args(argv)
    try:
        if args.report is not None:
            if args.report.resolve() in {args.contract.resolve(), args.csv_file.resolve()}:
                raise ContractError("report cannot overwrite either input")
            if args.report.exists() and any(
                os.path.samefile(args.report, item) for item in (args.contract, args.csv_file)
            ):
                raise ContractError("report cannot overwrite either input")
        contract = Contract.load(args.contract)
        with args.csv_file.open(encoding="utf-8-sig", newline="") as stream:
            report = validate_csv(stream, contract, max_samples=args.max_samples)
        text = json.dumps(report.as_dict(), ensure_ascii=True, indent=2) + "\n"
        if args.report is None:
            sys.stdout.write(text)
        else:
            _write_report(args.report, text)
    except ContractError as exc:
        print(f"Contract error: {exc}", file=sys.stderr)
        return 2
    except csv.Error:
        print("Input error: malformed CSV or field exceeds parser limits", file=sys.stderr)
        return 2
    except UnicodeError:
        print("Input error: expected valid UTF-8", file=sys.stderr)
        return 2
    except OSError:
        print("I/O error: cannot read input or write report", file=sys.stderr)
        return 2
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
