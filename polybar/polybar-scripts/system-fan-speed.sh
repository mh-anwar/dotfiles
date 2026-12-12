#!/bin/bash

STATE="${XDG_CACHE_HOME:-$HOME/.cache}/polybar-thermal"
FIFO="${XDG_RUNTIME_DIR:-/tmp}/polybar-fan.fifo"
cyan="#67d4f0"
orange="#f4b860"
fan_icon=$'\uf863'
temp_icon=$'\uf2c7'

[ -p "$FIFO" ] || mkfifo "$FIFO"
exec {sfd}<>"$FIFO"

# Discover hwmon paths once at startup (avoids forking `sensors` + `awk` every 15s)
TEMP_FILE=""
FAN_FILE=""
for h in /sys/class/hwmon/hwmon*; do
    [ -r "$h/name" ] || continue
    read -r hname < "$h/name"
    case "$hname" in
        k10temp|coretemp)
            [ -r "$h/temp1_input" ] && TEMP_FILE="$h/temp1_input"
            ;;
        dell_smm)
            [ -r "$h/fan1_input" ] && FAN_FILE="$h/fan1_input"
            [ -z "$TEMP_FILE" ] && [ -r "$h/temp2_input" ] && TEMP_FILE="$h/temp2_input"
            ;;
    esac
done

render() {
    local mode="fan" raw value line
    [ -r "$STATE" ] && read -r mode < "$STATE"
    if [ "$mode" = "temp" ]; then
        if [ -r "$TEMP_FILE" ] && read -r raw < "$TEMP_FILE" && [ -n "$raw" ]; then
            printf -v value '%d.%d°C' "$((raw / 1000))" "$(((raw % 1000) / 100))"
        else
            value="--"
        fi
        printf -v line '%%{F%s}%s%%{F-}%%{O8}%s' "$orange" "$temp_icon" "$value"
    else
        if [ -r "$FAN_FILE" ] && read -r raw < "$FAN_FILE" && [ -n "$raw" ]; then
            local tenths=$(( (raw + 50) / 100 ))
            printf -v value '%d.%dk' "$((tenths / 10))" "$((tenths % 10))"
        else
            value="--"
        fi
        printf -v line '%%{F%s}%s%%{F-}%%{O8}%s' "$cyan" "$fan_icon" "$value"
    fi
    if [ "$line" != "$last" ]; then
        printf '%s\n' "$line" || exit 0
        last=$line
    fi
}

last=""
render

while true; do
    read -r -t 15 -u "$sfd" 2>/dev/null || true
    render
done
