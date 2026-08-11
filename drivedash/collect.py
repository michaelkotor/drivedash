"""Disk enumeration and SMART acquisition.

Read-only throughout. The only external commands are `diskutil ... -plist` (for friendly
device metadata) and `smartctl --json` (for SMART data). Nothing here writes to a device.

Python 3.9 compatible.
"""

import json
import os
import plistlib
import subprocess
import concurrent.futures

SMARTCTL_SEARCH = (
    "/opt/homebrew/sbin/smartctl",
    "/opt/homebrew/bin/smartctl",
    "/usr/local/sbin/smartctl",
    "/usr/local/bin/smartctl",
)

# USB bridges need to be told which pass-through protocol they speak. Ordered most to least
# likely; `sat` covers the majority of modern enclosures.
TRANSPORTS = (
    "sat", "sat,12", "sat,16", "sat,auto",
    "usbjmicron", "usbjmicron,x", "usbsunplus", "usbprolific", "usbcypress", "usbasm1352r",
    "sntasmedia", "sntjmicron", "sntrealtek", "nvme", "scsi", "auto",
)

MACOS_USB_NOTE = (
    "macOS routes USB storage through IOUSBMassStorageDriver, which does not expose the ATA "
    "pass-through interface SMART needs. smartctl fails when it opens the device, before it "
    "sends a single command, so every transport fails identically. This is a platform "
    "limitation, not a fault in the drive or the enclosure. To read this drive's SMART data, "
    "connect it to a real SATA port or read it from a Linux machine."
)


class SmartctlMissing(Exception):
    pass


def find_smartctl():
    # An explicit choice wins over discovery. Without this the well-known Homebrew paths are
    # always preferred, so putting a different smartctl earlier on PATH has no effect -- which
    # is surprising in general, and specifically defeats the test simulator.
    override = os.environ.get("DRIVEDASH_SMARTCTL")
    if override:
        if os.path.isfile(override) and os.access(override, os.X_OK):
            return override
        raise SmartctlMissing(
            "DRIVEDASH_SMARTCTL is set to %r, which is not an executable file." % override)

    for p in SMARTCTL_SEARCH:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    for d in os.environ.get("PATH", "").split(os.pathsep):
        p = os.path.join(d, "smartctl")
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    raise SmartctlMissing("smartctl not found. Install it with: brew install smartmontools")


def _run(cmd, timeout=25):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, b"", b"timed out"
    except OSError as e:
        return 127, b"", str(e).encode()


def _smart_json(smartctl, dev, args, dtype=None, timeout=25):
    """Run smartctl with JSON output. Returns (dict, exit_status) or (None, rc)."""
    cmd = [smartctl, "--json=c"]
    if dtype:
        cmd += ["-d", dtype]
    cmd += list(args) + [dev]
    rc, out, _ = _run(cmd, timeout=timeout)
    if not out:
        return None, rc
    try:
        return json.loads(out.decode("utf-8", "replace")), rc
    except ValueError:
        return None, rc


# --------------------------------------------------------------------------- enumeration

def _plist(cmd):
    rc, out, _ = _run(cmd)
    if rc != 0 or not out:
        return None
    try:
        return plistlib.loads(out)
    except Exception:
        return None


def list_disks():
    """Every whole physical disk, internal and external. Safe: nothing is written."""
    top = _plist(["diskutil", "list", "-plist"])
    if not top:
        return []
    out = []
    for ident in top.get("WholeDisks", []):
        info = _plist(["diskutil", "info", "-plist", ident])
        if not info:
            continue
        if info.get("VirtualOrPhysical") == "Virtual":
            continue
        out.append({
            "id": ident,
            "dev": info.get("DeviceNode") or ("/dev/" + ident),
            "media_name": info.get("MediaName") or "Unknown",
            "capacity_bytes": info.get("Size") or info.get("TotalSize") or 0,
            "bus": info.get("BusProtocol") or "",
            "internal": bool(info.get("Internal")),
            "solid_state": info.get("SolidState"),
            "removable": bool(info.get("Removable")),
        })
    return out


# --------------------------------------------------------------------------- acquisition

def _has_payload(doc):
    """A transport only counts as working if it returns identity AND real data.

    Some bridges answer the identity query then stall on attributes. Grading an empty
    attribute table as 'all clear' would be worse than reporting no SMART at all.
    """
    if not doc or not doc.get("model_name"):
        return False
    ata = (doc.get("ata_smart_attributes") or {}).get("table") or []
    nvme = doc.get("nvme_smart_health_information_log") or {}
    return bool(ata) or bool(nvme)


def _probe(smartctl, dev):
    """Find a working transport. Returns (doc, dtype, reason_if_failed)."""
    # Direct first: internal NVMe and SATA need no -d at all.
    doc, _ = _smart_json(smartctl, dev, ["-a"])
    if _has_payload(doc):
        return doc, None, None

    errs = []
    for t in TRANSPORTS:
        ident, _ = _smart_json(smartctl, dev, ["-i"], dtype=t, timeout=12)
        if not ident or not ident.get("model_name"):
            for m in (ident or {}).get("smartctl", {}).get("messages", []):
                errs.append(m.get("string", ""))
            continue
        full, _ = _smart_json(smartctl, dev, ["-a"], dtype=t, timeout=20)
        if _has_payload(full):
            return full, t, None

    blob = " ".join(errs)
    if "Operation not supported by device" in blob or "Not a device of type" in blob:
        return None, None, MACOS_USB_NOTE
    if "Permission denied" in blob or "Operation not permitted" in blob:
        return None, None, ("Permission denied reading this device. Try running with sudo: "
                            "sudo ./drivedash.sh")
    return None, None, ("No SMART transport worked for this device. USB enclosures vary widely "
                        "in what they expose; a different enclosure or a direct SATA connection "
                        "would be needed to read this drive's SMART data.")


def _power_state(smartctl, dev, dtype):
    """Is the drive asleep? Uses -n standby so we never spin a sleeping disk up to ask."""
    cmd = [smartctl, "--json=c", "-n", "standby", "-i"]
    if dtype:
        cmd += ["-d", dtype]
    cmd += [dev]
    rc, out, _ = _run(cmd, timeout=12)
    if out:
        try:
            doc = json.loads(out.decode("utf-8", "replace"))
            for m in doc.get("smartctl", {}).get("messages", []):
                if "STANDBY" in m.get("string", "").upper():
                    return "standby"
        except ValueError:
            pass
    # smartctl exits with bit 1 (value 2) set when the device is in a low-power mode.
    if rc & 2:
        return "standby"
    return "active"


def _kind(doc, disk):
    proto = (doc.get("device") or {}).get("protocol", "")
    if proto == "NVMe" or doc.get("nvme_smart_health_information_log"):
        return "nvme"
    rot = doc.get("rotation_rate")
    if rot:
        return "ata-hdd"
    if rot == 0:
        return "ata-ssd"
    return "ata-ssd" if disk.get("solid_state") else "ata-hdd"


def _scttemp(smartctl, dev, dtype):
    """Lifetime temperature range, from the SCT temperature history log."""
    doc, _ = _smart_json(smartctl, dev, ["-l", "scttemp"], dtype=dtype, timeout=20)
    if not doc:
        return None
    t = doc.get("ata_sct_temperature_history") or {}
    lifetime = t.get("lifetime_min") or t.get("lifetime_max")
    if lifetime is None and not t:
        return None
    table = [x for x in (t.get("table") or []) if isinstance(x, int)]
    out = {
        "min": t.get("lifetime_min"),
        "max": t.get("lifetime_max"),
        "avg": int(round(sum(table) / float(len(table)))) if table else None,
    }
    return out if any(v is not None for v in out.values()) else None


def collect_one(smartctl, disk):
    """Everything DriveDash knows about one drive. Never raises for a single bad device."""
    base = {
        "id": disk["id"],
        "dev": disk["dev"],
        "model": disk["media_name"],
        "capacity_bytes": disk["capacity_bytes"],
        "bus": disk["bus"],
        "internal": disk["internal"],
        "smart_available": False,
        "smart_reason": None,
        "power_state": "active",
        "raw": None,
        "dtype": None,
        "kind": "ata-ssd" if disk.get("solid_state") else "ata-hdd",
        "temp_history": None,
    }

    try:
        doc, dtype, reason = _probe(smartctl, disk["dev"])
    except Exception as e:  # a single unhealthy device must not take the page down
        base["smart_reason"] = "Could not query this device: %s" % e
        return base

    if not doc:
        base["smart_reason"] = reason
        base["power_state"] = _power_state(smartctl, disk["dev"], None)
        return base

    kind = _kind(doc, disk)
    base.update({
        "smart_available": True,
        "raw": doc,
        "dtype": dtype,
        "kind": kind,
        "model": doc.get("model_name") or disk["media_name"],
        "serial": doc.get("serial_number"),
        "firmware": doc.get("firmware_version"),
        "rotation_rate": doc.get("rotation_rate"),
        "form_factor": (doc.get("form_factor") or {}).get("name"),
        "sata_version": (doc.get("sata_version") or {}).get("string"),
        "interface_speed": _iface_speed(doc),
        "power_state": _power_state(smartctl, disk["dev"], dtype),
    })
    if kind == "ata-hdd":
        base["temp_history"] = _scttemp(smartctl, disk["dev"], dtype)
    return base


def _iface_speed(doc):
    sp = doc.get("interface_speed") or {}
    cur = sp.get("current") or {}
    return cur.get("string")


def collect_all(smartctl=None, max_workers=4):
    """All drives, collected in parallel so one slow USB bridge cannot hang the page."""
    smartctl = smartctl or find_smartctl()
    disks = list_disks()
    if not disks:
        return []
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = dict((ex.submit(collect_one, smartctl, d), d) for d in disks)
        try:
            done = list(concurrent.futures.as_completed(futs, timeout=180))
        except concurrent.futures.TimeoutError:
            # Report whatever finished rather than failing the whole page. A wedged USB
            # bridge should cost you one drive, not the dashboard.
            done = [f for f in futs if f.done()]
        for f in done:
            d = futs[f]
            try:
                results.append(f.result())
            except Exception as e:
                results.append({
                    "id": d["id"], "dev": d["dev"], "model": d["media_name"],
                    "capacity_bytes": d["capacity_bytes"], "bus": d["bus"],
                    "internal": d["internal"], "smart_available": False,
                    "smart_reason": "Collection failed: %s" % e,
                    "power_state": "active", "raw": None, "dtype": None,
                    "kind": "ata-hdd", "temp_history": None,
                })
    results.sort(key=lambda r: r["id"])
    return results


def load_fixture(path, index=None):
    """A captured smartctl --json document, for exercising paths with no hardware attached.

    `index` assigns a synthetic diskN identity. Fixture documents all carry the same device
    node, so without it two fixtures shown together would collide on the same id and the
    sidebar could not tell them apart.
    """
    with open(path, "r") as fh:
        doc = json.load(fh)
    ident = ("disk%d" % index) if index is not None else \
        os.path.basename(path).replace(".json", "")
    disk = {
        "id": ident,
        "dev": ("/dev/%s" % ident) if index is not None
               else (doc.get("device") or {}).get("name", "fixture"),
        "media_name": doc.get("model_name") or "Fixture",
        "capacity_bytes": (doc.get("user_capacity") or {}).get("bytes", 0),
        "bus": "SATA", "internal": False, "solid_state": None, "removable": False,
    }
    kind = _kind(doc, disk)
    return {
        "id": disk["id"], "dev": disk["dev"], "model": disk["media_name"],
        "capacity_bytes": disk["capacity_bytes"], "bus": disk["bus"],
        "internal": False, "smart_available": True, "smart_reason": None,
        "power_state": "active", "raw": doc, "dtype": None, "kind": kind,
        "serial": doc.get("serial_number"), "firmware": doc.get("firmware_version"),
        "rotation_rate": doc.get("rotation_rate"),
        "form_factor": (doc.get("form_factor") or {}).get("name"),
        "sata_version": (doc.get("sata_version") or {}).get("string"),
        "interface_speed": _iface_speed(doc), "temp_history": None,
    }
