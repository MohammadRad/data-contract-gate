import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from data_contract_gate import Contract, ContractError, validate_csv
from data_contract_gate.cli import main


def spec():
    return {
        "version": 1,
        "fields": {
            "id": {"type": "integer", "minimum": 1},
            "amount": {"type": "number", "minimum": 0, "maximum": 1000},
            "region": {"type": "string", "enum": ["EU", "UK"]},
            "active": {"type": "boolean"},
            "day": {"type": "date"},
            "comment": {"type": "string", "nullable": True, "max_length": 12},
        },
        "unique_keys": [["id"]],
    }


HEADER = "id,amount,region,active,day,comment\n"
GOOD = "1,23.50,EU,true,2026-03-01,\n"


class ContractTests(unittest.TestCase):
    def test_strict_version(self):
        for version in (None, True, 2, "1"):
            with self.subTest(version=version), self.assertRaises(ContractError):
                Contract.from_dict({**spec(), "version": version})

    def test_invalid_field_options(self):
        for bad in (
            {"type": "integer", "minimum": 3, "maximum": 2},
            {"type": "string", "minimum": 2},
            {"type": "string", "enum": ["EU", "EU"]},
            {"type": "string", "max_length": True},
            {"type": "string", "nullable": "false"},
            {"type": "string", "unknown": 1},
            {"type": "number", "maximum": float("inf")},
            {"type": ["integer"]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                Contract.from_dict({**spec(), "fields": {"id": bad}})

    def test_unknown_nullable_and_duplicate_keys(self):
        for keys in ([["missing"]], [["comment"]], [["id", "id"]], [["id"], ["id"]], ["id"]):
            with self.subTest(keys=keys), self.assertRaises(ContractError):
                Contract.from_dict({**spec(), "unique_keys": keys})

    def test_duplicate_json_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.json"
            path.write_text('{"version":1,"version":1,"fields":{"id":{"type":"integer"}}}', encoding="utf-8")
            with self.assertRaises(ContractError):
                Contract.load(path)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.contract = Contract.from_dict(spec())

    def run_csv(self, data, max_samples=20):
        return validate_csv(io.StringIO(data, newline=""), self.contract, max_samples)

    def test_valid_records_nullable_and_scientific_notation(self):
        result = self.run_csv(HEADER + GOOD + "2,1.0e2,UK,FALSE,2024-02-29,ok\n")
        self.assertTrue(result.passed)
        self.assertEqual((result.rows_checked, result.rows_valid, result.rows_invalid), (2, 2, 0))

    def test_all_value_constraints(self):
        row = "abc,-1,OTHER,yes,2026-02-30,abcdefghijklmn\n"
        result = self.run_csv(HEADER + row)
        self.assertEqual(result.rows_invalid, 1)
        self.assertEqual(
            result.violations,
            {"invalid_integer": 1, "below_minimum": 1, "invalid_enum": 1,
             "invalid_boolean": 1, "invalid_date": 1, "max_length_exceeded": 1},
        )
        self.assertFalse(result.passed)

    def test_missing_values_and_above_maximum(self):
        result = self.run_csv(HEADER + ",1000.0001,EU,true,2026-03-01,\n")
        self.assertEqual(result.violations, {"required_value": 1, "above_maximum": 1})

    def test_nonfinite_and_non_iso_date(self):
        result = self.run_csv(HEADER + "1,NaN,EU,true,20260301,\n")
        self.assertEqual(result.violations, {"invalid_number": 1, "invalid_date": 1})

    def test_normalized_unique_keys(self):
        result = self.run_csv(HEADER + GOOD + "001,0,UK,false,2026-04-01,\n")
        self.assertEqual(result.violations, {"duplicate_key": 1})
        self.assertEqual(result.rows_valid, 1)

    def test_bad_rows_do_not_reserve_keys(self):
        result = self.run_csv(HEADER + "1,-1,EU,true,2026-03-01,\n" + GOOD)
        self.assertEqual(result.rows_valid, 1)
        self.assertNotIn("duplicate_key", result.violations)

    def test_composite_key(self):
        self.contract = Contract.from_dict({**spec(), "unique_keys": [["region", "day"]]})
        result = self.run_csv(HEADER + GOOD + "2,1,EU,true,2026-03-01,\n")
        self.assertEqual(result.samples[0]["columns"], ["region", "day"])
        self.assertEqual(result.rows_invalid, 1)

    def test_wrong_width_blank_row_and_multiline_record(self):
        result = self.run_csv(HEADER + "\n1,2,EU,true,2026-03-01,\"a\nb\"\n2,3\n")
        self.assertEqual(result.rows_checked, 3)
        self.assertEqual(result.rows_valid, 1)
        self.assertEqual(result.violations["wrong_column_count"], 2)

    def test_header_errors_do_not_report_unknown_names(self):
        result = self.run_csv("id,id,private-customer-name\n1,2,3\n")
        self.assertIn("duplicate_column_name", result.header_errors)
        self.assertIn("missing_column:region", result.header_errors)
        self.assertIn("unexpected_columns", result.header_errors)
        self.assertNotIn("private-customer-name", json.dumps(result.as_dict()))
        self.assertEqual(result.rows_checked, 0)

    def test_reordered_columns_and_extra_columns(self):
        self.contract = Contract.from_dict({**spec(), "allow_extra_columns": True})
        result = self.run_csv("active,day,id,amount,region,comment,extra\ntrue,2026-03-01,1,25,EU,,saved\n")
        self.assertTrue(result.passed)

    def test_bounded_samples_and_no_cell_values(self):
        result = self.run_csv(HEADER + "1,bad,SECRET,true,2026-03-01,\n" * 5, max_samples=2)
        rendered = result.as_dict()
        self.assertEqual(rendered["violation_counts"], {"invalid_enum": 5, "invalid_number": 5})
        self.assertEqual(len(rendered["error_samples"]), 2)
        self.assertTrue(rendered["samples_truncated"])
        self.assertNotIn("SECRET", json.dumps(rendered))

    def test_empty_file_vs_header_only(self):
        self.assertFalse(self.run_csv("").passed)
        self.assertTrue(self.run_csv(HEADER).passed)

    def test_malformed_csv_is_not_silently_accepted(self):
        with self.assertRaises(csv.Error):
            self.run_csv(HEADER + '1,10,EU,true,2026-03-01,"unclosed')

    def test_zero_samples(self):
        result = self.run_csv(HEADER + "bad,0,EU,true,2026-03-01,\n", max_samples=0)
        self.assertEqual(result.samples, [])
        self.assertTrue(result.as_dict()["samples_truncated"])


class CLITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.contract = self.base / "contract.json"
        self.contract.write_text(json.dumps(spec()), encoding="utf-8")
        self.csv_file = self.base / "input.csv"
        self.csv_file.write_text(HEADER + GOOD, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(self.contract), str(self.csv_file), *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def test_success_and_failure_stdout(self):
        code, stdout, stderr = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["status"], "pass")
        self.assertEqual(stderr, "")
        self.csv_file.write_text(HEADER + "1,-1,EU,true,2026-03-01,\n", encoding="utf-8")
        code, stdout, _ = self.call()
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(stdout)["status"], "fail")

    def test_atomic_file_report(self):
        path = self.base / "report.json"
        path.write_text("previous", encoding="utf-8")
        code, stdout, _ = self.call("--report", path)
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["rows_valid"], 1)
        self.assertEqual(set(p.name for p in self.base.iterdir()), {"contract.json", "input.csv", "report.json"})

    def test_refuse_input_overwrite(self):
        original = self.csv_file.read_bytes()
        code, _, err = self.call("--report", self.csv_file)
        self.assertEqual(code, 2)
        self.assertIn("cannot overwrite", err)
        self.assertEqual(self.csv_file.read_bytes(), original)

    def test_invalid_input_is_exit_2(self):
        self.csv_file.write_bytes(b"\xff")
        code, stdout, err = self.call()
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("UTF-8", err)

    def test_malformed_csv_is_exit_2(self):
        self.csv_file.write_text(HEADER + '1,10,EU,true,2026-03-01,"unclosed', encoding="utf-8")
        code, stdout, err = self.call()
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("malformed CSV", err)


if __name__ == "__main__":
    unittest.main()
