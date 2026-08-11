"""Starting and aborting drive self-tests.

This is the one place DriveDash commands a drive rather than reading from it, so it is kept
in its own module with a narrow, explicit surface.

What a self-test actually is matters for judging the risk: the drive tests itself, using its
own firmware, and reports the result in its own log. Nothing is written to your data. An
extended test is a read scan of every sector. It runs inside the drive, so it survives the
host going away, and it can be aborted at any time.

Two things it does cost you: the drive is busy for the duration, so I/O is slower, and an
extended test on a large disk takes hours.

Root is required to issue the command, and this asks for it through macOS's own
authentication dialog rather than handling a password itself.

Python 3.9 compatible.
"""

import re
import subprocess

# The only tests that may be started, mapped to smartctl's flag. Anything not in here is
# rejected -- the request never reaches a command line.
TESTS = {
    "short": {
        "flag": "short",
        "name": "Short",
        "blurb": "A few minutes. Checks the electronics and a small sample of the surface.",
    },
    "conveyance": {
        "flag": "conveyance",
        "name": "Conveyance",
        "blurb": "A few minutes. Looks for damage from shipping and handling.",
    },
    # Keyed "extended" to match driver.TEST_TYPES and smartctl's polling_minutes, which is
    # what the UI sends. smartctl's own flag for it is "long".
    "extended": {
        "flag": "long",
        "name": "Extended",
        "blurb": "Hours. Reads every sector -- the strongest read-only check there is.",
    },
}

# A device path this module is willing to touch. The caller resolves it from DriveDash's own
# enumeration, never from the request, and this is the belt to that pair of braces: with the
# path constrained to this shape there is nothing to escape with.
DEV_RE = re.compile(r"^/dev/r?disk\d+$")

# Transport names smartctl accepts for -d. Same reasoning.
DTYPE_RE = re.compile(r"^[A-Za-z0-9,._+-]{1,32}$")


class SelfTestError(Exception):
    pass


def _validate(dev, dtype, test):
    if test not in TESTS:
        raise SelfTestError("Unknown test %r." % test)
    if not DEV_RE.match(dev or ""):
        raise SelfTestError("Refusing to act on device path %r." % dev)
    if dtype and not DTYPE_RE.match(dtype):
        raise SelfTestError("Refusing to use transport %r." % dtype)


def _quote(s):
    """Single-quote for the shell string osascript hands to /bin/sh."""
    return "'" + s.replace("'", "'\\''") + "'"


def _run_privileged(smartctl, args, prompt):
    """Run smartctl as root via macOS's own authentication dialog.

    The prompt names the drive and the action, so what is being authorised is visible in the
    system dialog rather than only in this window. DriveDash never sees or handles the
    password.
    """
    inner = " ".join([_quote(smartctl)] + [_quote(a) for a in args])
    script = 'do shell script %s with administrator privileges with prompt %s' % (
        _quote(inner), _quote(prompt))
    p = subprocess.run(["/usr/bin/osascript", "-e", script],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    out = (p.stdout or b"").decode("utf-8", "replace")
    err = (p.stderr or b"").decode("utf-8", "replace")
    if p.returncode != 0:
        if "User canceled" in err or "-128" in err:
            raise SelfTestError("Cancelled — nothing was started.")
        raise SelfTestError((err.strip() or out.strip() or "smartctl failed")[:400])
    return out


def start(smartctl, dev, dtype, test, model=""):
    """Begin a self-test. Returns a short description of what was started."""
    _validate(dev, dtype, test)
    spec = TESTS[test]

    args = []
    if dtype:
        args += ["-d", dtype]
    args += ["-t", spec["flag"], dev]

    prompt = ("DriveDash needs administrator access to start a %s self-test on %s. "
              "The drive tests itself; your data is not modified."
              % (spec["name"], model or dev))
    out = _run_privileged(smartctl, args, prompt)

    if "Self-test has begun" not in out and "has begun" not in out:
        # smartctl exits 0 for some refusals, so trust the text rather than the status.
        raise SelfTestError((out.strip() or "The drive did not confirm the test started.")[:400])
    return {"started": True, "test": test, "name": spec["name"], "output": out.strip()}


def abort(smartctl, dev, dtype, model=""):
    """Cancel a running self-test. Always safe: the drive simply stops scanning."""
    _validate(dev, dtype, "short")   # reuse the path/transport checks
    args = []
    if dtype:
        args += ["-d", dtype]
    args += ["-X", dev]

    prompt = ("DriveDash needs administrator access to abort the self-test running on %s."
              % (model or dev))
    out = _run_privileged(smartctl, args, prompt)
    return {"aborted": True, "output": out.strip()}
