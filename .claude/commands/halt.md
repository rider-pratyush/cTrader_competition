---
description: Halt trading - create the HALT file so the risk guard refuses all new orders
allowed-tools: Bash(python -c:*), Write
---

Halt the desk.

1. Create the file `HALT` in the project root. Its content should be a single line:
   `halted <UTC timestamp> by /halt`, plus the reason `$ARGUMENTS` if one was given.
   Use the Write tool, or `python -c "..."`.
2. Confirm it exists (`python -c "import pathlib;print(pathlib.Path('HALT').exists())"`).
3. Append to `logs/journal.md`: `## <UTC time>: DESK HALTED` with the reason, if any.
4. Reply in 2-3 lines:
   - "🛑 Trading HALTED. The risk guard will refuse all new orders and size or entry changes to pending orders."
   - "Closing, cancelling and tightening stops are still allowed. Use /flatten to close everything, /resume to lift the halt."

Don't close or cancel anything as part of this command.
