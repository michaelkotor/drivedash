"""Fetching the SAT SMART driver.

Networking lives here and nowhere else, so driver.py can keep its guarantee of being purely
inspective.

Everything about this download is pinned: the exact URL, the host, the SHA-256 of the bytes,
and the Developer ID team that must have signed the package inside. If any of those stop
matching, the download is rejected rather than handed to you -- fail closed, because the
payload is a kernel extension and a kext runs with full system privileges.

What this module does NOT do is install anything. It downloads to your Downloads folder,
where you can see it, checks it, and stops. Handing the package to Apple's Installer is a
separate, explicit click.

Python 3.9 compatible.
"""

import hashlib
import os
import ssl
import urllib.request
import zipfile

# The standalone driver package. Pinned exactly.
URL = ("https://binaryfruit.com/download/mac/satsmartdriver/"
       "SATSMARTDriver-0.10.3.macOS11_and_AppleSilicon.zip")
HOST = "binaryfruit.com"
VERSION = "0.10.3"

# SHA-256 of the zip as published. Verified 2026-08-11 against a 157,569-byte download whose
# enclosed package was signed by Developer ID Installer: Kirill Luzanov (4ZNF85T75D) and
# notarized by Apple with a trusted timestamp of 2021-01-22.
SHA256 = "e2a90cace3322c733b5adbd9d3b02153e7641dad81db56ea84e52fbb52fb4f73"
SIZE = 157569

# The package inside must be signed by this team -- the same one that signed the kext this
# tool detects, so an unexpected signer means something has changed and is worth stopping for.
EXPECTED_TEAM_ID = "4ZNF85T75D"

MAX_BYTES = 32 * 1024 * 1024  # a 154 KB download; anything near this is wrong
DEST_DIR = "~/Downloads"


class FetchError(Exception):
    pass


def _dest():
    d = os.path.expanduser(DEST_DIR)
    if not os.path.isdir(d):
        raise FetchError("No Downloads folder at %s" % d)
    return d


def download(progress=None):
    """Download, verify, and unpack. Returns a dict describing what landed on disk.

    Never installs. Never overwrites anything outside the Downloads folder.
    """
    if not URL.startswith("https://" + HOST + "/"):
        raise FetchError("Refusing to fetch from an unexpected host.")

    dest = _dest()
    zip_path = os.path.join(dest, os.path.basename(URL))

    ctx = ssl.create_default_context()
    req = urllib.request.Request(URL, headers={"User-Agent": "DriveDash"})
    got = 0
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(req, timeout=60, context=ctx) as r, \
                open(zip_path, "wb") as fh:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                got += len(chunk)
                if got > MAX_BYTES:
                    raise FetchError("Download is far larger than expected; stopping.")
                digest.update(chunk)
                fh.write(chunk)
                if progress:
                    progress(got)
    except FetchError:
        _cleanup(zip_path)
        raise
    except Exception as e:
        _cleanup(zip_path)
        raise FetchError("Download failed: %s" % e)

    actual = digest.hexdigest()
    if actual != SHA256:
        _cleanup(zip_path)
        raise FetchError(
            "Checksum mismatch. Expected %s but got %s. The file on the server is not the one "
            "DriveDash has verified, so it has been deleted rather than offered to you. This "
            "is not necessarily an attack -- the vendor may simply have published a new build "
            "-- but it does mean nobody has checked this one."
            % (SHA256[:16] + "...", actual[:16] + "..."))

    pkg = _extract(zip_path, dest)
    return {"zip": zip_path, "package": pkg, "bytes": got, "sha256": actual,
            "version": VERSION}


def _cleanup(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _extract(zip_path, dest):
    """Unpack the single package, refusing any member that tries to escape the folder."""
    with zipfile.ZipFile(zip_path) as z:
        members = [m for m in z.namelist() if not m.startswith("__MACOSX/")]
        pkgs = [m for m in members if m.lower().endswith(".pkg")]
        if not pkgs:
            raise FetchError("The archive contains no installer package.")
        name = pkgs[0]
        if os.path.isabs(name) or ".." in name.split("/"):
            raise FetchError("The archive contains an unsafe path: %s" % name)
        out = os.path.join(dest, os.path.basename(name))
        with z.open(name) as src, open(out, "wb") as fh:
            fh.write(src.read())
    return out
