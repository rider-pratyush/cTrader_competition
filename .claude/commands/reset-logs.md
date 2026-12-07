---
description: Archive logs/*.jsonl and logs/journal.md into logs/archive/<timestamp>/ so a recording starts clean
allowed-tools: Bash(python -c:*)
---

Start the recording with clean logs. Nothing is deleted: the current logs are **moved** into an archive folder.

1. Run this single command from the project root:
   ```
   python -c "import pathlib,shutil,datetime;L=pathlib.Path('logs');L.mkdir(exist_ok=True);fs=sorted(list(L.glob('*.jsonl'))+[p for p in [L/'journal.md'] if p.exists()]);ts=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%SZ');d=L/'archive'/ts;[d.mkdir(parents=True,exist_ok=True)] if fs else None;[shutil.move(str(f),str(d/f.name)) for f in fs];print(f'moved {len(fs)} file(s) to {d}' if fs else 'nothing to archive');print('\n'.join(f'  {f.name}' for f in fs))"
   ```
2. Create a fresh `logs/journal.md` containing only the header:
   `# Trading journal (DEMO account: Spotware, Hedged, EUR)` and a blank line.
3. Reply in 1-2 lines: how many files were archived and where (the `logs/archive/<timestamp>/` path), and that
   `logs/journal.md` is fresh and `logs/audit.jsonl` will be recreated by the next trading action or guard block.

Don't touch `logs/archive/` contents. Don't run this while positions are open without saying so: open trades'
journal entries would move to the archive.
