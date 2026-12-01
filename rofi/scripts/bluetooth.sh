#!/usr/bin/env bash
# Lightweight Bluetooth menu: connect/disconnect paired devices, power on/off.
# Never scans, so it can't get flooded by nearby devices the way blueman's
# window does. "Pair new device" opens blueman for the rare pairing job.

notify() { notify-send -a osd -i bluetooth -h string:x-canonical-private-synchronous:bt "Bluetooth" "$1"; }

powered=$(bluetoothctl show | awk '/Powered:/ {print $2}')

rows=()
menu=""
if [[ $powered == yes ]]; then
    while read -r _ mac name; do
        [[ -z $mac ]] && continue
        if bluetoothctl info "$mac" | grep -q "Connected: yes"; then
            menu+="  $name  ✓"$'\n'
        else
            menu+="  $name"$'\n'
        fi
        rows+=("dev $mac $name")
    done < <(bluetoothctl devices Paired)
    menu+="⏻  Turn Bluetooth off"$'\n'; rows+=("off")
else
    menu+="⏻  Turn Bluetooth on"$'\n'; rows+=("on")
fi
menu+="+  Pair new device…"; rows+=("pair")

idx=$(rofi -dmenu -i -p "Bluetooth" -format i -no-custom <<< "$menu") || exit 0
read -r action mac name <<< "${rows[$idx]}"

case $action in
    on)   bluetoothctl power on >/dev/null && notify "On" ;;
    off)  bluetoothctl power off >/dev/null && notify "Off" ;;
    pair)
        # Short, bounded scan; only show devices that advertise a real name.
        notify "Scanning for 8s — put the device in pairing mode"
        bluetoothctl --timeout 8 scan on >/dev/null 2>&1
        found=$(comm -23 <(bluetoothctl devices | sort) <(bluetoothctl devices Paired | sort) \
            | awk '{mac=$2; $1=$2=""; sub(/^  /,""); n=$0; m=mac; gsub(":","-",m); if (n != m) print mac"\t"n}')
        [[ -z $found ]] && { notify "No devices found"; exit 0; }
        pick=$(cut -f2 <<< "$found" | rofi -dmenu -i -p "Pair" -format i -no-custom) || exit 0
        IFS=$'\t' read -r mac name <<< "$(sed -n "$((pick + 1))p" <<< "$found")"
        notify "Pairing $name…"
        if timeout 30 bluetoothctl pair "$mac" >/dev/null 2>&1; then
            bluetoothctl trust "$mac" >/dev/null
            timeout 15 bluetoothctl connect "$mac" >/dev/null 2>&1
            notify "Paired $name"
        else
            notify "Pairing $name failed"
        fi ;;
    dev)
        if bluetoothctl info "$mac" | grep -q "Connected: yes"; then
            bluetoothctl disconnect "$mac" >/dev/null && notify "Disconnected $name"
        else
            notify "Connecting $name…"
            if timeout 15 bluetoothctl connect "$mac" >/dev/null 2>&1; then
                notify "Connected $name"
            else
                notify "Couldn't reach $name — is it on and on this laptop's channel?"
            fi
        fi ;;
esac
