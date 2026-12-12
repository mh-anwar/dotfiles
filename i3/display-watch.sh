#!/bin/bash
# Re-apply the monitor layout (and bars) when the lid opens/closes or a screen
# is plugged/unplugged. Event-driven: udev DRM events for hotplug, plus a lid
# check every 5 s done with bash builtins only (no forks while idle).
# Single instance: replace any previous watcher (exec_always on every i3 reload)
PIDF="${XDG_RUNTIME_DIR:-/tmp}/display-watch.pid"
read -r old < "$PIDF" 2>/dev/null; [ -n "$old" ] && kill "$old" 2>/dev/null
echo $$ > "$PIDF"

lid_files=(/proc/acpi/button/lid/*/state)
lid=""
read_lid() { lid=""; [ -r "${lid_files[0]}" ] && read -r _ lid < "${lid_files[0]}"; }
# Connector status (connected/disconnected per output), read with builtins
outs=""
read_outputs() {
    local f s; outs=""
    for f in /sys/class/drm/card*-*/status; do
        [ -r "$f" ] && read -r s < "$f" && outs+="${f%/status}=$s "
    done
}
state() { read_lid; read_outputs; cur="$lid $outs"; }

udev_pid=""
start_udev() {
    [ -n "$ev" ] && exec {ev}<&-
    exec {ev}< <(exec udevadm monitor --udev --subsystem-match=drm 2>/dev/null)
    udev_pid=$!
}
trap '[ -n "$udev_pid" ] && kill "$udev_pid" 2>/dev/null' EXIT
trap 'exit 0' TERM INT HUP

ev=""
start_udev
state; last=$cur   # no re-layout on startup

while :; do
    if read -r -t 5 _ <&"$ev"; then
        # A DRM event: let the hub/monitors settle, swallow the rest of the burst
        sleep 2
        while read -r -t 0.5 _ <&"$ev"; do :; done
    elif (( $? <= 128 )); then
        # udevadm went away (EOF): restart it, keep lid polling meanwhile
        sleep 5; start_udev
    fi
    state
    [ "$cur" = "$last" ] && continue   # also ignores events caused by our own xrandr calls
    [ "$lid" != "${last%% *}" ] && sleep 2 && state   # lid: let the panel settle
    last=$cur
    "$HOME/.config/i3/monitors.sh" --probe {ev}<&-
    "$HOME/.config/polybar/launch.sh" >/dev/null 2>&1 {ev}<&- &
done
