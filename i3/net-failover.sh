#!/usr/bin/env bash
# Network failover for hackathons: if the current Wi-Fi stays connected but has
# no internet for ~30 s, switch to the phone hotspot. Every few minutes on the
# hotspot, try the previous network again (saves phone data/battery); if it's
# still dead, come straight back and wait longer before the next try.
# Captive portals ("sign in to Wi-Fi") never trigger a switch, just a reminder.
# If Wi-Fi drops entirely, NetworkManager itself falls back to the hotspot
# (it has a lower autoconnect priority than every other saved network).
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/net-failover.lock"; flock -n 9 || exit 0 # one instance only

HOTSPOT="Giedi Prime"
CHECK=10 # seconds between checks
STRIKES=3 # failed checks in a row before switching

say() { notify-send -a osd -i network-wireless -h string:x-canonical-private-synchronous:net-failover "Network" "$1"; }
current() { nmcli -t -f NAME,TYPE con show --active | awk -F: '$2=="802-11-wireless"{print $1; exit}'; }
visible() { nmcli -t -f SSID dev wifi list --rescan auto 2>/dev/null | grep -qxF "$1"; }

strikes=0 venue="" retry_at=0 backoff=300 portal_told=""
while sleep "$CHECK"; do
    [[ $(nmcli radio wifi) == enabled ]] || { strikes=0; continue; }
    net=$(current)
    [[ -n $net ]] || { strikes=0; continue; } # not connected: NetworkManager handles it
    state=$(nmcli networking connectivity check 2>/dev/null)

    if [[ $net == "$HOTSPOT" ]]; then
        strikes=0
        # Time to give the previous network another chance?
        if [[ -n $venue ]] && ((SECONDS >= retry_at)) && visible "$venue"; then
            if nmcli con up "$venue" >/dev/null 2>&1 && sleep 8 &&
                [[ $(nmcli networking connectivity check) == full ]]; then
                say "Back on $venue"
                venue="" backoff=300
            else
                nmcli con up "$HOTSPOT" >/dev/null 2>&1
                backoff=$((backoff * 2 > 1800 ? 1800 : backoff * 2))
                retry_at=$((SECONDS + backoff))
            fi
        fi
        continue
    fi

    case $state in
        full) strikes=0 portal_told="" ;;
        portal)
            strikes=0
            [[ $portal_told == "$net" ]] || { say "$net needs a sign-in — open any http:// page in the browser"; portal_told=$net; }
            ;;
        *)
            ((++strikes < STRIKES)) && continue
            strikes=0
            if visible "$HOTSPOT" && nmcli con up "$HOTSPOT" >/dev/null 2>&1; then
                venue=$net backoff=300 retry_at=$((SECONDS + 300))
                say "$net has no internet — switched to $HOTSPOT"
            else
                say "$net has no internet, and $HOTSPOT isn't on. Turn on your phone's hotspot."
            fi
            ;;
    esac
done
