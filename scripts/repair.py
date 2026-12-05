#!/usr/bin/env python3
"""Turn a model's almost-JSON into valid JSON, then check it against a schema.

Models emit fenced blocks, prose preambles, trailing commas, Python literals,
smart quotes, and string-typed numbers. Every one of those is a little repair
away from usable, and swallowing the whole response instead is the usual
over-correction. This tool applies the minimum set of fixes that makes the text
parse, records exactly which fixes it applied, and then validates and coerces
the result against a JSON Schema subset.

Standard library only.

    python3 repair.py raw.txt
    python3 repair.py raw.txt --schema schema.json --report
    python3 repair.py raw.txt --schema schema.json --json --out clean.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_NO_JSON = 2

FENCE = re.compile(r"```[a-zA-Z0-9_-]*\s*\n?(.*?)```", re.DOTALL)
SMART_QUOTES = {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'",
                "\u201e": '"', "\u2033": '"', "\u00ab": '"', "\u00bb": '"'}
SMART_DASHES = {"\u2013": "-", "\u2014": "-", "\u2212": "-"}
NON_BREAKING = {"\u00a0": " ", "\u202f": " ", "\u2009": " "}
TRAILING_COMMA = re.compile(r",(\s*[}\]])")
PY_LITERALS = re.compile(r"\b(True|False|None)\b")
NAN_INF = re.compile(r"(?<![\w.])(-?Infinity|NaN)(?![\w])")


def first_json_value(text):
    """The first balanced {...} or [...] in the text, string-aware."""
    for i, ch in enumerate(text):
        if ch not in "{[":
            continue
        depth, in_str, esc = 0, False, False
        for j in range(i, len(text)):
            c = text[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c in "{[":
                depth += 1
            elif c in "}]":
                depth -= 1
                if depth == 0:
                    return text[i:j + 1]
    return None


def _reject_constant(name):
    raise ValueError("non-standard JSON constant: %s" % name)


def _parse(candidate):
    """Strict JSON only. Python's json module accepts NaN and Infinity by
    default, which would let the tool emit output other parsers reject."""
    try:
        return json.loads(candidate, parse_constant=_reject_constant), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, str(exc)


def repair(raw):
    """Return (value, applied_fixes, notes). value is None when nothing parses."""
    applied = []
    notes = []
    text = raw.lstrip("\ufeff")

    m = FENCE.search(text)
    if m:
        text = m.group(1)
        applied.append("stripped_code_fence")

    candidate = text
    value, _err = _parse(candidate)
    if value is None:
        extracted = first_json_value(text)
        if extracted is not None and extracted.strip() != text.strip():
            got, _err = _parse(extracted)
            if got is not None:
                candidate, value = extracted, got
                applied.append("extracted_json_from_prose")
                notes.append("surrounding prose discarded")

    fixes = [
        ("normalized_smart_quotes", lambda s: _translate(s, SMART_QUOTES)),
        ("normalized_unicode_dashes", lambda s: _translate(s, SMART_DASHES)),
        ("normalized_nonbreaking_spaces", lambda s: _translate(s, NON_BREAKING)),
        ("replaced_python_literals", lambda s: PY_LITERALS.sub(
            lambda mm: {"True": "true", "False": "false", "None": "null"}[mm.group(1)], s)),
        ("replaced_nan_and_infinity", lambda s: NAN_INF.sub("null", s)),
        ("removed_trailing_commas", lambda s: TRAILING_COMMA.sub(r"\1", s)),
        ("converted_single_quotes", _single_to_double),
    ]

    pending = []
    for name, fn in fixes:
        if value is not None:
            break
        fixed = fn(candidate)
        if fixed == candidate:
            continue
        pending.append(name)
        candidate = fixed
        got, _err = _parse(candidate)
        if got is not None:
            value = got
            applied.extend(pending)
            pending = []

    if value is None:
        got, _err = _parse(candidate)
        if got is not None:
            value, applied = got, applied + pending
        else:
            extracted = first_json_value(candidate)
            if extracted is not None:
                got, _err = _parse(extracted)
                if got is not None:
                    value, applied = got, applied + pending + ["extracted_json_after_repair"]

    return value, applied, notes


def _translate(text, table):
    return text.translate(str.maketrans(table))


def _single_to_double(text):
    """Convert single-quote string delimiters, leaving double-quoted strings and
    the apostrophes inside them alone. Model output routinely mixes both, so
    bailing on the whole document when a double quote appears anywhere is wrong."""
    out = []
    in_double, esc = False, False
    for ch in text:
        if in_double:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_double = False
        elif ch == '"':
            in_double = True
            out.append(ch)
        elif ch == "'":
            out.append('"')
        else:
            out.append(ch)
    return "".join(out)


# --- schema validation (a deliberate subset) --------------------------------

def _coerce(value, want, notes, path):
    if want == "number" and isinstance(value, str):
        try:
            coerced = float(value)
        except ValueError:
            return value
        coerced = int(coerced) if coerced.is_integer() and "." not in value else coerced
        notes.append("%s: coerced %r to number" % (path, value))
        return coerced
    if want == "integer" and isinstance(value, str):
        try:
            notes.append("%s: coerced %r to integer" % (path, value))
            return int(value)
        except ValueError:
            return value
    if want == "boolean" and isinstance(value, str) and value.lower() in ("true", "false"):
        notes.append("%s: coerced %r to boolean" % (path, value))
        return value.lower() == "true"
    if want == "string" and isinstance(value, (int, float)) and not isinstance(value, bool):
        notes.append("%s: coerced %r to string" % (path, value))
        return str(value)
    return value


def validate(value, schema, path="$", notes=None, violations=None):
    """Validate and coerce. Returns (value, notes, violations); scalars are
    returned rather than mutated, so callers must take the value back."""
    notes = [] if notes is None else notes
    violations = [] if violations is None else violations
    if not isinstance(schema, dict):
        return value, notes, violations

    want = schema.get("type")
    if want:
        value = _coerce(value, want, notes, path)
        if not _type_ok(value, want):
            violations.append("%s: expected %s, got %s" % (path, want, _typename(value)))
            return value, notes, violations

    if "enum" in schema:
        options = schema["enum"]
        if value not in options:
            match = next((o for o in options if isinstance(o, str)
                          and isinstance(value, str) and o.lower() == value.lower()), None)
            if match is not None:
                notes.append("%s: %r matched enum %r case-insensitively" % (path, value, match))
                value = match
            else:
                violations.append("%s: %r is not one of %s" % (path, value, options))

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                prop = schema.get("properties", {}).get(key, {})
                if "default" in prop:
                    value[key] = prop["default"]
                    notes.append("%s.%s: filled from schema default" % (path, key))
                else:
                    violations.append("%s: missing required property %r" % (path, key))
        for key, prop in schema.get("properties", {}).items():
            if key in value:
                value[key], notes, violations = validate(value[key], prop, "%s.%s" % (path, key),
                                                         notes, violations)

    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            value[i], notes, violations = validate(item, schema["items"], "%s[%d]" % (path, i),
                                                   notes, violations)

    return value, notes, violations


def _typename(value):
    if isinstance(value, bool):
        return "boolean"
    return {int: "integer", float: "number", str: "string", list: "array",
            dict: "object", type(None): "null"}.get(type(value), type(value).__name__)


def _type_ok(value, want):
    if want == "object":
        return isinstance(value, dict)
    if want == "array":
        return isinstance(value, list)
    if want == "string":
        return isinstance(value, str)
    if want == "boolean":
        return isinstance(value, bool)
    if want == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if want == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if want == "null":
        return value is None
    return True


def render(result, source="-"):
    lines = ["%s: %s" % (source, "OK" if result["ok"] else "PROBLEM")]
    if result["applied_fixes"]:
        lines.append("  fixes: " + ", ".join(result["applied_fixes"]))
    if result["notes"]:
        for n in result["notes"]:
            lines.append("  note:  " + n)
    if result["violations"]:
        for v in result["violations"]:
            lines.append("  FAIL:  " + v)
    return "\n".join(lines)


def run(raw, schema=None):
    value, applied, notes = repair(raw)
    result = {
        "ok": value is not None,
        "applied_fixes": applied,
        "notes": notes,
        "violations": [],
        "value": value,
    }
    if value is None:
        result["error"] = "no JSON value found"
        return result
    if schema is not None:
        value, _n, violations = validate(value, schema, notes=result["notes"])
        result["value"] = value
        result["violations"] = violations
        result["ok"] = not violations
    return result


DEMO_RAW = """Sure! Here's the extracted record:

```json
{
  'device': 'Infusion pump',
  'flow_rate_ml_h': "20",
  'occlusion_alarm': True,
  'tolerance_mm': 0.15,
  'status': 'active',
}
```

Let me know if you need anything else!
"""

DEMO_SCHEMA = {
    "type": "object",
    "required": ["device", "flow_rate_ml_h", "occlusion_alarm", "batch"],
    "properties": {
        "device": {"type": "string"},
        "flow_rate_ml_h": {"type": "number"},
        "occlusion_alarm": {"type": "boolean"},
        "tolerance_mm": {"type": "number"},
        "status": {"type": "string", "enum": ["Active", "Retired"]},
        "batch": {"type": "string", "default": "unassigned"},
    },
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Repair model JSON and validate it against a schema.")
    ap.add_argument("path", nargs="?", help="file containing the raw model output")
    ap.add_argument("--stdin", action="store_true", help="read raw output from standard input")
    ap.add_argument("--schema", help="JSON Schema file to validate against")
    ap.add_argument("--out", help="write the repaired JSON here")
    ap.add_argument("--report", action="store_true", help="print the fix/violation report")
    ap.add_argument("--json", action="store_true", help="machine-readable result")
    ap.add_argument("--demo", action="store_true", help="run the built-in example")
    args = ap.parse_args(argv)

    if args.demo:
        raw, schema = DEMO_RAW, DEMO_SCHEMA
    elif args.stdin:
        raw = sys.stdin.read()
        schema = json.load(open(args.schema)) if args.schema else None
    elif args.path:
        raw = open(args.path, encoding="utf-8", errors="replace").read()
        schema = json.load(open(args.schema)) if args.schema else None
    else:
        ap.error("give a file, --stdin or --demo")

    result = run(raw, schema)
    if args.json:
        print(json.dumps(result, indent=2))
    elif args.report:
        print(render(result, args.path or "-"))
    if result["value"] is not None:
        if args.out:
            with open(args.out, "w") as fh:
                json.dump(result["value"], fh, indent=2)
            print("wrote %s" % args.out, file=sys.stderr)
        if not args.json and not args.report:
            print(json.dumps(result["value"], indent=2))
        return EXIT_OK if result["ok"] else EXIT_VIOLATIONS
    print(result["error"], file=sys.stderr)
    return EXIT_NO_JSON


if __name__ == "__main__":
    sys.exit(main())
