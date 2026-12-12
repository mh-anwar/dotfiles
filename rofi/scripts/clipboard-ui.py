#!/usr/bin/env python3
"""Clipboard history window ($mod+c and the polybar clipboard icon).

Shows the last 100 copies recorded by ~/.config/i3/clipd.py: text and
images with large previews. Type to search, Up/Down to move, Enter or
click to copy (the window closes), Shift+Delete or the x removes an entry,
Esc or clicking another window closes it. Running it again while it's open closes it (toggle).
"""
import cairo
import json
import math
import os
import socket
import subprocess
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

DIR = os.path.expanduser("~/.local/share/clipboard")
FILE = os.path.join(DIR, "history.json")
IMG_DIR = os.path.join(DIR, "img")
THUMB_W, THUMB_H = 660, 240
SOCK = "\0clipboard-ui-" + os.environ.get("USER", "u")

CSS = b"""
/* Popup card: rounded, opaque, light hairline edge (window corners outside it stay empty) */
window.rounded { background: transparent; }
.card { background: @window_bg_color; border: 1px solid alpha(white, 0.14); border-radius: 10px; }
/* Only layout bits: colours/fonts/buttons come from the system GTK theme
   (adw-gtk3-dark + ~/.config/gtk-3.0/gtk.css). */
.meta { opacity: 0.6; font-size: 9pt; }
.mono { font-family: monospace; font-size: 10pt; }
scrolledwindow, list, viewport { background: transparent; border: none; }
list row { background: @card_bg_color; border-radius: 10px; padding: 10px 8px 10px 14px;
           margin: 0 0 8px 0; border: 1px solid transparent; outline: none; }
list row:hover { background: shade(@card_bg_color, 1.12); }
list row:selected { background: shade(@card_bg_color, 1.2); color: @window_fg_color;
                    border-color: @accent_color; }
list row.copied, list row.copied:selected { background: alpha(@success_color, 0.18);
                                            border-color: @success_color; }
.copied-badge { color: @success_color; font-weight: 700; }
.thumb { border-radius: 6px; }
button.chip { padding: 2px 12px; border-radius: 99px; min-height: 0; }
button.remove:hover { color: @destructive_color; }
"""


def load():
    try:
        with open(FILE) as f:
            return [e for e in json.load(f) if isinstance(e, (str, dict))]
    except (OSError, ValueError):
        return []


def save(items):
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(items, f)
    os.replace(tmp, FILE)


def key(e):
    return ("img", e["img"]) if isinstance(e, dict) else ("txt", e)


def ago(t):
    if not t:
        return ""
    s = int(time.time() - t)
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return time.strftime("%b %d, %H:%M", time.localtime(t))


def copy(e):
    if isinstance(e, dict):
        cmd = ["xclip", "-selection", "clipboard", "-t", "image/png", "-i",
               os.path.join(IMG_DIR, e["img"])]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    else:
        p = subprocess.Popen(["xclip", "-selection", "clipboard", "-quiet"],
                             stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        p.stdin.write(e.encode())
        p.stdin.close()


def lbl(text="", *classes, xalign=0.0):
    w = Gtk.Label(label=text, xalign=xalign)
    for c in classes:
        w.get_style_context().add_class(c)
    return w


class Clipboard(Gtk.Window):
    def __init__(self):
        super().__init__(title="Clipboard")
        self.set_default_size(760, 720)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("destroy", Gtk.main_quit)
        self.connect("key-press-event", self.on_key)
        self.kind = "all"
        self.items = []
        self.dialog_open = False
        self.opened = time.monotonic()
        self.connect("focus-out-event", self.on_focus_out)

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
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=18)
        card.pack_start(box, True, True, 0)

        self.search = Gtk.SearchEntry(placeholder_text="Search clipboard…")
        self.search.connect("search-changed", lambda *_: self.refilter())
        self.search.connect("activate", lambda *_: self.activate_selected())
        box.pack_start(self.search, False, False, 0)

        bar = Gtk.Box(spacing=6)
        self.chips = {}
        for kind, name in (("all", "All"), ("text", "Text"), ("image", "Images")):
            b = Gtk.Button(label=name)
            b.get_style_context().add_class("chip")
            b.set_can_focus(False)
            b.connect("clicked", self.set_kind, kind)
            self.chips[kind] = b
            bar.pack_start(b, False, False, 0)
        clear = Gtk.Button(label="Clear all")
        clear.get_style_context().add_class("chip")
        clear.get_style_context().add_class("flat")
        clear.set_can_focus(False)
        clear.connect("clicked", self.clear_all)
        bar.pack_end(clear, False, False, 0)
        self.count = lbl("", "meta")
        bar.pack_end(self.count, False, False, 8)
        box.pack_start(bar, False, False, 0)

        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE)
        self.list.set_activate_on_single_click(True)
        self.list.connect("row-activated", lambda _l, row: self.pick(row))
        self.list.set_filter_func(self.filter_row)
        ph = lbl("Nothing here yet", "dim-label", xalign=0.5)
        ph.show()
        self.list.set_placeholder(ph)
        sw.add(self.list)
        box.pack_start(sw, True, True, 0)


        self.set_kind(None, "all")
        self.populate()
        self.search.grab_focus()

    # ---- rows -------------------------------------------------------------
    def populate(self):
        for r in self.list.get_children():
            r.destroy()
        self.items = load()
        pending = []
        for e in self.items:
            row = Gtk.ListBoxRow()
            row.entry = e
            h = Gtk.Box(spacing=10)
            v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            if isinstance(e, dict):
                img = Gtk.Image()
                img.get_style_context().add_class("thumb")
                img.set_halign(Gtk.Align.START)
                img.set_size_request(-1, min(THUMB_H, e.get("h", THUMB_H)))
                v.pack_start(img, False, False, 0)
                v.pack_start(lbl(f"Image · {e.get('w', '?')}×{e.get('h', '?')}"
                                 + (f" · {ago(e.get('t'))}" if e.get("t") else ""), "meta"),
                             False, False, 0)
                row.search = "image picture screenshot png"
                pending.append((img, os.path.join(IMG_DIR, e["img"])))
            else:
                lines = e.strip("\n").splitlines()
                shown = "\n".join(lines[:4])
                t = lbl(shown, "mono")
                t.set_line_wrap(True)
                t.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                t.set_lines(4)
                t.set_ellipsize(Pango.EllipsizeMode.END)
                t.set_max_width_chars(80)
                v.pack_start(t, False, False, 0)
                if len(lines) > 4:
                    v.pack_start(lbl(f"{len(lines)} lines", "meta"), False, False, 0)
                row.search = e.lower()
            h.pack_start(v, True, True, 0)
            badge = lbl("✓ Copied", "copied-badge")
            badge.set_valign(Gtk.Align.START)
            badge.set_no_show_all(True)
            row.badge = badge
            h.pack_start(badge, False, False, 0)
            rm = Gtk.Button(label="✕")
            rm.get_style_context().add_class("remove")
            rm.get_style_context().add_class("flat")
            rm.set_valign(Gtk.Align.START)
            rm.set_can_focus(False)
            rm.set_tooltip_text("Remove")
            rm.connect("clicked", lambda _b, r=row: self.remove(r))
            h.pack_start(rm, False, False, 0)
            row.add(h)
            self.list.add(row)
        self.list.show_all()
        self.refilter()
        GLib.idle_add(self.load_thumbs, pending)

    def load_thumbs(self, pending):
        # One per idle tick so the window opens instantly
        if not pending:
            return False
        img, path = pending.pop(0)
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, THUMB_W, THUMB_H, True)
            w, h = pb.get_width(), pb.get_height()
            # never upscale tiny images beyond 1:1 (new_from_file_at_scale can)
            src = GdkPixbuf.Pixbuf.get_file_info(path)
            if src[0] and (w > src[1] or h > src[2]):
                pb = GdkPixbuf.Pixbuf.new_from_file(path)
            img.set_from_pixbuf(pb)
            img.set_size_request(-1, pb.get_height())
        except GLib.Error:
            img.set_from_icon_name("image-missing", Gtk.IconSize.DIALOG)
        return bool(pending)

    def filter_row(self, row):
        e = row.entry
        if self.kind == "image" and not isinstance(e, dict):
            return False
        if self.kind == "text" and isinstance(e, dict):
            return False
        q = self.search.get_text().strip().lower()
        return all(w in row.search for w in q.split()) if q else True

    def visible_rows(self):
        return [r for r in self.list.get_children() if r.get_child_visible() and self.filter_row(r)]

    def refilter(self):
        self.list.invalidate_filter()
        rows = self.visible_rows()
        n_img = sum(isinstance(e, dict) for e in self.items)
        self.count.set_text(f"{len(self.items) - n_img} text · {n_img} image{'' if n_img == 1 else 's'}")
        sel = self.list.get_selected_row()
        if rows and (sel is None or sel not in rows):
            self.list.select_row(rows[0])

    def set_kind(self, _btn, kind):
        self.kind = kind
        for k, b in self.chips.items():
            ctx = b.get_style_context()
            (ctx.add_class if k == kind else ctx.remove_class)("suggested-action")
        self.refilter()

    # ---- actions ----------------------------------------------------------
    def pick(self, row):
        if getattr(self, "picked", False):
            return
        self.picked = True
        copy(row.entry)
        # Visible confirmation: row turns green with "✓ Copied", then the
        # window closes and a notification repeats it.
        row.get_style_context().add_class("copied")
        row.badge.show()
        e = row.entry
        if isinstance(e, dict):
            body = f"Image · {e.get('w', '?')}×{e.get('h', '?')}"
            icon = os.path.join(IMG_DIR, e["img"])
        else:
            one = " ".join(e.split())
            body = one[:120] + ("…" if len(one) > 120 else "")
            icon = "edit-copy"
        subprocess.Popen(["notify-send", "-a", "Clipboard", "-i", icon, "-t", "2000",
                          "-h", "string:x-dunst-stack-tag:clipboard", "Copied", body],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        GLib.timeout_add(550, Gtk.main_quit)

    def activate_selected(self):
        row = self.list.get_selected_row()
        if row and row in self.visible_rows():
            self.pick(row)

    def remove(self, row):
        rows = self.visible_rows()
        idx = rows.index(row) if row in rows else 0
        items = [e for e in load() if key(e) != key(row.entry)]
        save(items)
        if isinstance(row.entry, dict):
            try:
                os.remove(os.path.join(IMG_DIR, row.entry["img"]))
            except OSError:
                pass
        self.items = items
        row.destroy()
        rows = self.visible_rows()
        if rows:
            self.list.select_row(rows[min(idx, len(rows) - 1)])
        self.refilter()

    def clear_all(self, _btn):
        self.dialog_open = True
        d = Gtk.MessageDialog(transient_for=self, modal=True,
                              message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.OK_CANCEL,
                              text="Clear all clipboard history?")
        ok = d.run() == Gtk.ResponseType.OK
        d.destroy()
        self.dialog_open = False
        if not ok:
            return
        save([])
        try:
            for name in os.listdir(IMG_DIR):
                os.remove(os.path.join(IMG_DIR, name))
        except OSError:
            pass
        self.populate()

    def move(self, step):
        rows = self.visible_rows()
        if not rows:
            return
        sel = self.list.get_selected_row()
        i = rows.index(sel) if sel in rows else -1
        row = rows[max(0, min(len(rows) - 1, i + step))]
        self.list.select_row(row)
        # scroll it into view
        adj = self.list.get_parent().get_vadjustment() if isinstance(
            self.list.get_parent(), Gtk.Viewport) else None
        if adj:
            a = row.get_allocation()
            if a.y < adj.get_value():
                adj.set_value(a.y)
            elif a.y + a.height > adj.get_value() + adj.get_page_size():
                adj.set_value(a.y + a.height - adj.get_page_size())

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

    def on_focus_out(self, *_):
        # Close when you click/switch to another window. Ignore the first
        # moment after opening (i3 settling focus), our own dialogs, and
        # brief focus blips: only close if focus is still elsewhere 300 ms later.
        if self.dialog_open or getattr(self, "picked", False) or time.monotonic() - self.opened < 0.8:
            return False
        GLib.timeout_add(300, self.close_if_unfocused)
        return False

    def close_if_unfocused(self):
        if not self.is_active() and not self.dialog_open:
            Gtk.main_quit()
        return False

    def on_key(self, _w, ev):
        k = ev.keyval
        shift = ev.state & Gdk.ModifierType.SHIFT_MASK
        if k == Gdk.KEY_Escape:
            Gtk.main_quit()
        elif k in (Gdk.KEY_Down, Gdk.KEY_Tab):
            self.move(1)
        elif k in (Gdk.KEY_Up, Gdk.KEY_ISO_Left_Tab):
            self.move(-1)
        elif k == Gdk.KEY_Page_Down:
            self.move(5)
        elif k == Gdk.KEY_Page_Up:
            self.move(-5)
        elif k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.activate_selected()
        elif k == Gdk.KEY_Delete and (shift or not self.search.get_text()):
            row = self.list.get_selected_row()
            if row:
                self.remove(row)
        else:
            if not self.search.has_focus():
                self.search.grab_focus_without_selecting()
            return False
        return True


def main():
    # Toggle: if a window is already open, tell it to close and exit
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(SOCK)
    except OSError:
        try:
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.connect(SOCK)
            c.close()
        except OSError:
            pass
        return
    srv.listen(1)
    GLib.io_add_watch(srv.fileno(), GLib.IO_IN, lambda *_: Gtk.main_quit() or False)

    Gdk.set_program_class("Clipboard")
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    w = Clipboard()
    w.show_all()
    w.present()
    Gtk.main()


if __name__ == "__main__":
    main()
