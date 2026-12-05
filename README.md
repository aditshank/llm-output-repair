# llm-output-repair

Turn a model's almost-JSON into valid JSON, then check it against a schema — and
report exactly what had to be changed. Standard library only.

A model asked for JSON returns a fenced block with a friendly preamble, Python
`True`, a trailing comma, and the number `20` as a string. The usual response is
to discard the whole 400-token response and retry, which is slow, expensive, and
throws away correct data. Almost all of it is a small repair away from usable.

```
$ python3 scripts/repair.py --demo --report
-: OK
  fixes: stripped_code_fence, replaced_python_literals, removed_trailing_commas, converted_single_quotes
  note:  $.batch: filled from schema default
  note:  $.flow_rate_ml_h: coerced '20' to number
  note:  $.status: 'active' matched enum 'Active' case-insensitively
```

```
$ python3 scripts/repair.py --demo
{
  "device": "Infusion pump",
  "flow_rate_ml_h": 20,
  "occlusion_alarm": true,
  "tolerance_mm": 0.15,
  "status": "Active",
  "batch": "unassigned"
}
```

The input was a fenced block, single-quoted, with `True`, a trailing comma, `"20"`
as a string, `'active'` where the schema says `Active`, and no `batch` key at all.
Seven problems, one line of output, and the record survives.

## How it works

Repairs are applied **only as far as they are needed**. The text is parsed, and
if it fails, fixes are applied one at a time and re-parsed until something
parses. Fixes that had to be applied are reported; fixes that would have been
no-ops are not applied at all. So a response that is already valid JSON comes
back byte-identical, with an empty fix list.

| fix | example |
|---|---|
| `stripped_code_fence` | ` ```json ... ``` ` |
| `extracted_json_from_prose` | `Here you go: {...} hope that helps` |
| `normalized_smart_quotes` | `“key”` → `"key"` |
| `normalized_unicode_dashes` | en/em dashes inside numbers |
| `normalized_nonbreaking_spaces` | U+00A0 in place of a space |
| `replaced_python_literals` | `True` / `False` / `None` |
| `replaced_nan_and_infinity` | `NaN`, `Infinity` → `null` |
| `removed_trailing_commas` | `{"a": 1,}` |
| `converted_single_quotes` | `{'a': 1}` |

Two of these are deliberate about the hard cases:

- **Quote conversion is per-string, not whole-document.** The obvious
  implementation bails out if the document contains any double quote anywhere,
  which fails on the very common `{'a': "b"}`. This one walks the text and only
  rewrites single quotes that are outside a double-quoted string, so `"it's
  fine"` is left alone.
- **`NaN` and `Infinity` are rejected at parse time.** Python's `json` module
  accepts both by default and will happily emit them again — producing output
  that is invalid JSON to every other parser. Strictness here means the tool
  either returns valid JSON or reports that it could not.

Then it validates against a JSON Schema subset — `type`, `properties`,
`required`, `items`, `enum`, `default` — and coerces where the intent is
unambiguous: `"20"` → `20` for a `number`, `"true"` → `true` for a `boolean`,
`"active"` → `"Active"` for an enum, and a missing required property filled from
its `default`. Coerced values are written back into the parent object, so nested
arrays and objects come out repaired too.

## Usage

```
python3 scripts/repair.py raw.txt
python3 scripts/repair.py raw.txt --schema schema.json --report
python3 scripts/repair.py raw.txt --schema schema.json --json --out clean.json
python3 scripts/repair.py --demo
```

Exit codes: `0` repaired and valid, `1` repaired but schema violations remain,
`2` no JSON value found at all. That lets a caller distinguish "retry the model"
from "the model was wrong in a way the schema catches".

## Deliberately not attempted

- **No invented values.** A missing required field with no `default` is a
  violation, not a guess. Filling in plausible data would hide exactly the
  failure the schema exists to catch.
- **No semantic repair.** If the model wrote `"rate": "fast"` where a number was
  required, that is reported, not coerced. Only unambiguous conversions happen.
- **No `json.loads` fallback for non-standard dialects.** Python literals and
  unquoted keys are fixed explicitly; anything else fails loudly.

## Use it as a Claude Code skill

The repo root *is* the skill (`SKILL.md`), so one clone installs it:

```
git clone https://github.com/aditshank/llm-output-repair.git ~/.claude/skills/llm-output-repair
```

## Tests

```
python3 -m unittest discover -s tests -v
```

28 tests. They are written against the awkward inputs: stacked problems in one
response, apostrophes inside already-valid strings, `"fast"` against a numeric
field, `True` against `integer` (a violation — `bool` is not an `int` here),
deeply nested coercion, and the case where nothing parses at all. One test
exists purely to hold the transparency claim: every fix the final parse depended
on must appear in the report, not just the last one that happened to succeed.

## Notes

- Standard library only. No `json5`, no `pydantic`, no install step.
- `validate()` returns the value rather than mutating only in place, because
  coercing a scalar cannot be written back through a parent reference.
