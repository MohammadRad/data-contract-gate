# Data Contract Gate

A lightweight CSV data-quality gate for ETL jobs, scheduled exports, and CI pipelines. Declare the expected data shape in JSON, scan an input file, and produce a machine-readable validation report without exposing cell values.

## What it checks

- Required columns, duplicate headers, unexpected columns, and ragged records
- String, integer, decimal, boolean, and ISO calendar-date types
- Nullability, numeric bounds, string length, and allowed categorical values
- Single-column or composite uniqueness across valid records
- Exact decimal arithmetic, bounded issue samples, and stable command exit codes

Rows are read once. The validator uses Python's standard library rather than requiring a database, data-processing framework, or cloud account. Exact uniqueness requires retaining accepted keys in memory.

## Getting started

Prerequisite: Python 3.10 or later.

```bash
git clone https://github.com/MohammadRad/data-contract-gate.git
cd data-contract-gate
python -m pip install .
data-contract-gate examples/orders.contract.json examples/orders.valid.csv
```

If you received a source archive rather than a Git clone, extract the archive and run the installation and validation commands from the extracted project directory.

The included examples are synthetic.

```bash
data-contract-gate examples/orders.contract.json examples/orders.invalid.csv --report report.json --max-samples 5
```

This second command exits with status 1 and writes a JSON report. The output includes counts for checked, valid and invalid rows, header errors, aggregated violation codes, and selected issues (record number and contract-defined field names).

| Exit code | Meaning |
|---|---|
| 0 | All scanned rows and the header satisfy the contract |
| 1 | At least one data-quality violation |
| 2 | Invalid configuration, malformed CSV, encoding or I/O error |

Use the return code to prevent an invalid export from reaching a downstream system.

## Contract format

```json
{
  "version": 1,
  "fields": {
    "order_id": {"type": "integer", "minimum": 1},
    "total_eur": {"type": "number", "minimum": 0},
    "currency": {"type": "string", "enum": ["EUR"]},
    "placed_on": {"type": "date"},
    "note": {"type": "string", "nullable": true, "max_length": 40}
  },
  "unique_keys": [["order_id"]],
  "allow_extra_columns": false
}
```

- Every declared field must have a matching header. Column order may differ.
- `nullable` defaults to false. Blank or whitespace-only cells count as null. Leading and trailing whitespace is trimmed before validation and key comparison.
- Supported types: `string`, `integer`, `number` (finite decimal, including scientific notation), `boolean` (case-insensitive true/false), and `date` (YYYY-MM-DD).
- Bounds are inclusive and apply to numeric fields only. Categories and length limits apply to strings only.
- `unique_keys` is an optional array of column lists, each forming its own constraint. Key fields cannot be nullable. Rows rejected by other checks do not reserve keys; numerically equivalent key values compare equal.
- `allow_extra_columns` defaults to false. Unknown contract properties are rejected, helping catch misspellings.
- A header-only dataset passes; an empty file without a header fails. Empty physical records count as malformed-width records. Quoted commas and newlines are supported.
- Files must be comma-delimited UTF-8 (a BOM is accepted). Record numbering is one-based and excludes the header; a record can span multiple physical lines.

## Pipeline integration

Generate a structured artifact for a downstream job without emitting raw records:

```bash
data-contract-gate examples/orders.contract.json examples/orders.valid.csv --report report.json
```

The report is written atomically on the same filesystem and cannot overwrite either input. With no `--report` option, JSON is sent to standard output. Configuration and input failures are sent to standard error. Sample collection can be disabled with `--max-samples 0`; aggregate violation counts are still maintained.

### Python library

```python
from data_contract_gate import Contract, validate_csv

contract = Contract.load("examples/orders.contract.json")
with open("examples/orders.valid.csv", encoding="utf-8-sig", newline="") as stream:
    report = validate_csv(stream, contract)
print(report.as_dict())
```

## Development

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

GitHub Actions is configured to run the test suite and CLI smoke checks on Python 3.10–3.13.

## Boundaries and security

This is a local data validation tool, not a distributed processing service or a schema registry. There is no network access or telemetry in the validator. Reports do not include raw cell contents or unknown header strings; contract field names themselves should not contain secrets. Uniqueness requires memory proportional to retained key tuples, and the CSV parser's field-size limit is respected. Validate only trusted contract files and apply process-level resource limits when accepting untrusted or very large input files. No claim is made that this tool anonymizes the source data.

## License

MIT
