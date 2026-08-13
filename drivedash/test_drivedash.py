"""Tests for DriveDash.

    python3 -m unittest drivedash.test_drivedash -v

The fixture cases each prove one judgement the catalogue is supposed to make. They matter
because no spinning disk is attached to this machine, so the HDD paths are otherwise never
exercised.
"""

import json
import os
import unittest

from . import catalog as C
from . import collect, driver, fetch, health, selftest

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "testdata")


def analyze_fixture(name):
    return health.analyze(collect.load_fixture(os.path.join(DATA, name)))


class CatalogueIntegrity(unittest.TestCase):
    """A parameter with no description is a bug -- describing them is the point of this tool."""

    def all_params(self):
        return C.NVME_PARAMS + C.ATA_PARAMS

    def test_every_param_has_a_real_description(self):
        for p in self.all_params():
            self.assertTrue(p.description and len(p.description) > 40,
                            "%s (%s) has no usable description" % (p.key, p.label))

    def test_every_param_has_a_label_and_scope(self):
        for p in self.all_params():
            self.assertTrue(p.label.strip(), "%s has no label" % p.key)
            self.assertTrue(p.kind_scope, "%s applies to no drive kind" % p.key)

    def test_keys_are_unique(self):
        keys = [p.key for p in self.all_params()]
        self.assertEqual(len(keys), len(set(keys)), "duplicate parameter keys")

    def test_bands_are_contiguous_and_non_overlapping(self):
        ctx = {"spare_threshold": 10, "power_cycles": 500}
        for p in self.all_params():
            bands = p.resolve_bands(ctx)
            if bands is C.INFORMATIONAL or not bands:
                continue
            ordered = sorted(bands, key=lambda b: (b.lo is not None, b.lo))
            self.assertIsNone(ordered[0].lo, "%s: lowest band must be unbounded below" % p.key)
            self.assertIsNone(ordered[-1].hi, "%s: highest band must be unbounded above" % p.key)
            for a, b in zip(ordered, ordered[1:]):
                self.assertEqual(a.hi, b.lo,
                                 "%s: gap or overlap between %s and %s" % (p.key, a, b))

    def test_every_band_renders_readable_text(self):
        ctx = {"spare_threshold": 10, "power_cycles": 500}
        for p in self.all_params():
            for entry in p.band_text(ctx):
                self.assertTrue(entry["range"].strip(), "%s: unreadable range" % p.key)
                self.assertTrue(entry["note"].strip(), "%s: band has no note" % p.key)

    def test_every_value_lands_in_some_band(self):
        ctx = {"spare_threshold": 10, "power_cycles": 500}
        for p in self.all_params():
            if p.resolve_bands(ctx) in (C.INFORMATIONAL, None):
                continue
            for v in (0, 1, 50, 99, 100, 101, 10 ** 6):
                self.assertIn(p.band_of(v, ctx), (C.GREEN, C.YELLOW, C.RED),
                              "%s: value %s fell through every band" % (p.key, v))

    def test_every_selftest_result_is_complete(self):
        for r in C.SELFTEST_RESULTS:
            self.assertTrue(r.label.strip(), "%s: no label" % (r.code,))
            self.assertTrue(r.explanation.strip(), "%s: no explanation" % (r.code,))
            self.assertTrue(r.verdict.strip(), "%s: no verdict" % (r.code,))
            self.assertIn(r.band, (C.GREEN, C.YELLOW, C.RED, C.INFO),
                         "%s: band %r is not a real band" % (r.code, r.band))


class Normalization(unittest.TestCase):
    """The percentage column must reproduce DriveDx's arithmetic exactly."""

    def test_matches_drivedx_screenshot_values(self):
        # Composite Temperature: current 67, threshold 30 -> 53%
        self.assertEqual(health._pct(67, 30), 53)
        # Life Percentage Used: current 96, threshold 0 -> 96%
        self.assertEqual(health._pct(96, 0), 96)
        # Pure counters: current 100, threshold 0 -> 100%
        self.assertEqual(health._pct(100, 0), 100)

    def test_vendor_ceilings_above_100(self):
        """WD and Samsung normalize to 200, not 100. Assuming 100 yields 200%+ nonsense."""
        self.assertEqual(health._normalized_ceiling(200), 200)
        self.assertEqual(health._normalized_ceiling(100), 100)
        self.assertEqual(health._normalized_ceiling(253), 253)
        self.assertEqual(health._pct(200, 0), 100)     # WD healthy attribute
        self.assertEqual(health._pct(200, 51), 100)    # WD Raw_Read_Error_Rate
        self.assertEqual(health._pct(195, 21), 97)     # WD Spin_Up_Time

    def test_percentage_never_exceeds_100(self):
        for cur in (0, 50, 100, 114, 195, 200, 253):
            for thr in (0, 10, 51, 140):
                v = health._pct(cur, thr)
                self.assertTrue(0 <= v <= 100, "pct %s out of range (cur=%s thr=%s)" % (v, cur, thr))


class ValueColumn(unittest.TestCase):
    """The value column must never show three numbers that carry no information.

    A vendor parks the normalized value at a constant (200 on WD, 100 elsewhere) for pure
    counters and sets threshold 0, meaning "I will never fail this attribute". Showing
    200/200/0 beside a raw count of 510 is noise exactly where context is needed most.
    """

    def test_counters_show_reference_range_not_normalized(self):
        d = analyze_fixture("hdd-clean.json")
        load = self.find(d, 193)
        self.assertEqual(load["threshold"], 0)
        self.assertEqual(load["value_mode"], "range")
        self.assertEqual(load["limit"], 300000)
        self.assertEqual(load["limit_label"], "Green below")

    def test_real_thresholds_keep_normalized_values(self):
        """Where the drive publishes a live threshold, that IS the useful information."""
        d = analyze_fixture("hdd-clean.json")
        realloc = self.find(d, 5)
        self.assertTrue(realloc["threshold"] > 0)
        self.assertEqual(realloc["value_mode"], "normalized")

    def test_informational_params_show_no_threshold(self):
        d = analyze_fixture("hdd-seagate-composite.json")
        self.assertEqual(self.find(d, 241)["value_mode"], "none")
        self.assertIsNone(self.find(d, 241)["pct"])

    def test_temperature_has_no_headroom_percentage(self):
        """A drive at 33 C is healthy; as headroom below 45 C it would render as 27%."""
        d = analyze_fixture("hdd-clean.json")
        t = self.find(d, 194)
        self.assertEqual(t["value_mode"], "range")
        self.assertIsNone(t["pct"], "temperature must not show a headroom percentage")
        self.assertEqual(t["limit"], 45)

    def test_percentage_params_use_their_own_value(self):
        """SSD life left of 18% must read 18%, not 18 measured against the green boundary."""
        d = analyze_fixture("ssd-sata-worn.json")
        self.assertEqual(self.find(d, 231)["pct"], 18)

    def test_normalized_values_are_always_retained(self):
        """Whatever the column shows, the drive's own figures stay in the payload."""
        for name in ("hdd-clean.json", "ssd-sata-worn.json"):
            d = analyze_fixture(name)
            for i in d["indicators"]:
                for f in ("current", "worst", "threshold"):
                    self.assertIn(f, i, "%s/%s dropped %s" % (name, i["id"], f))

    def find(self, drive, aid):
        for i in drive["indicators"]:
            if i["id"] == aid and i["in_catalog"]:
                return i
        raise AssertionError("attribute %d not present" % aid)


class HddFixtures(unittest.TestCase):

    def test_clean_drive_is_ok(self):
        d = analyze_fixture("hdd-clean.json")
        self.assertEqual(d["kind"], "ata-hdd")
        self.assertEqual(d["status"], C.OK)
        self.assertEqual(d["health_score"], 100)

    def test_bad_sectors_fail(self):
        d = analyze_fixture("hdd-bad-sectors.json")
        self.assertEqual(d["status"], C.FAILING)
        self.assertEqual(d["bad_sectors"]["pending"], 8)
        self.assertEqual(d["bad_sectors"]["total"], 96 + 8 + 8)

    def test_drive_reporting_failure_is_failed(self):
        d = analyze_fixture("hdd-failed.json")
        self.assertEqual(d["status"], C.FAILED)
        self.assertFalse(d["selftests"]["log"][0]["passed"])

    def test_seagate_composite_values_are_never_graded(self):
        """A multi-million Raw_Read_Error_Rate is normal on Seagate and must not alarm."""
        d = analyze_fixture("hdd-seagate-composite.json")
        self.assertEqual(d["status"], C.OK)
        self.assertEqual(d["health_score"], 100)
        for aid in (1, 7, 195):
            ind = self.find(d, aid)
            self.assertEqual(ind["band"], C.INFO, "attribute %d must stay informational" % aid)
            self.assertEqual(ind["bands"], [], "attribute %d must publish no range" % aid)

    def test_crc_errors_cap_at_warning(self):
        """Interface errors are a cable fault, never grounds for condemning the drive."""
        d = analyze_fixture("hdd-crc-cable.json")
        self.assertEqual(d["status"], C.WARNING)
        self.assertEqual(self.find(d, 199)["status"], C.WARNING)

    def test_age_alone_never_fails_a_drive(self):
        """61,000 hours with clean counters is an old drive, not a failing one."""
        d = analyze_fixture("hdd-high-hours.json")
        self.assertNotIn(d["status"], (C.FAILING, C.FAILED))
        self.assertEqual(self.find(d, 9)["status"], C.WARNING)
        self.assertEqual(d["secondary_gauge"]["label"], "Service life used")
        self.assertEqual(d["secondary_gauge"]["pct"], 100)

    def test_helium_loss_is_caught(self):
        d = analyze_fixture("hdd-helium-loss.json")
        self.assertEqual(self.find(d, 22)["band"], C.RED)

    def test_hdd_has_no_endurance_gauge(self):
        """A spinning disk has no endurance counter; it must not fake one."""
        d = analyze_fixture("hdd-clean.json")
        self.assertEqual(d["secondary_gauge"]["label"], "Service life used")
        self.assertNotIn("nvme", [i["key"].split(".")[0] for i in d["indicators"]])

    def test_sata_ssd_uses_lifetime_gauge(self):
        d = analyze_fixture("ssd-sata-worn.json")
        self.assertEqual(d["kind"], "ata-ssd")
        self.assertEqual(d["secondary_gauge"]["label"], "Lifetime left")
        self.assertEqual(d["secondary_gauge"]["pct"], 18)

    def test_spin_params_absent_from_ssd(self):
        d = analyze_fixture("ssd-sata-worn.json")
        ids = [i["id"] for i in d["indicators"] if i["in_catalog"]]
        for spin_only in (10, 191, 193, 22):
            self.assertNotIn(spin_only, ids,
                             "attribute %d is spinning-disk only" % spin_only)

    def test_spin_params_are_gated_even_when_the_drive_reports_them(self):
        """The previous test passed only because the fixture omitted these attributes.

        An SSD that does report a spin-retry count must not have it graded against
        spinning-disk bands -- it has no spindle. It is still shown, but ungraded, so
        nothing the drive says is hidden.
        """
        def attr(aid, name, raw, value=100, thresh=0):
            return {"id": aid, "name": name, "value": value, "worst": value,
                    "thresh": thresh, "flags": {"prefailure": False, "updated_online": True},
                    "raw": {"value": raw, "string": str(raw)}}
        doc = {"model_name": "Odd SSD", "rotation_rate": 0, "device": {"protocol": "ATA"},
               "ata_smart_attributes": {"table": [
                   attr(5, "Reallocated_Sector_Ct", 0),
                   attr(10, "Spin_Retry_Count", 0),
                   attr(191, "G-Sense_Error_Rate", 0),
                   attr(193, "Load_Cycle_Count", 1000),
               ]}}
        d = health.analyze({"id": "x", "dev": "/dev/x", "model": "Odd SSD",
                            "capacity_bytes": 0, "bus": "SATA", "internal": False,
                            "smart_available": True, "kind": "ata-ssd",
                            "temp_history": None, "dtype": None, "raw": doc})
        by_id = dict((i["id"], i) for i in d["indicators"])
        for spin_only in (10, 191, 193):
            self.assertIn(spin_only, by_id, "must still be shown, not hidden")
            self.assertFalse(by_id[spin_only]["in_catalog"],
                             "attribute %d must not be graded on an SSD" % spin_only)
        self.assertTrue(by_id[5]["in_catalog"], "attribute 5 applies to both kinds")

    def test_nothing_the_drive_reports_is_hidden(self):
        """Attributes outside the catalogue still appear, marked as ungraded."""
        d = analyze_fixture("hdd-clean.json")
        with open(os.path.join(DATA, "hdd-clean.json")) as fh:
            raw = json.load(fh)
        reported = set(a["id"] for a in raw["ata_smart_attributes"]["table"])
        shown = set(i["id"] for i in d["indicators"])
        self.assertEqual(reported - shown, set())

    def find(self, drive, aid):
        for i in drive["indicators"]:
            if i["id"] == aid and i["in_catalog"]:
                return i
        raise AssertionError("attribute %d not present" % aid)


class SelfTests(unittest.TestCase):

    def test_failed_selftest_is_reported(self):
        d = analyze_fixture("hdd-failed.json")
        self.assertFalse(d["selftests"]["log"][0]["passed"])
        titles = [f["title"] for f in d["findings"]]
        self.assertIn("Self-test failed", titles)

    def test_short_only_history_flags_unverified_surface(self):
        """A long history of short tests still means the surface was never read."""
        d = analyze_fixture("hdd-shorts-only.json")
        s = d["selftests"]
        self.assertTrue(s["supported"])
        self.assertIsNone(s["last_extended"])
        self.assertIn("No extended test has ever been run", s["coverage_note"])
        self.assertIn("Surface never fully verified", [f["title"] for f in d["findings"]])

    def test_extended_history_reports_coverage(self):
        d = analyze_fixture("hdd-clean.json")
        s = d["selftests"]
        self.assertIsNotNone(s["last_extended"])
        self.assertIn("whole surface", s["coverage_note"])

    def test_durations_and_commands_are_offered(self):
        s = analyze_fixture("hdd-clean.json")["selftests"]
        names = dict((t["key"], t) for t in s["types"])
        self.assertEqual(names["extended"]["duration"], "3h 3m")
        self.assertTrue(names["extended"]["command"].endswith("-t long /dev/disk9"))
        for t in s["types"]:
            self.assertTrue(t["description"], "%s has no description" % t["key"])

    def test_hours_ago_is_computed_from_power_on_hours(self):
        s = analyze_fixture("hdd-clean.json")["selftests"]
        # fixture: power-on hours 12000, extended test at hour 11890
        self.assertEqual(s["last"]["hours_ago"], 110)

    def test_unsupported_drive_says_so(self):
        s = analyze_fixture("nvme-no-selftest.json")["selftests"]
        self.assertFalse(s["supported"])
        self.assertIn("does not implement", s["unsupported_reason"])
        self.assertEqual(s["log"], [])
        self.assertIsNone(s["status"])
        self.assertIsNone(s["summary"])

    def test_running_test_reports_progress_and_eta(self):
        s = analyze_fixture("hdd-selftest-running.json")["selftests"]
        self.assertTrue(s["status"]["running"])
        self.assertEqual(s["status"]["remaining_percent"], 40)
        self.assertEqual(s["status"]["progress_percent"], 60)
        # fixture: extended polling_minutes 183, 40% remaining -> round(183 * 0.4)
        self.assertEqual(s["status"]["eta_minutes"], 73)
        self.assertIn("60%", s["summary"])

    def test_failed_result_carries_a_red_band_and_explanation(self):
        s = analyze_fixture("hdd-failed.json")["selftests"]
        self.assertEqual(s["status"]["band"], C.RED)
        self.assertIn("read", s["status"]["explanation"].lower())
        self.assertEqual(s["log"][0]["band"], C.RED)
        self.assertIn("read", s["log"][0]["explanation"].lower())

    def test_clean_result_carries_a_green_band_and_verdict(self):
        s = analyze_fixture("hdd-clean.json")["selftests"]
        self.assertEqual(s["status"]["band"], C.GREEN)
        self.assertTrue(s["status"]["verdict"])
        self.assertEqual(s["summary"], s["status"]["verdict"])

    def test_shorts_only_summary_flags_the_coverage_gap_not_a_clean_bill(self):
        s = analyze_fixture("hdd-shorts-only.json")["selftests"]
        self.assertEqual(s["summary"], s["coverage_note"])
        self.assertIn("never actually been read", s["summary"])


class SatSmartDriver(unittest.TestCase):
    """The kext states this machine cannot demonstrate on its own."""

    def setUp(self):
        self._orig = driver._find_kext
        self._loaded = driver._is_loaded

    def tearDown(self):
        driver._find_kext = self._orig
        driver._is_loaded = self._loaded

    def fake(self, installed):
        driver._find_kext = (lambda: {"path": "/Library/Extensions/SATSMARTDriver.kext",
                                      "bundle_id": driver.KEXT_ID, "version": "0.10.3",
                                      "architectures": ["x86_64", "arm64e"]}) if installed \
            else (lambda: None)
        driver._is_loaded = lambda b: installed

    def usb(self, smart):
        return {"bus": "USB", "smart_available": smart, "model": "Test"}

    def test_missing_driver_with_blocked_usb_offers_steps(self):
        self.fake(False)
        s = driver.status([self.usb(False)])
        self.assertEqual(s["state"], "missing")
        self.assertTrue(s["preflight"]["steps"], "must explain how to install it")
        self.assertIn("IOUSBMassStorageDriver", s["detail"])

    def test_apple_silicon_checklist_mentions_recovery(self):
        pf = driver.preflight(installed=False, loaded=False, usb_working=False,
                              apple_silicon=True, staged=False)
        text = " ".join(x["title"] + x["detail"] for x in pf["steps"])
        self.assertIn("Startup Security Utility", text)
        self.assertIn("Reduced Security", text)
        self.assertIn("does not require disabling it", text)
        self.assertEqual(pf["steps"][0]["state"], "manual")
        self.assertFalse(pf["complete"])

    def test_intel_needs_no_boot_security_change(self):
        pf = driver.preflight(False, False, False, apple_silicon=False, staged=False)
        self.assertEqual(pf["steps"][0]["state"], "done")
        self.assertNotIn("Startup Security Utility", pf["steps"][0]["detail"])

    def test_staged_kext_proves_policy_allows_kexts(self):
        """The staged copy exists only after approval, so it answers two questions at once."""
        pf = driver.preflight(True, True, True, apple_silicon=True, staged=True)
        self.assertEqual(pf["steps"][0]["state"], "done")
        self.assertEqual(pf["steps"][3]["state"], "done")
        self.assertTrue(pf["complete"])

    def test_idle_on_demand_driver_is_not_unfinished_work(self):
        """The bug that left step 5 permanently blue.

        SATSMARTDriver is an on-demand IOKit personality: it loads when a matching USB
        device appears, not at boot. With nothing plugged in, 'not loaded' is the normal
        idle state, and marking it as work outstanding gives the user nothing to act on.
        """
        pf = driver.preflight(installed=True, loaded=False, usb_working=False,
                              apple_silicon=True, staged=True, usb_attached=0)
        self.assertEqual(pf["steps"][4]["state"], "done")
        self.assertIn("on demand", pf["steps"][4]["detail"])
        self.assertTrue(pf["complete"])

    def test_rebooted_and_still_not_loading_is_flagged_as_stuck(self):
        """Distinct from 'you have not restarted yet' — telling them to restart again is
        useless advice, so this case says so and points at the likely causes."""
        pf = driver.preflight(installed=True, loaded=False, usb_working=False,
                              apple_silicon=True, staged=True, usb_attached=1,
                              before_boot=True)
        self.assertEqual(pf["steps"][4]["state"], "manual")
        self.assertIn("will not help", pf["steps"][4]["detail"])

    def test_installed_after_last_boot_says_restart(self):
        pf = driver.preflight(installed=True, loaded=False, usb_working=False,
                              apple_silicon=True, staged=True, usb_attached=1,
                              before_boot=False)
        self.assertEqual(pf["steps"][4]["state"], "todo")
        self.assertIn("Restart", pf["steps"][4]["detail"])

    def test_verify_package_rejects_missing_file(self):
        self.assertIn("No such file", driver.verify_package("/nope.pkg")["error"])

    def test_verify_package_reads_a_developer_id_signature(self):
        r = driver.verify_package("/Library/Extensions/SATSMARTDriver.kext")
        if r.get("error"):
            self.skipTest("kext not present on this machine")
        self.assertTrue(r["developer_id"])
        self.assertIn("Developer ID", r["authority"])

    def test_installed_but_drive_still_blocked_is_a_warning(self):
        self.fake(True)
        s = driver.status([self.usb(False)])
        self.assertEqual(s["state"], "warn")
        self.assertIn("may not have loaded", s["detail"])

    def test_removed_but_still_loaded_is_reported(self):
        """Found during a real uninstall: the gap between removing a kext and rebooting.

        USB SMART keeps working because the old copy is still resident, so the empirical
        check alone calls it healthy -- the most misleading thing this panel could say.
        """
        driver._find_kext = lambda: None
        driver._is_loaded = lambda b: True
        s = driver.status([self.usb(True)])
        self.assertEqual(s["state"], "warn")
        self.assertIn("still running until you restart", s["headline"])
        self.assertIn("stops at the next restart", s["detail"])

    def test_loaded_is_detected_without_an_on_disk_copy(self):
        driver._find_kext = lambda: None
        driver._is_loaded = lambda b: True
        self.assertTrue(driver.status([])["loaded"])

    def test_empirical_result_outranks_inventory(self):
        """If USB SMART works without the kext, say nothing needs doing."""
        self.fake(False)
        s = driver.status([self.usb(True)])
        self.assertEqual(s["state"], "ok")
        self.assertIn("Nothing to do", s["detail"])

    def test_installed_and_working(self):
        self.fake(True)
        s = driver.status([self.usb(True)])
        self.assertEqual(s["state"], "ok")
        self.assertEqual(s["version"], "0.10.3")

    def test_internal_only_machine_needs_nothing(self):
        self.fake(False)
        s = driver.status([{"bus": "Apple Fabric", "smart_available": True}])
        self.assertEqual(s["state"], "absent")
        self.assertIn("never require it", s["detail"])

    # Every external command driver.py is allowed to run, and the only subcommand each may
    # be given. All are read-only: they inspect state and cannot change it.
    ALLOWED = {
        "/usr/bin/lipo": "-archs",
        "/usr/bin/kmutil": "showloaded",
        "/usr/sbin/kextstat": None,
        "/usr/bin/codesign": "-dv",
        "/usr/sbin/pkgutil": "--check-signature",
        "/usr/bin/csrutil": "status",
        # -n reads a value; changing one needs -w, which this constraint forbids.
        "/usr/sbin/sysctl": "-n",
    }

    def test_it_only_ever_runs_read_only_commands(self):
        """The module reports; it must not be able to change the system.

        Parsed from the AST rather than grepped for banned words, so an explanatory comment
        mentioning e.g. bputil does not trip it and a real call cannot slip past.
        """
        import ast
        with open(os.path.join(HERE, "driver.py")) as fh:
            tree = ast.parse(fh.read())

        calls = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
            if name != "_run" or not node.args:
                continue
            arg = node.args[0]
            self.assertIsInstance(arg, ast.List,
                                  "_run must be called with a literal command list")
            parts = [e.value for e in arg.elts if isinstance(e, ast.Constant)]
            self.assertTrue(parts, "could not read the command literal")
            calls.append(parts)

        self.assertTrue(calls, "expected driver.py to run at least one command")
        for parts in calls:
            exe = parts[0]
            self.assertIn(exe, self.ALLOWED, "driver.py must not run %s" % exe)
            sub = self.ALLOWED[exe]
            if sub is not None:
                self.assertIn(sub, parts,
                              "%s may only be used with %s" % (exe, sub))

    def test_path_guard_rejects_anything_but_installers(self):
        """The server listens on localhost, so this guard is what stands between a stray
        request and an arbitrary file being handed to `open`."""
        for bad in ("/etc/passwd", "/tmp/../etc/passwd", "/", "/System",
                    os.path.expanduser("~/Downloads/../.ssh/id_rsa"),
                    os.path.expanduser("~/.zshrc")):
            self.assertFalse(driver.is_allowed_path(bad),
                             "must refuse %s" % bad)

    def test_path_guard_accepts_a_real_installer_location(self):
        kext = "/Library/Extensions/SATSMARTDriver.kext"
        if not os.path.exists(kext):
            self.skipTest("kext not present")
        self.assertTrue(driver.is_allowed_path(kext))

    def test_candidates_only_match_installer_files(self):
        for c in driver.find_candidates():
            self.assertTrue(c["name"].lower().endswith(driver.CANDIDATE_SUFFIXES))
            self.assertTrue(any(h in c["name"].lower() for h in driver.CANDIDATE_HINTS))

    def test_one_recommended_source_and_all_https(self):
        rec = [s for s in driver.DOWNLOAD_SOURCES if s["recommended"]]
        self.assertEqual(len(rec), 1, "exactly one source should be recommended")
        for s in driver.DOWNLOAD_SOURCES:
            self.assertTrue(s["url"].startswith("https://"))
            self.assertTrue(s["note"], "%s has no explanation" % s["name"])

    def test_no_separate_arch_builds_are_offered(self):
        """The driver is one universal binary; offering an arch choice would be fiction."""
        self.assertIn("universal", driver.status([])["universal_note"].lower())

    def test_download_is_fully_pinned(self):
        """Every property of the download is fixed in advance, so it can fail closed."""
        self.assertTrue(fetch.URL.startswith("https://" + fetch.HOST + "/"))
        self.assertEqual(len(fetch.SHA256), 64)
        self.assertTrue(fetch.EXPECTED_TEAM_ID)
        self.assertLess(fetch.SIZE, fetch.MAX_BYTES)

    def test_download_url_matches_the_declared_source(self):
        direct = [s for s in driver.DOWNLOAD_SOURCES if s.get("direct")]
        self.assertEqual(len(direct), 1)
        self.assertEqual(direct[0]["url"], fetch.URL)

    def test_no_drivedx_download_links_remain(self):
        """The driver stands alone; nothing should route through the paid app."""
        for s2 in driver.DOWNLOAD_SOURCES:
            self.assertNotIn("drivedx", s2["url"].lower())
        with open(os.path.join(HERE, "driver.py")) as fh:
            self.assertNotIn("drivedx", fh.read().lower())

    def test_extract_refuses_unsafe_archive_paths(self):
        import zipfile, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            zp = os.path.join(tmp, "evil.zip")
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("../../escaped.pkg", b"x")
            with self.assertRaises(fetch.FetchError):
                fetch._extract(zp, tmp)

    def test_no_network_access(self):
        """driver.py must not fetch anything; that lives in fetch.py alone."""
        import ast
        with open(os.path.join(HERE, "driver.py")) as fh:
            tree = ast.parse(fh.read())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        for net in ("urllib", "http", "requests", "socket", "ssl", "ftplib"):
            self.assertNotIn(net, imported, "driver.py must not import %s" % net)


class Robustness(unittest.TestCase):
    """One odd drive must never take out the rest of the page."""

    JUNK = {
        "id": "d", "dev": "/dev/d", "model": "m", "capacity_bytes": 0, "bus": "USB",
        "internal": False, "smart_available": True, "kind": "ata-hdd",
        "temp_history": None, "dtype": None,
        "raw": {"ata_smart_attributes": {"table": [
            {"id": 5},                                                  # no raw, no value
            {"id": None, "raw": {"value": 1}},                          # null id
            {"id": 194, "value": None, "worst": None, "thresh": None,
             "raw": {"value": None}},                                   # all null
            {"id": 9, "value": 100, "worst": 100, "thresh": 0,
             "raw": {"value": "notanint"}},                             # wrong type
        ]}},
    }

    def test_malformed_attribute_table_does_not_raise(self):
        d = health.analyze(dict(self.JUNK))
        self.assertEqual(d["status"], C.OK)

    def test_non_numeric_raw_is_informational_not_a_crash(self):
        d = health.analyze(dict(self.JUNK))
        poh = [i for i in d["indicators"] if i["id"] == 9][0]
        self.assertEqual(poh["band"], C.INFO)
        self.assertNotIn("hours", poh["raw_display"])   # no arithmetic on a string

    def test_band_for_refuses_to_compare_non_numbers(self):
        bands = [C.Band(C.GREEN, None, 1, "x"), C.Band(C.RED, 1, None, "y")]
        for v in ("str", [], {}, object()):
            self.assertEqual(C.band_for(bands, v), C.INFO)

    def test_booleans_are_not_treated_as_numbers(self):
        bands = [C.Band(C.GREEN, None, 1, "x"), C.Band(C.RED, 1, None, "y")]
        self.assertEqual(C.band_for(bands, True), C.INFO)

    def test_unrecognised_selftest_code_falls_back_to_the_raw_string(self):
        # high nibble 10 -- not one of the codes SELFTEST_RESULTS knows, and the string
        # does not match any of their substrings either.
        r = C.selftest_result(160, "Vendor-specific pending code")
        self.assertEqual(r.band, C.INFO)
        self.assertEqual(r.verdict, "Vendor-specific pending code")

    def test_missing_selftest_status_does_not_raise(self):
        r = C.selftest_result(None, None)
        self.assertEqual(r.band, C.INFO)

    def test_one_unanalysable_drive_does_not_blank_the_others(self):
        from drivedash import server
        good = dict(self.JUNK, id="good")
        bad = dict(self.JUNK, id="bad", raw={"ata_smart_attributes": None})
        orig = health.analyze
        try:
            health.analyze = lambda d: (_ for _ in ()).throw(ValueError("boom")) \
                if d["id"] == "bad" else orig(d)
            out = [server._analyze(good), server._analyze(bad)]
        finally:
            health.analyze = orig
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1]["status"], "UNKNOWN")
        self.assertIn("could not interpret", out[1]["smart_reason"])
        self.assertFalse(out[1]["smart_available"])


class StartingSelfTests(unittest.TestCase):
    """The one place DriveDash commands a drive rather than reading from it."""

    def test_test_keys_match_what_the_ui_sends(self):
        """The UI sends the key the catalogue advertises; if the two drift, the button
        silently fails with 'unknown test'. This caught exactly that."""
        advertised = set(k for k, _n, _f, _d in health.TEST_TYPES)
        self.assertEqual(advertised, set(selftest.TESTS),
                         "health.TEST_TYPES and selftest.TESTS must agree")

    def test_flags_are_the_ones_smartctl_understands(self):
        self.assertEqual(selftest.TESTS["extended"]["flag"], "long")
        self.assertEqual(selftest.TESTS["short"]["flag"], "short")

    def test_rejects_anything_but_a_real_device_path(self):
        for dev in ("/dev/disk4; rm -rf /", "/dev/disk4' ; touch /tmp/x ; '",
                    "/etc/passwd", "", "disk4", "/dev/../etc/passwd", "/dev/disk4 extra"):
            with self.assertRaises(selftest.SelfTestError):
                selftest._validate(dev, None, "short")

    def test_rejects_a_crafted_transport(self):
        for dtype in ("sat; evil", "sat`id`", "sat$(id)", "sat|x", "a" * 33):
            with self.assertRaises(selftest.SelfTestError):
                selftest._validate("/dev/disk4", dtype, "short")

    def test_rejects_an_unknown_test(self):
        for t in ("destroy", "erase", "", None, "LONG"):
            with self.assertRaises(selftest.SelfTestError):
                selftest._validate("/dev/disk4", None, t)

    def test_accepts_legitimate_input(self):
        for dev in ("/dev/disk0", "/dev/disk12", "/dev/rdisk4"):
            for dtype in (None, "sat", "sat,12", "usbjmicron,x"):
                for t in selftest.TESTS:
                    selftest._validate(dev, dtype, t)   # must not raise

    def test_shell_quoting_neutralises_quotes(self):
        self.assertEqual(selftest._quote("a'b"), "'a'\\''b'")
        self.assertTrue(selftest._quote("/dev/disk4").startswith("'"))
        # Whatever goes in, the result is a single shell word.
        import shlex
        for s in ("a'b", "; rm -rf /", "$(id)", "`id`", "x y"):
            self.assertEqual(shlex.split(selftest._quote(s)), [s])


class SimulatedMachine(unittest.TestCase):
    """End-to-end against simulated hardware.

    The fixture tests feed a captured document straight to health.analyze, which skips the
    entire acquisition layer -- enumeration, transport probing, exit-status handling, standby
    detection. That layer is where the awkward hardware lives, and it is exactly the part
    that cannot be exercised without a drive plugged in.

    So these tests plug one in: testdata/simulator/ provides stand-in `diskutil` and
    `smartctl` binaries driven by a scenario file, and DriveDash discovers them the same way
    it discovers real drives. The scenario describes five drives chosen to cover the paths
    that real hardware here cannot reach.
    """

    SIM = os.path.join(DATA, "simulator")
    SCENARIO = os.path.join(SIM, "scenario-mixed.json")

    @classmethod
    def setUpClass(cls):
        if not os.access(os.path.join(cls.SIM, "smartctl"), os.X_OK):
            raise unittest.SkipTest("simulator is not executable")
        # Collected once: a full run probes every transport on every drive, which is a lot of
        # subprocesses to repeat per test method. The result is read-only here.
        env = dict(os.environ)
        try:
            os.environ["DRIVEDASH_SIM"] = cls.SCENARIO
            os.environ["PATH"] = cls.SIM + os.pathsep + os.environ.get("PATH", "")
            cls.drives = dict(
                (d["id"], health.analyze(d))
                for d in collect.collect_all(os.path.join(cls.SIM, "smartctl")))
        finally:
            os.environ.clear()
            os.environ.update(env)

    def test_every_simulated_disk_is_found(self):
        self.assertEqual(sorted(self.drives), ["disk0", "disk2", "disk3", "disk4", "disk5"])

    def test_internal_nvme_needs_no_transport(self):
        d = self.drives["disk0"]
        self.assertEqual(d["kind"], "nvme")
        self.assertTrue(d["smart_available"])
        self.assertIsNone(d["transport"], "a direct device must not need a -d flag")

    def test_usb_disk_is_reached_through_its_bridge_transport(self):
        d = self.drives["disk2"]
        self.assertTrue(d["smart_available"])
        self.assertEqual(d["transport"], "sat")
        self.assertEqual(d["kind"], "ata-hdd")

    def test_values_survive_the_whole_pipeline(self):
        """The point of the exercise: put known values on a simulated drive and check the
        program finds them, through enumeration, probing, parsing and grading."""
        d = self.drives["disk2"]
        self.assertEqual(d["bad_sectors"],
                         {"reallocated": 96, "pending": 8, "offline": 8, "total": 112})
        self.assertEqual(d["status"], C.FAILING)
        by_id = dict((i["id"], i) for i in d["indicators"])
        self.assertEqual(by_id[197]["raw"], 8)
        self.assertEqual(by_id[197]["band"], C.RED)

    def test_sct_temperature_history_is_read(self):
        """Only reachable with a device attached, so no fixture ever covered it."""
        self.assertEqual(self.drives["disk2"]["temp_history"],
                         {"min": 19, "max": 58, "avg": 41})

    def test_a_bridge_that_answers_identity_but_stalls_is_rejected(self):
        """The two-gate rule. Some enclosures return identity then never produce an
        attribute table; accepting that would render an empty table as 'all clear', which
        is worse than reporting no SMART at all."""
        d = self.drives["disk3"]
        self.assertTrue(d["smart_available"])
        self.assertEqual(d["transport"], "usbjmicron",
                         "must skip the transport that returned no attribute table")
        self.assertTrue(d["indicators"], "must have real data, not an empty table")

    def test_an_enclosure_macos_cannot_open_is_explained_not_failed(self):
        d = self.drives["disk4"]
        self.assertFalse(d["smart_available"])
        self.assertEqual(d["status"], C.UNKNOWN, "no SMART is not a failing drive")
        self.assertIn("IOUSBMassStorageDriver", d["smart_reason"])

    def test_a_sleeping_drive_is_reported_as_asleep(self):
        self.assertEqual(self.drives["disk5"]["power_state"], "standby")

    def test_one_unreadable_drive_does_not_affect_the_others(self):
        self.assertTrue(self.drives["disk0"]["smart_available"])
        self.assertTrue(self.drives["disk2"]["smart_available"])
        self.assertFalse(self.drives["disk4"]["smart_available"])

    def test_smartctl_can_be_overridden(self):
        """Without this the well-known Homebrew paths always win, so the app ran the real
        smartctl against simulated device nodes and reported the internal drive's data for
        every one of them."""
        env = dict(os.environ)
        try:
            os.environ["DRIVEDASH_SMARTCTL"] = os.path.join(self.SIM, "smartctl")
            self.assertEqual(collect.find_smartctl(), os.path.join(self.SIM, "smartctl"))
            os.environ["DRIVEDASH_SMARTCTL"] = "/nonexistent/smartctl"
            with self.assertRaises(collect.SmartctlMissing):
                collect.find_smartctl()
        finally:
            os.environ.clear()
            os.environ.update(env)

    def test_the_driver_panel_sees_the_simulated_usb_drives(self):
        drv = driver.status(list(self.drives.values()))
        self.assertEqual(drv["usb_drives"], 4)
        self.assertEqual(drv["usb_with_smart"], 3)
        self.assertEqual(drv["usb_without_smart"], 1)


class ServerGuards(unittest.TestCase):
    """The action routes are reachable from any page in the browser, so they are gated."""

    def handler(self, host="127.0.0.1"):
        from drivedash import server

        class Fake(server.Handler):
            def __init__(self):          # bypass BaseHTTPRequestHandler's socket setup
                self.headers = {"Host": host}
        return Fake()

    def test_loopback_hosts_accepted(self):
        for h in ("127.0.0.1", "127.0.0.1:8787", "localhost", "localhost:1", "[::1]:5", ""):
            self.assertTrue(self.handler(h)._host_ok(), "should accept Host: %r" % h)

    def test_non_loopback_hosts_rejected(self):
        """Closes DNS rebinding: binding to 127.0.0.1 does not stop a remote page whose
        hostname resolves there and whose requests the victim's browser makes."""
        # RFC 5737 / RFC 2606 reserved names, so nothing here resolves anywhere real.
        for h in ("evil.example", "evil.example:8787", "203.0.113.5", "attacker.test:80"):
            self.assertFalse(self.handler(h)._host_ok(), "should reject Host: %r" % h)


class Payload(unittest.TestCase):

    def test_every_indicator_is_ui_complete(self):
        for name in os.listdir(DATA):
            if not name.endswith(".json"):
                continue
            d = analyze_fixture(name)
            for i in d["indicators"]:
                for field in ("id", "label", "raw_display", "status", "band",
                              "description", "bands", "indicator_type", "collection"):
                    self.assertIn(field, i, "%s/%s missing %s" % (name, i["id"], field))
                self.assertIn(i["status"], (C.OK, C.WARNING, C.FAILING, C.FAILED))


if __name__ == "__main__":
    unittest.main()
