# AGENTS.md

Context for any coding agent working on `drivedash`. Read this before changing anything.

## What this is

A SMART dashboard for macOS. It reads drive health with `smartctl` and presents every
parameter alongside a plain-language description and explicit green / yellow / red
reference ranges — the point of the project is that a number is never shown without the
context needed to judge it. `README.md` explains the reasoning; read it if the ticket
touches how anything is presented or judged.

## Hard constraints

These are load-bearing. CI enforces most of them, and a change that breaks one is wrong
even if it works.

- **Standard library only.** No pip installs, ever. Adding `requirements.txt`,
  `pyproject.toml`, or `setup.py` fails CI by design.
- **Python 3.9 is the floor** — that is what ships with macOS, and it is what most people
  will run this on. No `match`, no `X | Y` type unions, no other 3.10+ syntax.
- **Never write to a drive.** The only command that is not a read is starting a self-test,
  and only on an explicit, authorised click.
- **Thresholds are data, not code.** Green / yellow / red live declaratively in
  `drivedash/catalog.py`. Do not add health judgements as branches elsewhere.
- **No build step.** `./drivedash.sh` runs the thing directly.
- No absolute home paths (`/Users/...`) or private IP addresses in tracked files — CI
  greps for both.

## Layout

| Path | What it holds |
| --- | --- |
| `drivedash/catalog.py` | Parameter descriptions and the reference ranges. Usually the file a threshold ticket touches. |
| `drivedash/collect.py` | Acquisition: runs `diskutil` and `smartctl`, normalises their output. |
| `drivedash/health.py` | Turns collected values into a per-drive verdict. |
| `drivedash/server.py` | The local HTTP server and JSON payload. |
| `drivedash/selftest.py` | Starting and aborting drive self-tests. |
| `drivedash/driver.py`, `fetch.py` | SAT SMART driver detection and download. |
| `drivedash/static/` | The front end: `index.html`, `app.js`, `style.css`. |
| `drivedash/test_drivedash.py` | The whole test suite. |
| `drivedash/testdata/` | JSON fixtures per drive scenario, plus `simulator/` stand-in `diskutil` and `smartctl` binaries. |
| `drivedash.sh` | Launcher. Also normalises a hostile Python environment; read its comments before touching it. |

## Verifying a change

Run what CI runs, from the repository root:

```bash
/usr/bin/python3 -m compileall -q drivedash/
/usr/bin/python3 -m unittest drivedash.test_drivedash -v
```

If the change touches acquisition or the launcher, exercise it against the simulator —
this needs no real drives and no `smartmontools`:

```bash
export DRIVEDASH_SIM="$PWD/drivedash/testdata/simulator/scenario-mixed.json"
export DRIVEDASH_SMARTCTL="$PWD/drivedash/testdata/simulator/smartctl"
PATH="$PWD/drivedash/testdata/simulator:$PATH" ./drivedash.sh --doctor
PATH="$PWD/drivedash/testdata/simulator:$PATH" ./drivedash.sh --once
```

If it touches a shell script:

```bash
bash -n drivedash.sh
shellcheck --severity=warning drivedash.sh tools/satsmart-kext.sh
```

New behaviour needs test coverage in `drivedash/test_drivedash.py`, with a fixture in
`drivedash/testdata/` when the case needs drive data that does not exist yet.

## Conventions

- Commit subjects are imperative and lowercase-ish, matching the existing log
  (`Add a drive simulator so the acquisition layer can be tested`). No `Co-Authored-By`
  trailer.
- Keep changes minimal — implement the ticket, not the adjacent improvements you notice.
- Scripts that must stay executable: `drivedash.sh`, `tools/satsmart-kext.sh`,
  `drivedash/testdata/simulator/diskutil`, `drivedash/testdata/simulator/smartctl`.
- Never commit secrets. `config/sortie/.env` in particular is off limits.

## Automated issue workflow

Issues can be handled by Claude Code through Sortie (`config/sortie/`), in two stages, each
triggered by a label: `agent-plan` produces an implementation plan as an issue comment, and
`plan-approved` implements the approved plan and opens a pull request. Both hand the issue
back with `agent-review`. See `scripts/sortie-plan.sh`.
