#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Switch UFS LUN 4 A/B active slot from macOS to the peer slot (e.g. Android on Slot A)
# and reboot safely. Uses the kernel's verified dual-GPT + UFS bBootLunEn switcher.
set -eu

DRY_RUN=0
ASSUME_YES=0

usage() {
    cat <<'EOF'
Usage: sudo uke-switch-slot.sh [--dry-run] [--yes]

Checks `kern.unixnu_ota_slots`, verifies LUN 4 GPT health, switches the active
A/B boot slot via `kern.unixnu_ota_slot_ctrl=switch_slot`, and reboots.

Options:
  --dry-run   Inspect slot status only; do not switch or reboot
  --yes, -y   Skip interactive confirmation prompt
  -h, --help  Show this help message
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --yes|-y) ASSUME_YES=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

if [ "$(id -u)" -ne 0 ]; then
    echo "Error: root privileges required (run with sudo)." >&2
    exit 1
fi

SLOTS="$(sysctl -n kern.unixnu_ota_slots 2>/dev/null || true)"
if [ -z "$SLOTS" ]; then
    echo "Error: sysctl kern.unixnu_ota_slots is unavailable on this kernel." >&2
    exit 1
fi

echo "Current LUN 4 A/B status:"
echo "  $SLOTS"

case "$SLOTS" in
    *"ok=1 "*"hcrc=1 "*"ecrc=1 "*) ;;
    *)
        echo "Error: LUN 4 GPT probe did not report healthy CRCs (ok=1 hcrc=1 ecrc=1); aborting." >&2
        exit 1
        ;;
esac

ACTIVE="$(printf '%s\n' "$SLOTS" | sed -n 's/.*active=\([ab]\).*/\1/p')"
TARGET="$(printf '%s\n' "$SLOTS" | sed -n 's/.*target=\([ab]\).*/\1/p')"
if [ -z "$ACTIVE" ] || [ -z "$TARGET" ] || [ "$ACTIVE" = "$TARGET" ]; then
    echo "Error: could not resolve distinct active/target slots from kern.unixnu_ota_slots." >&2
    exit 1
fi

echo "Resolved transition: Slot ${ACTIVE} (current) -> Slot ${TARGET} (peer OS)"

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run complete: no slot change or reboot performed."
    exit 0
fi

if [ "$ASSUME_YES" -ne 1 ]; then
    printf "Switch active slot to '%s' and reboot now? [y/N] " "$TARGET"
    read -r REPLY
    case "$REPLY" in
        y|Y|yes|YES) ;;
        *) echo "Cancelled."; exit 0 ;;
    esac
fi

echo "Switching active slot via kern.unixnu_ota_slot_ctrl=switch_slot..."
sysctl -w kern.unixnu_ota_slot_ctrl=switch_slot

echo "Slot switched to '${TARGET}'. Syncing filesystems and rebooting..."
sync
reboot
