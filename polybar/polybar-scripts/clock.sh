#!/bin/bash

STATE="${XDG_CACHE_HOME:-$HOME/.cache}/polybar-clock"
FIFO="${XDG_RUNTIME_DIR:-/tmp}/polybar-clock.fifo"
last=""

# Zero-fork sleep pipe: writing a newline to $FIFO wakes `read -t` instantly on click.
# Leave TERM/INT/HUP/PIPE untrapped (default) so SIGTERM kills `read -t` immediately.
[ -p "$FIFO" ] || mkfifo "$FIFO"
exec {sfd}<>"$FIFO"

render() {
    local mode="minute" line
    [ -r "$STATE" ] && read -r mode < "$STATE"
    if [ "$mode" = "seconds" ]; then
        printf -v line '%(%H:%M:%S)T' -1
    else
        printf -v line '%(%H:%M)T' -1
    fi
    if [ "$line" != "$last" ]; then
        printf '%s\n' "$line" || exit 0
        last=$line
    fi
}

calc_wait() {
    local now=${EPOCHREALTIME%.*} efrac=${EPOCHREALTIME#*.} mode="minute" wait_h
    efrac=${efrac:0:2}
    efrac=$((10#${efrac:-0}))
    [ -r "$STATE" ] && read -r mode < "$STATE"
    if [ "$mode" = "seconds" ]; then
        wait_h=$((100 - efrac))
    else
        wait_h=$(((60 - (now % 60)) * 100 - efrac))
    fi
    [ "$wait_h" -lt 1 ] && wait_h=1
    printf -v WAIT_STR '%d.%02d' "$((wait_h / 100))" "$((wait_h % 100))"
}

render

while true; do
    calc_wait
    read -r -t "$WAIT_STR" -u "$sfd" 2>/dev/null || true
    render
done
