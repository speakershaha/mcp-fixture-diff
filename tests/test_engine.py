import json
from pathlib import Path
import tempfile
import unittest

from mcp_fixture_diff import DiffCategory, DiffReport, Severity, TraceError, diff_traces, load_trace
from mcp_fixture_diff.loader import strict_json
from mcp_fixture_diff.models import Call
from mcp_fixture_diff.normalizer import normalize, within_tolerance
from mcp_fixture_diff.schema_diff import compare_tools
from mcp_fixture_diff.semantic_diff import compare_calls, load_rules

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "fixtures" / "benchmark"


def tool_schema(field, **root):
    return {"search": {"inputSchema": {"type": "object", "properties": {"q": field}, **root}}}


def success(value, arguments=None):
    payload = {"content": [{"type": "text", "text": json.dumps(value)}]}
    return Call("query", {} if arguments is None else arguments, {"result": payload})


class SchemaTests(unittest.TestCase):
    def test_parameter_and_bound_tightening(self):
        old = tool_schema({"type": "string", "minLength": 1, "maxLength": 8})
        old["search"]["inputSchema"]["properties"]["legacy"] = {"type": "boolean"}
        new = tool_schema({"type": "string", "minLength": 2, "maxLength": 4},
                          required=["q"], additionalProperties=False)
        report = DiffReport()
        compare_tools(old, new, report)
        self.assertEqual({f.code for f in report.findings}, {
            "parameter-removed", "required-added", "tightened-minLength",
            "tightened-maxLength", "additional-properties",
        })

    def test_numeric_exclusivity_and_integer_widening(self):
        report = DiffReport()
        compare_tools(tool_schema({"type": "integer", "minimum": 1, "maximum": 10}),
                      tool_schema({"type": "number", "exclusiveMinimum": 1, "maximum": 11}),
                      report)
        self.assertEqual([f.code for f in report.findings], ["tightened-minimum"])

    def test_additional_properties_value_schema_tightens(self):
        report = DiffReport()
        compare_tools(tool_schema({}, additionalProperties={"type": "number"}),
                      tool_schema({}, additionalProperties={"type": "integer"}), report)
        self.assertEqual([f.code for f in report.findings], ["input-type"])

    def test_enum_boolean_and_number_remain_distinct(self):
        report = DiffReport()
        compare_tools(tool_schema({"enum": [True, 1]}), tool_schema({"enum": [1.0]}), report)
        self.assertEqual([f.code for f in report.findings], ["enum-narrowed"])

    def test_complex_keywords_are_indeterminate(self):
        for key, value in (("oneOf", [{}]), ("allOf", [{}]), ("anyOf", [{}]),
                           ("$ref", "#/definitions/query"), ("pattern", "a+")):
            with self.subTest(key=key):
                report = DiffReport()
                compare_tools(tool_schema({"type": "string"}),
                              tool_schema({"type": "string", key: value}), report)
                self.assertEqual(report.exit_code(), 0)
                self.assertEqual(report.exit_code(True), 2)
                self.assertIn(key, report.findings[0].message)

    def test_output_schema_change_requires_review(self):
        old = tool_schema({})
        new = tool_schema({})
        new["search"]["outputSchema"] = {"type": "object"}
        report = DiffReport()
        compare_tools(old, new, report)
        self.assertEqual(report.exit_code(True), 2)


class SemanticTests(unittest.TestCase):
    def test_normalization_with_escaped_pointer(self):
        actual = normalize({"a/b": [{"value": 2, "timestamp": 1}, {"value": 1}],
                            "~note": True}, {"timestamp"}, {"/~0note"}, {"/a~1b"})
        self.assertEqual(actual, {"a/b": [{"value": 1}, {"value": 2}]})

    def test_tolerance_uses_baseline_and_supports_large_integers(self):
        self.assertTrue(within_tolerance(100, 110, 0, 0.1))
        self.assertFalse(within_tolerance(100, 111, 0, 0.1))
        self.assertTrue(within_tolerance(0, 1, 1, 0.1))
        self.assertTrue(within_tolerance(10**400, 10**400 + 1, 1, 0))

    def test_sorted_normalization_does_not_hide_invariant_violation(self):
        args = {"filter": "active"}
        report = DiffReport()
        compare_calls([success({"items": [2, 10]}, args)], [success({"items": [10, 2]}, args)],
                      {"tools": {"query": {"unordered_lists": ["/items"], "invariants": [
                          {"path": "/items", "sorted": "ascending", "when_arguments": args}
                      ]}}}, report)
        self.assertEqual([f.code for f in report.findings], ["invariant-sorted"])

    def test_tolerance_and_volatile_keys(self):
        report = DiffReport()
        compare_calls([success({"latency": 100, "request_id": "a"})],
                      [success({"latency": 105, "request_id": "b"})],
                      {"tools": {"query": {"tolerances": {"/latency": {"absolute": 5}}}}}, report)
        self.assertEqual(report.findings, [])

    def test_calls_matched_by_arguments_and_occurrence(self):
        a = success("a", {"key": 1})
        b = success("b", {"key": 2})
        report = DiffReport()
        compare_calls([a, b, a], [b, a, success("changed", {"key": 1})], {}, report)
        self.assertEqual([(f.code, f.path) for f in report.findings],
                         [("value-changed", "/calls/3/query")])

    def test_missing_calls_are_indeterminate(self):
        report = DiffReport()
        compare_calls([success("a", {"x": 1})], [success("a", {"x": 2})], {}, report)
        self.assertEqual(report.exit_code(True), 2)
        self.assertEqual(len(report.findings), 2)

    def test_field_add_and_remove(self):
        report = DiffReport()
        compare_calls([success({"legacy": 1})], [success({"new": 2})], {}, report)
        self.assertEqual([f.code for f in report.findings], ["field-removed", "field-added"])
        self.assertEqual(report.exit_code(), 1)

    def test_unit_and_list_length_rules(self):
        report = DiffReport()
        candidate = success({"unit": "s", "items": [1]})
        compare_calls([candidate], [candidate], {"tools": {"query": {"invariants": [
            {"path": "/unit", "unit": "ms"}, {"path": "/items", "min_length": 2},
        ]}}}, report)
        self.assertEqual([f.code for f in report.findings], ["invariant-unit", "invariant-min_length"])

    def test_structured_content_is_authoritative(self):
        report = DiffReport()
        match = success({"value": 1})
        structured = Call("query", {}, {"result": {
            "structuredContent": {"value": 1}, "content": [{"type": "text", "text": "ignored"}],
        }})
        compare_calls([match], [structured], {}, report)
        self.assertEqual(report.findings, [])

    def test_malformed_rule_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text('{"tools":{"query":{"tolerances":{"/latency":{"relative":-1}}}}}',
                            encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid tolerance"):
                load_rules(path)


class TraceTests(unittest.TestCase):
    def test_strict_json_rejects_duplicates_and_non_finite_numbers(self):
        for text in ('{"id":1,"id":2}', "1e1000", "NaN"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                strict_json(text)

    def test_protocol_faults_are_separate_from_rpc_error_responses(self):
        for filename in ("wrong-version", "wrong-id"):
            report = diff_traces(BENCH / "baseline.jsonl", BENCH / "holdout" / f"{filename}.jsonl")
            self.assertEqual(report.exit_code(), 3)
            self.assertEqual(report.findings[0].category, DiffCategory.PROTOCOL)
        report = diff_traces(BENCH / "baseline.jsonl", BENCH / "dev" / "rpc-error-channel.jsonl")
        self.assertEqual(report.exit_code(), 1)
        self.assertIn("tool-error to rpc-error", report.findings[0].message)

    def test_loader_rejects_missing_notification_boolean_ids_and_bad_page_cursor(self):
        lines = (BENCH / "baseline.jsonl").read_text(encoding="utf-8").splitlines()
        cases = [
            (lines[:3] + lines[4:], "notifications/initialized"),
            ([*lines[:2], lines[2].replace('"id":1', '"id":true'), *lines[3:]], "ID mismatch"),
            ([*lines[:6], lines[6].replace('"next"', '"bad"'), *lines[7:]], "cursor mismatch"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.jsonl"
            for events, message in cases:
                with self.subTest(message=message):
                    path.write_text("\n".join(events) + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(TraceError, message):
                        load_trace(path)

    def test_exit_code_precedence(self):
        report = DiffReport()
        report.add(DiffCategory.INDETERMINATE, Severity.WARNING, "a", "", "")
        self.assertEqual(report.exit_code(True), 2)
        report.add(DiffCategory.STRUCTURAL, Severity.BREAKING, "b", "", "")
        self.assertEqual(report.exit_code(True), 1)
        report.add(DiffCategory.PROTOCOL, Severity.BREAKING, "c", "", "")
        self.assertEqual(report.exit_code(True), 3)
