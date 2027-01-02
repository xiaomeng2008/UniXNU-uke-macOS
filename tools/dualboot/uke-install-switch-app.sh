#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Install a one-tap macOS desktop & /Applications launcher ("SwitchToAndroid.app")
# that switches UFS LUN 4 Slot B -> Slot A (Android) via uke-switch-slot.sh.
# Strictly gated on `ota-dualboot=1` unless --force is passed so single-OS installs stay untouched.
set -eu

PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PATH

FORCE=0
SWITCH_SRC=""

while [ $# -gt 0 ]; do
    case "$1" in
        --force) FORCE=1 ;;
        --switcher=*) SWITCH_SRC="${1#*=}" ;;
        -h|--help)
            echo "Usage: sudo $0 [--force] [--switcher=/path/to/uke-switch-slot.sh]"
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 2
            ;;
    esac
    shift
done

if [ "$(id -u)" -ne 0 ]; then
    echo "Error: root privileges required." >&2
    exit 1
fi

if [ "$FORCE" -ne 1 ]; then
    case "$(sysctl -n kern.bootargs 2>/dev/null || true)" in
        *ota-dualboot=1*) ;;
        *) exit 0 ;;
    esac
fi

if [ -z "$SWITCH_SRC" ]; then
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    if [ -x "/private/var/ngpu/bin/uke-switch-slot.sh" ]; then
        SWITCH_SRC="/private/var/ngpu/bin/uke-switch-slot.sh"
    elif [ -f "${SCRIPT_DIR}/uke-switch-slot.sh" ]; then
        SWITCH_SRC="${SCRIPT_DIR}/uke-switch-slot.sh"
    else
        echo "Error: uke-switch-slot.sh not found; pass --switcher=PATH." >&2
        exit 1
    fi
fi

SWITCH_BIN="/usr/local/bin/uke-switch-slot"
if [ "$SWITCH_SRC" = "/private/var/ngpu/bin/uke-switch-slot.sh" ]; then
    SWITCH_BIN="/private/var/ngpu/bin/uke-switch-slot.sh"
else
    mkdir -p /usr/local/bin
    cp "$SWITCH_SRC" "$SWITCH_BIN"
    chown 0:0 "$SWITCH_BIN"
    chmod 0755 "$SWITCH_BIN"
fi

mkdir -p /private/etc/sudoers.d
cat > /private/etc/sudoers.d/unixnu-switch-slot <<EOF
%admin ALL=(root) NOPASSWD: ${SWITCH_BIN} --yes
EOF
chown 0:0 /private/etc/sudoers.d/unixnu-switch-slot
chmod 0440 /private/etc/sudoers.d/unixnu-switch-slot

install_app() {
    app="$1"
    mkdir -p "$app/Contents/MacOS"
    cat > "$app/Contents/Info.plist" <<'PLISTEOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleDevelopmentRegion</key><string>en</string>
  <key>CFBundleExecutable</key><string>SwitchToAndroid</string>
  <key>CFBundleIdentifier</key><string>org.unixnu.switch-to-android</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>SwitchToAndroid</string>
  <key>CFBundleDisplayName</key><string>Switch to Android</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
</dict></plist>
PLISTEOF
    cat > "$app/Contents/MacOS/SwitchToAndroid" <<EXEEOF
#!/bin/sh
export PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
if /usr/bin/osascript -e 'display dialog "Switch active slot back to Android (Slot A) and reboot now?" with title "Switch to Android" buttons {"Cancel", "Reboot to Android"} default button "Reboot to Android"' >/dev/null 2>&1; then
    OUT="\$(/usr/bin/sudo -n ${SWITCH_BIN} --yes 2>&1)" || \\
        /usr/bin/osascript -e "display alert \\"Switch Failed\\" message \\"\$(printf '%s' "\$OUT" | tr '\\n"' '  ')\\" as critical" >/dev/null 2>&1
fi
EXEEOF
    chmod 0644 "$app/Contents/Info.plist"
    chmod 0755 "$app/Contents/MacOS/SwitchToAndroid"
}

install_app "/Applications/SwitchToAndroid.app"
chown -R 0:0 "/Applications/SwitchToAndroid.app"

for udir in /Users/*; do
    [ -d "$udir/Desktop" ] || continue
    uname="$(basename "$udir")"
    [ "$uname" = "Shared" ] && continue
    install_app "$udir/Desktop/SwitchToAndroid.app"
    chown -R "$uname:staff" "$udir/Desktop/SwitchToAndroid.app" 2>/dev/null || true
done
