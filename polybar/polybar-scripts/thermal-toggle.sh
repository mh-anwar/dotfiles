#!/bin/bash

STATE="${XDG_CACHE_HOME:-$HOME/.cache}/polybar-thermal"
FIFO="${XDG_RUNTIME_DIR:-/tmp}/polybar-fan.fifo"

mode="fan"
[ -r "$STATE" ] && read -r mode < "$STATE"
if [ "$mode" = "temp" ]; then
    echo fan > "$STATE"
else
    echo temp > "$STATE"
fi

[ -p "$FIFO" ] && { printf '\n' >&3; } 3<>"$FIFO" 2>/dev/null
