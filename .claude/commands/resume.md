---
description: Resume trading - delete the HALT file
allowed-tools: Bash(python -c:*)
---

Resume the desk. Only this command, run by me, may remove the halt.

1. Show the current HALT file contents, if it exists (it says when and why it was halted).
   If it doesn't exist, say "Desk is not halted" and stop.
2. Delete it: `python -c "import pathlib;pathlib.Path('HALT').unlink(missing_ok=True)"`
3. Confirm it's gone: `python -c "import pathlib;print(pathlib.Path('HALT').exists())"` should print False.
4. Append `## <UTC time>: DESK RESUMED` to `logs/journal.md`.
5. Reply in one line: "✅ Trading resumed. Risk guard limits still apply (symbols, lot caps, SL+TP, max SL, €10 per trade, max 2 open, €20 total, R:R ≥ 1.5)."
