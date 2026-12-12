#!/bin/bash
# When the Bluetooth adapter (re)appears (bluetooth service restart, resume, USB
# reset), power it on and reconnect every trusted device: mouse, headset.
# Autostarted from i3. Turning Bluetooth off yourself is left alone: this only
# acts when the adapter itself shows up again.

# One instance only (i3 reloads / re-runs autostarts would otherwise stack copies)
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/bt-reconnect.lock"
flock -n 9 || exit 0
# Take our helpers (pactl/gdbus pipeline) down with us so none are orphaned
trap 'trap - TERM EXIT; kill 0 2>/dev/null' EXIT TERM INT HUP

reconnect() {
    sleep 2
    bluetoothctl power on >/dev/null
    bluetoothctl devices Trusted | awk '{print $2}' | while read -r mac; do
        bluetoothctl info "$mac" | grep -q "Connected: yes" || bluetoothctl connect "$mac" >/dev/null 2>&1 9>&- &
    done
}
gdbus monitor --system --dest org.bluez 2>/dev/null 9>&- |
    grep --line-buffered "InterfacesAdded (objectpath '/org/bluez/hci[0-9]*'," |
    while read -r _; do reconnect; done &
wait $!  # (wait, unlike a foreground pipeline, lets the TERM trap run at once)
