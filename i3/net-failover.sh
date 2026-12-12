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
CHECK=60      # seconds between checks while the internet works
SUSPECT=10    # ...and while it looks down (so a dead network is still caught in ~30 s)
STRIKES=3     # failed checks in a row before switching
PROBE=http://connectivity-check.ubuntu.com/  # NetworkManager's own check URL (HTTP 204, empty body)

say() { notify-send -a osd -i network-wireless -h string:x-canonical-private-synchronous:net-failover "Network" "$1"; }
current() { nmcli -t -f NAME,TYPE con show --active | awk -F: '$2=="802-11-wireless"{print $1; exit}'; }
# Saved connection names can differ from the network's SSID: look the SSID up
ssid_of() { nmcli -g 802-11-wireless.ssid connection show "$1" 2>/dev/null; }
visible() {
    local ssid; ssid=$(ssid_of "$1"); ssid=${ssid:-$1}
    nmcli -t -f SSID dev wifi list --rescan auto 2>/dev/null | grep -qxF "$ssid"
}
# full / portal / none. NetworkManager's own connectivity checking is switched off
# on this machine (its cached state just says "full" whenever there's a route), so
# probe ourselves: one tiny HTTP request a minute (~1.4k/day, ~0 bytes of body),
# never on the metered hotspot.
connectivity() {
    if [[ $(busctl get-property org.freedesktop.NetworkManager /org/freedesktop/NetworkManager \
            org.freedesktop.NetworkManager ConnectivityCheckEnabled 2>/dev/null) == "b true" ]]; then
        nmcli -g CONNECTIVITY general 2>/dev/null   # cached by NM, no request from us
        return
    fi
    local code
    code=$(curl -s -o /dev/null -m 6 -w '%{http_code}' "$PROBE" 2>/dev/null)
    case $code in
        204) echo full ;;
        000 | "") echo none ;;
        *) echo portal ;;  # redirect / login page instead of the empty 204
    esac
}

strikes=0 venue="" retry_at=0 backoff=300 portal_told=""
while sleep $((strikes ? SUSPECT : CHECK)) 9>&-; do  # (9>&-: a leftover sleep mustn't hold the lock)
    [[ $(nmcli radio wifi) == enabled ]] || { strikes=0; continue; }
    net=$(current)
    [[ -n $net ]] || { strikes=0; continue; } # not connected: NetworkManager handles it

    if [[ $net == "$HOTSPOT" ]]; then
        strikes=0
        # Time to give the previous network another chance?
        if [[ -n $venue ]] && ((SECONDS >= retry_at)) && visible "$venue"; then
            if nmcli con up "$venue" >/dev/null 2>&1 && sleep 8 &&
                [[ $(connectivity) == full ]]; then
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

    state=$(connectivity)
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
