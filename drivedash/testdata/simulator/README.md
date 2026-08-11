# Simulated drives

Stand-in `diskutil` and `smartctl` binaries, so DriveDash can be tested against drives that
are not plugged in.

## Why

The fixture tests feed a captured `smartctl --json` document straight to `health.analyze`.
That covers grading well, but it skips the entire acquisition layer — enumeration, transport
probing, exit-status handling, standby detection — which is precisely where awkward hardware
causes trouble, and precisely what you cannot exercise without owning the awkward hardware.

The simulator closes that gap: DriveDash discovers these drives through the same code path it
uses for real ones. It has no idea they are not real.

## Running

Two variables. `DRIVEDASH_SIM` points at the scenario; `DRIVEDASH_SMARTCTL` picks the
simulated binary. **Both are needed** — PATH alone is not enough, because smartctl is looked
up at its well-known absolute paths first, so the real one would win.

```bash
export DRIVEDASH_SIM="$PWD/drivedash/testdata/simulator/scenario-mixed.json"
export DRIVEDASH_SMARTCTL="$PWD/drivedash/testdata/simulator/smartctl"
export PATH="$PWD/drivedash/testdata/simulator:$PATH"   # for the simulated diskutil

./drivedash.sh --once     # or just ./drivedash.sh for the dashboard
```

Useful for looking at a failing drive without owning one — `disk2` in the mixed scenario is a
4 TB disk with 112 bad sectors.

`drivedash/test_drivedash.py::SimulatedMachine` asserts against `scenario-mixed.json`, so
changing its values will fail the suite.

## Scenario format

```json
{
  "disks": {
    "disk2": {
      "info":          { "MediaName": "...", "Size": 4000787030016,
                         "BusProtocol": "USB", "Internal": false },
      "smart":         { "sat": "hdd-bad-sectors.json" },
      "identity_only": ["usbjmicron"],
      "standby":       false,
      "open_fails":    false,
      "scttemp":       { "lifetime_min": 19, "lifetime_max": 58, "table": [30, 41, 58] }
    }
  }
}
```

| Key | Meaning |
|---|---|
| `info` | what `diskutil info -plist` returns |
| `smart` | transport → fixture file. `""` means no `-d` flag was given |
| `identity_only` | transports that answer `-i` but return no attribute table |
| `standby` | report the drive as spun down when asked with `-n standby` |
| `open_fails` | every transport fails at device open — what macOS does for USB without the SAT SMART kext |
| `scttemp` | the SCT temperature history log |

Fixture paths are relative to `drivedash/testdata/`.

## What `scenario-mixed.json` covers

| Disk | Represents |
|---|---|
| `disk0` | internal NVMe — reachable directly, no `-d` flag |
| `disk2` | USB disk with real damage, reachable only via `sat` |
| `disk3` | a bridge that answers identity then stalls on `sat`, and works on `usbjmicron` |
| `disk4` | an enclosure macOS refuses to open at all |
| `disk5` | a drive that is spun down |

`disk3` is the interesting one. Some enclosures return identity and then never produce an
attribute table; accepting that would render an empty table as "all clear", which is worse
than reporting no SMART at all. DriveDash must skip that transport and keep probing.

## Adding hardware you own

If you have a drive this project has not seen, capture it and add it here — that is the most
useful contribution to this repo:

```bash
smartctl --json=c -a /dev/diskN > drivedash/testdata/my-drive.json
```

Then reference it from a scenario. Remember to change the serial number to something
obviously synthetic before committing.
