#!/bin/bash

mic_on=$''
mic_off=$''
blue="#8ab4f8"
alert="#f47174"
bg="#18181b"

output() {
    muted=$(pactl get-source-mute @DEFAULT_SOURCE@ | awk '{print $2}')
    vol=$(pactl get-source-volume @DEFAULT_SOURCE@ | grep -oP '\d+%' | head -1)

    if [ "$muted" = "yes" ]; then
        echo "%{B${alert}}%{F${bg}} ${mic_off} MUTED %{F-}%{B-}"
    else
        echo "%{F${blue}}${mic_on}%{F-}%{O8}${vol}"
    fi
}

output

# pactl runs on its own fd and is killed when this script exits (no orphaned
# `pactl subscribe` left behind when polybar restarts); one grep filters events
# instead of spawning a grep per event.
exec {pa_fd}< <(exec pactl subscribe 2>/dev/null)
pa_pid=$!
trap 'kill "$pa_pid" 2>/dev/null' EXIT
trap 'exit 0' TERM INT HUP

while read -r _; do
    output
done < <(exec grep --line-buffered "on source" <&"$pa_fd")
