#!/bin/bash
# Lay out screens left→right at native resolution, each at its highest supported
# refresh rate (side Dell S2721Ds at native 2560x1440 @ 75 Hz with 60 Hz MST
# fallback; middle Dell G2723HN at native 1920x1080 @ 120 Hz superscaled via
# --scale-from 2560x1440 so text and geometry match across all three 27" panels).
# Laptop leftmost when the lid is open with <3 externals; turned off when the lid
# is closed with any external, or whenever 3+ externals are connected (lid open
# for airflow). Re-run by display-watch.sh on lid / hotplug.

FORCE=0
PROBE=0
for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        --probe) PROBE=1 ;;
    esac
done

# One run at a time: an i3 reload (exec_always) and display-watch.sh can fire together.
# A second run waits, then lays out again with the then-current state.
exec {LOCKFD}>"${XDG_RUNTIME_DIR:-/tmp}/monitors.lock"
flock -w 30 "$LOCKFD" || exit 1

# Use --current (~10 ms) for i3 reloads; full --query (~840 ms MST probe) on hotplug (--probe/--force).
if [ "$PROBE" -eq 1 ] || [ "$FORCE" -eq 1 ]; then
    Q=$(xrandr --query)
else
    Q=$(xrandr --current)
fi
# Parse connected outputs once (avoids dozens of grep subshells)
declare -A CONN
while read -r o st _; do
    [ "$st" = connected ] && CONN[$o]=1
done <<<"$Q"
connected() { [ -n "${CONN[$1]:-}" ]; }

# External outputs in fallback order (known screens are placed by serial below).
# DisplayPort-1/-2 = USB-C MST hub, HDMI-A-0 = HDMI port, DisplayPort-0 = USB-C direct.
ORDER=(DisplayPort-1 HDMI-A-0 DisplayPort-2 DisplayPort-0)
# The hub's MST ports get renumbered (DisplayPort-3, -4, …) each time it
# reconnects (resume, replug): append every other output xrandr reports.
while read -r o _; do
    [[ $o == eDP* || " ${ORDER[*]} " == *" $o "* ]] || ORDER+=("$o")
done < <(grep -E '^[A-Za-z].* (dis)?connected' <<<"$Q")

# Preferred (native) resolution for an output, falling back to its first mode.
natmode() { awk -v o="$1" '
    $1 == o && $2 == "connected" { f = 1; next }
    /^[^ ]/ { f = 0 }
    f && /^   [0-9]+x[0-9]+/ {
        if (!first) first = $1
        if ($0 ~ /\+/) { print $1; found = 1; exit }
    }
    END { if (!found && first) print first }' <<<"$Q"; }

# Highest refresh rate offered for a specific output + mode.
# On HDMI, prefer CVT-RB PC timing (e.g. 119.98 Hz @ 285.5 MHz) over CEA TV timing
# (120.00 Hz @ 297 MHz) when within 0.05 Hz of max (lower TMDS clock/heat).
maxrate() { awk -v o="$1" -v mode="$2" -v hdmi="$([[ $1 == HDMI* ]] && echo 1 || echo 0)" '
    $1 == o && $2 == "connected" { f = 1; next }
    /^[^ ]/ { f = 0 }
    f && $1 == mode {
        for (i = 2; i <= NF; i++) {
            r = $i + 0
            if (r > 0) rates[++n] = r
            if (r > m) m = r
        }
        s = 1
    }
    END {
        if (!s) exit
        best = m
        if (hdmi) {
            for (i = 1; i <= n; i++) {
                d = m - rates[i]
                if (d > 0.005 && d <= 0.05) { best = rates[i]; break }
            }
        }
        print best
    }' <<<"$Q"; }

# Preferred (+) refresh rate for a specific output + mode (60 Hz MST fallback).
prefrate() { awk -v o="$1" -v mode="$2" '
    $1 == o && $2 == "connected" { f = 1; next }
    /^[^ ]/ { f = 0 }
    f && $1 == mode {
        for (i = 2; i <= NF; i++) {
            if ($i ~ /\+/) { print $i + 0; exit }
        }
        print $2 + 0; exit
    }' <<<"$Q"; }

# Known monitors are placed by their EDID serial, not the port name: the two
# Dells on the MST hub can swap DisplayPort-1/-2 between plugs. Physical
# left→right: Dell 114MP43, Dell G2723HN G8RB5P3, Dell 711MP43. Unknown monitors follow
# in ORDER.
SERIALS=(114MP43 G8RB5P3 711MP43)
# EDIDs from the kernel (no second Xorg probe). DRM connectors count from 1, the
# amdgpu xrandr names from 0: card1-DP-2 = DisplayPort-1, card1-HDMI-A-1 = HDMI-A-0
# (checked byte-for-byte against `xrandr --verbose`).
declare -A EDID
for d in /sys/class/drm/card*-*; do
    [ "$(cat "$d/status" 2>/dev/null)" = connected ] || continue
    c=${d##*/}; c=${c#card*-}; t=${c%-*}; i=${c##*-}
    case $t in DP) o=DisplayPort-$((i - 1)) ;; HDMI-A) o=HDMI-A-$((i - 1)) ;; *) continue ;; esac
    EDID[$o]=$(od -An -tx1 "$d/edid" 2>/dev/null | tr -d ' \n')
done
hexof() { printf %s "$1" | od -An -tx1 | tr -d ' \n'; }
declare -A SHEX
for s in "${SERIALS[@]}"; do SHEX[$s]=$(hexof "$s"); done

# Outputs whose EDID matches none of SERIALS (e.g. a replacement monitor).
known() { local s; for s in "${SERIALS[@]}"; do [[ ${EDID[$1]:-} == *"${SHEX[$s]}"* ]] && return 0; done; return 1; }
UNKNOWN=()
for o in "${ORDER[@]}"; do connected "$o" && ! known "$o" && UNKNOWN+=("$o"); done

EXT=() placed=" "
for s in "${SERIALS[@]}"; do
    h=${SHEX[$s]} hit=
    for o in "${ORDER[@]}"; do
        [[ $placed == *" $o "* ]] && continue
        if connected "$o" && [[ ${EDID[$o]} == *"$h"* ]]; then
            EXT+=("$o"); placed+="$o "; hit=1; break
        fi
    done
    # A known screen is missing: an unknown one takes its slot (new monitor
    # in the same spot), so the layout keeps its left→right order.
    if [ -z "$hit" ] && [ ${#UNKNOWN[@]} -gt 0 ]; then
        EXT+=("${UNKNOWN[0]}"); placed+="${UNKNOWN[0]} "; UNKNOWN=("${UNKNOWN[@]:1}")
    fi
done
for o in "${ORDER[@]}"; do
    [[ $placed == *" $o "* ]] || ! connected "$o" || EXT+=("$o")
done

LID=open
grep -qs closed /proc/acpi/button/lid/*/state && LID=closed

SCREENS=()
if [ ${#EXT[@]} -eq 0 ] || { [ "$LID" = open ] && [ ${#EXT[@]} -lt 3 ]; }; then
    SCREENS+=(eDP)
fi
SCREENS+=("${EXT[@]}")

# Primary: laptop if on, else the middle external
if [ "${SCREENS[0]}" = eDP ]; then PRIMARY=eDP
else PRIMARY=${SCREENS[$(( (${#SCREENS[@]} - 1) / 2 ))]}; fi

# Collect native modes; match logical height across external monitors so text
# and cursor movement stay consistent while every panel runs at native pixels.
declare -A MODE W H LW LH
ext_max_h=0
for o in "${SCREENS[@]}"; do
    m=$(natmode "$o")
    [ -z "$m" ] && m="1920x1080"
    MODE[$o]=$m
    W[$o]=${m%x*}
    H[$o]=${m#*x}
    [ "$o" != eDP ] && (( H[$o] > ext_max_h )) && ext_max_h=${H[$o]}
done

max_h=0
for o in "${SCREENS[@]}"; do
    if [ "$o" != eDP ] && (( ext_max_h > H[$o] )); then
        LW[$o]=$(( W[$o] * ext_max_h / H[$o] ))
        LH[$o]=$ext_max_h
    else
        LW[$o]=${W[$o]}
        LH[$o]=${H[$o]}
    fi
    (( LH[$o] > max_h )) && max_h=${LH[$o]}
done

build_args() {
    local dp_mode=$1   # max | pref (MST bandwidth fallback)
    ARGS=()
    DESIRED=""
    local x=0 o m y r prim
    for o in "${SCREENS[@]}"; do
        m=${MODE[$o]}
        y=$(( (max_h - LH[$o]) / 2 ))
        ARGS+=(--output "$o" --mode "$m" --pos "${x}x${y}" --rotate normal)
        if (( LW[$o] != W[$o] || LH[$o] != H[$o] )); then
            ARGS+=(--scale-from "${LW[$o]}x${LH[$o]}" --filter bilinear)
        else
            ARGS+=(--scale 1x1)
        fi
        if [ "$dp_mode" = pref ] && [[ $o == DisplayPort* ]]; then
            r=$(prefrate "$o" "$m")
        else
            r=$(maxrate "$o" "$m")
        fi
        [ -n "$r" ] && ARGS+=(--rate "$r")
        prim=""
        if [ "$o" = "$PRIMARY" ]; then
            ARGS+=(--primary)
            prim="primary "
        fi
        # HDMI high-refresh modes are TV (CEA) modes, so "Automatic" picks limited
        # 16-235 range; clamp bpc to 8 (matches panel, saves TMDS headroom) and
        # tag Graphics to disable TV post-processing.
        if [[ $o == HDMI* ]]; then
            ARGS+=(--set "Broadcast RGB" Full --set "max bpc" 8 --set "content type" Graphics)
        fi
        DESIRED+="${o}:${prim}${LW[$o]}x${LH[$o]}+${x}+${y}:${m}:${r}"$'\n'
        x=$((x + LW[$o]))
    done
    for o in eDP "${ORDER[@]}"; do
        [[ " ${SCREENS[*]} " == *" $o "* ]] || ARGS+=(--output "$o" --off)
    done
}

# Check if xrandr already matches the desired layout (avoids flicker + work on i3 reload)
layout_matches() {
    local cur o line geom mode rate
    cur=""
    for o in "${SCREENS[@]}"; do
        line=$(grep "^$o connected " <<<"$Q")
        geom=$(awk '{ if ($3 == "primary") print "primary " $4; else print $3 }' <<<"$line")
        [[ $geom =~ ^[a-z\ ]*[0-9]+x[0-9]+\+[0-9]+\+[0-9]+$ ]] || return 1
        read -r mode rate < <(awk -v o="$o" '
            $1 == o && $2 == "connected" { f = 1; next }
            /^[^ ]/ { f = 0 }
            f && /\*/ {
                for (i = 2; i <= NF; i++) if ($i ~ /\*/) { print $1, $i + 0; exit }
            }' <<<"$Q")
        cur+="${o}:${geom}:${mode}:${rate}"$'\n'
    done
    # Ensure no disabled output is still active
    for o in eDP "${ORDER[@]}"; do
        [[ " ${SCREENS[*]} " == *" $o "* ]] && continue
        grep -qE "^$o (dis)?connected (primary )?[0-9]+x[0-9]+\+" <<<"$Q" && return 1
    done
    [ "$cur" = "$DESIRED" ]
}

build_args max
NEED_APPLY=1
if [ "$FORCE" -eq 0 ] && layout_matches; then
    NEED_APPLY=0
fi

if [ "$NEED_APPLY" -eq 1 ]; then
    if ! xrandr "${ARGS[@]}" 2>/dev/null; then
        # MST hub bandwidth cap (e.g. 2-lane HBR3): fall back DP outputs to preferred 60 Hz
        build_args pref
        xrandr "${ARGS[@]}"
    fi
    # Re-apply warm night-light gamma if toggled on (xrandr mode changes reset gamma)
    [ -x "$HOME/.config/i3/night-light.sh" ] && "$HOME/.config/i3/night-light.sh" reapply
fi

# Pin workspaces 1, 2, 3… to screens left→right only when layout changed or pin file differs
WSCONF="$HOME/.cache/i3/workspaces.conf"
mkdir -p "${WSCONF%/*}"
new=$(n=1; for o in "${SCREENS[@]}"; do echo "workspace $n output $o"; n=$((n + 1)); done)
WS_CHANGED=0
[ "$new" != "$(cat "$WSCONF" 2>/dev/null)" ] && WS_CHANGED=1

if [ "$NEED_APPLY" -eq 1 ] || [ "$WS_CHANGED" -eq 1 ]; then
    # Preserve whichever workspace you were on instead of yanking to workspace 1
    CUR_WS=$(i3-msg -t get_workspaces 2>/dev/null | python3 -c '
import json, sys
try:
    print(next((w["name"] for w in json.load(sys.stdin) if w.get("focused")), ""))
except Exception:
    pass')

    n=1
    for o in "${SCREENS[@]}"; do
        i3-msg "workspace $n, move workspace to output $o" >/dev/null
        n=$((n + 1))
    done
    i3-msg "workspace \"${CUR_WS:-1}\"" >/dev/null

    if [ "$WS_CHANGED" -eq 1 ]; then
        printf '%s\n' "$new" > "$WSCONF"
        i3-msg reload >/dev/null
    fi

    sleep 0.3
    W3="$HOME/.cache/wallpapers/oldworm-2560.jpg"
    [ -f "$W3" ] || W3="$HOME/.config/i3/oldworm.jpg"
    # --bg-fill preserves aspect ratio (no stretching 16:10 onto 16:9); 4 args cover eDP + 3 externals
    feh --no-fehbg --bg-fill \
        "$HOME/.config/i3/stormtrooperblue.jpg" \
        "$HOME/.config/i3/lockscreen.png" \
        "$W3" \
        "$HOME/.config/i3/stormtrooperblue.jpg"

    # Keep the lock screen's pre-rendered image in step with the new layout (background).
    "$HOME/.config/i3/lock.sh" render {LOCKFD}>&- >/dev/null 2>&1 &
fi
