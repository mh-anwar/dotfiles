#!/usr/bin/env python3
"""Deadlines window ($mod+t). A small GTK form instead of a rofi menu.
All reads/writes go through deadline.sh so polybar, the dashboard and the
warnings keep using one list. Esc or the close button closes it."""

import cairo
import math
import os
import re
import subprocess
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deadline.sh")
LIST = os.path.expanduser("~/.local/share/deadlines/list")
PRESETS = ("+24 hours", "+36 hours", "tomorrow 12:00", "fri 23:59")

CSS = b"""
/* Popup card: rounded, opaque, light hairline edge (window corners outside it stay empty) */
window.rounded { background: transparent; }
.card { background: #18181b; border: 1px solid alpha(white, 0.14); border-radius: 10px; }
window { background: #18181b; color: #ececef; font-family: Inter; font-size: 11pt; }
.title { font-size: 15pt; font-weight: 600; }
.dim { color: #8b8b94; }
.small { font-size: 10pt; }
.section { color: #8b8b94; font-size: 9pt; font-weight: 600; letter-spacing: 1px; }
.row { background: #232327; border-radius: 10px; padding: 10px 6px 10px 14px; }
.soon { color: #f4b860; } .urgent { color: #f47174; } .ok { color: #8ab4f8; }
entry { background: #232327; color: #ececef; border: 1px solid #2e2e33; border-radius: 10px;
        padding: 9px 12px; box-shadow: none; caret-color: #8ab4f8; }
entry:focus { border-color: #8ab4f8; }
button { background: #232327; color: #ececef; border: 1px solid #2e2e33; border-radius: 8px;
         padding: 5px 10px; box-shadow: none; text-shadow: none; -gtk-icon-shadow: none; }
button:hover { background: #2e2e33; }
button.chip { padding: 3px 10px; font-size: 10pt; border-radius: 99px; }
button.primary { background: #8ab4f8; color: #18181b; border-color: #8ab4f8; font-weight: 600; padding: 8px 18px; }
button.primary:hover { background: #a6c6fa; }
button.primary:disabled { background: #2e2e33; color: #8b8b94; border-color: #2e2e33; }
button.remove { background: transparent; border: none; color: #8b8b94; padding: 4px 8px; }
button.remove:hover { color: #f47174; background: #2e2e33; }
"""


def fmt_left(s):
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return f"{d}d {h}h" if d else f"{h}h {m}m" if h else f"{m}m"


def parse_when(text):
    """Unix time for `date -d TEXT`, with deadline.sh's 'bare past time = tomorrow' rule."""
    text = text.strip()
    if not text:
        return None
    r = subprocess.run(["date", "-d", text, "+%s"], capture_output=True, text=True)
    if r.returncode:
        return None
    when = int(r.stdout)
    if when <= time.time() and re.fullmatch(r"[0-9:apmAPM ]+", text):
        when += 86400
    return when


def label(text="", *classes, xalign=0.0):
    w = Gtk.Label(label=text, xalign=xalign)
    for c in classes:
        w.get_style_context().add_class(c)
    return w


class Deadlines(Gtk.Window):
    def __init__(self):
        super().__init__(title="Deadlines")
        self.set_default_size(480, -1)
        self.set_resizable(False)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("destroy", Gtk.main_quit)
        self.connect("key-press-event", self.on_key)

        # Rounded card with its own anti-aliased border: an RGBA visual leaves the corners
        # outside the card empty (the card itself is opaque). picom only adds the shadow.
        vis = self.get_screen().get_rgba_visual()
        if vis and self.get_screen().is_composited():
            self.set_visual(vis)
            self.set_app_paintable(True)
            self.get_style_context().add_class("rounded")
        else:
            self._shaped_size = (0, 0)
            self.connect("size-allocate", self._apply_shape)
            self.connect("realize", lambda *_: self._apply_shape(self, self.get_allocation()))
        card = Gtk.Box()
        card.get_style_context().add_class("card")
        self.add(card)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=22)
        card.pack_start(box, True, True, 0)
        box.pack_start(label("Deadlines", "title"), False, False, 0)

        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(self.list, False, False, 0)

        box.pack_start(label("ADD A DEADLINE", "section"), False, False, 8)
        self.name = Gtk.Entry(placeholder_text="e.g. Hackathon submission")
        self.when = Gtk.Entry(placeholder_text="e.g. fri 23:59, nov 30 14:00, +48 hours")
        for title, e in (("What's due?", self.name), ("When?", self.when)):
            e.connect("changed", lambda *_: self.validate())
            e.connect("activate", self.on_enter)
            box.pack_start(label(title, "dim", "small"), False, False, 0)
            box.pack_start(e, False, False, 0)

        chips = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=6,
                            column_spacing=6, row_spacing=6)
        for p in PRESETS:
            b = Gtk.Button(label=p)
            b.get_style_context().add_class("chip")
            b.connect("clicked", lambda _b, p=p: (self.when.set_text(p), self.when.grab_focus()))
            chips.add(b)
        box.pack_start(chips, False, False, 0)

        bottom = Gtk.Box(spacing=10)
        self.preview = label("", "dim", "small")
        self.preview.set_line_wrap(True)
        self.add_btn = Gtk.Button(label="Add deadline")
        self.add_btn.get_style_context().add_class("primary")
        self.add_btn.connect("clicked", lambda *_: self.add_deadline())
        bottom.pack_start(self.preview, True, True, 0)
        bottom.pack_end(self.add_btn, False, False, 0)
        box.pack_start(bottom, False, False, 4)

        self.refresh()
        self.validate()
        GLib.timeout_add_seconds(30, lambda: (self.refresh(), True)[1])
        self.show_all()
        self.name.grab_focus()

    # list -----------------------------------------------------------------
    def refresh(self):
        for c in self.list.get_children():
            c.destroy()
        try:
            rows = [l.split("\t", 1) for l in open(LIST).read().splitlines() if "\t" in l]
        except OSError:
            rows = []
        now = int(time.time())
        rows = sorted((int(w), n) for w, n in rows if int(w) >= now - 3600)
        if not rows:
            self.list.pack_start(label("Nothing due. Add one below.", "dim"), False, False, 4)
        for when, name in rows:
            left = when - now
            row = Gtk.Box(spacing=10)
            row.get_style_context().add_class("row")
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.pack_start(label(name), False, False, 0)
            urgency = "urgent" if left <= 1800 else "soon" if left <= 7200 else "ok"
            left_txt = f"in {fmt_left(left)}" if left > 0 else "time's up"
            sub = label(f"{left_txt}  ·  {time.strftime('%a %-d %b, %H:%M', time.localtime(when))}",
                        "small", urgency)
            text.pack_start(sub, False, False, 0)
            rm = Gtk.Button(label="✕")
            rm.set_tooltip_text("Remove")
            rm.get_style_context().add_class("remove")
            rm.set_valign(Gtk.Align.CENTER)
            rm.connect("clicked", lambda _b, n=name: self.remove(n))
            row.pack_start(text, True, True, 0)
            row.pack_end(rm, False, False, 0)
            self.list.pack_start(row, False, False, 0)
        self.list.show_all()

    # form -----------------------------------------------------------------
    def validate(self):
        when = parse_when(self.when.get_text())
        if self.when.get_text().strip() and when is None:
            self.preview.set_text("Can't read that time")
        elif when:
            left = when - int(time.time())
            due = time.strftime("%a %-d %b, %H:%M", time.localtime(when))
            self.preview.set_text(f"{due}  ·  in {fmt_left(left)}" if left > 0 else f"{due}  ·  already passed")
        else:
            self.preview.set_text("")
        self.add_btn.set_sensitive(bool(self.name.get_text().strip()) and when is not None
                                   and when > time.time())
        return when

    def add_deadline(self):
        if not self.add_btn.get_sensitive():
            return
        subprocess.run([SCRIPT, "add", self.when.get_text().strip(), self.name.get_text().strip()])
        self.name.set_text("")
        self.when.set_text("")
        self.refresh()
        self.name.grab_focus()

    def remove(self, name):
        subprocess.run([SCRIPT, "rm", name])
        self.refresh()

    def on_enter(self, entry):
        if entry is self.name and not self.when.get_text().strip():
            self.when.grab_focus()
        else:
            self.add_deadline()

    def _apply_shape(self, _w, alloc):
        w, h = alloc.width, alloc.height
        if w <= 1 or h <= 1 or (w, h) == self._shaped_size or not self.get_realized():
            return
        self._shaped_size = (w, h)
        r = 10
        surf = cairo.ImageSurface(cairo.FORMAT_A1, w, h)
        cr = cairo.Context(surf)
        cr.new_sub_path()
        cr.arc(w - r, r, r, -math.pi / 2, 0)
        cr.arc(w - r, h - r, r, 0, math.pi / 2)
        cr.arc(r, h - r, r, math.pi / 2, math.pi)
        cr.arc(r, r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.fill()
        self.shape_combine_region(Gdk.cairo_region_create_from_surface(surf))

    def on_key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            self.destroy()


if __name__ == "__main__":
    GLib.set_prgname("deadlines")
    Gdk.set_program_class("Deadlines")
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                             Gtk.STYLE_PROVIDER_PRIORITY_USER)
    Deadlines()
    Gtk.main()
