#!/bin/bash

_fifo=$(mktemp -u "${XDG_RUNTIME_DIR:-/tmp}/polybar-cpu-sleep.XXXXXX")
mkfifo "$_fifo"
exec {sfd}<>"$_fifo"
rm -f "$_fifo"

read_cpu() {
    read -r _ u n s idle iowait irq softirq steal _ < /proc/stat
    idle_all=$((idle + iowait))
    total=$((u + n + s + idle + iowait + irq + softirq + steal))
}

read_cpu
prev_total=$total
prev_idle=$idle_all
last=""
delay=0.3

while true; do
    read -r -t "$delay" -u "$sfd" 2>/dev/null || true
    delay=2
    read_cpu
    dt=$((total - prev_total))
    di=$((idle_all - prev_idle))
    prev_total=$total
    prev_idle=$idle_all
    if [ "$dt" -gt 0 ]; then
        line="$((100 * (dt - di) / dt))%"
    else
        line="0%"
    fi
    if [ "$line" != "$last" ]; then
        printf '%s\n' "$line" || exit 0
        last=$line
    fi
done
