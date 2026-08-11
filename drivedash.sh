#!/bin/bash
# drivedash - read-only SMART dashboard for macOS.
#
#   ./drivedash.sh                  start the dashboard and open a browser
#   ./drivedash.sh --once           print a text summary and exit
#   ./drivedash.sh --once --json    print the raw payload and exit
#   ./drivedash.sh --driver-status  SAT SMART driver install checklist
#   ./drivedash.sh --doctor         show what this launcher found, and stop
#   ./drivedash.sh --help           all options
#
# Read-only: it only ever issues smartctl reads. It never writes to a drive.

set -uo pipefail
cd "$(dirname "$0")" || exit 3

# --------------------------------------------------------------------------- environment
#
# Python dies during pre-initialisation if it inherits a broken environment, and the error
# it prints ("failed to get the locale encoding", "Fatal Python error ... preinitialized")
# names the symptom rather than the cause. Two things in an interactive shell commonly do
# it: a stale PYTHONHOME/PYTHONPATH pointing at an interpreter that has since moved, and a
# locale that is exported but not installed. Neither has anything to do with this program,
# so the launcher clears them for its child rather than making you debug your shell.

unset PYTHONHOME PYTHONPATH PYTHONSTARTUP PYTHONEXECUTABLE
export PYTHONUTF8=1            # do not depend on the locale's encoding at all
export PYTHONCOERCECLOCALE=0
export PYTHONNOUSERSITE=1      # ignore ~/.local site-packages; we need no third-party code

# Use a locale that actually exists on this machine.
#
# The available list is captured once rather than piped per check: `locale -a | grep -q ...`
# looks correct but is a trap under `set -o pipefail`, because grep exits at the first match,
# locale is killed by SIGPIPE with status 141, and the pipeline is then reported as failed
# even though it matched.
LOCALES=" $(locale -a 2>/dev/null | tr '\n' ' ') "
locale_ok() {
    [[ -n ${1:-} ]] || return 1
    case "$LOCALES" in
        *" $1 "*) return 0 ;;
        *)        return 1 ;;
    esac
}
if ! locale_ok "${LC_ALL:-${LANG:-}}"; then
    for cand in en_US.UTF-8 C.UTF-8 UTF-8 C POSIX; do
        if locale_ok "$cand"; then
            export LC_ALL="$cand" LANG="$cand"
            break
        fi
    done
    unset LC_CTYPE LC_MESSAGES LC_NUMERIC LC_TIME LC_COLLATE LC_MONETARY
fi

# --------------------------------------------------------------------------- interpreter
#
# Do not merely check that an interpreter exists -- check that it *runs*. An interpreter can
# be present and still fail to start, which is exactly the failure this guards against.

PY=""
PY_ERR=""
for cand in /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    command -v "$cand" >/dev/null 2>&1 || continue
    if out="$("$cand" -c 'import sys; print(sys.version.split()[0])' 2>&1)"; then
        PY="$cand"
        PY_VER="$out"
        break
    fi
    PY_ERR="${PY_ERR}
  $cand:
$(printf '%s' "$out" | sed 's/^/      /')"
done

if [[ -z $PY ]]; then
    cat >&2 <<EOF
error: no working python3 found.

Every interpreter this launcher tried failed to start:
$PY_ERR

Python 3 ships with macOS, so this usually means the environment is telling it to look in
the wrong place. Things worth checking in your shell:

    echo "PYTHONHOME=\$PYTHONHOME PYTHONPATH=\$PYTHONPATH"
    echo "LANG=\$LANG LC_ALL=\$LC_ALL"
    /usr/bin/python3 -V

If PYTHONHOME is set, unset it -- it points at an interpreter installation and is almost
never wanted. If LANG or LC_ALL names a locale that 'locale -a' does not list, unset that.
EOF
    exit 3
fi

# --------------------------------------------------------------------------- smartctl

# Mirrors collect.find_smartctl, override included -- otherwise --doctor would report a
# different binary from the one actually used, which is worse than not reporting at all.
SMARTCTL="${DRIVEDASH_SMARTCTL:-}"
if [[ -n $SMARTCTL && ! -x $SMARTCTL ]]; then
    echo "error: DRIVEDASH_SMARTCTL is set to '$SMARTCTL', which is not executable." >&2
    exit 3
fi
if [[ -z $SMARTCTL ]]; then
    for cand in /opt/homebrew/sbin/smartctl /opt/homebrew/bin/smartctl \
                /usr/local/sbin/smartctl /usr/local/bin/smartctl; do
        [[ -x $cand ]] && { SMARTCTL="$cand"; break; }
    done
fi
[[ -z $SMARTCTL ]] && SMARTCTL="$(command -v smartctl 2>/dev/null || true)"

if [[ -z $SMARTCTL ]]; then
    cat >&2 <<'EOF'
error: smartctl not found.

drivedash reads SMART data through smartmontools. Install it with:

    brew install smartmontools
EOF
    exit 3
fi

# --------------------------------------------------------------------------- doctor

if [[ ${1:-} == "--doctor" ]]; then
    cat <<EOF
drivedash launcher check

  working dir : $(pwd)
  python      : $PY  ($PY_VER)
  smartctl    : $SMARTCTL
                $("$SMARTCTL" --version 2>/dev/null | head -1)
  locale      : LANG=${LANG:-<unset>}  LC_ALL=${LC_ALL:-<unset>}
  python env  : PYTHONHOME=${PYTHONHOME:-<cleared>}  PYTHONPATH=${PYTHONPATH:-<cleared>}
                PYTHONUTF8=$PYTHONUTF8
  package     : $([[ -f drivedash/server.py ]] && echo "found drivedash/server.py" \
                                              || echo "MISSING drivedash/server.py")
EOF
    "$PY" -c "import drivedash, sys; print('  import      : ok (%s)' % drivedash.__version__)" \
        2>&1 | sed 's/^Traceback/  import      : FAILED\n&/'
    exit 0
fi

# --------------------------------------------------------------------------- run

if [[ ! -f drivedash/server.py ]]; then
    echo "error: drivedash/server.py not found next to this script." >&2
    echo "       Run drivedash.sh from inside the project folder." >&2
    exit 3
fi

exec "$PY" -m drivedash.server "$@"
