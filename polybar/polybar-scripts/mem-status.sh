#!/bin/bash

_fifo=$(mktemp -u "${XDG_RUNTIME_DIR:-/tmp}/polybar-mem-sleep.XXXXXX")
mkfifo "$_fifo"
exec {sfd}<>"$_fifo"
rm -f "$_fifo"

last=""

while true; do
    total=0
    avail=0
    while read -r key val _; do
        case "$key" in
            MemTotal:) total=$val ;;
            MemAvailable:) avail=$val ;;
        esac
    done < /proc/meminfo
    if [ "$total" -gt 0 ]; then
        line="$(((total - avail) * 100 / total))%"
    else
        line="--%"
    fi
    if [ "$line" != "$last" ]; then
        printf '%s\n' "$line" || exit 0
        last=$line
    fi
    read -r -t 3 -u "$sfd" 2>/dev/null || true
done
