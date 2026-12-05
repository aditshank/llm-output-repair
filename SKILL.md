---
name: llm-output-repair
description: Repair a model's almost-JSON into valid JSON and validate it against a JSON Schema, reporting exactly which fixes were applied and which fields are still wrong. Use when a response has a fenced code block, a prose preamble, Python literals, trailing commas, smart quotes or string-typed numbers, or when structured output must be checked before it is trusted.
license: MIT
compatibility: Python 3.9+, no third-party dependencies
metadata:
  author: Aditya Shankar
  version: 1.0.0
---

# LLM output repair

Parse structured output that is *nearly* valid, apply the minimum set of fixes
needed, and report both the fixes and anything still wrong.

## Workflow

1. Repair and validate in one step:

   ```
   python3 scripts/repair.py response.txt --schema schema.json --report
   ```

2. Read the result before using the data:
   - exit `0` — parsed and satisfies the schema.
   - exit `1` — parsed, but violations remain. Read the `FAIL:` lines; these are
     real problems, not formatting.
   - exit `2` — no JSON value found. Retrying the model is the right move.

3. Always show the fix list when the output is going to a human. "Repaired 4
   issues" is information; silently fixing a trailing comma hides that the
   model's formatting is drifting.

## Rules

- **Never invent a value to satisfy a schema.** A missing required property
  without a `default` is a violation. Filling it in with something plausible
  defeats the reason the schema exists.
- **Only coerce when the intent is unambiguous.** `"20"` → `20` for a `number`,
  `"true"` → `true` for a `boolean`, and a case-insensitive `enum` match are
  safe. `"fast"` against a `number` is a violation, not a repair.
- **Do not retry the model before repairing.** A fenced block with a trailing
  comma costs nothing to fix and a full round trip to regenerate.
- **Treat the fix list as a signal.** The same fix recurring across responses
  means the prompt or the parser should change, not the post-processing.
- **`bool` is not an `int`.** `True` against `{"type": "integer"}` is a
  violation. Python's type hierarchy makes this an easy silent bug.

## Output

`run(raw, schema)` returns `{ok, applied_fixes, notes, violations, value}`.
`applied_fixes` lists only changes that the final parse actually depended on.
Exit codes: 0 valid, 1 violations, 2 no JSON found.
