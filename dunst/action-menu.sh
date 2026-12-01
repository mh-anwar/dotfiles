#!/usr/bin/env bash
# dunst's "dmenu": gets lines like "#Confirm (Bluetooth) [370,confirm]" on stdin,
# prints the chosen line. Shows them as buttons (action-buttons.py).
# Auto-popup (target file set): only that notification, ignoring plain "default"
# click actions. Manual right-click (no target file): every action.
target_file="${XDG_RUNTIME_DIR:-/tmp}/dunst-action-target"
lines=$(cat)
if [[ -f $target_file ]] && (( $(date +%s) - $(stat -c %Y "$target_file") < 5 )); then
    ids=$(cut -d' ' -f1 "$target_file" | paste -sd'|')
    export TRAY_LIFETIME=$(cut -sd' ' -f2 "$target_file" | sort -n | tail -1)
    rm -f "$target_file"
    lines=$(grep -E "\[($ids),[^]]+\]\$" <<< "$lines" | grep -v ",default\]\$")
fi
[[ -z $lines ]] && exit 0
exec python3 "$(dirname "$0")/action-buttons.py" <<< "$lines"
