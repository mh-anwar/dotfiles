# Dotfiles - i3 Desktop Environment

`~/.config` dotfiles for an i3wm desktop on Ubuntu/Debian. Only these are tracked in git: `i3`, `dashboard`, `polybar`, `notifyd`, `dunst` (retired), `picom`, `rofi`, `kitty`, `nvim`, `gtk-3.0`, `themes/TrueBlack`, `flameshot`, `lyrebird`, `pavucontrol.ini`. Everything else in `~/.config` is app state — ignore it.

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
- `monitors.sh` — xrandr layout: laptop (eDP) + DisplayPort-0 + HDMI-A-0, all 1080p
- Idle lock: `xss-lock` → `lock-if-idle.sh` (skips if audio playing or fullscreen) → `betterlockscreen`
- Manual lock `$mod+Shift+p`: `i3lock-multimonitor` (clone into `i3/i3lock-multimonitor/`)
- `osd.sh` — volume/brightness/mic keys; forwards to the dashboard process (D-Bus `dev.dashboard.Osd`), which applies the change and shows the Windows-style bottom-centre popup. Falls back to plain pactl/brightnessctl if the dashboard isn't running
- `docker-toggle.sh` — helper script
- `net-failover.sh` — autostarted; Wi-Fi with no internet for ~30 s → phone hotspot `Giedi Prime` (autoconnect-priority -10, metered), retries the venue network with backoff; captive portals only notify
- Deadlines: `$mod+t` → `rofi/scripts/deadline.sh` → GTK window `deadline-ui.py` (named deadlines in `~/.local/share/deadlines/list`); nearest shown in polybar (`module/deadline`) and the dashboard clock tile; 1 day / 2 h / 30 min / time's-up notifications
- Rofi popups (`rofi -dmenu`) use `rofi/menu.rasi` (graphite) via `@theme` in `config.rasi`; launchers pass their own `-theme`
- Dashboard (`dashboard/`; six tiles: art+tools, Running (agents, dev servers, services — stopped ones folded) / Memory / Print tabs, clock, System (CPU/mem/swap/temp/fan/network), Controls (toggles, audio dropdowns, power profile). Services auto-discover Supabase projects from container labels, remembered in `~/.cache/dashboard/`): full-screen bento grid on workspace 0 (`$mod+``, pinned to eDP). Workspace 0 is dashboard-only: apps opened there get moved to the previous workspace. Holds network, uptime, brightness (moved off polybar)
- Notifications: `notifyd/notifyd.py` (own daemon, replaced dunst 2026-11-30): graphite cards top-right of the focused monitor, action buttons inside the card, click = default action / focus app, ✕ or right-click dismisses, hover pauses. Implements dunst's `pauseLevel` so the dashboard Focus toggle works. `notifyd/notifyctl history-pop|close-all|pause|resume` ($mod+n / $mod+Shift+n). Ubuntu's AppArmor profile for `/usr/bin/notify-send` blocks its buttons unless `/etc/apparmor.d/local/notify-send` allows GetCapabilities + the signals
- Autostarts: picom, polybar, notifyd, nm-applet, blueman, flameshot, clipd, kdeconnect, udiskie, easyeffects, keepassxc, polkit-gnome, firefox, `dashboard/launch.sh`

### Polybar (`polybar/`)
- Bar `the_one_bar`, launched on every monitor by `launch.sh`
- Fonts: JetBrains Mono NL + Font Awesome 6 Free
- Custom modules in `polybar-scripts/` (clock, cpu, mem, network, brightness, bluetooth, mic, fan, thermal, uptime)
- Script deps: `pactl`, `bluetoothctl`, `brightnessctl`, `sensors`, `playerctl`, `notify-send`

### Picom (`picom/picom.conf`)
- GLX backend (use `xrender` if it misbehaves). Needs picom v12+ for the animation block.

### Rofi (`rofi/`)
- adi1090x theme collection; custom launcher style `launchers/type-6/style-1-dune.rasi`
- Extra scripts in `scripts/`: `audio-switch.sh`, `clipboard.py` (history from `i3/clipd.py`, last 100 copies incl. images (PNGs in `~/.local/share/clipboard/img`), skips KeePassXC; `$mod+c`/bar icon open `clipboard-ui.py` (GTK window, big image previews, search, Text/Images filter; toggles); `$mod+c`, the polybar clipboard icon, or the launcher Clipboard tab; Enter/click/Ctrl+C copies, Alt+Delete removes), `utilities.sh`, `omnitools.sh` (serves the local OmniTools fork — `~/.local/share/omni-tools`, branch `custom`, no Docker — on 127.0.0.1:8765; also used by the dashboard Tools card)
- Icons: `papirus-icon-theme`

### GTK (`themes/TrueBlack`, `gtk-3.0/`)
- adw-gtk3-dark (GTK3) + stock libadwaita (GTK4), recoloured graphite in `gtk-*/gtk.css`; Inter 11, Adwaita icons and cursor (Papirus tried, rejected). TrueBlack is kept but unused
- Install theme to `~/.themes/TrueBlack`

### Others
- **kitty** — Fira Code 12pt
- **nvim** — NvChad + Lazy.nvim
- **flameshot**, **lyrebird**, **pavucontrol** — app settings only

## Install Deps (Ubuntu)

```bash
sudo apt install -y i3 feh polybar picom rofi kitty neovim flameshot \
  xss-lock dunst easyeffects blueman udiskie brightnessctl playerctl lm-sensors \
  fonts-inter fonts-firacode fonts-jetbrains-mono fonts-font-awesome papirus-icon-theme
```
`betterlockscreen` and `i3lock-multimonitor` are installed manually.
