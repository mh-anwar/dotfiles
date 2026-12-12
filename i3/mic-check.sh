#!/bin/bash
# Mic A/B check: a notification with buttons to play your voice without
# processing (Before) and through EasyEffects (After), and to record a fresh
# 8-second sample of both. Clips live in ~/Music/mic-test/.
#   mic-check.sh          show the player (records first if there are no clips)
#   mic-check.sh record   record a new sample, then show the player
DIR=~/Music/mic-test
RAW=alsa_input.pci-0000_04_00.6.HiFi__Headset__source
TAG=(-a "Mic check" -i audio-input-microphone -h string:x-dunst-stack-tag:mic-check)
mkdir -p "$DIR"

rec() {
    notify-send "${TAG[@]}" -t 9000 "Recording… talk now" "8 seconds, at your normal volume and distance"
    # dont-move: otherwise EasyEffects reroutes the raw recording through itself
    timeout 8 pw-record -P '{ node.dont-move = true }' --target "$RAW" --channels 1 "$DIR/before.wav" &
    timeout 8 pw-record -P '{ node.dont-move = true }' --target easyeffects_source --channels 1 "$DIR/after.wav"
    wait
}

[ "$1" = record ] || [ ! -f "$DIR/after.wav" ] && rec

player=""
stop() { [ -n "$player" ] && kill "$player" 2>/dev/null; player=""; }
trap stop EXIT
status="Press Before or After to hear each one"
while :; do
    act=$(notify-send "${TAG[@]}" -t 0 -A before=Before -A after=After -A record="Record new" \
          "Mic check" "$status")
    stop
    case "$act" in
        before|after)
            paplay "$DIR/$act.wav" & player=$!
            status="Playing: ${act^} — press the other to compare" ;;
        record) rec; status="New sample recorded — press Before or After" ;;
        *) exit 0 ;;  # dismissed
    esac
done
