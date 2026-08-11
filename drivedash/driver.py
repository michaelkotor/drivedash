"""Detection and guidance for the SAT SMART kernel extension.

Out of the box, macOS routes USB storage through IOUSBMassStorageDriver, which does not
expose the ATA pass-through interface SMART needs -- smartctl fails when it *opens* the
device, before sending a command. The fix is a kernel extension that adds that pass-through
for USB-SATA bridges: com.binaryfruit.driver.SATSMARTDriver, a signed, notarized build of the
open-source kasbert/OS-X-SAT-SMART-Driver, distributed as a standalone package. Once present
it is a system-wide component that any SMART tool benefits from, including smartctl and this
dashboard.

This module only *reports*. It deliberately does not install anything: putting a kernel
extension on a Mac means reducing the machine's boot security in Recovery and running a
third-party installer as root, which is the owner's decision to make deliberately, at the
keyboard, not something a dashboard should do on their behalf.

Python 3.9 compatible.
"""

import os
import platform
import re
import plistlib
import subprocess

KEXT_ID = "com.binaryfruit.driver.SATSMARTDriver"
# The open-source original; BinaryFruit ships a signed, arm64e-capable build of it.
UPSTREAM = "https://github.com/kasbert/OS-X-SAT-SMART-Driver"

# The driver is open source either way, so "can I use an open build instead?" is really a
# question about code signing. On Apple silicon a kext must be signed with a Developer ID
# certificate to load under Reduced Security. A self-built one is not, which forces the
# machine down to Permissive Security with SIP disabled -- a considerably worse posture than
# the signed build requires. Upstream also has no arm64e build (its own issue #77 is a
# standing request for one), so using it on an M-series Mac means doing that port yourself.
OPENNESS = {
    "license": "Apple Public Source License (APSL)",
    "upstream": UPSTREAM,
    "summary": (
        "This driver is open source. BinaryFruit distributes a build of the APSL-licensed "
        "kasbert/OS-X-SAT-SMART-Driver project, ported to arm64e and signed with a Developer "
        "ID certificate and notarized by Apple. It is free, and is distributed as a "
        "standalone package that stands on its own."),
    "self_build": (
        "You can build it from source, but on Apple silicon that trades one security "
        "compromise for a worse one. A Developer ID signature is what lets the shipped build "
        "load under Reduced Security with SIP still enabled; an unsigned self-built kext needs "
        "Permissive Security and SIP disabled. Upstream also has no arm64e build -- that port "
        "is exactly what its issue #77 asks for -- so an M-series Mac means doing the port "
        "yourself as well."),
}

SEARCH_PATHS = (
    "/Library/Extensions/SATSMARTDriver.kext",
    "/System/Library/Extensions/SATSMARTDriver.kext",
)

# macOS copies a kext here only once the user has approved it in Privacy & Security and the
# system has consented to stage it. Its presence is therefore proof of two things at once:
# boot security permits third-party kexts, and this one was approved.
STAGED_PATH = "/Library/StagedExtensions/Library/Extensions/SATSMARTDriver.kext"

# Bus types that go through the USB mass-storage stack and therefore need the kext.
NEEDS_KEXT_BUSES = ("USB", "FireWire")


def _run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except Exception:
        return 1, ""


def _find_kext():
    for path in SEARCH_PATHS:
        info = os.path.join(path, "Contents", "Info.plist")
        if not os.path.isfile(info):
            continue
        try:
            with open(info, "rb") as fh:
                d = plistlib.load(fh)
        except Exception:
            d = {}
        binary = os.path.join(path, "Contents", "MacOS", "SATSMARTDriver")
        arches = []
        if os.path.isfile(binary):
            rc, out = _run(["/usr/bin/lipo", "-archs", binary])
            if rc == 0:
                arches = out.split()
        return {
            "path": path,
            "bundle_id": d.get("CFBundleIdentifier"),
            "version": d.get("CFBundleShortVersionString") or d.get("CFBundleVersion"),
            "architectures": arches,
        }
    return None


def _is_loaded(bundle_id):
    # kmutil answers this without elevated privileges; kextstat is the older fallback.
    rc, out = _run(["/usr/bin/kmutil", "showloaded", "--bundle-identifier", bundle_id])
    if rc == 0 and out:
        return bundle_id in out
    rc, out = _run(["/usr/sbin/kextstat"])
    if rc == 0 and out:
        return bundle_id in out
    return None


def verify_package(path):
    """Report who signed an installer the user downloaded, before they run it.

    This is the one part of installing a kernel extension where a tool can genuinely reduce
    risk: a kext runs with full system privileges, so knowing the package really is signed by
    the developer you expect -- and not merely 'signed by someone' -- is worth checking before
    it is opened. DriveDash verifies; it does not run anything.
    """
    if not os.path.exists(path):
        return {"ok": False, "error": "No such file: %s" % path}

    if path.endswith(".pkg") or path.endswith(".mpkg"):
        rc, out = _run(["/usr/sbin/pkgutil", "--check-signature", path], timeout=30)
        trusted = "signed by a certificate trusted by macOS" in out or "Developer ID" in out
        authority = None
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("1. ") or line.startswith("Developer ID"):
                authority = line.lstrip("1. ").strip()
                break
        return {"ok": rc == 0 and trusted, "kind": "package", "path": path,
                "authority": authority, "raw": out.strip(),
                "developer_id": bool(authority and "Developer ID" in authority)}

    rc, out = _run(["/usr/bin/codesign", "-dv", "--verbose=2", path], timeout=30)
    authority = None
    for line in out.splitlines():
        if line.startswith("Authority=") and authority is None:
            authority = line.split("=", 1)[1].strip()
    return {"ok": rc == 0 and bool(authority), "kind": "bundle", "path": path,
            "authority": authority, "raw": out.strip(),
            "developer_id": bool(authority and authority.startswith("Developer ID"))}


DOWNLOAD_SOURCES = [
    {
        "name": "SAT SMART Driver 0.10.3 (signed, notarized, universal)",
        "url": ("https://binaryfruit.com/download/mac/satsmartdriver/"
                "SATSMARTDriver-0.10.3.macOS11_and_AppleSilicon.zip"),
        "note": "The standalone driver package: signed by Developer ID Installer Kirill "
                "Luzanov (4ZNF85T75D), notarized by Apple, and universal, so it loads on both "
                "Apple silicon and Intel. DriveDash can fetch this one directly and check it "
                "for you, because its exact bytes are pinned.",
        "recommended": True,
        "direct": True,
    },
    {
        "name": "kasbert/OS-X-SAT-SMART-Driver (source)",
        "url": UPSTREAM,
        "note": "The open-source original this is built from. Its released binaries are "
                "unsigned and Intel-only, so on Apple silicon they will not load -- issue #77 "
                "is the standing request for an arm64e build. Useful if you intend to build "
                "and sign it yourself.",
        "recommended": False,
        "direct": False,
    },
]

# Panes that can be opened directly. Opening a settings pane is navigation, not a change.
SETTINGS_PANES = {
    "privacy-extensions":
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Extensions",
    "general-login-items":
        "x-apple.systempreferences:com.apple.LoginItems-Settings.extension",
}

# Where a downloaded installer plausibly lives, and what it plausibly looks like.
CANDIDATE_DIRS = ("~/Downloads", "~/Desktop", "/Volumes")
CANDIDATE_SUFFIXES = (".pkg", ".mpkg", ".dmg", ".kext")
CANDIDATE_HINTS = ("smart", "sat", "binaryfruit")


def find_candidates(limit=12):
    """Installer files already on disk that look like they could be this driver.

    Saves the user typing a path into a web page -- they pick from what is actually in their
    Downloads folder. Only the file name, size and signature are read; nothing is opened.
    """
    out = []
    for d in CANDIDATE_DIRS:
        base = os.path.expanduser(d)
        if not os.path.isdir(base):
            continue
        try:
            names = os.listdir(base)
        except OSError:
            continue
        for name in names:
            low = name.lower()
            if not low.endswith(CANDIDATE_SUFFIXES):
                continue
            if not any(h in low for h in CANDIDATE_HINTS):
                continue
            path = os.path.join(base, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            out.append({"path": path, "name": name, "dir": d,
                        "size": st.st_size, "mtime": int(st.st_mtime)})
    out.sort(key=lambda c: c["mtime"], reverse=True)
    return out[:limit]


def is_allowed_path(path):
    """Guard for anything the UI asks the server to touch.

    The server listens on localhost, so a request could come from any page in the browser.
    Only real installer files, in the handful of places one would actually be, are eligible --
    never an arbitrary path.
    """
    try:
        real = os.path.realpath(path)
    except OSError:
        return False
    if not os.path.exists(real):
        return False
    if not real.lower().endswith(CANDIDATE_SUFFIXES):
        return False
    roots = [os.path.realpath(os.path.expanduser(d)) for d in CANDIDATE_DIRS]
    roots.append(os.path.realpath("/Library/Extensions"))
    return any(real == r or real.startswith(r + os.sep) for r in roots)


def _installed_before_boot():
    """Was the extension already in place when this Mac last booted?

    Distinguishes "you have not restarted yet" from "you restarted and it still is not
    loading", which are the same screen otherwise and want opposite advice. Uses ctime, not
    mtime: an installer preserves the package's original modification date (2021, in this
    driver's case), so mtime says nothing about when it landed here.
    """
    try:
        rc, out = _run(["/usr/sbin/sysctl", "-n", "kern.boottime"])
        m = re.search(r"sec\s*=\s*(\d+)", out or "")
        if not m:
            return None
        boot = int(m.group(1))
        for path in SEARCH_PATHS:
            if os.path.exists(path):
                return os.stat(path).st_ctime < boot
    except Exception:
        pass
    return None


def preflight(installed, loaded, usb_working, apple_silicon, staged=None,
              usb_attached=0, before_boot=None):
    """Where the owner is in the install, as five checkable states.

    Each step reports done / todo / manual. 'manual' means no software can do it -- the boot
    security change happens in Recovery before macOS is running, and the approval is a click
    in System Settings. Those two gates are why no installer, ours or anyone's, can run this
    end to end unattended.
    """
    if staged is None:
        staged = os.path.exists(STAGED_PATH)

    def step(n, title, state, detail, command=None, settings_hint=None):
        return {"n": n, "title": title, "state": state, "detail": detail,
                "command": command, "settings_hint": settings_hint}

    steps = []

    # 1. Boot security. bputil needs root, but a staged third-party kext is proof the policy
    #    already permits them, which is the question that actually matters.
    if staged:
        sec_state, sec_detail = "done", (
            "A third-party kernel extension is staged on this Mac, so boot security already "
            "permits them. Nothing to change.")
    elif not apple_silicon:
        sec_state, sec_detail = "done", (
            "Intel Macs do not need a boot security change for a signed kernel extension.")
    else:
        sec_state, sec_detail = "manual", (
            "Shut down. Hold the power button until 'Loading startup options' appears, then "
            "choose Options > Utilities > Startup Security Utility. Select your system disk, "
            "choose Security Policy, pick Reduced Security, and tick 'Allow user management "
            "of kernel extensions from identified developers'. System Integrity Protection "
            "can stay enabled -- this does not require disabling it. Restart afterwards. "
            "This step happens before macOS is running, so no software can do it for you.")
    steps.append(step(
        1, "Allow kernel extensions", sec_state, sec_detail,
        settings_hint={
            "where": "System Settings > Privacy & Security > Security",
            "row_label": "Allow applications from",
            "row_value": "App Store & Known Developers",
            "note": "This is the Security section you are looking for. When a kernel "
                    "extension is waiting for consent, an Allow button appears here, "
                    "directly below this row, naming the developer. If you do not see one, "
                    "the extension has either not been installed yet or has already been "
                    "approved. Leaving this setting on 'App Store & Known Developers' is "
                    "correct -- the driver is signed by an identified developer, so it does "
                    "not need the weaker 'Anywhere' option.",
        }))

    # 2. Get and check the installer.
    steps.append(step(
        2, "Download and verify the installer",
        "done" if installed else "todo",
        "Press Download below and DriveDash will fetch the signed package, check its "
        "SHA-256 against a pinned value, and confirm the Developer ID that signed it. If any "
        "of that fails it deletes the file instead of offering it to you. A kernel extension "
        "runs with full system privileges, so it is worth being strict about.",
        command=None))

    # 3. Install.
    steps.append(step(
        3, "Run the installer", "done" if installed else "todo",
        "Open the package and let it install. It places the extension in "
        "/Library/Extensions. DriveDash does not do this for you: it means running a "
        "third-party installer as root, which is yours to approve deliberately."))

    # 4. Approve.
    steps.append(step(
        4, "Approve it in System Settings",
        "done" if staged else ("todo" if installed else "manual"),
        "System Settings > Privacy & Security will show a blocked system extension from the "
        "developer. Click Allow and authenticate. This is a GUI consent gate that cannot be "
        "scripted -- by design, since it is what stops software installing kernel code "
        "behind your back."))

    # 5. Restart and verify.
    #
    # This driver is an on-demand IOKit personality: it is loaded when a matching USB device
    # appears, not held resident from boot. So "not loaded" with nothing plugged in is the
    # normal idle state, and treating it as unfinished work leaves this step stuck on TO DO
    # forever with no way to act on it.
    if before_boot is None:
        before_boot = _installed_before_boot()

    if usb_working:
        v_state, v_detail = "done", (
            "The extension is loaded and USB drives are reporting SMART. Nothing left to do.")
    elif loaded:
        v_state, v_detail = "done", (
            "The extension is loaded. Attach a USB drive and it will report SMART.")
    elif installed and staged and not usb_attached:
        v_state, v_detail = "done", (
            "Installed and approved. This driver is loaded on demand when a USB drive is "
            "attached rather than held in memory from boot, so showing as 'not loaded' with "
            "nothing plugged in is normal. Attach a drive to see it work.")
    elif installed and staged and before_boot is False:
        v_state, v_detail = "todo", (
            "Restart the Mac. It was installed after this Mac last booted, and a kernel "
            "extension is only picked up at boot. Then reload this page.")
    elif installed and staged and before_boot is True:
        v_state, v_detail = "manual", (
            "This Mac has restarted since the extension was installed, and a USB drive is "
            "attached, but it still is not loading. Restarting again will not help. Check "
            "System Settings > Privacy & Security for a pending Allow, and confirm the "
            "enclosure actually supports SAT pass-through -- not all of them do.")
    elif installed:
        v_state, v_detail = "todo", (
            "Approve it, then restart. It is on disk but has not been staged, which means "
            "macOS is still waiting for your consent.")
    else:
        v_state, v_detail = "todo", "Install it, then restart and reload this page."
    steps.append(step(5, "Restart and verify", v_state, v_detail))

    return {"steps": steps, "staged": staged, "staged_path": STAGED_PATH,
            "complete": all(s["state"] == "done" for s in steps)}


def _signature(path):
    """Who signed it. A Developer ID signature is what allows loading under Reduced Security."""
    rc, out = _run(["/usr/bin/codesign", "-dv", "--verbose=2", path])
    if rc != 0 or not out:
        return {"signed": False, "authority": None, "team_id": None}
    authority, team = None, None
    for line in out.splitlines():
        if line.startswith("Authority=") and authority is None:
            authority = line.split("=", 1)[1].strip()
        elif line.startswith("TeamIdentifier="):
            team = line.split("=", 1)[1].strip()
    return {"signed": bool(authority), "authority": authority, "team_id": team,
            "developer_id": bool(authority and authority.startswith("Developer ID"))}


def _sip():
    rc, out = _run(["/usr/bin/csrutil", "status"])
    text = out.strip().splitlines()[0] if out.strip() else ""
    return {"raw": text, "enabled": "enabled" in text.lower()}


def _arch_ok(info):
    if not info or not info["architectures"]:
        return None
    machine = platform.machine()
    if machine == "arm64":
        return any(a.startswith("arm64") for a in info["architectures"])
    return "x86_64" in info["architectures"]


def _fetch_version():
    # Imported lazily so driver.py itself stays free of any networking import.
    try:
        from . import fetch
        return fetch.VERSION
    except Exception:
        return None


def status(drives=None):
    """Report on the SAT SMART kext, grounded in what the attached drives actually do."""
    drives = drives or []
    info = _find_kext()
    apple_silicon = platform.machine() == "arm64"

    usb = [d for d in drives if (d.get("bus") or "") in NEEDS_KEXT_BUSES]
    usb_working = [d for d in usb if d.get("smart_available")]
    usb_blocked = [d for d in usb if not d.get("smart_available")]

    out = {
        "bundle_id": KEXT_ID,
        "installed": bool(info),
        "path": info["path"] if info else None,
        "version": info["version"] if info else None,
        "architectures": info["architectures"] if info else [],
        "arch_ok": _arch_ok(info),
        # Checked independently of the on-disk copy: after an uninstall the extension stays
        # resident until the next boot, and that gap is the state most worth reporting.
        "loaded": _is_loaded((info or {}).get("bundle_id") or KEXT_ID),
        "apple_silicon": apple_silicon,
        "sip": _sip(),
        "usb_drives": len(usb),
        "usb_with_smart": len(usb_working),
        "usb_without_smart": len(usb_blocked),
        "upstream": UPSTREAM,
        "openness": OPENNESS,
        "sources": DOWNLOAD_SOURCES,
        "download_version": _fetch_version(),
        "candidates": find_candidates(),
        "universal_note": (
            "There is no Apple silicon build to choose separately from an Intel one: the "
            "driver ships as a single universal binary containing both. On this Mac the "
            "architecture that matters is %s."
            % ("arm64e" if apple_silicon else "x86_64")),
        "signature": _signature(info["path"]) if info else None,
        "preflight": None,
        "state": "unknown",
        "headline": "",
        "detail": "",
    }

    # Removed but still resident. USB SMART keeps working until the reboot, so the empirical
    # check alone would call this healthy -- which would be the most misleading thing this
    # panel could say. Report it before anything else.
    if not out["installed"] and out["loaded"]:
        out["state"] = "warn"
        out["headline"] = "Removed — still running until you restart"
        out["detail"] = (
            "The extension is no longer in /Library/Extensions, but the copy loaded at the "
            "last boot is still resident in the kernel, so USB drives keep reporting SMART "
            "for now. That stops at the next restart. Either install it again, or restore a "
            "backup, before you reboot -- otherwise USB SMART will simply disappear and the "
            "reason will not be obvious later.")
        out["preflight"] = preflight(out["installed"], bool(out["loaded"]),
                                     bool(usb_working), apple_silicon,
                                     usb_attached=len(usb))
        return out

    # The empirical result outranks any inventory check: if USB drives are returning SMART,
    # the pass-through is working, whatever the kext inventory says.
    if out["installed"] and usb_working:
        out["state"] = "ok"
        out["headline"] = "Installed and working"
        out["detail"] = (
            "Version %s is installed at %s. %d USB drive%s currently returning SMART data "
            "through it -- without this extension macOS would refuse to open %s for SMART "
            "at all."
            % (out["version"], out["path"], len(usb_working),
               " is" if len(usb_working) == 1 else "s are",
               "it" if len(usb_working) == 1 else "them"))
    elif out["installed"] and not usb:
        out["state"] = "ok"
        out["headline"] = "Installed"
        out["detail"] = (
            "Version %s is installed at %s. No USB or FireWire drives are attached at the "
            "moment, so there is nothing for it to do right now -- plug one in and it will "
            "be able to report SMART." % (out["version"], out["path"]))
    elif out["installed"] and usb_blocked:
        out["state"] = "warn"
        out["headline"] = "Installed, but this drive is still unreadable"
        out["detail"] = (
            "Version %s is installed, but %d attached USB drive%s still not reporting SMART. "
            "The extension may not have loaded (it only loads after a reboot), or this "
            "particular bridge chipset may not be supported -- enclosures vary widely in "
            "which pass-through commands they implement."
            % (out["version"], len(usb_blocked), " is" if len(usb_blocked) == 1 else "s are"))
    elif usb_blocked:
        out["state"] = "missing"
        out["headline"] = "Not installed — USB drives cannot report SMART"
        out["detail"] = (
            "%d attached USB drive%s no SMART data. macOS routes USB storage through "
            "IOUSBMassStorageDriver, which does not expose the ATA pass-through that SMART "
            "needs, so smartctl fails when it opens the device. A kernel extension adds that "
            "pass-through."
            % (len(usb_blocked), " has" if len(usb_blocked) == 1 else "s have"))
    elif usb_working:
        out["state"] = "ok"
        out["headline"] = "Not needed — USB SMART already works"
        out["detail"] = (
            "The extension is not installed, but attached USB drives are reporting SMART "
            "anyway, so this enclosure and macOS are managing without it. Nothing to do.")
    else:
        out["state"] = "absent"
        out["headline"] = "Not installed"
        out["detail"] = (
            "No USB or FireWire drives are attached, so nothing needs it right now. Internal "
            "NVMe and SATA drives never require it -- they report SMART directly.")

    out["preflight"] = preflight(out["installed"], bool(out["loaded"]),
                                 bool(usb_working), apple_silicon,
                                 usb_attached=len(usb))
    return out
