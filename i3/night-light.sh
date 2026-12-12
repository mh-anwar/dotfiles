#!/usr/bin/env bash
# Toggle warm night-light color temperature across all active monitors.
# Uses xsct if installed, else pure xrandr --gamma (zero daemon overhead).
STATE="${XDG_CACHE_HOME:-$HOME/.cache}/night-light"
WARM_TEMP=4200
WARM_GAMMA="1.0:0.84:0.68"

apply_state() {
    local mode=$1
    if command -v xsct >/dev/null 2>&1; then
        [ "$mode" = on ] && xsct "$WARM_TEMP" || xsct 6500
    else
        local g="1.0:1.0:1.0"
        [ "$mode" = on ] && g="$WARM_GAMMA"
        for o in $(xrandr --listactivemonitors | awk 'NR>1{print $NF}'); do
            xrandr --output "$o" --gamma "$g"
        done
    fi
}

case "${1:-toggle}" in
    on)
        echo on > "$STATE"
        apply_state on
        notify-send -a osd -i display-brightness-symbolic -h string:x-canonical-private-synchronous:night-light "Night Light" "On (warm)"
        ;;
    off)
        echo off > "$STATE"
        apply_state off
        notify-send -a osd -i display-brightness-symbolic -h string:x-canonical-private-synchronous:night-light "Night Light" "Off (neutral)"
        ;;
    reapply)
        [ "$(cat "$STATE" 2>/dev/null)" = on ] && apply_state on
        ;;
    toggle)
        if [ "$(cat "$STATE" 2>/dev/null)" = on ]; then
            "$0" off
        else
            "$0" on
        fi
        ;;
esac
