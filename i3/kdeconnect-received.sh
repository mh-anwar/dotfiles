#!/usr/bin/env bash
# When KDE Connect receives a file from the phone, show a notification with
# Open / Show in folder buttons. Autostarted from i3/config.
dbus-monitor --session "type='signal',interface='org.kde.kdeconnect.device.share',member='shareReceived'" 2>/dev/null |
while read -r line; do
    [[ $line =~ ^string\ \"(.*)\"$ ]] || continue
    url=${BASH_REMATCH[1]}
    path=$(python3 -c 'import sys,urllib.parse as u; print(u.unquote(u.urlparse(sys.argv[1]).path))' "$url")
    [ -e "$path" ] || continue
    (
        act=$(notify-send -a "KDE Connect" -i kdeconnect -A open=Open -A folder="Show in folder" \
              "Received from phone" "$(basename "$path")")
        case $act in
            open)   xdg-open "$path" ;;
            folder) nautilus --select "$path" ;;
        esac
    ) >/dev/null 2>&1 &
done
