# drivedash

[![CI](https://github.com/mikhailkotor/drivedash/actions/workflows/ci.yml/badge.svg)](https://github.com/mikhailkotor/drivedash/actions/workflows/ci.yml)

**A SMART dashboard for macOS that explains itself.** Every drive parameter comes with a
plain-language description and explicit green / yellow / red reference ranges — so a number is
never shown without the context needed to judge it.

It never writes to your data. The one thing it can ask a drive to do is run a self-test, and
only when you click the button and authorise it.

```bash
brew install smartmontools     # one-time
./drivedash.sh
```

Opens in your browser. No pip packages, no build step — it uses only the Python 3 that ships
with macOS.

![The health indicators view](docs/screenshots/01-indicators.png)

## Why

`smartctl` already tells you everything about a drive's health. The problem is that it tells you
in the form of `Load_Cycle_Count 0x0032 200 200 000 Old_age Always - 510`, and almost nobody
knows whether 510 is fine.

Worse, the parts that *look* alarming usually aren't, and the parts that matter are easy to miss.
A healthy Seagate reports millions of "raw read errors". A drive with eight clean self-tests may
never have had its surface read. `drivedash` encodes those judgements so you don't have to
already know them.

## The point of it

Click any row and you get what the raw numbers don't give you: what the parameter means, and
where the current value sits against defensible thresholds.

![A parameter expanded, showing its description and reference ranges](docs/screenshots/02-ranges.png)

Green / yellow / red are **data**, not code branches — they live in one declarative catalogue
(`drivedash/catalog.py`), so the UI can print the ranges next to the value instead of just
colouring it. Adding a parameter or moving a threshold means editing one entry.

## A drive in trouble

![A failing hard disk](docs/screenshots/03-hdd-failing.png)

Four statuses: `OK`, `WARNING`, `FAILING`, `FAILED`. `FAILED` is reserved for a parameter past
the drive's *own* SMART threshold, or a drive whose overall self-assessment has failed — the
drive declaring failure, not us inferring it.

Hard disks get equal depth to flash, including things with no NVMe equivalent: bad sectors, spin
retries, head load cycles, shock events, high-fly writes and helium level. Plus a combined
bad-sector headline and lifetime temperature range.

## Self-tests

![The self-test view](docs/screenshots/04-selftests.png)

A drive can test itself, and that is the strongest read-only check there is — firmware reading
its own raw media. This view shows what the drive supports and how long each test takes (read
from the drive, not guessed), the full history with how long ago each ran, and the thing that
actually matters:

> **Surface never fully verified** — No extended test has ever been run on this drive. Short
> tests check the electronics and a small sample of the surface only, so most of the media has
> never actually been read and verified.

A drive can show a long, clean self-test history and still never have had its media read. Only
the *extended* test reads every sector.

You can start one from here, or copy the command and run it yourself. Each test carries its
real duration read from the drive, and starting one asks for confirmation first — an extended
test is hours of the disk being busy, which is not a one-click decision.

A self-test is the drive scanning itself with its own firmware: **your data is not modified**,
an extended test is a read pass, and it can be aborted at any moment. It runs inside the drive,
so it survives unplugging. macOS asks for administrator authorisation in its own dialog;
`drivedash` never sees your password.

## SMART over USB

![The SAT SMART driver view](docs/screenshots/05-driver.png)

Out of the box, macOS cannot read SMART from most USB drives: it routes USB storage through
`IOUSBMassStorageDriver`, which does not expose the ATA pass-through SMART needs, so `smartctl`
fails when it *opens* the device — before sending a single command.

The fix is a kernel extension. The **System → SAT SMART driver** view reports whether it is
installed, whether it is actually *loaded*, which architectures it was built for, who signed it,
and how many USB drives are currently reporting SMART. That last line decides the verdict: the
empirical result outranks the inventory.

It carries a live five-step install checklist that re-checks itself on every reload, with a
**Download and verify** button. The download is pinned — URL, SHA-256, expected Developer ID —
and **fails closed**, deleting the file rather than offering you something nobody has verified.

It will not install the extension for you. Two of the five steps cannot be automated by any
software: the boot-security change happens in Recovery *before macOS is running*, and the
approval is a consent click whose entire purpose is to stop software installing kernel code
unattended.

## Three numbers that cause needless panic

The catalogue deliberately refuses to grade some values, and says so rather than quietly
ignoring them:

- **UDMA CRC Error Count (199)** — a *cable* fault, not a drive fault. Over USB it is extremely
  common and usually fixed by swapping the cable. Capped at WARNING; never counted against
  drive health.
- **Raw Read Error Rate (1)**, **Seek Error Rate (7)**, **Hardware ECC Recovered (195)** —
  vendor-encoded composites. Seagate packs several counters into one integer, so a perfectly
  healthy drive reports millions and the numbers are not comparable between brands.
- **Power-on hours** and **load/unload cycles** — these describe a drive that has worked hard,
  not one that is failing. They cap at WARNING, so age alone can never condemn a drive.

Anything the drive reports that is not in the catalogue still appears, marked *not in
catalogue*. Nothing is hidden from you.

## The value column

SMART's normalized `current / worst / threshold` triple only carries information when the
threshold is nonzero — that is the drive saying *"I will declare failure here"*. For pure
counters, vendors park the normalized value at a constant (200 on Western Digital, 100 almost
everywhere else) and never update it, so a load-cycle count of 510 gets shown as `200 / 200 / 0`:
three numbers of noise, on exactly the rows where context matters most.

So the column adapts:

| The drive publishes | Column shows |
|---|---|
| a live threshold (> 0) | `Current / Worst / Threshold` — the drive's own margin |
| threshold 0, and we have ranges | `Now / Green below / Headroom` |
| threshold 0, no defensible range | *no threshold — reported for information* |

The drive's own figures stay in the expanded detail. Nothing is discarded.

## Two gauges, kept separate

**Overall health** is `100 - (40 × failing + 12 × warning)`, printed in the UI beside the number.
It is a transparent score of our own and does not claim to reproduce any commercial tool's
rating.

The second gauge depends on the drive:

| Drive | Gauge | From |
|---|---|---|
| NVMe | Lifetime left | `100 - percentage_used` |
| SATA SSD | Lifetime left | attribute 231 or 177 |
| Hard disk | **Service life used** | power-on hours vs a 45,000 h reference |

A spinning disk has no endurance counter, so it gets an *age* indicator instead — labelled as
such, because an old drive with clean counters is in good shape and the UI must not imply
otherwise.

## Usage

```bash
./drivedash.sh                       # dashboard, opens a browser
./drivedash.sh --once                # text summary, no server
./drivedash.sh --once --json         # the raw payload
./drivedash.sh --driver-status       # SAT SMART driver install checklist
./drivedash.sh --driver-check F.pkg  # who signed this? (verifies, never runs)
./drivedash.sh --fixture F.json      # analyze a captured smartctl document
```

`--port N` pins the port, `--no-browser` skips opening one, `--help` lists everything.

Any view is linkable: `#/driver`, `#/disk4/selftests`, `#/disk4/indicators/ata.5` (which expands
that parameter and scrolls to it).

### What it can and cannot do

**It never writes to your data**, and it never installs anything. Everything on the dashboard
comes from `smartctl` reads.

There is exactly one thing it can tell a drive to do: **start or abort a self-test**, and only
when you click the button and authorise it. That is a read scan the drive performs on itself —
no data is modified and it can be aborted at any time — but it is an instruction rather than a
query, so it is treated as one: confirmed in the UI, the device resolved from DriveDash's own
enumeration rather than from the request, and authorised through macOS's own dialog.

Sleeping drives are left alone — it passes `-n standby` so a spun-down disk reports as asleep
instead of being woken, which is also why auto-refresh is off by default.

## Tests

```bash
python3 -m unittest drivedash.test_drivedash -v
```

Seven groups worth knowing about:

**Catalogue integrity** — every parameter must have a real description, bands must be contiguous
and non-overlapping, and every value must land in some band. A parameter with no description
fails the suite; describing them is the point of the tool, so it is enforced.

**Simulated hardware** — `drivedash/testdata/simulator/` provides stand-in `diskutil` and
`smartctl` binaries driven by a scenario file, so the acquisition layer can be tested against
drives that are not plugged in. Fixtures alone skip enumeration, transport probing and
standby handling entirely, which is where awkward hardware causes trouble. The mixed scenario
covers an internal NVMe, a USB disk reachable only through one bridge transport, a bridge that
answers identity then stalls, an enclosure macOS cannot open, and a sleeping drive. You can
run the app against it too — see `drivedash/testdata/simulator/README.md`.

**Fixtures** — the HDD paths run against captured `smartctl --json` documents in
`drivedash/testdata/`, each isolating one judgement: bad sectors fail, age alone never fails,
Seagate composites stay informational, CRC errors cap at warning, helium loss is caught, and a
drive past its own threshold reads FAILED. Regenerate with
`python3 drivedash/testdata/make_fixtures.py`.

**Self-tests** — a failed test becomes a finding, a shorts-only history is reported as an
unverified surface, and a drive without self-test support says so.

**Driver states** — including the one found by actually uninstalling the extension: *removed but
still loaded*. Between an uninstall and the next reboot the old copy stays resident, so USB SMART
keeps working and a naive check calls it healthy — the most misleading thing the panel could say.

**Robustness** — that one drive DriveDash cannot interpret does not blank the page for the
others, that a non-numeric attribute value is reported as informational rather than raising,
and that `kind_scope` is enforced even when a drive reports an attribute that does not apply
to it (an SSD with a spin-retry count shows it ungraded, rather than graded against
spinning-disk bands).

**Starting self-tests** — that the key the UI sends matches the one the backend accepts (a
drift there fails silently as "unknown test"), and that crafted device paths, transports and
test names are refused before anything reaches a command line.

**Server guards** — the action routes are reachable from any page in the browser, so they
check `X-DriveDash`, validate paths, and reject a non-loopback `Host` (DNS rebinding).

Two tests keep the driver module honest: one parses its AST and asserts every command it can
execute is on a read-only allowlist (`lipo -archs`, `kmutil showloaded`, `kextstat`,
`codesign -dv`, `pkgutil --check-signature`, `csrutil status`); the other asserts it imports no
networking module.

## Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request to `main`:

| Job | Does |
|---|---|
| **macOS system python** | tests on `/usr/bin/python3` — the interpreter `drivedash.sh` actually picks — plus the launcher and a full run against simulated hardware |
| **python 3.9 / 3.12 / 3.13** | the supported floor and ceiling, and a check that no dependency file has appeared |
| **shell and hygiene** | `bash -n`, ShellCheck, executable bits, no personal identifiers, README images present |

The simulated-hardware step is the interesting one: CI has no drives worth inspecting and no
smartmontools installed, yet the whole acquisition path runs and the assertions are on real
values — `disk2` must come back `FAILING` with 112 bad sectors, `disk3` must be reached via
`usbjmicron` after `sat` is rejected, `disk5` must report as asleep.

There is also a step that runs the launcher with `PYTHONHOME=/nonexistent` and a broken
locale, because that is the failure this project has already hit once.

## Layout

```
drivedash.sh              launcher
drivedash/
  catalog.py              the parameter catalogue: labels, descriptions, bands
  collect.py              disk enumeration + smartctl --json
  health.py               grading, statuses, scores
  driver.py               SAT SMART kext detection and install guidance
  fetch.py                the pinned driver download (the only networking here)
  selftest.py             starting and aborting self-tests (the only drive commands)
  server.py               HTTP server, action routes and CLI
  static/                 the UI
  testdata/               fixtures + their generator
    simulator/            stand-in diskutil and smartctl for end-to-end tests
  test_drivedash.py
tools/
  satsmart-kext.sh        back up / remove / restore the kernel extension
```

`catalog.py` is where the knowledge lives.

## Requirements

macOS with [smartmontools](https://www.smartmontools.org) (`brew install smartmontools`).
Python 3 ships with macOS; the code targets 3.9 so the system interpreter works. No pip packages.

Developed against macOS 15 on Apple silicon, with an Apple NVMe SSD and a USB-attached WD
spinning disk.

## Contributing

Adding a parameter means one entry in `drivedash/catalog.py` — a label, a description a
non-expert can act on, and bands you can defend. If a threshold is not defensible, mark it
`INFORMATIONAL` and explain why; an invented cutoff is worse than none.

Run the tests before opening a PR. If you have hardware this project has not seen — SAS, a
helium drive, an SSD with unusual attributes — a captured `smartctl --json=c -a` document in
`drivedash/testdata/` is the most useful contribution there is.

Working with an AI coding agent? See `AGENTS.md` for the agent-facing version of these rules.

## Licence

[MIT](LICENSE).

SMART attribute interpretation is inherently vendor-specific. The thresholds here are defensible
defaults, not guarantees — read the descriptions, keep backups, and treat a clean report as one
input rather than a promise.
