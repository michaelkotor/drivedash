"""Turn collected SMART data into graded indicators, statuses and scores.

The normalized percentage reproduces DriveDx's own arithmetic:

    pct = (current - threshold) / (100 - threshold)

Verified against DriveDx's display: Composite Temperature current 67 / threshold 30 -> 53%;
Life Percentage Used current 96 / threshold 0 -> 96%.

Python 3.9 compatible.
"""

from . import catalog as C

NVME_CRITICAL_TEMP = 70  # the temperature the synthesized threshold is anchored to
HDD_SERVICE_LIFE_HOURS = 45000


def _normalized_ceiling(current):
    """The maximum a normalized SMART value can reach, which is not always 100.

    Most vendors scale normalized values 0-100, but Western Digital and Samsung commonly
    use 200, and a few attributes use 253. Assuming 100 makes a healthy WD drive report
    percentages like 200% and 304%, so the ceiling is inferred from the value itself.
    """
    if current is None or current <= 100:
        return 100
    if current <= 200:
        return 200
    return 253


def _pct(current, threshold, ceiling=None):
    if current is None:
        return None
    t = threshold or 0
    top = ceiling or _normalized_ceiling(current)
    if t >= top:
        return 0
    return _clamp(int(round((current - t) / float(top - t) * 100)))


def _clamp(n, lo=0, hi=100):
    return max(lo, min(hi, n))


# --------------------------------------------------------------------------- NVMe

def _nvme_indicators(doc):
    log = doc.get("nvme_smart_health_information_log") or {}
    ctx = {
        "spare_threshold": log.get("available_spare_threshold"),
        "power_cycles": log.get("power_cycles"),
    }
    out = []
    for p in C.NVME_PARAMS:
        if p.nvme_field not in log:
            continue  # 16/17 are absent on many drives; omit rather than show a false zero
        raw = log.get(p.nvme_field)
        if raw is None:
            continue

        if p.synth == "temp":
            current = 100 - raw
            threshold = 100 - NVME_CRITICAL_TEMP
        elif p.synth == "life":
            current = _clamp(100 - raw)
            threshold = 0
        elif p.synth == "spare":
            current = raw
            threshold = log.get("available_spare_threshold") or 0
        else:
            current = 100
            threshold = 0

        band = p.band_of(raw, ctx)
        out.append(_indicator(p, raw, current, current, threshold, band, ctx))
    return out


# --------------------------------------------------------------------------- ATA

def _ata_grading_value(attr_id, entry, doc):
    """The number the bands are applied to, which is not always raw.value."""
    raw = (entry.get("raw") or {})
    rv = raw.get("value")
    if attr_id in (194, 190):
        t = (doc.get("temperature") or {}).get("current")
        if t is not None:
            return t
        # Raw often packs Min/Max; the low byte is the current reading.
        return rv & 0xFF if isinstance(rv, int) else rv
    if attr_id in (231, 177, 22):
        # Percentage-style attributes: the normalized value is the meaningful figure.
        return entry.get("value")
    return rv


def _ata_indicators(doc, kind="ata-hdd"):
    table = (doc.get("ata_smart_attributes") or {}).get("table") or []
    out = []
    seen = set()
    by_id = dict((e.get("id"), e) for e in table if e.get("id") is not None)

    # Catalogued parameters first, in catalogue order.
    for p in C.ATA_PARAMS:
        if kind not in p.kind_scope:
            # Out of scope for this kind of drive: an SSD has no spindle to retry or heads
            # to park, so our bands for those do not apply to it. Deliberately not added to
            # `seen`, so if the drive reports the attribute anyway it still falls through to
            # the uncatalogued pass below and is shown ungraded rather than hidden.
            continue
        entry = by_id.get(p.id)
        if not entry:
            continue
        seen.add(p.id)
        value = _ata_grading_value(p.id, entry, doc)
        current = entry.get("value")
        worst = entry.get("worst")
        thresh = entry.get("thresh")
        band = C.INFO if p.id in C.NEVER_GRADED_ATA else p.band_of(value, None)
        ind = _indicator(p, value, current, worst, thresh, band, None,
                         flags=entry.get("flags"), raw_string=(entry.get("raw") or {}).get("string"))
        out.append(ind)

    # Anything the drive reports that the catalogue does not describe still gets shown --
    # never silently dropped -- but is explicitly marked as ungraded.
    for entry in table:
        aid = entry.get("id")
        if aid in seen or aid is None:
            continue
        out.append(_uncatalogued(entry))
    return out


def _uncatalogued(entry):
    raw = entry.get("raw") or {}
    flags = entry.get("flags") or {}
    current, thresh = entry.get("value"), entry.get("thresh")
    status = C.OK
    if current is not None and thresh and current <= thresh:
        status = C.FAILED
    return {
        "id": entry.get("id"),
        "key": "ata.%s" % entry.get("id"),
        "label": (entry.get("name") or "Unknown").replace("_", " "),
        "indicator_type": "pre-fail" if flags.get("prefailure") else "life-span",
        "collection": "online" if flags.get("updated_online") else "offline",
        "raw": raw.get("value"),
        "raw_display": raw.get("string") or str(raw.get("value")),
        "current": current, "worst": entry.get("worst"), "threshold": thresh,
        "pct": _pct(current, thresh) if thresh else None,
        "value_mode": "normalized" if thresh else "none",
        "limit": None, "limit_label": None, "headroom_pct": None,
        "band": C.INFO, "status": status, "in_catalog": False,
        "description": ("This attribute is not in DriveDash's catalogue, so it has no reference "
                        "ranges. It is shown with the drive's own normalized value and threshold "
                        "so nothing the drive reports is hidden from you."),
        "bands": [],
    }


# --------------------------------------------------------------------------- shared

def _value_presentation(p, raw, threshold, ctx):
    """Decide what the value column should actually say.

    A drive's normalized value/worst/threshold triple only carries information when the
    threshold is nonzero -- that is the drive saying "I will declare failure here". For pure
    counters vendors park the normalized value at a constant (200 on WD, 100 elsewhere) and
    never update it, so displaying 200/200/0 next to a raw count of 510 is three numbers of
    noise. In that case show the value's position against our own reference ranges instead,
    which is the context the reader actually needs. The raw triple stays in the expanded
    detail so nothing the drive reports is lost.
    """
    none = {"value_mode": "none", "limit": None, "limit_label": None,
            "headroom_pct": None, "lower_better": True}

    bands = p.resolve_bands(ctx)
    green = None
    if bands is not C.INFORMATIONAL and bands:
        for b in bands:
            if b.level == C.GREEN:
                green = b
                break

    if green is None or raw is None or not isinstance(raw, (int, float)):
        # No bands to position against. The normalized triple is still worth showing if the
        # drive publishes a live threshold; otherwise there is nothing meaningful to say.
        if threshold:
            return {"value_mode": "normalized", "limit": None, "limit_label": None,
                    "headroom_pct": None, "lower_better": True}
        return none

    lower_better = green.lo is None

    if threshold:
        return {"value_mode": "normalized", "limit": None, "limit_label": None,
                "headroom_pct": None, "lower_better": lower_better}

    limit = green.hi if lower_better else green.lo
    label = "Green below" if lower_better else "Green from"

    if p.no_bar or not limit:
        # Some parameters have no meaningful zero to measure headroom from -- temperature
        # being the obvious one, where a drive at 33 C is not "27% healthy". The range text
        # is still useful; the percentage is not, so it is left off and the bar just carries
        # the band colour.
        head = None
    elif lower_better:
        head = _clamp(int(round((limit - raw) / float(limit) * 100)))
    else:
        head = _clamp(int(round(raw / float(limit) * 100)))

    return {"value_mode": "range", "limit": limit, "limit_label": label,
            "headroom_pct": head, "lower_better": lower_better}


def _indicator(p, raw, current, worst, threshold, band, ctx, flags=None, raw_string=None):
    status = C.BAND_TO_STATUS.get(band, C.OK)

    # Past the drive's own threshold is the drive declaring failure, which outranks our bands.
    if current is not None and threshold and current <= threshold:
        status = C.FAILED

    # Age, wear and interface quality describe a drive that has worked hard or is badly
    # cabled -- not one that is failing. They are ceilinged so they cannot condemn it.
    if p.cap and C.STATUS_RANK[status] > C.STATUS_RANK[p.cap]:
        status = p.cap

    itype, coll = p.indicator_type, p.collection
    if flags:  # the drive's real flags beat the catalogue's assumption
        itype = "pre-fail" if flags.get("prefailure") else "life-span"
        coll = "online" if flags.get("updated_online") else "offline"

    display = raw_string if (raw_string and not p.humanize) else p.display_raw(raw)
    pres = _value_presentation(p, raw, threshold, ctx)

    # The bar tracks whatever the value column is showing, so the two never disagree.
    if pres["value_mode"] == "none" or p.no_bar:
        pct = None
    elif p.unit == "%" and isinstance(raw, (int, float)):
        # The value is already a percentage. Re-normalizing it against the drive's own
        # threshold distorts it -- 18% of SSD life left would render as 9% against a
        # threshold of 10 -- so it is used directly whichever mode the column is in.
        pct = _clamp(int(round(100 - raw))) if pres["lower_better"] else _clamp(int(round(raw)))
    elif pres["value_mode"] == "normalized":
        pct = _pct(current, threshold)
    else:
        pct = pres["headroom_pct"]

    out = {
        "id": p.id,
        "key": p.key,
        "label": p.label,
        "indicator_type": itype,
        "collection": coll,
        "raw": raw,
        "raw_display": display,
        "current": current,
        "worst": worst,
        "threshold": threshold,
        "pct": pct,
        "band": band,
        "status": status,
        "in_catalog": True,
        "description": p.description,
        "bands": p.band_text(ctx),
    }
    out.update(pres)
    return out


def _bad_sectors(indicators, kind):
    if kind != "ata-hdd" and kind != "ata-ssd":
        return None
    found = dict((i["id"], i) for i in indicators if i["key"].startswith("ata."))
    vals = {}
    for aid, name in ((5, "reallocated"), (197, "pending"), (198, "offline")):
        ind = found.get(aid)
        vals[name] = ind["raw"] if ind and isinstance(ind["raw"], int) else None
    known = [v for v in vals.values() if v is not None]
    if not known:
        return None
    vals["total"] = sum(known)
    return vals


def _secondary_gauge(kind, doc, indicators):
    if kind == "nvme":
        log = doc.get("nvme_smart_health_information_log") or {}
        used = log.get("percentage_used")
        if used is None:
            return None
        return {"label": "Lifetime left", "pct": _clamp(100 - used),
                "explain": ("The drive's own estimate of remaining write endurance: 100 minus "
                            "Life Percentage Used (%d%%)." % used)}
    if kind == "ata-ssd":
        for aid in (231, 177):
            ind = next((i for i in indicators if i["id"] == aid and i["in_catalog"]), None)
            if ind and ind["raw"] is not None:
                return {"label": "Lifetime left", "pct": _clamp(int(ind["raw"])),
                        "explain": "From SMART attribute %d (%s)." % (aid, ind["label"])}
        return None
    # Spinning disks have no endurance counter. Age is not a health prediction, and the
    # label says so: a old drive with clean counters is fine.
    poh = next((i for i in indicators if i["id"] == 9 and i["in_catalog"]), None)
    if not poh or not isinstance(poh["raw"], int):
        return None
    pct = _clamp(int(round(poh["raw"] / float(HDD_SERVICE_LIFE_HOURS) * 100)))
    return {"label": "Service life used", "pct": pct,
            "explain": ("%s power-on hours against a %s-hour reference. This is an age "
                        "indicator, not a failure prediction - an old drive with clean counters "
                        "is in good shape." % ("{:,}".format(poh["raw"]),
                                               "{:,}".format(HDD_SERVICE_LIFE_HOURS)))}


TEST_TYPES = (
    ("short", "Short", "-t short",
     "A quick electrical and mechanical check plus a scan of a small portion of the surface. "
     "It confirms the drive is broadly functional, but it does not read the whole disk -- a "
     "clean short test says very little about the state of the media."),
    ("conveyance", "Conveyance", "-t conveyance",
     "Looks for damage caused by shipping and handling. Worth running once on a drive that "
     "has just arrived in the post, and rarely useful otherwise."),
    ("extended", "Extended", "-t long",
     "Reads every sector on the drive. This is the strongest read-only check available -- the "
     "drive testing its own media end to end, using firmware that sees the raw surface. It "
     "takes hours, but it runs inside the drive: you can unplug it and the test resumes."),
)


def _duration(minutes):
    if not minutes:
        return None
    if minutes < 60:
        return "%d min" % minutes
    h, m = divmod(int(minutes), 60)
    return "%dh %dm" % (h, m) if m else "%dh" % h


def _selftests(doc, kind, poh, dev, dtype):
    """Everything the drive says about testing itself.

    Reports what the drive supports, how long each test takes, what it has already run, and
    the command to start one by hand. Actually issuing the command lives in selftest.py --
    this module only reads.
    """
    out = {
        "supported": False, "unsupported_reason": None, "types": [],
        "status": None, "count": 0, "error_count": 0, "log": [],
        "last": None, "last_extended": None, "coverage_note": None, "commands": [],
        "summary": None,
    }

    if kind == "nvme":
        cmds = doc.get("nvme_optional_admin_commands") or {}
        if not cmds.get("self_test"):
            out["unsupported_reason"] = (
                "This drive does not implement the NVMe device self-test command, so it cannot "
                "test itself on request. Apple's built-in SSDs are in this category. Its health "
                "counters above are still fully reported.")
            return out
        out["supported"] = True
        log = doc.get("nvme_self_test_log") or {}
        for e in (log.get("table") or []):
            out["log"].append({
                "type": (e.get("self_test_operation") or {}).get("string"),
                "status": (e.get("self_test_result") or {}).get("string"),
                "passed": (e.get("self_test_result") or {}).get("value") == 0,
                "hours": e.get("power_on_hours"), "hours_ago": None, "lba": e.get("lba"),
            })
        out["count"] = len(out["log"])
    else:
        data = doc.get("ata_smart_data") or {}
        caps = data.get("capabilities") or {}
        st = data.get("self_test") or {}
        if not caps.get("self_tests_supported"):
            out["unsupported_reason"] = (
                "This drive reports that it does not support SMART self-tests. Some USB "
                "enclosures also hide this capability even when the drive itself has it.")
            return out

        out["supported"] = True
        polling = st.get("polling_minutes") or {}
        for key, name, flag, desc in TEST_TYPES:
            if key == "conveyance" and not caps.get("conveyance_self_test_supported"):
                continue
            mins = polling.get(key)
            out["types"].append({"key": key, "name": name, "minutes": mins,
                                 "duration": _duration(mins), "description": desc,
                                 "command": _cmd(dev, dtype, flag)})

        status = st.get("status") or {}
        remaining = status.get("remaining_percent")
        running = remaining is not None
        out["status"] = {
            "string": status.get("string"),
            "passed": status.get("passed"),
            "running": running,
            "remaining_percent": remaining,
            "progress_percent": (100 - remaining) if running else None,
            "eta_minutes": None,
            "band": None, "explanation": None, "verdict": None,
        }
        if running:
            # smartctl does not report which test type is currently running, so the ETA is
            # anchored to the extended test's duration -- the only one long enough for an ETA
            # to matter; short and conveyance tests finish in a couple of minutes regardless.
            ext_minutes = polling.get("extended")
            if ext_minutes:
                out["status"]["eta_minutes"] = int(round(ext_minutes * remaining / 100.0))
        else:
            r = C.selftest_result(status.get("value"), status.get("string"))
            out["status"]["band"] = r.band
            out["status"]["explanation"] = r.explanation
            out["status"]["verdict"] = r.verdict

        std = (doc.get("ata_smart_self_test_log") or {}).get("standard") or {}
        out["count"] = std.get("count") or 0
        out["error_count"] = std.get("error_count_total") or 0
        for e in (std.get("table") or []):
            hours = e.get("lifetime_hours")
            estatus = e.get("status") or {}
            r = C.selftest_result(estatus.get("value"), estatus.get("string"))
            out["log"].append({
                "type": (e.get("type") or {}).get("string"),
                "status": estatus.get("string"),
                "passed": estatus.get("passed"),
                "hours": hours,
                "hours_ago": (poh - hours) if (poh is not None and hours is not None) else None,
                "lba": (e.get("lba_first_failure")),
                "band": r.band,
                "explanation": r.explanation,
                "verdict": r.verdict,
            })

    if out["log"]:
        out["last"] = out["log"][0]
        for e in out["log"]:
            if e["type"] and "xtended" in e["type"]:
                out["last_extended"] = e
                break

    # The coverage gap that matters: short tests do not read the whole surface, so a drive
    # can have a long clean test history and still never have had its media verified.
    if out["supported"]:
        if out["last_extended"]:
            ago = out["last_extended"]["hours_ago"]
            out["coverage_note"] = (
                "The whole surface was last read %s."
                % ("%s power-on hours ago" % "{:,}".format(ago) if ago else "in the most recent test"))
        elif out["log"]:
            out["coverage_note"] = (
                "No extended test has ever been run on this drive. Short tests check the "
                "electronics and a small sample of the surface only, so most of the media has "
                "never actually been read and verified.")
        else:
            out["coverage_note"] = (
                "This drive has never run a self-test. An extended test is the strongest "
                "read-only check available and needs no special software.")

        # The short answer the ticket asks for: a running test outranks everything, a bad
        # result outranks a coverage gap, and a clean result must not oversell itself when
        # the surface has never actually been fully read.
        stt = out["status"]
        if stt and stt["running"]:
            out["summary"] = ("A self-test is running (%d%% complete). Check back for the "
                              "result." % stt["progress_percent"])
        elif stt and stt["band"] and stt["band"] != C.GREEN:
            out["summary"] = stt["verdict"]
        elif not out["last_extended"] and out["coverage_note"]:
            out["summary"] = out["coverage_note"]
        elif stt and stt["verdict"]:
            out["summary"] = stt["verdict"]
        else:
            out["summary"] = out["coverage_note"]

    return out


def _cmd(dev, dtype, flag):
    d = ("-d %s " % dtype) if dtype else ""
    return "sudo smartctl %s%s %s" % (d, flag, dev)


def _error_log(doc, kind):
    if kind == "nvme":
        log = doc.get("nvme_smart_health_information_log") or {}
        n = log.get("num_err_log_entries") or 0
        return {"count": n, "entries": []}
    summary = (doc.get("ata_smart_error_log") or {}).get("summary") or {}
    entries = []
    for e in (summary.get("table") or []):
        entries.append({
            "n": e.get("error_number"),
            "hours": e.get("lifetime_hours"),
            "message": (e.get("error_description") or ""),
        })
    return {"count": summary.get("count") or 0, "entries": entries}


def _findings(indicators, drive):
    out = []
    for i in indicators:
        if i["status"] in (C.WARNING, C.FAILING, C.FAILED):
            note = ""
            for b in i["bands"]:
                if b["level"] == i["band"]:
                    note = b["note"]
                    break
            out.append({"level": i["status"], "title": i["label"],
                        "detail": note or i["description"][:160]})
    st = drive.get("_selftests")
    if st:
        for e in st.get("log", []):
            if e.get("passed") is False:
                out.append({"level": C.FAILING, "title": "Self-test failed",
                            "detail": "%s at power-on hour %s: %s"
                                      % (e.get("type"), e.get("hours"), e.get("status"))})
                break
        if st.get("supported") and not st.get("last_extended"):
            out.append({"level": "INFO", "title": "Surface never fully verified",
                        "detail": st.get("coverage_note") or ""})
    if drive.get("smart_reason"):
        out.append({"level": "INFO", "title": "SMART data unavailable",
                    "detail": drive["smart_reason"]})
    order = {C.FAILED: 0, C.FAILING: 1, C.WARNING: 2, "INFO": 3}
    out.sort(key=lambda f: order.get(f["level"], 9))
    return out


def analyze(drive):
    """Collected drive dict -> the full payload the UI consumes."""
    doc = drive.get("raw")
    result = {
        "id": drive["id"], "dev": drive["dev"], "model": drive["model"],
        "serial": drive.get("serial"), "firmware": drive.get("firmware"),
        "capacity_bytes": drive.get("capacity_bytes"), "bus": drive.get("bus"),
        "internal": drive.get("internal"), "kind": drive.get("kind"),
        "rotation_rate": drive.get("rotation_rate"), "form_factor": drive.get("form_factor"),
        "sata_version": drive.get("sata_version"),
        "interface_speed": drive.get("interface_speed"),
        "smart_available": drive.get("smart_available", False),
        "smart_reason": drive.get("smart_reason"),
        "power_state": drive.get("power_state", "active"),
        "transport": drive.get("dtype"),
        "temp_history": drive.get("temp_history"),
        "indicators": [], "bad_sectors": None, "selftests": None,
        "error_log": {"count": 0, "entries": []},
        "health_score": None, "secondary_gauge": None,
        "status": C.UNKNOWN, "findings": [],
    }

    if not drive.get("smart_available") or not doc:
        result["findings"] = _findings([], drive)
        return result

    kind = drive["kind"]
    indicators = _nvme_indicators(doc) if kind == "nvme" else _ata_indicators(doc, kind)
    result["indicators"] = indicators
    result["bad_sectors"] = _bad_sectors(indicators, kind)

    poh = None
    for i in indicators:
        if i["id"] in (9, 12) and i["in_catalog"] and isinstance(i["raw"], int):
            if (kind == "nvme" and i["key"] == "nvme.12") or (kind != "nvme" and i["key"] == "ata.9"):
                poh = i["raw"]
    result["selftests"] = _selftests(doc, kind, poh, drive["dev"], drive.get("dtype"))
    result["error_log"] = _error_log(doc, kind)
    result["secondary_gauge"] = _secondary_gauge(kind, doc, indicators)
    result["temperature_c"] = (doc.get("temperature") or {}).get("current")

    graded = [i for i in indicators if i["in_catalog"] and i["band"] != C.INFO]
    bad = sum(1 for i in graded if i["status"] in (C.FAILING, C.FAILED))
    warn = sum(1 for i in graded if i["status"] == C.WARNING)
    result["health_score"] = _clamp(100 - (40 * bad + 12 * warn))
    result["score_explain"] = ("100 - (40 x %d failing + 12 x %d warning). Informational "
                               "parameters never affect the score." % (bad, warn))

    status = C.OK
    for i in indicators:
        if C.STATUS_RANK[i["status"]] > C.STATUS_RANK[status]:
            status = i["status"]

    # The drive's own overall verdict outranks everything.
    if (doc.get("smart_status") or {}).get("passed") is False:
        status = C.FAILED

    # Unreadable or retired sectors force a failing verdict regardless of score arithmetic.
    if any(i["id"] in C.BAD_SECTOR_IDS and i["band"] == C.RED and i["key"].startswith("ata.")
           for i in indicators):
        if C.STATUS_RANK[status] < C.STATUS_RANK[C.FAILING]:
            status = C.FAILING

    result["status"] = status
    drive["_selftests"] = result["selftests"]
    result["findings"] = _findings(indicators, drive)
    return result
