#!/usr/bin/env python3
"""Generate smartctl --json fixtures for the ATA/HDD paths.

No spinning disk is attached to this machine, so the HDD code paths are exercised against
captured-shape documents instead. Each fixture isolates one behaviour worth proving.

    python3 drivedash/testdata/make_fixtures.py
"""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# id -> (name, thresh, prefail, updated_online)
ATTR_META = {
    1:   ("Raw_Read_Error_Rate", 6, True, True),
    3:   ("Spin_Up_Time", 0, True, True),
    4:   ("Start_Stop_Count", 20, False, True),
    5:   ("Reallocated_Sector_Ct", 10, True, True),
    7:   ("Seek_Error_Rate", 30, True, True),
    9:   ("Power_On_Hours", 0, False, True),
    10:  ("Spin_Retry_Count", 97, True, True),
    12:  ("Power_Cycle_Count", 20, False, True),
    22:  ("Current_Helium_Level", 25, True, True),
    187: ("Reported_Uncorrect", 0, False, True),
    188: ("Command_Timeout", 0, False, True),
    189: ("High_Fly_Writes", 0, False, True),
    190: ("Airflow_Temperature_Cel", 45, False, True),
    191: ("G-Sense_Error_Rate", 0, False, True),
    192: ("Power-Off_Retract_Count", 0, False, True),
    193: ("Load_Cycle_Count", 0, False, True),
    194: ("Temperature_Celsius", 0, False, True),
    195: ("Hardware_ECC_Recovered", 0, False, True),
    196: ("Reallocated_Event_Count", 0, False, True),
    197: ("Current_Pending_Sector", 0, False, True),
    198: ("Offline_Uncorrectable", 0, False, False),
    199: ("UDMA_CRC_Error_Count", 0, False, True),
    200: ("Multi_Zone_Error_Rate", 0, False, True),
    240: ("Head_Flying_Hours", 0, False, True),
    241: ("Total_LBAs_Written", 0, False, True),
    177: ("Wear_Leveling_Count", 0, False, True),
    231: ("SSD_Life_Left", 10, True, True),
}


def attr(aid, raw, value=100, worst=None, thresh=None, raw_string=None):
    name, dthresh, prefail, online = ATTR_META[aid]
    return {
        "id": aid,
        "name": name,
        "value": value,
        "worst": value if worst is None else worst,
        "thresh": dthresh if thresh is None else thresh,
        "when_failed": "",
        "flags": {"value": 50, "string": "-O--CK",
                  "prefailure": prefail, "updated_online": online,
                  "performance": False, "error_rate": False,
                  "event_count": True, "auto_keep": True},
        "raw": {"value": raw, "string": raw_string or str(raw)},
    }


def doc(model, attrs, rpm=7200, temp=34, passed=True, serial="DEMO-0000-0001",
        capacity=4000787030016, errors=0, selftest=None, selftest_supported=True,
        selftest_status=None):
    return {
        "json_format_version": [1, 0],
        "smartctl": {"version": [7, 5], "exit_status": 0, "messages": []},
        "device": {"name": "/dev/disk9", "info_name": "/dev/disk9",
                   "type": "sat", "protocol": "ATA"},
        "model_name": model,
        "serial_number": serial,
        "firmware_version": "01.01A01",
        "user_capacity": {"blocks": capacity // 512, "bytes": capacity},
        "logical_block_size": 512,
        "physical_block_size": 4096,
        "rotation_rate": rpm,
        "form_factor": {"ata_value": 2, "name": "3.5 inches"},
        "sata_version": {"string": "SATA 3.1", "value": 31},
        "interface_speed": {"current": {"string": "6.0 Gb/s"}},
        "smart_support": {"available": True, "enabled": True},
        "smart_status": {"passed": passed},
        "temperature": {"current": temp},
        "power_on_time": {"hours": 12000},
        "ata_smart_data": {
            "offline_data_collection": {
                "status": {"value": 0, "string": "was never started"},
                "completion_seconds": 11040},
            "self_test": {
                "status": selftest_status or {
                    "value": 0, "string": "completed without error", "passed": True},
                "polling_minutes": {"short": 2, "extended": 183, "conveyance": 3}},
            "capabilities": {
                "values": [113, 3],
                "exec_offline_immediate_supported": True,
                "offline_is_aborted_upon_new_cmd": False,
                "offline_surface_scan_supported": False,
                "self_tests_supported": selftest_supported,
                "conveyance_self_test_supported": True,
                "selective_self_test_supported": True,
                "attribute_autosave_enabled": True,
                "error_logging_supported": True,
                "gp_logging_supported": True},
        },
        "ata_smart_attributes": {"revision": 16, "table": attrs},
        "ata_smart_error_log": {"summary": {"revision": 1, "count": errors}},
        "ata_smart_self_test_log": {"standard": {
            "revision": 1,
            "count": len(selftest) if selftest is not None else 1,
            "error_count_total": 0,
            "table": selftest if selftest is not None else [
            {"type": {"value": 2, "string": "Extended offline"},
             "status": {"value": 0, "string": "Completed without error", "passed": True},
             "lifetime_hours": 11890},
        ]}},
    }


def base_attrs(over=None):
    """A healthy 7200rpm drive; pass a dict to override raw values by attribute id."""
    vals = {1: 0, 3: 7800, 4: 812, 5: 0, 7: 0, 9: 12000, 10: 0, 12: 810,
            187: 0, 188: 0, 189: 0, 190: 34, 191: 0, 192: 44, 193: 41200,
            194: 34, 195: 0, 196: 0, 197: 0, 198: 0, 199: 0, 200: 0,
            240: 11800, 241: 91230000000}
    vals.update(over or {})
    out = []
    for aid in sorted(vals):
        raw = vals[aid]
        norm, worst, thresh = 100, 100, None
        if aid == 194:
            norm = worst = 100 - raw
            raw_s = "%d (Min/Max 21/44)" % raw
        elif aid == 190:
            norm = worst = 100 - raw
            raw_s = str(raw)
        elif aid == 5 and raw:
            norm = worst = max(1, 100 - raw // 4)
            raw_s = str(raw)
        elif aid == 22:
            norm = worst = raw
            raw_s = str(raw)
        elif aid == 9:
            norm = worst = max(1, 100 - raw // 1000)
            raw_s = str(raw)
        else:
            raw_s = str(raw)
        out.append(attr(aid, raw, value=norm, worst=worst, thresh=thresh, raw_string=raw_s))
    return out


FIXTURES = {
    # Nothing wrong: proves a healthy spinning disk reads as all-OK.
    "hdd-clean.json": doc(
        "WDC WD40EFRX-68N32N0", base_attrs()),

    # Retired and unreadable sectors: proves the red path and the bad-sector override.
    "hdd-bad-sectors.json": doc(
        "ST4000DM004-2CV104", base_attrs({5: 96, 197: 8, 198: 8, 187: 3}),
        serial="DEMO-0000-0002"),

    # Seagate composite encoding: a huge attribute 1 must stay informational and not
    # move the score. This is the single most common source of false panic.
    "hdd-seagate-composite.json": doc(
        "ST8000VN004-2M2101", base_attrs({1: 216334104, 7: 4489216012, 195: 216334104}),
        serial="DEMO-0000-0003"),

    # Interface errors only: must cap at WARNING, never condemn the drive.
    "hdd-crc-cable.json": doc(
        "TOSHIBA MG08ACA16TE", base_attrs({199: 1842}), serial="DEMO-0000-0004"),

    # Old but clean: high hours must not be graded as failure.
    "hdd-high-hours.json": doc(
        "HGST HUS726040ALE610", base_attrs({9: 61000, 4: 61, 193: 622000, 240: 60800}),
        serial="DEMO-0000-0005"),

    # Helium-sealed drive with attribute 22 present and leaking.
    "hdd-helium-loss.json": doc(
        "WDC WUH721816ALE6L4", base_attrs({22: 93}), serial="DEMO-0000-0006",
        capacity=16000900661248),

    # Past its own SMART threshold and self-reporting failure: the FAILED state.
    "hdd-failed.json": doc(
        "ST2000DM001-1ER164", base_attrs({5: 2100, 197: 640, 198: 640, 10: 12}),
        passed=False, serial="DEMO-0000-0007",
        selftest=[{"type": {"value": 2, "string": "Extended offline"},
                   "status": {"value": 121, "string": "Completed: read failure",
                              "passed": False, "remaining_percent": 30},
                   "lifetime_hours": 11990}],
        selftest_status={"value": 121, "string": "Completed: read failure", "passed": False}),

    # SATA SSD: proves the ata-ssd kind and the attribute-231 lifetime gauge.
    "ssd-sata-worn.json": doc(
        "Samsung SSD 860 EVO 1TB",
        [attr(5, 0), attr(9, 28000, value=72, worst=72), attr(12, 1240),
         attr(177, 18, value=18, worst=18), attr(187, 0), attr(194, 41, value=59, worst=59),
         attr(199, 0), attr(231, 18, value=18, worst=18), attr(241, 412000000000)],
        rpm=0, temp=41, serial="DEMO-0000-0008", capacity=1000204886016),
    # Only ever short-tested: a clean history that nonetheless never read the surface.
    # This is the real state of the WD drive attached to this machine.
    "hdd-shorts-only.json": doc(
        "WDC WD10SPZX-00Z10T0", base_attrs({9: 40}), rpm=5400, serial="DEMO-0000-0009",
        capacity=1000204886016,
        selftest=[{"type": {"value": 1, "string": "Short offline"},
                   "status": {"value": 0, "string": "Completed without error", "passed": True},
                   "lifetime_hours": 31 - (i // 3)} for i in range(8)]),

    # An extended self-test in progress: nothing else exercises the running branch.
    "hdd-selftest-running.json": doc(
        "WDC WD40EFRX-68N32N0", base_attrs(), serial="DEMO-0000-0012",
        selftest_status={"value": 249, "string": "in progress", "remaining_percent": 40}),

    # A drive that reports no self-test support at all.
    "hdd-no-selftest.json": doc(
        "Generic USB Bridge Disk", base_attrs(), serial="DEMO-0000-0010",
        selftest_supported=False, selftest=[]),
}


def nvme_doc(model, serial, self_test_supported=False, capacity=500107862016):
    """An NVMe drive. Apple's built-in SSDs do not implement the self-test command."""
    return {
        "json_format_version": [1, 0],
        "smartctl": {"version": [7, 5], "exit_status": 0, "messages": []},
        "device": {"name": "/dev/disk9", "info_name": "/dev/disk9",
                   "type": "nvme", "protocol": "NVMe"},
        "model_name": model,
        "serial_number": serial,
        "firmware_version": "499.0.9",
        "user_capacity": {"blocks": capacity // 512, "bytes": capacity},
        "nvme_total_capacity": capacity,
        "logical_block_size": 512,
        "nvme_optional_admin_commands": {
            "value": 4, "firmware_download": True, "self_test": self_test_supported,
            "format_nvm": False, "security_send_receive": False},
        "smart_status": {"passed": True, "nvme": {"value": 0}},
        "temperature": {"current": 34},
        "spare_available": {"current_percent": 100, "threshold_percent": 99},
        "endurance_used": {"current_percent": 4},
        "power_cycle_count": 476,
        "power_on_time": {"hours": 4415},
        "nvme_smart_health_information_log": {
            "critical_warning": 0, "temperature": 34, "available_spare": 100,
            "available_spare_threshold": 99, "percentage_used": 4,
            "data_units_read": 397523313, "data_units_written": 234222283,
            "host_reads": 7167634640, "host_writes": 4381650268,
            "controller_busy_time": 0, "power_cycles": 476, "power_on_hours": 4415,
            "unsafe_shutdowns": 49, "media_errors": 0, "num_err_log_entries": 0},
    }


FIXTURES["nvme-no-selftest.json"] = nvme_doc("APPLE SSD AP0512Q", "DEMO-0000-0011")


def main():
    for name, d in FIXTURES.items():
        path = os.path.join(HERE, name)
        with open(path, "w") as fh:
            json.dump(d, fh, indent=1)
        print("wrote %s" % name)


if __name__ == "__main__":
    main()
