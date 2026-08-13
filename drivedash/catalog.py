"""The parameter catalogue.

Every drive parameter DriveDash can display is one declarative entry here: its label, a
plain-language description, and explicit green/yellow/red reference ranges. Descriptions and
bands are *data*, not code branches, so the UI can render the ranges beside the value rather
than merely coloring it.

Some parameters genuinely have no defensible threshold -- vendor-encoded composites, pure
counters. Those get bands=INFORMATIONAL and say so, rather than carrying an invented cutoff.

Python 3.9 compatible: no match statements, no PEP 604 unions.
"""

from collections import namedtuple

# lo is inclusive, hi is exclusive, None means unbounded on that side.
Band = namedtuple("Band", "level lo hi note")

INFORMATIONAL = "informational"

GREEN, YELLOW, RED, INFO = "green", "yellow", "red", "info"

# Rank for combining: worse wins.
BAND_RANK = {INFO: 0, GREEN: 1, YELLOW: 2, RED: 3}

# DriveDx-style status names.
OK, WARNING, FAILING, FAILED, UNKNOWN = "OK", "WARNING", "FAILING", "FAILED", "UNKNOWN"
STATUS_RANK = {UNKNOWN: -1, OK: 0, WARNING: 1, FAILING: 2, FAILED: 3}

BAND_TO_STATUS = {INFO: OK, GREEN: OK, YELLOW: WARNING, RED: FAILING}


# --------------------------------------------------------------------------- formatting

def _fmt_num(n):
    # Drives are not obliged to be sensible. smartctl's schema says raw values are integers,
    # but a hand-written fixture or an unusual firmware can put anything here, and a display
    # helper is no place to raise.
    if not isinstance(n, (int, float)) or isinstance(n, bool):
        return str(n)
    if isinstance(n, float) and n != int(n):
        return "%.1f" % n
    return "{:,}".format(int(n))


def format_band(band, unit=""):
    """Render one band as human-readable range text, e.g. 'yellow: 1-50 count'."""
    u = (" " + unit) if unit else ""
    lo, hi = band.lo, band.hi
    if lo is None and hi is None:
        return "any"
    if lo is None:
        return "< %s%s" % (_fmt_num(hi), u)
    if hi is None:
        return ">= %s%s" % (_fmt_num(lo), u)
    if hi - lo == 1:
        return "%s%s" % (_fmt_num(lo), u)
    return "%s-%s%s" % (_fmt_num(lo), _fmt_num(hi - 1), u)


def band_for(bands, value):
    """Which band does value fall in? Returns a level string.

    A value that is not a number cannot be placed on a scale, so it is reported as
    informational rather than compared -- comparing a str to an int would raise, and one odd
    attribute should never be able to take down the display.
    """
    if bands is INFORMATIONAL or not bands or value is None:
        return INFO
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return INFO
    for b in bands:
        lo_ok = b.lo is None or value >= b.lo
        hi_ok = b.hi is None or value < b.hi
        if lo_ok and hi_ok:
            return b.level
    return INFO


# --------------------------------------------------------------------------- humanizers

def h_hours(v):
    return "%s hours" % _fmt_num(v)


def h_minutes(v):
    return "%s minutes" % _fmt_num(v)


def h_celsius(v):
    return "%s C" % _fmt_num(v)


def h_percent(v):
    return "%s%%" % _fmt_num(v)


def h_data_units(v):
    """NVMe data units are 512,000 bytes each."""
    return _bytes(v * 512000)


def h_lba512(v):
    return _bytes(v * 512)


def _bytes(n):
    for unit, div in (("PB", 1000 ** 5), ("TB", 1000 ** 4), ("GB", 1000 ** 3), ("MB", 1000 ** 2)):
        if n >= div:
            return "%.1f %s" % (n / float(div), unit)
    return "%s bytes" % _fmt_num(n)


def h_critical_warning(v):
    bits = decode_critical_warning(v)
    return ", ".join(bits) if bits else "none"


NVME_CRITICAL_WARNING_BITS = (
    (0x01, "spare capacity below threshold"),
    (0x02, "temperature outside safe range"),
    (0x04, "NVM subsystem reliability degraded"),
    (0x08, "media placed in read-only mode"),
    (0x10, "volatile memory backup failed"),
    (0x20, "persistent memory region unreliable"),
)


def decode_critical_warning(v):
    if not v:
        return []
    return [name for mask, name in NVME_CRITICAL_WARNING_BITS if v & mask]


# --------------------------------------------------------------------------- Param

class Param(object):
    """One displayable parameter.

    bands may be a list of Band, INFORMATIONAL, or a callable(ctx) -> list of Band for
    parameters whose ranges depend on drive-reported values (e.g. Available Spare, whose
    thresholds come from the drive itself).
    """

    def __init__(self, id, key, label, kind_scope, description,
                 bands=INFORMATIONAL, unit="", indicator_type="life-span",
                 collection="online", humanize=None, nvme_field=None, synth="counter",
                 cap=None, no_bar=False):
        self.id = id
        self.key = key
        self.label = label
        self.kind_scope = kind_scope
        self.description = description
        self.bands = bands
        self.unit = unit
        self.indicator_type = indicator_type
        self.collection = collection
        self.humanize = humanize
        self.nvme_field = nvme_field
        self.synth = synth
        # Ceiling on the status this parameter may produce. Used for measures of age, wear
        # and interface quality: they describe a drive that has worked hard or is badly
        # cabled, neither of which is the drive failing. Without this an old-but-clean
        # drive would be condemned purely for having been switched on for a long time.
        self.cap = cap
        # True when the parameter has no meaningful zero point, so a "headroom" percentage
        # would mislead. Temperature is the case that matters: 33 C is healthy, but measured
        # as headroom below a 45 C limit it renders as a 27% bar, which reads as alarming.
        self.no_bar = no_bar

    def resolve_bands(self, ctx=None):
        if callable(self.bands):
            return self.bands(ctx or {})
        return self.bands

    def band_of(self, value, ctx=None):
        return band_for(self.resolve_bands(ctx), value)

    def band_text(self, ctx=None):
        """List of {level, range, note} for the UI's reference-range display."""
        bands = self.resolve_bands(ctx)
        if bands is INFORMATIONAL or not bands:
            return []
        return [{"level": b.level, "range": format_band(b, self.unit), "note": b.note}
                for b in bands]

    def display_raw(self, value):
        if value is None:
            return "-"
        base = _fmt_num(value)
        # Humanizers do arithmetic (bytes, hours, temperatures); only feed them numbers.
        if self.humanize and isinstance(value, (int, float)) and not isinstance(value, bool):
            extra = self.humanize(value)
            if extra != base:
                return "%s (%s)" % (base, extra)
        return base


NO_THRESHOLD = ("This is a running total, not a health measure. There is no value at which it "
                "becomes bad, so DriveDash reports it without a range rather than inventing one.")

VENDOR_ENCODED = ("Vendor-encoded: manufacturers pack several counters into this single number, "
                  "so a healthy drive can report millions here and values cannot be compared "
                  "between brands. Shown for reference, never graded.")

FLASH = ("nvme", "ata-ssd")
SPIN = ("ata-hdd",)
ATA = ("ata-hdd", "ata-ssd")
ALL = ("nvme", "ata-ssd", "ata-hdd")


# --------------------------------------------------------------------------- NVMe

def _spare_bands(ctx):
    """Bands anchored to the drive's own published spare threshold.

    Spare is capped at 100, so the green band has to start at or below 100 -- a drive
    reporting a threshold of 99 must still be able to reach green at 100.
    """
    t = ctx.get("spare_threshold")
    if t is None:
        t = 10
    warn_top = min(t + 10, 100)
    bands = [Band(RED, None, t, "Below the drive's own spare threshold - replace it")]
    if warn_top > t:
        bands.append(Band(YELLOW, t, warn_top, "Close to the drive's spare threshold"))
    bands.append(Band(GREEN, warn_top, None, "Healthy reserve of spare blocks"))
    return bands


def _unsafe_shutdown_bands(ctx):
    """Judged as a share of power cycles, with an absolute floor.

    Unclean shutdowns risk data that was in flight; they do not wear the drive. Sleep/wake
    and forced restarts make a modest count normal, so the bar is deliberately high and
    needs both a large share and a meaningful absolute count before it says anything.
    """
    cycles = ctx.get("power_cycles") or 0
    cut = max(50, int(cycles * 0.25))
    return [Band(GREEN, None, cut, "A normal share of power-downs were unclean"),
            Band(YELLOW, cut, None,
                 "Most power-downs were unclean - check power and cabling, and note this "
                 "risks in-flight data rather than damaging the drive")]


NVME_PARAMS = [
    Param(1, "nvme.1", "Critical Warning", ("nvme",), nvme_field="critical_warning",
          indicator_type="pre-fail", humanize=h_critical_warning, synth="counter",
          description=("The drive's own emergency flags. Any bit set here means the controller "
                       "has declared a specific problem: spare capacity exhausted, temperature "
                       "out of range, degraded reliability, media forced read-only, backup power "
                       "failure, or an unreliable persistent memory region. This is the drive "
                       "telling you directly that something is wrong."),
          bands=[Band(GREEN, None, 1, "No warning flags set"),
                 Band(RED, 1, None, "The controller has raised a critical warning")]),

    Param(2, "nvme.2", "Composite Temperature", ("nvme",), nvme_field="temperature",
          unit="C", humanize=h_celsius, synth="temp",
          description=("The controller's overall temperature reading. Flash tolerates far more "
                       "heat than a spinning disk, so the limits here are much higher than an "
                       "HDD's. Sustained operation near the top of the range causes the drive to "
                       "throttle rather than fail outright."),
          bands=[Band(GREEN, None, 60, "Normal operating temperature"),
                 Band(YELLOW, 60, 70, "Warm - expect thermal throttling under load"),
                 Band(RED, 70, None, "At or past the drive's critical temperature")]),

    Param(3, "nvme.3", "Available Spare", ("nvme",), nvme_field="available_spare",
          unit="%", indicator_type="pre-fail", humanize=h_percent, synth="spare",
          description=("The percentage of the drive's reserve blocks still available to replace "
                       "worn or failed ones. It starts at 100% and falls as the drive retires "
                       "blocks. The drive publishes its own threshold; dropping below that is the "
                       "controller declaring it is running out of replacements."),
          bands=_spare_bands),

    Param(4, "nvme.4", "Available Spare Threshold", ("nvme",),
          nvme_field="available_spare_threshold", unit="%", humanize=h_percent,
          description=("The level at which the drive will raise a critical warning about its "
                       "spare pool. This is a fixed property the manufacturer sets, not a "
                       "measurement, so it has no range of its own - it is the reference point "
                       "for Available Spare above.")),

    Param(5, "nvme.5", "Life Percentage Used", ("nvme",), nvme_field="percentage_used",
          unit="%", indicator_type="pre-fail", humanize=h_percent, synth="life",
          description=("The vendor's estimate of how much of the drive's rated write endurance "
                       "has been consumed, counting up from 0. It is allowed to exceed 100: that "
                       "means the drive has passed the write volume it was warranted for, not "
                       "that it has failed. Drives routinely run well past 100% in practice."),
          bands=[Band(GREEN, None, 80, "Well within rated endurance"),
                 Band(YELLOW, 80, 100, "Approaching the rated write limit - plan replacement"),
                 Band(RED, 100, None, "Past rated endurance; retention is no longer warranted")]),

    Param(6, "nvme.6", "Data Units Read", ("nvme",), nvme_field="data_units_read",
          humanize=h_data_units, description=("Total data read over the drive's life, counted in "
                                              "512,000-byte units. " + NO_THRESHOLD)),

    Param(7, "nvme.7", "Data Units Written", ("nvme",), nvme_field="data_units_written",
          humanize=h_data_units,
          description=("Total data written over the drive's life, counted in 512,000-byte units. "
                       "This is what drives the Life Percentage Used figure. " + NO_THRESHOLD)),

    Param(8, "nvme.8", "Host Read Commands", ("nvme",), nvme_field="host_reads",
          description="Number of read commands the host has issued. " + NO_THRESHOLD),

    Param(9, "nvme.9", "Host Write Commands", ("nvme",), nvme_field="host_writes",
          description="Number of write commands the host has issued. " + NO_THRESHOLD),

    Param(10, "nvme.10", "Controller Busy Time", ("nvme",), nvme_field="controller_busy_time",
          humanize=h_minutes,
          description=("Total time the controller spent servicing I/O, in minutes. A measure of "
                       "how hard the drive has worked, not of its condition. " + NO_THRESHOLD)),

    Param(11, "nvme.11", "Power Cycles", ("nvme",), nvme_field="power_cycles",
          description=("How many times the drive has been powered on. Flash is not meaningfully "
                       "worn by power cycling. " + NO_THRESHOLD)),

    Param(12, "nvme.12", "Power On Hours", ("nvme",), nvme_field="power_on_hours",
          unit="h", humanize=h_hours, cap=WARNING,
          description=("Total hours the drive has been powered. For flash this matters far less "
                       "than data written - an SSD that has been on for years but barely written "
                       "to is in good shape. Treat a high figure as context, not a fault."),
          bands=[Band(GREEN, None, 20000, "Normal service life"),
                 Band(YELLOW, 20000, 40000, "Long service - worth watching alongside endurance"),
                 Band(RED, 40000, None, "Very long service life")]),

    Param(13, "nvme.13", "Unsafe Shutdowns", ("nvme",), nvme_field="unsafe_shutdowns",
          description=("Times the drive lost power without being told to shut down first. This "
                       "risks in-flight data, but does not damage the drive. Judged against the "
                       "power cycle count, since a handful out of thousands is unremarkable "
                       "while most-of-them signals a power or cabling problem."),
          bands=_unsafe_shutdown_bands),

    Param(14, "nvme.14", "Media and Data Integrity Errors", ("nvme",), nvme_field="media_errors",
          indicator_type="pre-fail",
          description=("Unrecoverable data integrity failures: reads the controller could not "
                       "correct even with its error-correcting codes. Unlike most counters here, "
                       "any value above zero means real data was at risk."),
          bands=[Band(GREEN, None, 1, "No uncorrectable errors"),
                 Band(RED, 1, None, "Data could not be recovered - back up and replace")]),

    Param(15, "nvme.15", "Error Information Log Entries", ("nvme",),
          nvme_field="num_err_log_entries",
          description=("How many entries the controller has written to its internal error log "
                       "over the drive's life. Entries include transient and recovered conditions, "
                       "so a nonzero count is worth reading but is not itself a failure."),
          bands=[Band(GREEN, None, 1, "No logged errors"),
                 Band(YELLOW, 1, None, "The controller has logged errors - review the log")]),

    Param(16, "nvme.16", "Warning Composite Temperature Time", ("nvme",),
          nvme_field="warning_temp_time", unit="min", humanize=h_minutes,
          description=("Total minutes spent above the drive's warning temperature. Any "
                       "accumulation means the drive has been running hot enough to throttle, "
                       "which usually points to airflow rather than a drive fault."),
          bands=[Band(GREEN, None, 1, "Never exceeded the warning temperature"),
                 Band(YELLOW, 1, None, "Has run above the warning temperature - check cooling")]),

    Param(17, "nvme.17", "Critical Composite Temperature Time", ("nvme",),
          nvme_field="critical_comp_time", unit="min", humanize=h_minutes,
          description=("Total minutes spent above the drive's critical temperature. At this point "
                       "the drive is at risk of shutting down to protect itself, and sustained "
                       "exposure shortens its life."),
          bands=[Band(GREEN, None, 1, "Never exceeded the critical temperature"),
                 Band(RED, 1, None, "Has run above the critical temperature")]),
]


# --------------------------------------------------------------------------- ATA

ATA_PARAMS = [
    # --- media damage -------------------------------------------------------
    Param(5, "ata.5", "Reallocated Sectors Count", ATA, indicator_type="pre-fail",
          description=("Sectors the drive found bad and permanently swapped for spares from its "
                       "reserve pool. A small, static count is an old scar and common on used "
                       "drives. A count that grows between checks means the surface is actively "
                       "degrading - that trend matters far more than the absolute number."),
          bands=[Band(GREEN, None, 1, "No sectors have been retired"),
                 Band(YELLOW, 1, 51, "Some damage; stable counts are usually survivable"),
                 Band(RED, 51, None, "Heavy media damage; the spare pool is being consumed")]),

    Param(197, "ata.197", "Current Pending Sectors", ATA, indicator_type="pre-fail",
          description=("Sectors the drive cannot currently read and has not yet remapped. This is "
                       "the most urgent of the bad-sector counters: the data in them is unreadable "
                       "right now. They clear once the sector is successfully rewritten, either "
                       "recovering or being reallocated."),
          bands=[Band(GREEN, None, 1, "Nothing waiting to be remapped"),
                 Band(RED, 1, None, "Unreadable sectors right now - back up immediately")]),

    Param(198, "ata.198", "Offline Uncorrectable", ATA, collection="offline",
          indicator_type="pre-fail",
          description=("Sectors that failed during the drive's own background scan and could not "
                       "be corrected. Because these come from the drive testing itself rather "
                       "than from host reads, they often surface damage in areas you have not "
                       "touched recently."),
          bands=[Band(GREEN, None, 1, "Background scans found nothing uncorrectable"),
                 Band(RED, 1, None, "The drive's own scan found unrecoverable sectors")]),

    Param(187, "ata.187", "Reported Uncorrectable Errors", ATA, indicator_type="pre-fail",
          description=("Read errors the drive's error-correcting hardware could not fix. In "
                       "Backblaze's published failure data this is one of the strongest single "
                       "predictors of a drive failing soon."),
          bands=[Band(GREEN, None, 1, "No uncorrectable errors reported"),
                 Band(RED, 1, None, "Errors that error-correction could not recover")]),

    Param(196, "ata.196", "Reallocation Event Count", ATA,
          description=("How many times the drive has attempted to move a sector to a spare, "
                       "counting both successes and failures. Complements the reallocated count "
                       "by showing the number of remap operations rather than sectors."),
          bands=[Band(GREEN, None, 1, "No remap operations"),
                 Band(YELLOW, 1, None, "The drive has been remapping sectors")]),

    Param(183, "ata.183", "Runtime Bad Block", ATA,
          description=("Blocks that went bad during normal operation, as opposed to those found "
                       "by a scan. Not all vendors implement this attribute."),
          bands=[Band(GREEN, None, 1, "No bad blocks during operation"),
                 Band(YELLOW, 1, None, "Blocks failed during normal use")]),

    Param(184, "ata.184", "End-to-End Error", ATA, indicator_type="pre-fail",
          description=("Data that changed between the drive's cache and the platters, caught by "
                       "an internal parity check. This means the drive's own data path is "
                       "corrupting data, which is a serious electronics fault rather than surface "
                       "wear."),
          bands=[Band(GREEN, None, 1, "Internal data path is consistent"),
                 Band(RED, 1, None, "The drive corrupted data internally")]),

    Param(200, "ata.200", "Multi-Zone Error Rate", ATA,
          description=("Errors while writing to the platters. On drives that implement it, a "
                       "rising count points to write problems on the surface."),
          bands=[Band(GREEN, None, 1, "No write errors recorded"),
                 Band(YELLOW, 1, None, "Write errors on the platter")]),

    Param(201, "ata.201", "Soft Read Error Rate", ATA,
          description=("Read errors that were corrected by retrying rather than by error "
                       "correction. A rising count often precedes sectors going pending."),
          bands=[Band(GREEN, None, 1, "No soft read errors"),
                 Band(YELLOW, 1, None, "Reads are needing retries")]),

    # --- mechanics ----------------------------------------------------------
    Param(10, "ata.10", "Spin Retry Count", SPIN, indicator_type="pre-fail",
          description=("Times the motor failed to reach operating speed on the first attempt. "
                       "This is a mechanical fault in the spindle or its bearings, and unlike "
                       "sector damage it cannot be worked around. Any value here is serious."),
          bands=[Band(GREEN, None, 1, "The motor always spun up first time"),
                 Band(RED, 1, None, "The spindle motor is struggling to start")]),

    Param(11, "ata.11", "Calibration Retry Count", SPIN,
          description=("Times the drive had to repeat its head-positioning calibration. Suggests "
                       "the servo system is having difficulty."),
          bands=[Band(GREEN, None, 1, "Calibration always succeeded first time"),
                 Band(YELLOW, 1, None, "The drive is repeating head calibration")]),

    Param(193, "ata.193", "Load/Unload Cycle Count", SPIN, unit="cycles", cap=WARNING,
          description=("How many times the heads have parked and unparked. Laptop and "
                       "external drives park aggressively to save power, so an ex-laptop drive "
                       "can accumulate these very fast. High counts mean mechanical wear, not "
                       "imminent failure - most drives are rated for around 600,000."),
          bands=[Band(GREEN, None, 300000, "Well within the typical rating"),
                 Band(YELLOW, 300000, 600000, "Substantial head wear"),
                 Band(RED, 600000, None, "Past the typical 600,000-cycle rating")]),

    Param(4, "ata.4", "Start/Stop Count", SPIN, unit="cycles", cap=WARNING,
          description=("How many times the motor has spun up and down. Each cycle is more "
                       "mechanically stressful than continuous running, which is why drives left "
                       "spinning often outlast ones that sleep constantly."),
          bands=[Band(GREEN, None, 50000, "Normal for the drive's age"),
                 Band(YELLOW, 50000, None, "Heavy spin-up cycling")]),

    Param(192, "ata.192", "Power-Off Retract Count", SPIN, cap=WARNING,
          description=("Emergency head retracts, usually from losing power without warning. The "
                       "heads are yanked to a safe position rather than parked gently, which is "
                       "harder on the mechanism."),
          bands=[Band(GREEN, None, 5000, "Few emergency retracts"),
                 Band(YELLOW, 5000, None, "Many emergency retracts - check power and cabling")]),

    Param(191, "ata.191", "G-Sense Error Rate", SPIN,
          description=("Errors caused by physical shock or vibration detected by the drive's "
                       "accelerometer. Common in portable drives that get knocked while running; "
                       "a climbing count means the drive is being handled roughly."),
          bands=[Band(GREEN, None, 1, "No shock-induced errors"),
                 Band(YELLOW, 1, None, "Physical shock has caused errors")]),

    Param(189, "ata.189", "High Fly Writes", SPIN,
          description=("Writes that happened while a head was flying outside its safe height "
                       "above the platter. The data may not have been written reliably, and "
                       "repeated occurrences suggest mechanical or airflow trouble."),
          bands=[Band(GREEN, None, 1, "All writes at correct head height"),
                 Band(YELLOW, 1, None, "Heads have flown outside their safe range")]),

    Param(22, "ata.22", "Helium Level", SPIN, unit="%",
          description=("On helium-sealed drives, the remaining internal helium as a percentage of "
                       "normal. Helium lets the platters spin with less drag; if the seal leaks "
                       "the drive overheats and fails. Only present on helium-filled models."),
          bands=[Band(RED, None, 95, "Significant helium loss - the seal is failing"),
                 Band(YELLOW, 95, 100, "Slight helium loss"),
                 Band(GREEN, 100, None, "Full helium charge")]),

    Param(220, "ata.220", "Disk Shift", SPIN,
          description=("Measured shift of the platter stack relative to the spindle, usually from "
                       "shock or heat. Units are vendor-specific and not comparable between "
                       "models. " + NO_THRESHOLD)),

    Param(240, "ata.240", "Head Flying Hours", SPIN, unit="h", humanize=h_hours,
          description=("Hours the heads have spent flying over the platters, as opposed to parked. "
                       "Useful context for how hard the drive has actually worked. " + NO_THRESHOLD)),

    Param(3, "ata.3", "Spin-Up Time", SPIN,
          description=("How long the motor takes to reach operating speed. Meaningful only "
                       "against the same model's own history - a value that grows over time can "
                       "indicate bearing wear, but the absolute number varies by design. "
                       + NO_THRESHOLD)),

    # --- age, environment, interface ---------------------------------------
    Param(9, "ata.9", "Power On Hours", ATA, unit="h", humanize=h_hours, cap=WARNING,
          description=("Total hours the drive has been powered on. Useful as age context, not as "
                       "a fault: a ten-year-old drive with clean counters is in better shape than "
                       "a new one with pending sectors. Around 45,000 hours is roughly five years "
                       "of continuous running."),
          bands=[Band(GREEN, None, 25000, "Normal service life"),
                 Band(YELLOW, 25000, 45000, "Long service - keep backups current"),
                 Band(RED, 45000, None, "Well past the usual service life")]),

    Param(194, "ata.194", "Temperature", ATA, unit="C", humanize=h_celsius, no_bar=True,
          description=("Current drive temperature. Spinning disks are far more heat-sensitive "
                       "than flash: sustained operation above the mid-50s measurably shortens "
                       "their life, and heat is one of the few failure causes you can actually "
                       "do something about."),
          bands=[Band(GREEN, None, 45, "Comfortable operating temperature"),
                 Band(YELLOW, 45, 55, "Warm - improve airflow if it stays here"),
                 Band(RED, 55, None, "Too hot; sustained heat shortens drive life")]),

    Param(190, "ata.190", "Airflow Temperature", ATA, unit="C", humanize=h_celsius, no_bar=True,
          description=("Temperature measured at the drive's airflow sensor. Some vendors encode "
                       "the raw value as 100 minus the temperature, so DriveDash prefers "
                       "smartctl's normalized reading where the two disagree."),
          bands=[Band(GREEN, None, 45, "Comfortable operating temperature"),
                 Band(YELLOW, 45, 55, "Warm - improve airflow if it stays here"),
                 Band(RED, 55, None, "Too hot; sustained heat shortens drive life")]),

    Param(188, "ata.188", "Command Timeout", ATA, cap=WARNING,
          description=("Commands that did not complete in time. On a directly attached drive this "
                       "suggests the drive is struggling. Over USB it just as often means an "
                       "under-powered enclosure or a marginal cable, so weigh it with that in "
                       "mind before blaming the drive."),
          bands=[Band(GREEN, None, 1, "No timed-out commands"),
                 Band(YELLOW, 1, 11, "Occasional timeouts - suspect cabling or power first"),
                 Band(RED, 11, None, "Frequent timeouts")]),

    Param(199, "ata.199", "UDMA CRC Error Count", ATA, cap=WARNING,
          description=("Data corrupted in transit between the drive and the computer, caught by a "
                       "checksum. This is a cable, connector or enclosure fault - not damage to "
                       "the drive itself. Over USB it is extremely common and usually fixed by "
                       "swapping the cable. DriveDash never counts it against drive health."),
          bands=[Band(GREEN, None, 1, "Clean interface"),
                 Band(YELLOW, 1, None, "Interface errors - suspect the cable or enclosure, "
                                       "not the drive")]),

    Param(1, "ata.1", "Raw Read Error Rate", ATA, description=VENDOR_ENCODED),
    Param(7, "ata.7", "Seek Error Rate", SPIN, description=VENDOR_ENCODED),
    Param(195, "ata.195", "Hardware ECC Recovered", ATA, description=VENDOR_ENCODED),

    Param(12, "ata.12", "Power Cycle Count", ATA,
          description="How many times the drive has been powered on. " + NO_THRESHOLD),

    Param(241, "ata.241", "Total LBAs Written", ATA, humanize=h_lba512,
          description=("Total data written over the drive's life, counted in 512-byte logical "
                       "blocks. On an SSD this drives wear; on an HDD it is context only. "
                       + NO_THRESHOLD)),

    # --- SSD-over-ATA -------------------------------------------------------
    Param(231, "ata.231", "SSD Life Left", ("ata-ssd",), unit="%", indicator_type="pre-fail",
          humanize=h_percent,
          description=("The controller's estimate of remaining flash endurance, counting down "
                       "from 100. Unlike the NVMe equivalent this counts down rather than up. "
                       "Note some vendors reuse attribute 231 for temperature - if the value "
                       "looks like degrees rather than a percentage, read it as such."),
          bands=[Band(RED, None, 11, "Flash is worn out"),
                 Band(YELLOW, 11, 31, "Endurance running low - plan replacement"),
                 Band(GREEN, 31, None, "Healthy endurance remaining")]),

    Param(177, "ata.177", "Wear Levelling Count", ("ata-ssd",), unit="%",
          indicator_type="pre-fail", humanize=h_percent,
          description=("How much of the flash's rated erase-cycle budget remains, as a percentage "
                       "counting down from 100. The SSD equivalent of tread depth."),
          bands=[Band(RED, None, 11, "Erase-cycle budget nearly exhausted"),
                 Band(YELLOW, 11, 31, "Wear budget running low"),
                 Band(GREEN, 31, None, "Plenty of erase cycles remaining")]),
]


ATA_BY_ID = dict((p.id, p) for p in ATA_PARAMS)
NVME_BY_ID = dict((p.id, p) for p in NVME_PARAMS)

# Bad-sector group: any red here forces the drive status, regardless of score arithmetic.
BAD_SECTOR_IDS = (5, 197, 198)

# Attributes shown but never allowed to affect health.
NEVER_GRADED_ATA = (1, 7, 195, 3, 12, 220, 240, 241)

# Parameters whose status ceiling is set via Param.cap -- see the note on Param.__init__.
CAPPED = tuple(p.key for p in (NVME_PARAMS + ATA_PARAMS) if p.cap)


def params_for_kind(kind):
    src = NVME_PARAMS if kind == "nvme" else ATA_PARAMS
    return [p for p in src if kind in p.kind_scope]


# --------------------------------------------------------------------------- self-tests

# The ATA SELF-TEST EXECUTION STATUS byte packs its result code into the high nibble
# (value >> 4) -- 0x79 (121), for instance, has high nibble 7, matching smartctl's own
# "Completed: read failure" for the same code. `match` is the substring fallback used when
# the code itself is not recognised.
SelftestResult = namedtuple("SelftestResult", "code label band match explanation verdict")

SELFTEST_RESULTS = (
    SelftestResult(
        0, "Completed without error", GREEN, "without error",
        "The test ran to completion and the drive found nothing wrong in what it checked.",
        "This test found no problems."),
    SelftestResult(
        1, "Aborted by host", INFO, "aborted",
        "Something on this machine -- an abort request, another tool, or a reboot -- stopped "
        "the test before it finished. The drive itself had not reported a problem up to that "
        "point.",
        "The test was stopped before it reached a result."),
    SelftestResult(
        2, "Interrupted by a reset", INFO, "interrupted",
        "The test was interrupted by a hardware or software reset -- typically the drive "
        "losing power or the bus resetting mid-test -- rather than by anything the test "
        "itself found.",
        "The test did not finish because of a reset, not a problem it found."),
    SelftestResult(
        3, "Fatal or unknown error", RED, "fatal",
        "The drive could not complete the test and does not say why. Treat this as a "
        "failure until a repeat test says otherwise.",
        "The test could not run to completion."),
    SelftestResult(
        4, "Unknown test element failed", RED, "unknown test element",
        "One stage of the test failed, but the drive does not identify which. Re-running "
        "the test can narrow it down.",
        "Part of the test failed."),
    SelftestResult(
        5, "Electrical element failed", RED, "electrical",
        "The drive's own electronics failed a stage of the test -- this points at the "
        "controller board, not the magnetic media.",
        "The drive's electronics failed part of the test."),
    SelftestResult(
        6, "Servo (mechanical) element failed", RED, "servo",
        "The drive's head-positioning mechanism failed a stage of the test -- a mechanical "
        "fault, not a data problem.",
        "The drive's head-positioning mechanism failed part of the test."),
    SelftestResult(
        7, "Read element failed", RED, "read failure",
        "The drive tried to read part of its own surface and could not. This is a real "
        "read failure found by the drive's own firmware.",
        "The drive found data it could not read."),
    SelftestResult(
        8, "Handling damage", RED, "handling damage",
        "The drive detected damage consistent with rough handling, such as shock while "
        "running.",
        "The drive reports damage consistent with rough handling."),
    SelftestResult(
        15, "In progress", INFO, "in progress",
        "The test had not finished at the time this was recorded.",
        "This test was still running."),
)


def selftest_result(value, string):
    """What a self-test execution status actually means, for the UI's explanation and verdict.

    An unrecognised code falls back to a case-insensitive substring match against smartctl's
    own string, and then to an INFO passthrough of that string -- an unrecognised result must
    never raise or invent an explanation.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        code = value >> 4
        for r in SELFTEST_RESULTS:
            if r.code == code:
                return r
    if string:
        low = string.lower()
        for r in SELFTEST_RESULTS:
            if r.match in low:
                return r
    return SelftestResult(None, string or "Unknown result", INFO, "",
                          "DriveDash does not recognise this self-test result; shown exactly "
                          "as the drive reported it.",
                          string or "Unrecognised self-test result.")
