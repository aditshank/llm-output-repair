"""Checks for repair.py. Run: python3 -m unittest discover -s tests -v"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import repair  # noqa: E402


class RepairTest(unittest.TestCase):
    def test_plain_json_is_untouched(self):
        value, applied, _ = repair.repair('{"a": 1, "b": [1, 2]}')
        self.assertEqual(value, {"a": 1, "b": [1, 2]})
        self.assertEqual(applied, [])

    def test_strips_a_fenced_block(self):
        raw = 'Here you go:\n```json\n{"a": 1}\n```\nHope that helps!'
        value, applied, _ = repair.repair(raw)
        self.assertEqual(value, {"a": 1})
        self.assertIn("stripped_code_fence", applied)

    def test_extracts_json_from_surrounding_prose_without_a_fence(self):
        raw = 'The result is: {"a": 1, "b": "two"} and that is all.'
        value, applied, _ = repair.repair(raw)
        self.assertEqual(value, {"a": 1, "b": "two"})
        self.assertIn("extracted_json_from_prose", applied)

    def test_removes_trailing_comma(self):
        value, applied, _ = repair.repair('{"a": 1, "b": 2,}')
        self.assertEqual(value, {"a": 1, "b": 2})
        self.assertIn("removed_trailing_commas", applied)

    def test_replaces_python_literals(self):
        value, applied, _ = repair.repair('{"ok": True, "missing": None, "no": False}')
        self.assertEqual(value, {"ok": True, "missing": None, "no": False})
        self.assertIn("replaced_python_literals", applied)

    def test_normalizes_smart_quotes(self):
        value, applied, _ = repair.repair('{\u201ckey\u201d: \u201cvalue\u201d}')
        self.assertEqual(value, {"key": "value"})
        self.assertIn("normalized_smart_quotes", applied)

    def test_replaces_nan_and_infinity(self):
        value, applied, _ = repair.repair('{"big": Infinity, "bad": NaN}')
        self.assertEqual(value, {"big": None, "bad": None})
        self.assertIn("replaced_nan_and_infinity", applied)

    def test_single_quoted_document_is_converted(self):
        value, applied, _ = repair.repair("{'device': 'pump', 'rate': 20}")
        self.assertEqual(value, {"device": "pump", "rate": 20})
        self.assertIn("converted_single_quotes", applied)

    def test_single_quotes_left_alone_when_double_quotes_are_present(self):
        raw = '{"note": "it\'s fine", "b": 2}'
        value, _applied, _ = repair.repair(raw)
        self.assertEqual(value, {"note": "it's fine", "b": 2})

    def test_stacked_problems_are_all_repaired(self):
        raw = "```\n{'a': '1', 'b': True, 'c': [1, 2,],}\n```"
        value, applied, _ = repair.repair(raw)
        self.assertEqual(value, {"a": "1", "b": True, "c": [1, 2]})
        self.assertTrue({"stripped_code_fence", "converted_single_quotes"} <= set(applied))

    def test_unrecoverable_text_returns_none(self):
        value, applied, _ = repair.repair("I am sorry, I cannot help with that request.")
        self.assertIsNone(value)
        self.assertEqual(applied, [])


class ValidateTest(unittest.TestCase):
    def test_numeric_string_is_coerced(self):
        schema = {"type": "object", "properties": {"rate": {"type": "number"}}}
        value, notes, violations = repair.validate({"rate": "20"}, schema)
        self.assertEqual(value, {"rate": 20})
        self.assertEqual(violations, [])
        self.assertTrue(any("coerced" in n for n in notes))

    def test_integer_and_boolean_coercion(self):
        schema = {"type": "object", "properties": {"n": {"type": "integer"},
                                                   "flag": {"type": "boolean"}}}
        value, _n, violations = repair.validate({"n": "7", "flag": "false"}, schema)
        self.assertEqual(value, {"n": 7, "flag": False})
        self.assertEqual(violations, [])

    def test_boolean_is_not_accepted_as_an_integer(self):
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
        _v, _n, violations = repair.validate({"n": True}, schema)
        self.assertEqual(len(violations), 1)

    def test_non_numeric_string_against_number_is_a_violation(self):
        schema = {"type": "object", "properties": {"rate": {"type": "number"}}}
        _v, _n, violations = repair.validate({"rate": "fast"}, schema)
        self.assertEqual(len(violations), 1)
        self.assertIn("$.rate", violations[0])

    def test_enum_is_coerced_case_insensitively(self):
        schema = {"type": "object", "properties": {"status": {"enum": ["Active", "Retired"]}}}
        value, notes, violations = repair.validate({"status": "active"}, schema)
        self.assertEqual(value["status"], "Active")
        self.assertEqual(violations, [])
        self.assertTrue(any("case-insensitively" in n for n in notes))

    def test_enum_miss_is_a_violation(self):
        schema = {"type": "object", "properties": {"status": {"enum": ["Active"]}}}
        _v, _n, violations = repair.validate({"status": "sold"}, schema)
        self.assertEqual(len(violations), 1)

    def test_missing_required_with_default_is_filled(self):
        schema = {"type": "object", "required": ["batch"],
                  "properties": {"batch": {"type": "string", "default": "unassigned"}}}
        value, notes, violations = repair.validate({}, schema)
        self.assertEqual(value["batch"], "unassigned")
        self.assertEqual(violations, [])

    def test_missing_required_without_default_is_a_violation(self):
        schema = {"type": "object", "required": ["device"], "properties": {}}
        _v, _n, violations = repair.validate({}, schema)
        self.assertEqual(len(violations), 1)
        self.assertIn("device", violations[0])

    def test_nested_paths_appear_in_violations(self):
        schema = {"type": "object", "properties": {
            "device": {"type": "object", "properties": {"rate": {"type": "number"}}}}}
        _v, _n, violations = repair.validate({"device": {"rate": "fast"}}, schema)
        self.assertIn("$.device.rate", violations[0])

    def test_array_items_are_validated_and_coerced(self):
        schema = {"type": "array", "items": {"type": "object",
                                             "properties": {"n": {"type": "integer"}}}}
        value, _n, violations = repair.validate([{"n": "1"}, {"n": "2"}], schema)
        self.assertEqual(value, [{"n": 1}, {"n": 2}])
        self.assertEqual(violations, [])

    def test_nested_coercion_is_written_back_to_the_parent(self):
        schema = {"type": "object", "properties": {"items": {"type": "array",
                                                             "items": {"type": "integer"}}}}
        value, _n, violations = repair.validate({"items": ["3", "4"]}, schema)
        self.assertEqual(value, {"items": [3, 4]})
        self.assertEqual(violations, [])


class RunTest(unittest.TestCase):
    def test_report_lists_every_fix_that_was_needed(self):
        """The transparency claim: intermediate fixes that the final parse
        depended on must appear, not just the last one that succeeded."""
        result = repair.run(repair.DEMO_RAW)
        self.assertTrue({"stripped_code_fence", "converted_single_quotes",
                         "replaced_python_literals", "removed_trailing_commas"}
                        <= set(result["applied_fixes"]), result["applied_fixes"])

    def test_demo_repairs_and_validates(self):
        result = repair.run(repair.DEMO_RAW, repair.DEMO_SCHEMA)
        self.assertTrue(result["ok"], result["violations"])
        self.assertEqual(result["value"]["flow_rate_ml_h"], 20)
        self.assertEqual(result["value"]["batch"], "unassigned")
        self.assertEqual(result["value"]["status"], "Active")
        self.assertIn("stripped_code_fence", result["applied_fixes"])

    def test_violations_make_the_result_not_ok(self):
        result = repair.run('{"rate": "fast"}', {"type": "object",
                                                 "properties": {"rate": {"type": "number"}}})
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["violations"]), 1)

    def test_no_json_reports_an_error(self):
        result = repair.run("no structured data here")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["value"])
        self.assertIn("error", result)

    def test_output_round_trips_through_json(self):
        result = repair.run('{"a": "1"}', {"type": "object", "properties": {"a": {"type": "number"}}})
        self.assertEqual(json.loads(json.dumps(result["value"])), {"a": 1})

    def test_render_lists_fixes_and_failures(self):
        result = repair.run('{"a": 1,}', {"type": "object", "required": ["b"], "properties": {}})
        text = repair.render(result, "r.txt")
        self.assertIn("PROBLEM", text)
        self.assertIn("removed_trailing_commas", text)
        self.assertIn("FAIL", text)


if __name__ == "__main__":
    unittest.main()
