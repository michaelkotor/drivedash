#!/bin/bash
# Back up, remove and restore the SAT SMART kernel extension.
#
#   ./tools/satsmart-kext.sh status     what is installed, staged and loaded
#   ./tools/satsmart-kext.sh backup     copy the kext somewhere safe (no changes made)
#   ./tools/satsmart-kext.sh remove     back up, then remove it   [needs sudo + reboot]
#   ./tools/satsmart-kext.sh restore    put the backup back       [needs sudo + reboot]
#
# Written for testing DriveDash's install flow on a machine that already has the driver:
# remove it, watch the app's checklist go red, install it through the app, and put the
# original back if anything goes wrong.
#
# Deliberately standalone bash with no dependency on DriveDash, python, or a network — if
# the app is what broke, the way back must not go through the app. Keep a copy of this file
# somewhere outside the project before you run `remove`.
#
# What it will not do: touch /Library/StagedExtensions. That copy is SIP-protected and
# managed by macOS; it clears itself when the extension goes away and the caches rebuild.

set -euo pipefail

KEXT_ID="com.binaryfruit.driver.SATSMARTDriver"
KEXT="/Library/Extensions/SATSMARTDriver.kext"
STAGED="/Library/StagedExtensions/Library/Extensions/SATSMARTDriver.kext"
BACKUP_DIR="${SATSMART_BACKUP_DIR:-$HOME/drivedash-kext-backup}"

C_R=$'\033[31m'; C_G=$'\033[32m'; C_Y=$'\033[33m'; C_B=$'\033[1m'; C_0=$'\033[0m'

say()  { printf '%s\n' "$*"; }
ok()   { printf '%s\n' "${C_G}✓${C_0} $*"; }
warn() { printf '%s\n' "${C_Y}!${C_0} $*"; }
die()  { printf '%s\n' "${C_R}error:${C_0} $*" >&2; exit 1; }

need_root() {
    [[ ${EUID:-$(id -u)} -eq 0 ]] && return 0
    die "this step changes /Library/Extensions, so it needs root:
    sudo $0 $ACTION"
}

kext_version() {
    [[ -f "$1/Contents/Info.plist" ]] || { echo "unknown"; return; }
    /usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" \
        "$1/Contents/Info.plist" 2>/dev/null || echo "unknown"
}

latest_backup() {
    # No `ls | head`: under `set -o pipefail` head exits at the first line, ls is killed by
    # SIGPIPE with status 141, and the pipeline reports failure -- which here would mean
    # "no backup exists" and block a restore. Whether it trips depends on pipe buffering,
    # which is exactly the kind of thing not to rely on in a recovery path.
    [[ -d $BACKUP_DIR ]] || return 1
    local newest="" f
    for f in "$BACKUP_DIR"/SATSMARTDriver-*.kext; do
        [[ -d $f ]] || continue
        [[ -z $newest || $f -nt $newest ]] && newest="$f"
    done
    [[ -n $newest ]] || return 1
    printf '%s\n' "$newest"
}

verify_bundle() {  # verify_bundle <path> -> prints the signing authority, fails if unsigned
    local auth
    auth="$(codesign -dv --verbose=2 "$1" 2>&1 | awk -F= '/^Authority=/{print $2; exit}')"
    [[ -n $auth ]] || return 1
    printf '%s\n' "$auth"
}

rebuild_and_prompt_reboot() {
    say ""
    say "Updating the boot caches so the change takes effect..."
    if kmutil install --update-preboot 2>&1 | sed 's/^/    /'; then
        ok "caches updated"
    else
        warn "kmutil reported a problem — the change may still apply after a reboot"
    fi
    say ""
    say "${C_B}Reboot now.${C_0} A kernel extension is only loaded or unloaded at boot, so"
    say "nothing you just did is visible until you restart."
}

# ---------------------------------------------------------------- status

do_status() {
    say "${C_B}SAT SMART kernel extension${C_0}"
    say ""
    if [[ -d $KEXT ]]; then
        ok "installed   $KEXT  (v$(kext_version "$KEXT"))"
        if auth="$(verify_bundle "$KEXT")"; then
            say "            signed by:$auth"
        else
            warn "            unsigned, or the signature could not be read"
        fi
    else
        warn "not installed at $KEXT"
    fi

    if [[ -d $STAGED ]]; then
        ok "staged      $STAGED"
        say "            (macOS stages a copy only after you approve it; SIP-protected)"
    else
        warn "not staged — it has not been approved, or has been removed"
    fi

    if kmutil showloaded --bundle-identifier "$KEXT_ID" 2>/dev/null | grep -q "$KEXT_ID"; then
        ok "loaded      currently in the running kernel"
    else
        warn "not loaded  (a reboot is needed after installing or removing)"
    fi

    if b="$(latest_backup)"; then
        ok "backup      $b"
    else
        warn "no backup in $BACKUP_DIR — run '$0 backup' before removing anything"
    fi
}

# ---------------------------------------------------------------- backup

do_backup() {
    [[ -d $KEXT ]] || die "nothing to back up: $KEXT does not exist"
    mkdir -p "$BACKUP_DIR"
    local dest
    dest="$BACKUP_DIR/SATSMARTDriver-$(kext_version "$KEXT")-$(date -u +%Y%m%dT%H%M%SZ).kext"

    say "Copying $KEXT"
    say "     to $dest"
    # ditto preserves ownership, permissions and extended attributes, which matters: a kext
    # with the wrong metadata will not load even if the bytes are identical.
    if [[ ${EUID:-$(id -u)} -eq 0 ]]; then
        ditto "$KEXT" "$dest"
    else
        ditto "$KEXT" "$dest" 2>/dev/null || die "could not copy — try: sudo $0 backup"
    fi

    if auth="$(verify_bundle "$dest")"; then
        ok "backup made, signature intact:$auth"
    else
        rm -rf "$dest"
        die "the copy did not verify — backup deleted rather than leaving a broken one"
    fi

    cat > "${dest%.kext}.txt" <<EOF
SAT SMART kernel extension backup
source      : $KEXT
version     : $(kext_version "$KEXT")
taken       : $(date -u +%Y-%m-%dT%H:%M:%SZ)
signature   :$auth
restore with: sudo $(cd "$(dirname "$0")" && pwd)/$(basename "$0") restore
EOF
    say ""
    say "To put this back later:  ${C_B}sudo $0 restore${C_0}"
}

# ---------------------------------------------------------------- remove

do_remove() {
    need_root
    [[ -d $KEXT ]] || die "$KEXT does not exist — nothing to remove"

    # Never remove without a way back.
    local b
    if ! b="$(latest_backup)"; then
        say "No backup exists yet. Making one first."
        do_backup
        b="$(latest_backup)" || die "backup failed; refusing to remove"
    fi
    say ""
    ok "a backup exists: $b"

    say ""
    say "${C_Y}This removes the kernel extension that lets macOS read SMART data from USB"
    say "drives. Until you reboot, the currently-loaded copy keeps working. After the"
    say "reboot, USB drives will stop reporting SMART until it is installed again.${C_0}"
    say ""
    printf 'Type REMOVE to continue: '
    read -r reply
    [[ $reply == "REMOVE" ]] || die "cancelled — nothing was changed"

    rm -rf "$KEXT"
    ok "removed $KEXT"
    if [[ -d $STAGED ]]; then
        say ""
        say "The staged copy at"
        say "  $STAGED"
        say "is SIP-protected and cannot be deleted directly. macOS clears it when the caches"
        say "rebuild and you restart — that is expected, not a failure."
    fi
    rebuild_and_prompt_reboot
}

# ---------------------------------------------------------------- restore

do_restore() {
    need_root
    local src
    src="${2:-}"
    if [[ -z $src ]]; then
        src="$(latest_backup)" || die "no backup found in $BACKUP_DIR
    pass one explicitly:  sudo $0 restore /path/to/SATSMARTDriver-....kext"
    fi
    [[ -d $src ]] || die "not a backup bundle: $src"

    local auth
    auth="$(verify_bundle "$src")" || die "that backup does not verify — refusing to install it"

    say "Restoring $src"
    say "       to $KEXT"
    say "signature:$auth"
    say ""

    [[ -d $KEXT ]] && { warn "$KEXT already exists — it will be replaced"; rm -rf "$KEXT"; }

    ditto "$src" "$KEXT"
    chown -R root:wheel "$KEXT"
    chmod -R go-w "$KEXT"
    ok "restored, owned by root:wheel"

    if auth="$(verify_bundle "$KEXT")"; then
        ok "signature intact after restore:$auth"
    else
        die "the restored copy does not verify — remove $KEXT and install the driver fresh"
    fi

    say ""
    say "If macOS blocks it, open System Settings > Privacy & Security and press Allow in"
    say "the Security section, then restart."
    rebuild_and_prompt_reboot
}

# ---------------------------------------------------------------- main

ACTION="${1:-status}"
case "$ACTION" in
    status)  do_status ;;
    backup)  do_backup ;;
    remove)  do_remove ;;
    restore) do_restore "$@" ;;
    -h|--help|help)
        sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//' ;;
    *) die "unknown action '$ACTION' — try: status, backup, remove, restore" ;;
esac
