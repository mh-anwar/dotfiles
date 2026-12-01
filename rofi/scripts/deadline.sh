#!/usr/bin/env bash
# Deadlines (hackathon submission, assignments, anything). One list is shared by
# polybar, the dashboard clock tile and the warnings, so they always agree.
#   deadline.sh                  window to add / remove deadlines (deadline-ui.py, $mod+t)
#   deadline.sh add WHEN NAME    WHEN is anything `date -d` takes: "14:00", "fri 23:59", "+24 hours"
#   deadline.sh rm NAME
#   deadline.sh status           nearest deadline for polybar ("" when none); also sends the
#                                1 day / 2 h / 30 min / time's-up warnings, once each
# List: ~/.local/share/deadlines/list, one "unix-time<TAB>name" per line.
dir="$HOME/.local/share/deadlines"
file="$dir/list"
mkdir -p "$dir"
touch "$file"

say() { notify-send -a deadline "$@"; }

# rewrite AWK-ARGS...: filter the list through awk and replace it atomically. Every bar
# runs `status` on its own timer, so writes take a lock and use a unique temp file
# (a shared list.tmp let one bar's mv steal another's file and print the error on the bar).
rewrite() {
    (
        flock 9
        local tmp
        tmp=$(mktemp "$file.XXXXXX") || exit 1
        awk -F'\t' "$@" "$file" | sort -n >"$tmp" && mv -f "$tmp" "$file" || rm -f "$tmp"
    ) 9>"$dir/.lock"
}
fmt_when() { date -d "@$1" '+%a %-d %b, %H:%M'; }
fmt_left() { # seconds -> "2d 3h" / "4h 12m" / "25m"
    local s=$1 d h m
    d=$((s / 86400)) h=$((s % 86400 / 3600)) m=$((s % 3600 / 60))
    if ((d)); then echo "${d}d ${h}h"; elif ((h)); then echo "${h}h ${m}m"; else echo "${m}m"; fi
}

# Upcoming deadlines (plus ones that passed less than an hour ago), soonest first.
# Older ones are dropped from the list for good.
live() {
    local now cutoff
    now=$(date +%s) cutoff=$((now - 3600))
    rewrite -v c="$cutoff" '$1 >= c'
    cat "$file"
}

add() { # add WHEN NAME
    local when name=$2
    when=$(date -d "$1" +%s 2>/dev/null) || { say "Deadline" "Couldn't read the time “$1”"; return 1; }
    # A bare time that already passed today ("9:00" at 23:00) means tomorrow.
    ((when <= $(date +%s))) && [[ $1 =~ ^[0-9:apmAPM\ ]+$ ]] && when=$((when + 86400))
    rm_name "$name" quiet
    printf '%s\t%s\n' "$when" "$name" >>"$file"
    rm -rf "$dir/warned-${name//\//_}"-*
    # Don't warn about thresholds it was already past when added.
    local left=$((when - $(date +%s))) key
    for key in 1d:86400 2h:7200; do
        ((left <= ${key#*:})) && mkdir -p "$dir/warned-${name//\//_}-${key%%:*}"
    done
    say "Deadline added" "$name · $(fmt_when "$when")"
}

rm_name() { # rm_name NAME [quiet]
    rewrite -v n="$1" '$2 != n'
    rm -rf "$dir/warned-${1//\//_}"-*
    [[ ${2:-} ]] || say "Deadline removed" "$1"
}

# warn NAME KEY TITLE BODY: once per deadline (mkdir is atomic, so three bars can't double-send)
warn() { mkdir "$dir/warned-${1//\//_}-$2" 2>/dev/null && say -u critical "$3" "$4"; }

status() {
    local now when name left first="" count=0
    now=$(date +%s)
    while IFS=$'\t' read -r when name; do
        [[ $when ]] || continue
        left=$((when - now))
        if ((left <= 0)); then warn "$name" up "Time's up: $name" "It's due now."
        else
            ((left <= 86400 && left > 7200)) && warn "$name" 1d "$name due in $(fmt_left "$left")" "$(fmt_when "$when")"
            ((left <= 7200 && left > 1800)) && warn "$name" 2h "$name due in $(fmt_left "$left")" "Start wrapping up."
            ((left <= 1800)) && warn "$name" 30m "$name due in $(fmt_left "$left")" "Finish and submit."
        fi
        ((count++))
        [[ $first ]] || first="$when"$'\t'"$name"
    done < <(live)
    [[ $first ]] || { echo; return; }
    when=${first%%$'\t'*} name=${first#*$'\t'} left=$((when - now))
    local color="#8ab4f8" txt more=""
    ((count > 1)) && more="  %{F#8b8b94}+$((count - 1))%{F-}"
    if ((left <= 0)); then echo "%{F#f47174}$name: time's up%{F-}$more"; return; fi
    ((left <= 7200)) && color="#f4b860"
    ((left <= 1800)) && color="#f47174"
    echo "%{F$color}$name in $(fmt_left "$left")%{F-}$more"
}

menu() {
    local now rows="" when name pick
    now=$(date +%s)
    while IFS=$'\t' read -r when name; do
        [[ $when ]] || continue
        left=$((when - now))
        rows+="$name   <span alpha='55%'>$( ((left > 0)) && echo "in $(fmt_left "$left")" || echo "time's up")  ·  $(fmt_when "$when")</span>"$'\n'
    done < <(live)
    pick=$(printf '%s+ New deadline' "$rows" |
        rofi -dmenu -i -markup-rows -format i -no-custom -p "Deadlines" \
            -mesg "Pick one to remove it, or add a new one") || exit 0
    if [[ $pick -ge $(grep -c . "$file") ]]; then
        name=$(printf '%s\n' "Hackathon submission" "Assignment" "Exam" |
            rofi -dmenu -i -p "What's due?" -mesg "Type a name or pick one") || exit 0
        [[ $name ]] || exit 0
        when=$(printf '%s\n' "+24 hours" "+36 hours" "tomorrow 12:00" "fri 23:59" |
            rofi -dmenu -i -p "When?" -mesg "e.g. “14:00”, “sat 9am”, “nov 30 23:59”, “+48 hours”") || exit 0
        [[ $when ]] && add "$when" "$name"
    else
        name=$(sed -n "$((pick + 1))p" "$file" | cut -f2)
        [[ $(printf 'Remove\nKeep' | rofi -dmenu -i -no-custom -p "$name") == Remove ]] && rm_name "$name"
    fi
}

case "${1:-}" in
    add) add "$2" "${*:3}" ;;
    rm) rm_name "${*:2}" ;;
    status) status ;;
    *) # one window at a time: a second $mod+t focuses the open one
        wmctrl -x -a deadlines.Deadlines 2>/dev/null || exec python3 "$(dirname "$0")/deadline-ui.py" ;;
esac
