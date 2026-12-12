#!/bin/bash
# Keeps the mic level where it sounds right, so neither you (pwvucontrol,
# alsamixer, a stray scroll) nor an app's "auto adjust mic" can knock it off.
# Event-driven: whenever PipeWire reports a change, it puts back
#   - the D4 Mini headset input at LEVEL (38% = ~-26 dBFS speech, no clipping)
#   - every app's recording stream from it / from EasyEffects at 100%
# Mute is left alone (that's the mic key). Autostarted from i3.
MIC=alsa_input.pci-0000_04_00.6.HiFi__Headset__source
LEVEL=38%
WATCH="$MIC easyeffects_source"
last_note=0

# One instance only (i3 reloads / re-runs autostarts would otherwise stack copies)
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/mic-guard.lock"
flock -n 9 || exit 0
# Take our helpers (pactl/gdbus pipeline) down with us so none are orphaned
trap 'trap - TERM EXIT; kill 0 2>/dev/null' EXIT TERM INT HUP

vol() { pactl get-source-volume "$1" 2>/dev/null | grep -o '[0-9]*%' | head -1; }

note() {  # tell the user once a minute at most, so a slider drag isn't a flood
    (( $(date +%s) - last_note < 60 )) && return
    last_note=$(date +%s)
    notify-send -a "Mic" -i audio-input-microphone -u low -h string:x-dunst-stack-tag:mic-guard \
        "Mic level is set automatically" "$1"
}

enforce() {
    local v
    v=$(vol "$MIC")
    if [ -n "$v" ] && [ "$v" != "$LEVEL" ]; then
        pactl set-source-volume "$MIC" "$LEVEL"
        note "Put the mic back to $LEVEL (it was $v)."
    fi
    # App recording streams (Discord, browser, OBS…) attached to the mic or EasyEffects
    local ids
    ids=$(pactl list short sources | awk -v w=" $WATCH " 'index(w, " " $2 " ") {print $1}' | tr '\n' ' ')
    # Read via process substitution (not a pipe) so note() updates last_note in
    # this shell, keeping the once-a-minute limit working.
    while read -r id src _; do
        [[ " $ids " == *" $src "* ]] || continue
        v=$(pactl list source-outputs | awk -v id="#$id" '$0 ~ "^Source Output " {f = ($3 == id)} f && /^\tVolume:/ {print $5; exit}')
        if [ -n "$v" ] && [ "$v" != "100%" ]; then
            pactl set-source-output-volume "$id" 100%
            note "Reset an app's mic stream from $v to 100%."
        fi
    done < <(pactl list short source-outputs)
}

# Only source / app-stream events (pactl itself makes a constant churn of client events).
# Outer loop: if PipeWire restarts, pactl exits — wait and resubscribe.
while :; do
    enforce
    while read -r _; do
        # drain the burst (one slider drag = dozens of events), then fix once
        while read -r -t 0.3 _; do :; done
        enforce
    done < <(pactl subscribe 2>/dev/null 9>&- | grep --line-buffered -E "'(change|new)' on source")
    sleep 2
done
