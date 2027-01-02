#!/system/bin/sh
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Switch from rooted Android (Slot A) to UniXNU macOS (Slot B) on Xiaomi Pad 7 (uke).
# Validates boot_b (ANDROID! UEFI < 16 MiB), vendor_boot_b (VNDRBOOT), and the target
# LUN 0 GPT partition header (SHNGROOT) before switching active A/B slot.
set -eu

MACOS_PART="${MACOS_PART:-macos}"
DRY_RUN=0

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --part=*) MACOS_PART="${arg#--part=}" ;;
        -h|--help)
            echo "Usage: su -c 'sh android-boot-macos.sh [--part=macos] [--dry-run]'"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

[ "$(id -u)" = 0 ] || { echo "Error: root privileges required." >&2; exit 1; }

DEVICE="$(getprop ro.product.device 2>/dev/null || true)"
SLOT="$(getprop ro.boot.slot_suffix 2>/dev/null || true)"
if [ "$DEVICE" != "uke" ] || [ "$SLOT" != "_a" ]; then
    echo "Error: expected device=uke on Android slot _a (got device=${DEVICE:-?} slot=${SLOT:-?})." >&2
    exit 1
fi

BOOT_B="/dev/block/by-name/boot_b"
VBOOT_B="/dev/block/by-name/vendor_boot_b"
PART_DEV="/dev/block/by-name/${MACOS_PART}"

for dev in "$BOOT_B" "$VBOOT_B" "$PART_DEV"; do
    if [ ! -e "$dev" ]; then
        echo "Error: required block device not found: $dev" >&2
        exit 1
    fi
done

# 1. Verify boot_b carries a valid ANDROID! header with a compact UEFI image (< 16 MiB kernel).
BOOT_MAGIC="$(dd if="$BOOT_B" bs=8 count=1 2>/dev/null | tr -d '\0')"
if [ "$BOOT_MAGIC" != "ANDROID!" ]; then
    echo "Error: boot_b does not start with ANDROID! magic; refusing to switch." >&2
    exit 1
fi

KSIZE="$(dd if="$BOOT_B" bs=1 skip=8 count=4 2>/dev/null | od -An -tu4 | tr -d ' \n\r')"
if [ -z "$KSIZE" ] || [ "$KSIZE" -le 0 ] || [ "$KSIZE" -ge 16777216 ]; then
    echo "Error: boot_b kernel_size=${KSIZE:-0} does not look like uefi-uke (< 16 MiB); aborting." >&2
    exit 1
fi

# 2. Verify vendor_boot_b starts with VNDRBOOT magic (UniXNU payload container).
VB_MAGIC="$(dd if="$VBOOT_B" bs=8 count=1 2>/dev/null | tr -d '\0')"
if [ "$VB_MAGIC" != "VNDRBOOT" ]; then
    echo "Error: vendor_boot_b does not start with VNDRBOOT magic; refusing to switch." >&2
    exit 1
fi

# 3. Verify the target LUN 0 macOS partition starts with SHNGROOT manifest magic.
ROOT_MAGIC="$(dd if="$PART_DEV" bs=8 count=1 2>/dev/null | tr -d '\0')"
if [ "$ROOT_MAGIC" != "SHNGROOT" ]; then
    echo "Error: ${PART_DEV} does not start with SHNGROOT manifest magic; refusing to switch." >&2
    exit 1
fi

echo "Verified: boot_b (UEFI ${KSIZE} B), vendor_boot_b (VNDRBOOT), ${MACOS_PART} (SHNGROOT)."

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run complete: active slot unchanged."
    exit 0
fi

echo "Switching active slot to B (1)..."
SWITCHED=0
if service check android.hardware.boot.IBootControl/default 2>/dev/null | grep -q ": found$"; then
    if service call android.hardware.boot.IBootControl/default 9 i32 1 | grep -Eq 'Parcel\(0{8}([ )]|$)'; then
        SWITCHED=1
    fi
fi
if [ "$SWITCHED" -eq 0 ]; then
    if command -v qbootctl >/dev/null 2>&1; then
        qbootctl -s b
        SWITCHED=1
    elif command -v bootctl >/dev/null 2>&1; then
        bootctl set-active-boot-slot 1
        SWITCHED=1
    fi
fi

if [ "$SWITCHED" -eq 0 ]; then
    echo "Error: failed to switch active slot via IBootControl / qbootctl / bootctl." >&2
    exit 1
fi

echo "Slot B active. Rebooting into macOS..."
sync
svc power reboot || reboot
