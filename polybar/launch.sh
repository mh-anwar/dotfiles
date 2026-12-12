#!/usr/bin/env bash

# 0. Serialize: concurrent triggers (lid + hotplug + i3 reload) wait their turn
#    instead of racing and spawning duplicate bars. fd 9 is closed for the bars
#    themselves (9>&-) so they don't keep holding the lock.
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/polybar-launch.lock"
flock -w 20 9 || exit 1

# 1. Kill all existing polybar processes and any lingering tail scripts
pkill -u "$USER" -x polybar
pkill -u "$USER" -f '^/bin/(ba)?sh .*/polybar/polybar-scripts/'

# 2. WAIT loop (capped at 2s so a stuck child can never deadlock flock)
for _ in 1 2 3 4 5 6 7 8 9 10; do
    pgrep -u "$UID" -x polybar >/dev/null || break
    sleep 0.2
done
pkill -9 -u "$USER" -x polybar 2>/dev/null || true
pkill -9 -u "$USER" -f '^/bin/(ba)?sh .*/polybar/polybar-scripts/' 2>/dev/null || true
for fifo in /tmp/polybar_mqueue.*; do
    [ -e "$fifo" ] || continue
    pid=${fifo##*.}
    kill -0 "$pid" 2>/dev/null || rm -f "$fifo"
done

# 3. Launch full bar on primary monitor and lightweight secondary_bar on others
#    (avoids spawning 3x copies of cpu/mem/sensors/pactl scripts).
#    Scale height/DPI by each monitor's logical height so 1440p and 1080p match.
if type "xrandr" > /dev/null; then
  monitors=$(xrandr --listactivemonitors)
  primary=$(awk 'NR>1 && /\*/ {print $NF; exit}' <<<"$monitors")
  while read -r m h; do
    if (( h >= 1400 )); then
      bar_h=45 bar_dpi=128
    else
      bar_h=34 bar_dpi=96
    fi
    if [ -z "$primary" ] || [ "$m" = "$primary" ]; then
      MONITOR=$m POLYBAR_HEIGHT=$bar_h POLYBAR_DPI=$bar_dpi polybar --reload the_one_bar 9>&- &
    else
      MONITOR=$m POLYBAR_HEIGHT=$bar_h POLYBAR_DPI=$bar_dpi polybar --reload secondary_bar 9>&- &
    fi
  done < <(awk 'NR>1 {
    split($3, a, "x");
    split(a[2], b, "/");
    print $NF, b[1]+0
  }' <<<"$monitors")
else
  polybar --reload the_one_bar 9>&- &
fi
