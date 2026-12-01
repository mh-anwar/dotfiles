#!/usr/bin/env bash
# Kills blueman's device window if it gets stuck burning CPU (it chokes when
# dozens of nearby Bluetooth devices flood it), so it can't drag the desktop down.
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/bt-watchdog.lock"; flock -n 9 || exit 0   # one instance only

strikes=0
while sleep 5; do
    pid=$(pgrep -f /usr/bin/blueman-manager | head -1)
    if [[ -z $pid ]]; then strikes=0; continue; fi
    # ps pcpu is a lifetime average; sample the last 5s instead.
    t1=$(awk '{print $14+$15}' /proc/"$pid"/stat 2>/dev/null) || continue
    sleep 5
    t2=$(awk '{print $14+$15}' /proc/"$pid"/stat 2>/dev/null) || continue
    cpu=$(( (t2 - t1) * 100 / $(getconf CLK_TCK) / 5 ))
    if (( cpu > 70 )); then ((strikes++)); else strikes=0; fi
    if (( strikes >= 3 )); then
        kill -9 "$pid"
        notify-send -a osd -i bluetooth "Bluetooth" "Blueman froze and was closed. Use right-click on the bar Bluetooth icon instead."
        strikes=0
    fi
done
