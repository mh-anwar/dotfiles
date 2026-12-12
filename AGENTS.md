# Dotfiles - i3 Desktop Environment

`~/.config` dotfiles for an i3wm desktop on Ubuntu/Debian. Only these are tracked in git: `i3`, `dashboard`, `polybar`, `notifyd`, `picom`, `rofi`, `kitty`, `nvim`, `gtk-3.0`, `gtk-4.0`, `themes/TrueBlack`, `flameshot`, `lyrebird`, `pavucontrol.ini`, `pipewire`, `wireplumber`, `speech-dispatcher`, `brave-flags.conf`, `chrome-flags.conf`. Everything else in `~/.config` is app state — ignore it.

## How to Work With Me

**Responses** — short, no walls of text. Use these sections (skip any that are empty):
- **Summary** — what you did, 1–3 bullets
- **Actions for you** — commands I need to run, things to reload/test (e.g. `$mod+Shift+r`)
- **Notes** — caveats or open questions, only if they matter

Lead with the conclusion. No deep technical explanations unless I ask.

**Efficiency**
- Don't overthink. For small changes, read the relevant file, make the edit, done.
- Don't explore the whole repo or re-read files you just edited.
- Fix the specific thing I asked about — don't refactor, rename, or remove features unless asked.
- But do fix small polish issues you notice along the way (hover states, alignment, icon sizes, contrast) without asking — check hover/open states, not just the idle screenshot.
- If something is genuinely ambiguous, ask one short question instead of guessing big.


## Components

### i3 (`i3/`)
- Terminal `kitty`, launcher `rofi/scripts/launcher_dune_random` (`$mod+d`)
- Wallpapers set per-monitor with `feh --bg-scale` (args = monitors left→right)
- `monitors.sh` — xrandr layout, generic: laptop (eDP) leftmost, then externals placed by EDID serial (`SERIALS`: Dell 114MP43, Dell G2723HN G8RB5P3, Dell 711MP43 — MST hub ports DisplayPort-1/2 can swap), an unknown one takes the slot of a missing known one (replacement monitor), others after in port order; side Dell S2721Ds at native 2560×1440 (75 Hz with 60 Hz MST fallback), middle G2723HN at native 1080p @ 120 Hz superscaled via `--scale-from 2560x1440` (HDMI forced to full RGB range; FreeSync via `/etc/X11/xorg.conf.d/20-amdgpu.conf`). eDP turns off on lid closed with any external or whenever 3+ externals are connected. `display-watch.sh` (autostarted) re-runs it + polybar on lid/hotplug changes
- Lock (`lock.sh`): unified locker for both `xss-lock` (idle — skips if audio playing or fullscreen — and pre-suspend) and manual lock `$mod+Shift+p` (`lock.sh now`), using `i3lock-multimonitor` (clone into `i3/i3lock-multimonitor/`). Screen only powers off while locked (`xset dpms 0 0 0` otherwise)
- `audio-policy.py` — automatic output/input routing priority (USB Apple EarPods > Zyfer BT > speakers)
- `night-light.sh` — warm 4200 K color temperature toggle (`xsct` / `xrandr --gamma`)
- `mic-guard.sh` — autostarted; pins the D4 Mini input at 38% and app mic streams at 100% (reverts manual or app auto-gain changes; level set in the script). Polybar mic scroll removed
- `bt-reconnect.sh` — autostarted; when the Bluetooth adapter reappears (service restart / resume) powers it on and reconnects trusted devices
- `osd.sh` — volume/brightness/mic keys; forwards to the dashboard process (D-Bus `dev.dashboard.Osd`), which applies the change and shows the Windows-style bottom-centre popup. Falls back to plain pactl/brightnessctl if the dashboard isn't running
- `docker-toggle.sh` — helper script
- `net-failover.sh` — autostarted; Wi-Fi with no internet for ~30 s → phone hotspot `Giedi Prime` (autoconnect-priority -10, metered), retries the venue network with backoff; captive portals only notify
- `battery-watch.py` — autostarted; third-party pack (2026-12-05): logs BAT0 to `~/.local/share/battery-watch/`, critical notification on over-voltage/sag/high current/% jumps, measures each unplugged session (`battery-watch.py report`)
- `health-watch.py` — autostarted hardware watchdog: critical notification (max every 30 min per kind) for fan stopped while hot / maxed while idle, CPU/GPU/SSD overheating, RAM/swap/disk nearly full, new SSD SMART media errors or spare drop (udisks, no root; baseline `~/.local/share/health-watch/ssd-baseline.json`), kernel I/O/NVMe/MCE/EDAC/OOM/GPU-hang errors. `health-watch.py status`
- Deadlines: `$mod+t` → `rofi/scripts/deadline.sh` → GTK window `deadline-ui.py` (named deadlines in `~/.local/share/deadlines/list`); nearest shown in polybar (`module/deadline`) and the dashboard clock tile; 1 day / 2 h / 30 min / time's-up notifications
- Rofi popups (`rofi -dmenu`) use `rofi/menu.rasi` (graphite) via `@theme` in `config.rasi`; launchers pass their own `-theme`
- Dashboard (`dashboard/`; six tiles: art+tools, Running (busy CPU — any process pinning a core for 2+ min, also notified at 5 min — agents, dev servers, services — stopped ones folded) / Compute (top 5 apps by memory and by CPU) / Print tabs, clock, System (CPU/mem/swap/temp/fan/network), Controls (toggles, audio dropdowns, power profile). Services auto-discover Supabase projects from container labels, remembered in `~/.cache/dashboard/`): full-screen bento grid on workspace 0 (`$mod+``, pinned to eDP). Workspace 0 is dashboard-only: apps opened there get moved to the previous workspace. Holds network, uptime, brightness (moved off polybar; also sets external monitors over DDC/CI with ddcutil)
- Notifications: `notifyd/notifyd.py` (own daemon, replaced dunst 2026-11-30): 520 px wide graphite cards top-right of the focused monitor, action buttons inside the card, click = default action / focus app, ✕ or right-click dismisses, hover pauses. Bell-slash button mutes the app or just that kind (category hint, else summary) for 15 min/1 h/8 h, with Undo; mutes persist in `~/.local/state/notifyd/mutes.json`. Signal notifications are skipped (history only) while a Signal window is on a visible workspace (`QUIET_WHEN_VISIBLE`). Implements dunst's `pauseLevel` so the dashboard Focus toggle works. `notifyd/notifyctl history-pop|close-all|pause|resume|mutes|unmute-all` ($mod+n / $mod+Shift+n). Ubuntu's AppArmor profile for `/usr/bin/notify-send` blocks its buttons unless `/etc/apparmor.d/local/notify-send` allows GetCapabilities + the signals
- Autostarts: picom, polybar, notifyd, nm-applet, blueman, flameshot, clipd, udiskie, easyeffects, keepassxc, polkit-gnome, firefox, `dashboard/launch.sh`

### Polybar (`polybar/`)
- Full `the_one_bar` on primary monitor and lightweight `secondary_bar` on other monitors, DPI-scaled for 1440p/1080p by `launch.sh` (also cleans stale `/tmp/polybar_mqueue.*` FIFOs)
- Fonts: JetBrains Mono NL + Font Awesome 6 Free
- Custom modules in `polybar-scripts/` (clock, cpu, mem, network, brightness, bluetooth, mic, fan, thermal, uptime)
- Script deps: `pactl`, `bluetoothctl`, `brightnessctl`, `sensors`, `playerctl`, `notify-send`

### Picom (`picom/picom.conf`)
- GLX backend (use `xrender` if it misbehaves). Needs picom v12+ for the animation block.

### Rofi (`rofi/`)
- adi1090x theme collection; custom launcher style `launchers/type-6/style-1-dune.rasi`
- Extra scripts in `scripts/`: `audio-switch.sh`, `clipboard.py` (history from `i3/clipd.py`, last 100 copies incl. images (PNGs in `~/.local/share/clipboard/img`), skips KeePassXC; `$mod+c`/bar icon open `clipboard-ui.py` (GTK window, big image previews, search, Text/Images filter; toggles); `$mod+c`, the polybar clipboard icon, or the launcher Clipboard tab; Enter/click/Ctrl+C copies, Alt+Delete removes), `utilities.sh` (incl. Mic Check → `i3/mic-check.sh`: notification with Before/After/Record new buttons), `omnitools.sh` (serves the local OmniTools fork — `~/.local/share/omni-tools`, branch `custom`, no Docker — on 127.0.0.1:8765; also used by the dashboard Tools card)
- Icons: `papirus-icon-theme`

### GTK (`themes/TrueBlack`, `gtk-3.0/`)
- adw-gtk3-dark (GTK3) + stock libadwaita (GTK4), recoloured graphite in `gtk-*/gtk.css`; Inter 11, Adwaita icons and cursor (Papirus tried, rejected). TrueBlack is kept but unused
- Install theme to `~/.themes/TrueBlack`

### Others
- **kitty** — Fira Code 12pt
- **nvim** — NvChad + Lazy.nvim
- **flameshot**, **lyrebird**, **pavucontrol** — app settings only
- **Audio & speech** (`pipewire/`, `wireplumber/`, `speech-dispatcher/`) — AudioRelay virtual mic sink, 3.5 mm headset mic no-suspend, device priorities (unused GPU HDMI audio disabled), snapd/libcamera WirePlumber noise silenced, `speech-dispatcher` autospawn disabled
- **Browsers** (`brave-flags.conf`, `chrome-flags.conf`) — Chromium 159+ VA-API zero-copy decode/encode, GPU rasterization, 512 MiB `/tmp` RAM cache, a11y disabled; loaded via `~/.local/bin/` wrappers & `~/.local/share/applications/` desktop entries (Firefox uses profile `user.js`)

## Install Deps (Ubuntu)

```bash
sudo apt install -y i3 feh polybar picom rofi kitty neovim flameshot \
  xss-lock easyeffects blueman udiskie brightnessctl playerctl lm-sensors \
  fonts-inter fonts-firacode fonts-jetbrains-mono fonts-font-awesome papirus-icon-theme
```
`betterlockscreen` and `i3lock-multimonitor` are installed manually.
