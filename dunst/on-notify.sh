#!/usr/bin/env bash
# Runs for every notification (dunstrc [action_buttons] rule). Remembers its id
# and asks dunst for the action menu; action-menu.sh then shows buttons only if
# this notification has real choices (e.g. Bluetooth Confirm/Deny).
[[ $DUNST_APP_NAME == osd ]] && exit 0
# "id seconds": how long the auto tray may hold the notification (dunst freezes
# its timeout while the tray is open). Bluetooth pairing gets a minute.
life=10; [[ $DUNST_APP_NAME == blueman ]] && life=60
echo "$DUNST_ID $life" >> "${XDG_RUNTIME_DIR:-/tmp}/dunst-action-target"
sleep 0.15   # let dunst draw the notification first so the tray sits under it
exec dunstctl context
