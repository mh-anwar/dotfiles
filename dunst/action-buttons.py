#!/usr/bin/env python3
"""Button tray that sits right under dunst's notification(s).

Reads dunst's action lines ("#Confirm (Bluetooth) [370,confirm]") on stdin,
prints the clicked one back to dunst. Stays until a button is clicked or the
notification goes away (answered elsewhere / dismissed / app cancelled).
"""
import os
import re
import subprocess
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

LINE = re.compile(r"^#(?P<label>.*) \((?P<summary>.*)\) \[(?P<id>\d+),(?P<key>[^]]*)\]$")
NEGATIVE = ("deny", "reject", "decline", "cancel", "dismiss", "block")

CSS = b"""
window { background: transparent; }
#card {
    background: #26262b; border: 1px solid #4a4a52; border-radius: 6px;
    padding: 10px 12px;
}
#title { color: #9a9aa3; font-size: 9pt; }
button {
    background: #34343a; color: #ececef; border: 1px solid #4a4a52;
    border-radius: 5px; padding: 4px 12px; box-shadow: none;
    font-family: "Inter"; font-size: 10pt;
}
button:hover { background: #3f3f46; }
button.primary { background: #8ab4f8; color: #1b1b1f; border-color: #8ab4f8; }
button.primary:hover { background: #a1c3fa; }
button.negative { color: #f47174; }
button.close { background: transparent; border: none; color: #9a9aa3; padding: 0 4px; }
button.close:hover { color: #ececef; }
"""


def parse(raw):
    groups = {}  # id -> (summary, [(label, key, line)])
    for line in raw.splitlines():
        m = LINE.match(line)
        if m:
            g = groups.setdefault(int(m["id"]), [m["summary"], []])
            g[1].append((m["label"], m["key"], line))
        elif line.strip():  # URL lines etc.
            groups.setdefault(-1, ["Links", []])[1].append((line.strip()[:40], "", line))
    return groups


def dunst_geometry():
    """(x, y, w, h) of dunst's visible window, or None."""
    try:
        ids = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", "Dunst"],
                             capture_output=True, text=True, timeout=1).stdout.split()
        for wid in ids:
            out = subprocess.run(["xdotool", "getwindowgeometry", "--shell", wid],
                                 capture_output=True, text=True, timeout=1).stdout
            g = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
            if int(g.get("HEIGHT", 0)) > 1:
                return int(g["X"]), int(g["Y"]), int(g["WIDTH"]), int(g["HEIGHT"])
    except Exception:
        pass
    return None


class Tray(Gtk.Window):
    def __init__(self, groups):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.open_ids = {i for i in groups if i >= 0}
        self.had_ids = bool(self.open_ids)
        screen = self.get_screen()
        if screen.get_rgba_visual():
            self.set_visual(screen.get_rgba_visual())
        self.set_app_paintable(True)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(screen, provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, name="card")
        self.add(card)
        for i, (summary, actions) in enumerate(groups.values()):
            if len(groups) > 1:  # several notifications: label which buttons are whose
                title = Gtk.Label(label=summary, xalign=0, name="title", ellipsize=3)
                card.pack_start(title, False, False, 0)

            row = Gtk.Box(spacing=6, homogeneous=False)
            buttons = Gtk.Box(spacing=6, homogeneous=True)
            row.pack_start(buttons, True, True, 0)
            if i == 0:
                close = Gtk.Button(label="✕", tooltip_text="Hide buttons")
                close.get_style_context().add_class("close")
                close.connect("clicked", lambda *_: self.finish(None))
                row.pack_end(close, False, False, 0)
            first = True
            for label, key, line in actions:
                b = Gtk.Button(label=label)
                ctx = b.get_style_context()
                if key.lower() in NEGATIVE:
                    ctx.add_class("negative")
                elif first:
                    ctx.add_class("primary")
                    first = False
                b.connect("clicked", lambda _b, ln=line: self.finish(ln))
                buttons.pack_start(b, True, True, 0)
            card.pack_start(row, False, False, 0)

        self.geo = dunst_geometry()
        width = self.geo[2] if self.geo else 380
        self.set_size_request(width, -1)
        self.connect("realize", self.place)

        # Close once the notification is gone some other way (dismissed, answered
        # in the app, cancelled). dunst only tells the sending app, so poll it:
        # closed notifications land in history; nothing displayed = all gone.
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        GLib.timeout_add(700, self.check_still_open)

        # dunst freezes a notification's timeout while this tray is open, so an
        # auto-popped tray must give up on its own or the notification never
        # leaves. Hovering the tray holds it open.
        self.hovered = False
        self.connect("enter-notify-event", lambda *_: setattr(self, "hovered", True))
        self.connect("leave-notify-event", lambda *_: setattr(self, "hovered", False))
        self.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.life = int(os.environ.get("TRAY_LIFETIME") or 0)
        if self.life:
            GLib.timeout_add_seconds(1, self.tick)

    def tick(self):
        if not self.hovered:
            self.life -= 1
            if self.life <= 0:
                self.finish(None)
                return False
        return True

    def _dunst(self, iface, method, args=None):
        return self.bus.call_sync("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                                  iface, method, args, None, Gio.DBusCallFlags.NONE, 1000,
                                  None).unpack()[0]

    def check_still_open(self):
        try:
            shown = self._dunst("org.freedesktop.DBus.Properties", "Get",
                                GLib.Variant("(ss)", ("org.dunstproject.cmd0", "displayedLength")))
            if shown and self.open_ids:
                history = self._dunst("org.dunstproject.cmd0", "NotificationListHistory")
                self.open_ids -= {n.get("id") for n in history}
        except GLib.Error:
            shown = 0
        if not shown or (self.had_ids and not self.open_ids):
            self.finish(None)
            return False
        return True

    def place(self, *_):
        _, nat = self.get_preferred_size()
        if self.geo:
            x, y, w, h = self.geo
            self.move(x + w - max(nat.width, w), y + h + 6)
        else:
            mon = self.get_display().get_monitor_at_point(0, 0).get_geometry()
            self.move(mon.x + mon.width - nat.width - 16, mon.y + 16)

    def finish(self, line):
        if line:
            print(line, flush=True)
        Gtk.main_quit()


def main():
    groups = parse(sys.stdin.read())
    if not groups:
        return
    tray = Tray(groups)
    tray.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
