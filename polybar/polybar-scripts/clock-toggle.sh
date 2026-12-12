#!/bin/bash

STATE="${XDG_CACHE_HOME:-$HOME/.cache}/polybar-clock"
FIFO="${XDG_RUNTIME_DIR:-/tmp}/polybar-clock.fifo"

mode="minute"
[ -r "$STATE" ] && read -r mode < "$STATE"
if [ "$mode" = "seconds" ]; then
    echo minute > "$STATE"
else
    echo seconds > "$STATE"
fi

[ -p "$FIFO" ] && { printf '\n' >&3; } 3<>"$FIFO" 2>/dev/null
