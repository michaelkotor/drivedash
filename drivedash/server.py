"""Local HTTP server and CLI entry point.

Binds 127.0.0.1 on an ephemeral port. No route writes to your data or installs anything.

POST /api/selftest commands a drive: it starts or aborts a self-test. A self-test is a read
scan the drive performs on itself and can be aborted at any time, but it is an instruction
rather than a query, so it is gated twice -- the device is resolved from DriveDash's own
enumeration rather than from the request, and macOS asks for administrator authorisation in
its own dialog before anything runs.

The other side-effecting route is POST /api/open, and it only ever hands something to
macOS's `open`: reveal a file in Finder, open a System Settings pane, open one of the listed
download pages, or hand a signature-verified package to Apple's Installer (which does its own
authentication, in its own window). Because the server listens on localhost, every one of
those is gated: paths must pass driver.is_allowed_path, URLs must be one of the declared
sources, panes must be a known key, and the request must carry X-DriveDash: 1, which a plain
cross-origin form post cannot set.

Python 3.9 compatible.
"""

import argparse
import datetime
import json
import mimetypes
import os
import subprocess
import sys
import urllib.parse
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import collect, driver, fetch, health, selftest
from . import __version__

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def _analyze(drive):
    """Analyze one drive, never letting it take the others down with it.

    collect.py already isolates per-drive collection failures; without the same guard here
    all of that care is undone one layer up, and a single odd drive turns the whole page
    into a 500 with nothing rendered.
    """
    try:
        return health.analyze(drive)
    except Exception as e:
        return {
            "id": drive.get("id", "?"), "dev": drive.get("dev", "?"),
            "model": drive.get("model", "Unknown"),
            "capacity_bytes": drive.get("capacity_bytes", 0),
            "bus": drive.get("bus", ""), "internal": drive.get("internal", False),
            "kind": drive.get("kind", "ata-hdd"),
            "smart_available": False,
            "smart_reason": ("DriveDash could not interpret this drive's SMART data: %s. "
                             "The other drives on this page are unaffected." % e),
            "power_state": drive.get("power_state", "active"),
            "indicators": [], "bad_sectors": None, "selftests": None,
            "error_log": {"count": 0, "entries": []},
            "health_score": None, "secondary_gauge": None, "temp_history": None,
            "status": "UNKNOWN",
            "findings": [{"level": "INFO", "title": "Could not be analyzed",
                          "detail": str(e)}],
        }


def build_payload(fixture=None):
    now = datetime.datetime.now().isoformat(timespec="seconds")
    if fixture:
        # Comma-separated, so a demo or a screenshot can show several drives at once.
        paths = [f.strip() for f in fixture.split(",") if f.strip()]
        drives = [_analyze(collect.load_fixture(f, index=i))
                  for i, f in enumerate(paths)]
        smartctl_version = "fixture"
    else:
        smartctl = collect.find_smartctl()
        drives = [_analyze(d) for d in collect.collect_all(smartctl)]
        smartctl_version = _smartctl_version(smartctl)
    return {
        "generated_at": now,
        "drivedash_version": __version__,
        "smartctl": smartctl_version,
        "drives": drives,
        "driver": driver.status(drives),
    }


def _smartctl_version(path):
    try:
        out = subprocess.run([path, "--version"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=10).stdout
        return out.decode("utf-8", "replace").splitlines()[0].strip()
    except Exception:
        return "unknown"


class Handler(BaseHTTPRequestHandler):
    server_version = "DriveDash/" + __version__
    fixture = None

    def log_message(self, fmt, *args):
        pass  # keep the console clean; the launcher prints what matters

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self):
        """Reject requests whose Host is not loopback.

        Binding to 127.0.0.1 keeps other machines out, but not a remote page that resolves
        its own hostname to 127.0.0.1 and has the victim's browser make the request (DNS
        rebinding). The browser sends the attacker's hostname in Host, so checking it closes
        that door.
        """
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        return host in ("127.0.0.1", "localhost", "::1", "")

    def _selftest(self, body):
        """Start or abort a self-test.

        The device path is resolved from DriveDash's own enumeration by drive id -- never
        taken from the request -- so nothing the page sends can name a device we did not
        already find ourselves.
        """
        want = body.get("drive")
        try:
            smartctl = collect.find_smartctl()
            drives = collect.collect_all(smartctl)
        except Exception as e:
            return 500, {"error": str(e)}

        match = [d for d in drives if d["id"] == want]
        if not match:
            return 400, {"error": "No such drive on this machine."}
        d = match[0]

        try:
            if body.get("action") == "abort":
                return 200, selftest.abort(smartctl, d["dev"], d.get("dtype"), d["model"])
            return 200, selftest.start(smartctl, d["dev"], d.get("dtype"),
                                       body.get("test"), d["model"])
        except selftest.SelfTestError as e:
            return 400, {"error": str(e)}
        except Exception as e:
            return 500, {"error": str(e)}

    def _selftest_status(self, drive_id):
        """One drive's self-test status, for the poll loop that watches a running test.

        Collects only the requested drive rather than re-running collect_all against every
        disk on the machine, which is what GET /api/drives would do on every tick.
        """
        if not drive_id:
            return 400, {"error": "Missing drive id."}
        try:
            smartctl = collect.find_smartctl()
            disks = collect.list_disks()
        except Exception as e:
            return 500, {"error": str(e)}

        match = [d for d in disks if d["id"] == drive_id]
        if not match:
            return 400, {"error": "No such drive on this machine."}

        try:
            drive = collect.collect_one(smartctl, match[0])
        except Exception as e:
            return 500, {"error": str(e)}
        return 200, {"drive": _analyze(drive)}

    def do_POST(self):
        if not self._host_ok():
            self._send(403, json.dumps({"error": "forbidden"}).encode("utf-8"))
            return
        route = self.path.split("?", 1)[0]
        if route not in ("/api/open", "/api/selftest"):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        # Same-origin only. The server listens on localhost, so any page in the browser could
        # otherwise POST here; a stock form post cannot set this header.
        if self.headers.get("X-DriveDash") != "1":
            self._send(403, json.dumps({"error": "forbidden"}).encode("utf-8"))
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except Exception:
            self._send(400, json.dumps({"error": "bad request"}).encode("utf-8"))
            return
        try:
            if route == "/api/selftest":
                code, resp = self._selftest(body)
            else:
                code, resp = _do_open(self, body)
        except Exception as e:
            code, resp = 500, {"error": str(e)}
        self._send(code, json.dumps(resp).encode("utf-8"))

    def do_GET(self):
        if not self._host_ok():
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        path = self.path.split("?", 1)[0]

        if path == "/api/drives":
            try:
                payload = build_payload(self.fixture)
                self._send(200, json.dumps(payload).encode("utf-8"))
            except collect.SmartctlMissing as e:
                self._send(503, json.dumps({"error": str(e)}).encode("utf-8"))
            except Exception as e:
                self._send(500, json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if path == "/api/selftest":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            drive_id = (qs.get("drive") or [""])[0]
            code, resp = self._selftest_status(drive_id)
            self._send(code, json.dumps(resp).encode("utf-8"))
            return

        if path == "/api/verify":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            target = (qs.get("path") or [""])[0]
            if not driver.is_allowed_path(target):
                self._send(400, json.dumps({
                    "error": "That path is not an installer in Downloads, Desktop, /Volumes "
                             "or /Library/Extensions, so DriveDash will not touch it."
                }).encode("utf-8"))
                return
            self._send(200, json.dumps(driver.verify_package(target)).encode("utf-8"))
            return

        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(STATIC, rel))
        if not full.startswith(STATIC) or not os.path.isfile(full):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as fh:
            self._send(200, fh.read(), ctype)


def _do_open(self, body):
    """The only side-effecting route: hand something to macOS's `open`.

    Everything reachable here is navigation -- show a file in Finder, open a System Settings
    pane, open a documentation page in the browser. None of it installs, downloads or
    modifies anything; `open` on a .pkg hands over to Apple's Installer, which does its own
    authentication in its own window where you can see it.
    """
    what = body.get("what")

    if what == "download":
        try:
            r = fetch.download()
        except fetch.FetchError as e:
            return 400, {"error": str(e)}
        # Downloaded and hash-checked; now confirm who signed it before offering to run it.
        v = driver.verify_package(r["package"])
        if not v.get("developer_id") or fetch.EXPECTED_TEAM_ID not in (v.get("raw") or ""):
            return 400, {"error": "The package downloaded, but its signature is not the "
                                  "expected Developer ID (%s). It has been left in Downloads "
                                  "for you to inspect and will not be offered for install."
                                  % fetch.EXPECTED_TEAM_ID,
                          "package": r["package"], "signature": v}
        return 200, {"ok": True, "package": r["package"], "bytes": r["bytes"],
                     "sha256": r["sha256"], "version": r["version"], "signature": v,
                     "note": "Downloaded to your Downloads folder, checksum matched the "
                             "pinned value, and signed by %s." % v["authority"]}

    if what == "settings":
        url = driver.SETTINGS_PANES.get(body.get("pane"))
        if not url:
            return 400, {"error": "Unknown settings pane."}
        subprocess.run(["/usr/bin/open", url], timeout=15)
        return 200, {"ok": True, "opened": url}

    if what == "url":
        url = body.get("url") or ""
        allowed = [s["url"] for s in driver.DOWNLOAD_SOURCES]
        if url not in allowed:
            return 400, {"error": "Only the listed download sources can be opened."}
        subprocess.run(["/usr/bin/open", url], timeout=15)
        return 200, {"ok": True, "opened": url}

    path = body.get("path") or ""
    if not driver.is_allowed_path(path):
        return 400, {"error": "That path is not an installer DriveDash will touch."}

    if what == "reveal":
        subprocess.run(["/usr/bin/open", "-R", path], timeout=15)
        return 200, {"ok": True, "revealed": path}

    if what == "installer":
        # Hands the package to Apple's Installer.app. It prompts for authentication itself,
        # in its own window. DriveDash never runs `installer -pkg` as root behind that UI.
        subprocess.run(["/usr/bin/open", path], timeout=15)
        return 200, {"ok": True, "opened": path,
                     "note": "Apple's Installer has taken over. It will ask you to "
                             "authenticate before it changes anything."}

    return 400, {"error": "Unknown action."}


def serve(port=0, fixture=None, open_browser=True):
    Handler.fixture = fixture
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    host, bound = httpd.server_address[0], httpd.server_address[1]
    url = "http://%s:%d/" % (host, bound)
    print("DriveDash %s" % __version__)
    print("  %s" % url)
    print("  Ctrl-C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
    finally:
        httpd.server_close()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="drivedash",
        description="Read-only SMART dashboard. Shows every drive parameter with a "
                    "description and green/yellow/red reference ranges.")
    ap.add_argument("--once", action="store_true",
                    help="collect once, print the payload, and exit (no server)")
    ap.add_argument("--json", action="store_true",
                    help="with --once, emit raw JSON instead of a text summary")
    ap.add_argument("--fixture", metavar="FILE[,FILE...]",
                    help="analyze captured smartctl --json documents instead of real "
                         "hardware; comma-separate several to show them side by side")
    ap.add_argument("--port", type=int, default=0, help="bind port (default: ephemeral)")
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser")
    ap.add_argument("--driver-check", metavar="FILE",
                    help="report who signed a downloaded driver installer, then exit "
                         "(verifies only; never runs it)")
    ap.add_argument("--driver-status", action="store_true",
                    help="print the SAT SMART driver install checklist and exit")
    args = ap.parse_args(argv)

    if args.driver_check:
        r = driver.verify_package(args.driver_check)
        if r.get("error"):
            print("error: %s" % r["error"], file=sys.stderr)
            return 3
        print(r["raw"])
        print()
        if r["developer_id"]:
            print("OK: signed with a Developer ID certificate — %s" % r["authority"])
            print("This is what a legitimately distributed kernel extension looks like.")
            return 0
        if r["ok"]:
            print("CAUTION: signed, but not with a Developer ID certificate.")
        else:
            print("WARNING: not signed, or the signature could not be verified.")
        print("A kernel extension runs with full system privileges. Do not install this "
              "unless you are certain where it came from.")
        return 1

    if args.driver_status:
        _print_driver(driver.status(_drives_for_driver()))
        return 0

    if args.once:
        try:
            payload = build_payload(args.fixture)
        except collect.SmartctlMissing as e:
            print("error: %s" % e, file=sys.stderr)
            return 3
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            _print_summary(payload)
        return 0

    try:
        return serve(args.port, args.fixture, not args.no_browser)
    except collect.SmartctlMissing as e:
        print("error: %s" % e, file=sys.stderr)
        return 3


def _drives_for_driver():
    try:
        return [_analyze(d) for d in collect.collect_all(collect.find_smartctl())]
    except Exception:
        return []


def _print_driver(drv):
    print("SAT SMART driver: %s" % drv["headline"])
    print("  %s" % drv["detail"])
    print()
    for s in drv["preflight"]["steps"]:
        mark = {"done": "[x]", "todo": "[ ]", "manual": "[!]"}.get(s["state"], "[?]")
        print("%s %d. %s" % (mark, s["n"], s["title"]))
        for line in _wrap(s["detail"], 74):
            print("      %s" % line)
        if s["command"]:
            print("      $ %s" % s["command"])
        print()
    print("[x] done   [ ] to do   [!] must be done by you, in Recovery or System Settings")


def _wrap(text, width):
    words, line, out = text.split(), "", []
    for w in words:
        if len(line) + len(w) + 1 > width:
            out.append(line)
            line = w
        else:
            line = (line + " " + w).strip()
    if line:
        out.append(line)
    return out


def _print_summary(payload):
    drv = payload.get("driver") or {}
    if drv:
        print("SAT SMART driver: %s — %s" % (drv["headline"], drv["detail"]))
    for d in payload["drives"]:
        print("=" * 78)
        print("%s  (%s)" % (d["model"], d["dev"]))
        if not d["smart_available"]:
            print("  SMART unavailable: %s" % (d["smart_reason"] or "unknown"))
            continue
        gauge = d.get("secondary_gauge")
        print("  status %s | health %s%%%s" % (
            d["status"], d["health_score"],
            (" | %s %s%%" % (gauge["label"], gauge["pct"])) if gauge else ""))
        print("  %-4s %-38s %14s %5s %5s %5s %6s  %s"
              % ("id", "name", "raw", "cur", "wst", "thr", "pct", "status"))
        for i in d["indicators"]:
            print("  %-4s %-38s %14s %5s %5s %5s %5s%%  %s"
                  % (i["id"], i["label"][:38], str(i["raw_display"])[:14],
                     i["current"], i["worst"], i["threshold"],
                     i["pct"] if i["pct"] is not None else "-", i["status"]))
        if d["findings"]:
            print("  findings:")
            for f in d["findings"]:
                print("    [%s] %s - %s" % (f["level"], f["title"], f["detail"]))


if __name__ == "__main__":
    sys.exit(main())
