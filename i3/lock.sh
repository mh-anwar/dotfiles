#!/usr/bin/env bash
# One locker for everything.
#   lock.sh now     manual lock ($mod+Shift+p, power menu): always locks, pauses media
#   lock.sh         xss-lock: idle (skipped while audio plays or a window is fullscreen)
#                   and before suspend (--transfer-sleep-lock: XSS_SLEEP_LOCK_FD is set)
#   lock.sh render  pre-render the blurred wallpaper into tmpfs (login, monitor change)
#
# Locking never waits on ImageMagick: on a cache miss it locks on solid #101010 at once
# and renders in the background for next time. Only one lock at a time (flock), the
# screen powers off 60 s into the lock, notifications are held until unlock.

WALL=$HOME/.config/i3/storm.jpg
RUN=${XDG_RUNTIME_DIR:-/tmp}/lock
BG=101010
NOTIFYCTL=$HOME/.config/notifyd/notifyctl
mkdir -p -m 700 "$RUN"

# Active monitor geometries ("WxH+X+Y" per line), read from X without probing connectors.
monitors() {
    xrandr --listactivemonitors 2>/dev/null | awk 'NR > 1 {
        split($3, a, /[\/x+]/)          # W/mmW x H/mmH +X+Y
        print a[1] "x" a[3] "+" a[5] "+" a[6] }' | sort
}

cache_key() {
    { monitors; stat -c %Y-%s "$WALL" 2>/dev/null; } | md5sum | cut -c1-16
}

render() {
    exec 8>"$RUN/render.lock"
    flock 8                                           # one renderer; later callers re-check
    local key mons tw=0 th=0 args=() g w h x y
    key=$(cache_key)
    [ -s "$RUN/$key.raw" ] && [ -s "$RUN/$key.dim" ] && { echo "$key" >"$RUN/current"; return 0; }
    mons=$(monitors)
    [ -n "$mons" ] && [ -r "$WALL" ] || return 1
    while read -r g; do
        w=${g%%x*}; g=${g#*x}; h=${g%%+*}; g=${g#*+}; x=${g%%+*}; y=${g#*+}
        (( x + w > tw )) && tw=$((x + w))
        (( y + h > th )) && th=$((y + h))
        # cover-crop, cheap blur (downscale → blur → smooth upscale), dim
        args+=( \( "$WALL" -resize "${w}x${h}^" -gravity center -extent "${w}x${h}"
                   -scale 10% -blur 0x3 -resize "${w}x${h}!"
                   -fill black -colorize 45% \)
                -gravity northwest -geometry "+${x}+${y}" -composite )
    done <<<"$mons"
    nice -n19 magick -size "${tw}x${th}" "xc:#$BG" "${args[@]}" -depth 8 "RGB:$RUN/$key.raw.tmp" || {
        rm -f "$RUN/$key.raw.tmp"; return 1; }
    echo "${tw}x${th}" >"$RUN/$key.dim"
    mv -f "$RUN/$key.raw.tmp" "$RUN/$key.raw"
    echo "$key" >"$RUN/current"
    for f in "$RUN"/*.raw "$RUN"/*.dim; do
        [[ -e $f && $f != "$RUN/$key".* ]] && rm -f "$f"
    done
    return 0
}

[ "$1" = render ] && { render; exit; }

# Valid xss-lock sleep-lock fd (closing it lets the suspend go ahead).
SLEEP_FD=
[[ $XSS_SLEEP_LOCK_FD =~ ^[0-9]+$ ]] && SLEEP_FD=$XSS_SLEEP_LOCK_FD
release_sleep() { [ -n "$SLEEP_FD" ] && eval "exec $SLEEP_FD>&-"; SLEEP_FD=; }

# Already locked (double-press, idle while locked, suspend while locked, or any other
# i3lock on screen): do nothing.
exec {HELD}>"$RUN/held"
if ! flock -n "$HELD" || pgrep -xu "$UID" i3lock >/dev/null; then
    release_sleep
    exit 0
fi

# Idle policy: never lock under a video, a call or slides. Suspend always locks.
if [ "$1" != now ] && [ -z "$SLEEP_FD" ]; then
    if pactl list sink-inputs 2>/dev/null | grep -q 'Corked: no'; then
        xset s reset; exit 0
    fi
    if i3-msg -t get_tree 2>/dev/null | python3 -c '
import json, sys
def walk(n):
    if n.get("focused"):
        sys.exit(0 if n.get("fullscreen_mode") else 1)
    for c in n.get("nodes", []) + n.get("floating_nodes", []):
        walk(c)
walk(json.load(sys.stdin)); sys.exit(1)'; then
        xset s reset; exit 0
    fi
fi

PREV_PAUSE=
LOCKED=
cleanup() {
    xset dpms 0 0 0 2>/dev/null
    if [ -n "$PREV_PAUSE" ]; then
        "$NOTIFYCTL" resume-to "$PREV_PAUSE" 2>/dev/null
    fi
    [ -n "$LOCKED" ] && busctl call org.freedesktop.login1 /org/freedesktop/login1/session/auto \
        org.freedesktop.login1.Session SetLockedHint b false 2>/dev/null
}
trap cleanup EXIT
trap 'exit 1' TERM INT HUP

# Hold notifications (even critical ones) until unlock; restore Focus mode as it was.
p=$("$NOTIFYCTL" paused 2>/dev/null)
if [[ $p =~ ^[0-9]+$ ]]; then
    (( p >= 100 )) && p=0                             # stale lock level from a crash
    PREV_PAUSE=$p
    "$NOTIFYCTL" lock 2>/dev/null
fi

[ "$1" = now ] && playerctl -a pause 2>/dev/null

args=(-e -c "$BG")
key=$(cache_key)
if [ -s "$RUN/$key.raw" ] && [ -s "$RUN/$key.dim" ]; then
    args+=(--raw="$(<"$RUN/$key.dim"):rgb" -i "$RUN/$key.raw")
else
    # for next time; don't wait for it, and don't let it hold the lock or the sleep delay
    ( release_sleep; render ) {HELD}>&- >/dev/null 2>&1 &
fi

xset dpms 0 0 60 2>/dev/null

# Without -n, i3lock forks once keyboard+pointer are grabbed: exit 0 == screen is locked.
if [ -n "$SLEEP_FD" ]; then
    eval 'i3lock "${args[@]}" '"$SLEEP_FD"'>&-'
else
    i3lock "${args[@]}"
fi
rc=$?
release_sleep                                         # locked (or failed): let suspend go on
[ $rc -eq 0 ] || exit $rc

LOCKED=1
busctl call org.freedesktop.login1 /org/freedesktop/login1/session/auto \
    org.freedesktop.login1.Session SetLockedHint b true 2>/dev/null

pid=$(pgrep -nxu "$UID" i3lock)
[ -n "$pid" ] && waitpid -e "$pid" 2>/dev/null
exit 0
