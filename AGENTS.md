# AGENTS.md

Agent-facing brief for working in this repo. `README.md` is the human-facing pitch; this file
is the short version an agent needs before editing code. When in doubt, the sources below are
authoritative — this file only summarizes them.

## What this is

A pure Python 3 SMART dashboard for macOS. No pip packages, no build step, targets the Python
3 that ships with macOS — **3.9 is the floor**, so no `match` statements and no PEP 604
(`X | Y`) unions. Every module under `drivedash/` states this in its own docstring.

It never writes to a drive. The only things it can ask a drive to do are read SMART data and,
with explicit user confirmation, start or abort a self-test (`drivedash/selftest.py`).

## Commands

```bash
./drivedash.sh                       # dashboard, opens a browser
./drivedash.sh --once                # text summary, no server
./drivedash.sh --once --json         # the raw payload
python3 -m unittest drivedash.test_drivedash -v   # tests
```

See `README.md`'s "Usage" and "Tests" sections for the full command list and what the seven
test groups cover.

## Conventions

- **Thresholds are data, not code branches.** Every parameter DriveDash can display is one
  entry in `drivedash/catalog.py` — label, description, green/yellow/red bands. Adding a
  parameter or moving a threshold means editing that one entry, not writing conditional logic.
  If a threshold isn't defensible, mark it `INFORMATIONAL` rather than inventing a cutoff.
- **No third-party dependencies.** Adding `requirements.txt`, `pyproject.toml`, or `setup.py`
  fails CI by design (`.github/workflows/ci.yml`, `python-versions` job).
- **Python 3.9 compatible, stdlib only.** Every module docstring says so explicitly.

## Before committing

CI (`.github/workflows/ci.yml`) runs on every push and pull request to `main`:

- the test suite, on `/usr/bin/python3` and on 3.9/3.12/3.13
- byte-compile (`python3 -m compileall -q drivedash/`)
- the launcher against simulated hardware (`drivedash/testdata/simulator/`)
- `bash -n` and `shellcheck --severity=warning` on any shell script touched
- executable bits on `drivedash.sh`, `tools/satsmart-kext.sh`, and the simulator binaries
- no `/Users/<name>/` paths or `192.168.x.x` addresses in tracked files
- README image links must point at files that exist

Run the test suite locally before opening a PR; see `README.md`'s "Contributing" section for
what makes a good catalogue entry.
