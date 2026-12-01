#!/usr/bin/env python3
"""notifyd: the desktop's notification daemon (replaces dunst).

Speaks org.freedesktop.Notifications and shows each notification as a graphite
card in the top-right of the focused monitor, with its action buttons INSIDE the
card (dunst could only bolt a separate tray window underneath).

  click card       run the app's default action, else focus the app; then close
  buttons          run that action (Bluetooth Confirm/Deny, KDE Connect Open, …)
  ✕ / right-click  dismiss          hover          pauses the timeout

Also implements dunst's `pauseLevel` property (org.dunstproject.cmd0) so the
dashboard's Focus toggle keeps working, plus a small control interface used by
`notifyctl` ($mod+n re-shows the last one, $mod+Shift+n dismisses all).
"""
import html
import json
import re
import subprocess
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

BUS_NAME = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
WIDTH, MARGIN, GAP, MAX_VISIBLE, ICON = 380, 16, 10, 5, 40
TIMEOUT = {0: 5000, 1: 8000, 2: 0}            # by urgency (ms); 0 = until dismissed
APP_TIMEOUT = {"blueman": 60000, "KDE Connect": 10000, "osd": 2500}
NEGATIVE = ("deny", "reject", "decline", "cancel", "dismiss", "block", "no")
HISTORY_LEN = 50

XML = """<node>
 <interface name="org.freedesktop.Notifications">
  <method name="GetCapabilities"><arg direction="out" type="as"/></method>
  <method name="Notify">
   <arg direction="in" type="s"/><arg direction="in" type="u"/><arg direction="in" type="s"/>
   <arg direction="in" type="s"/><arg direction="in" type="s"/><arg direction="in" type="as"/>
   <arg direction="in" type="a{sv}"/><arg direction="in" type="i"/><arg direction="out" type="u"/>
  </method>
  <method name="CloseNotification"><arg direction="in" type="u"/></method>
  <method name="GetServerInformation">
   <arg direction="out" type="s"/><arg direction="out" type="s"/>
   <arg direction="out" type="s"/><arg direction="out" type="s"/>
  </method>
  <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
  <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
 </interface>
 <interface name="org.dunstproject.cmd0">
  <property name="pauseLevel" type="u" access="readwrite"/>
 </interface>
 <interface name="dev.notifyd.Control">
  <method name="HistoryPop"/>
  <method name="CloseAll"/>
 </interface>
</node>"""

CSS = b"""
/* The window is only a canvas: corners outside the rounded card stay empty, and the card
   draws its own anti-aliased border (picom used to clip square corners through it). */
window.notif { background: transparent; }
.card { background: #232327; border: 1px solid alpha(white, 0.14); border-radius: 14px; }
.card.hover { background: #28282d; }
.card.critical { border-color: #f47174; }
.app { color: #8b8b94; font-size: 8.5pt; font-weight: 600; letter-spacing: 0.4px; }
.summary { color: #ececef; font-size: 10.5pt; font-weight: 700; }
.body { color: #c9c9d0; font-size: 10pt; }
.osd .summary { font-size: 10pt; }
button.close { background: none; border: none; box-shadow: none; color: #6e6e76;
               padding: 0 4px; min-height: 0; min-width: 0; }
button.close:hover { color: #ececef; }
button.action { background: #2f2f35; color: #ececef; border: 1px solid #3a3a40;
                border-radius: 8px; padding: 5px 14px; box-shadow: none; text-shadow: none;
                font-weight: 600; }
button.action:hover { background: #3a3a41; }
button.action.primary { background: #4f86e8; border-color: #4f86e8; color: #ffffff; }
button.action.primary:hover { background: #6596ee; }
button.action.negative { color: #f47174; }
progressbar trough { background: #2e2e33; border: none; border-radius: 3px; min-height: 5px; }
progressbar progress { background: #8ab4f8; border: none; border-radius: 3px; min-height: 5px; }
"""


def focused_rect():
    """Usable rect (excludes bars) of the focused monitor, from i3."""
    try:
        out = subprocess.run(["i3-msg", "-t", "get_workspaces"], capture_output=True,
                             text=True, timeout=1).stdout
        ws = next(w for w in json.loads(out) if w["focused"])
        return ws["rect"]
    except Exception:
        g = Gdk.Display.get_default().get_primary_monitor().get_workarea()
        return {"x": g.x, "y": g.y, "width": g.width, "height": g.height}


def safe_markup(text):
    """Body markup: keep what Pango accepts, else show it as plain text."""
    text = re.sub(r"<(/?)(a|img)\b[^>]*>", "", text or "")  # links/images: not rendered
    try:
        Pango.parse_markup(text, -1, "\0")
        return text
    except GLib.Error:
        return html.escape(text)


def pixbuf_from_hints(hints, app_icon):
    data = hints.get("image-data") or hints.get("image_data") or hints.get("icon_data")
    if data:
        w, h, stride, alpha, bps, ch, raw = data
        pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(raw)), GdkPixbuf.Colorspace.RGB,
                                             alpha, bps, w, h, stride)
        return pb.scale_simple(ICON, ICON, GdkPixbuf.InterpType.BILINEAR)
    for src in (hints.get("image-path"), hints.get("image_path"), app_icon):
        if not src:
            continue
        try:
            if src.startswith("file://"):
                src = GLib.filename_from_uri(src)[0]
            if src.startswith("/"):
                return GdkPixbuf.Pixbuf.new_from_file_at_scale(src, ICON, ICON, True)
            return Gtk.IconTheme.get_default().load_icon(src, ICON, Gtk.IconLookupFlags.FORCE_SIZE)
        except GLib.Error:
            continue
    return None


class Card(Gtk.Window):
    def __init__(self, daemon, n):
        super().__init__(type=Gtk.WindowType.POPUP)  # override-redirect: never steals focus
        self.daemon, self.n = daemon, n
        self.set_wmclass("notifyd", "Notifyd")
        self.set_default_size(WIDTH, -1)
        self.set_size_request(WIDTH, -1)
        self.get_style_context().add_class("notif")
        vis = self.get_screen().get_rgba_visual()
        if vis:  # lets the corners outside the rounded card be empty (card stays opaque)
            self.set_visual(vis)
            self.set_app_paintable(True)
        self.timer = None
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                        | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("button-press-event", self.on_click)
        self.connect("enter-notify-event", self.on_enter)
        self.connect("leave-notify-event", self.on_leave)
        self.build()

    def build(self):
        n = self.n
        for c in self.get_children():
            self.remove(c)
        self.frame = Gtk.Box()
        fctx = self.frame.get_style_context()
        fctx.add_class("card")
        if n["urgency"] == 2:
            fctx.add_class("critical")
        if n["app"] == "osd":
            fctx.add_class("osd")

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                        margin_top=12, margin_bottom=12, margin_start=14, margin_end=10)
        row = Gtk.Box(spacing=12)
        pb = pixbuf_from_hints(n["hints"], n["icon"])
        if pb:
            img = Gtk.Image.new_from_pixbuf(pb)
            img.set_valign(Gtk.Align.START)
            row.pack_start(img, False, False, 0)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        if n["app"] and n["app"] not in ("notify-send", "osd"):
            text.pack_start(self.label(n["app"].upper(), "app"), False, False, 0)
        text.pack_start(self.label(GLib.markup_escape_text(n["summary"]), "summary"), False, False, 0)
        if n["body"]:
            text.pack_start(self.label(safe_markup(n["body"]), "body", lines=6), False, False, 0)
        if isinstance(n["hints"].get("value"), int):
            bar = Gtk.ProgressBar(fraction=max(0, min(100, n["hints"]["value"])) / 100, margin_top=6)
            text.pack_start(bar, False, False, 0)
        row.pack_start(text, True, True, 0)

        close = Gtk.Button(label="✕", valign=Gtk.Align.START)
        close.get_style_context().add_class("close")
        close.connect("clicked", lambda *_: self.daemon.close(n["id"], 2))
        row.pack_end(close, False, False, 0)
        outer.pack_start(row, False, False, 0)

        buttons = [(k, l) for k, l in n["actions"] if k != "default"]
        if buttons:
            bar = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_end=4)
            for i, (key, label) in enumerate(buttons):
                b = Gtk.Button(label=label)
                b.get_style_context().add_class("action")
                neg = key.lower() in NEGATIVE or label.lower() in NEGATIVE
                if neg:
                    b.get_style_context().add_class("negative")
                elif i == len(buttons) - 1 or len(buttons) == 1:
                    b.get_style_context().add_class("primary")
                b.connect("clicked", lambda _b, k=key: self.daemon.invoke(n["id"], k))
                bar.pack_start(b, False, False, 0)
            outer.pack_start(bar, False, False, 0)
        self.frame.pack_start(outer, True, True, 0)
        self.add(self.frame)
        self.frame.show_all()

    @staticmethod
    def label(markup, cls, lines=2):
        w = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                      max_width_chars=1, lines=lines, ellipsize=Pango.EllipsizeMode.END)
        w.set_markup(markup)
        w.get_style_context().add_class(cls)
        return w

    def start_timer(self, ms=None):
        self.pause()
        ms = self.n["timeout"] if ms is None else ms
        if ms > 0:
            self.deadline = time.monotonic() + ms / 1000
            self.timer = GLib.timeout_add(ms, self.expire)

    def pause(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        return False

    def on_enter(self, _w, _ev):
        self.frame.get_style_context().add_class("hover")
        self.pause()
        return False

    def on_leave(self, _w, ev):
        if ev.detail != Gdk.NotifyType.INFERIOR:
            self.frame.get_style_context().remove_class("hover")
        if ev.detail != Gdk.NotifyType.INFERIOR and self.n["timeout"] > 0:
            self.start_timer(max(2500, self.n["timeout"] // 2))
        return False

    def expire(self):
        self.timer = None
        self.daemon.close(self.n["id"], 1)
        return False

    def on_click(self, _w, ev):
        if ev.button == 3 or ev.button == 2:
            self.daemon.close(self.n["id"], 2)
        elif ev.button == 1:
            if any(k == "default" for k, _ in self.n["actions"]):
                self.daemon.invoke(self.n["id"], "default")
            else:
                self.daemon.focus_app(self.n["app"])
                self.daemon.close(self.n["id"], 2)
        return True


class Daemon:
    def __init__(self):
        self.next_id = 1
        self.cards: dict[int, Card] = {}   # shown, newest first in self.order
        self.order: list[int] = []
        self.queue: list[dict] = []        # waiting for a free slot
        self.history: list[dict] = []
        self.pause_level = 0
        self.conn = None
        self.node = Gio.DBusNodeInfo.new_for_xml(XML)

    # ── D-Bus ────────────────────────────────────────────────────────────
    def on_bus(self, conn, _name):
        self.conn = conn
        for iface in self.node.interfaces:
            conn.register_object(PATH, iface, self.on_call, self.on_get, self.on_set)

    def emit(self, signal, sig, args):
        if self.conn:
            self.conn.emit_signal(None, PATH, BUS_NAME, signal, GLib.Variant(sig, args))

    def on_get(self, _c, _s, _p, _i, prop):
        return GLib.Variant("u", self.pause_level) if prop == "pauseLevel" else None

    def on_set(self, _c, _s, _p, _i, prop, value):
        if prop == "pauseLevel":
            was = self.pause_level
            self.pause_level = value.unpack()
            if was and not self.pause_level:
                self.reflow()
            return True
        return False

    def on_call(self, _c, _sender, _path, _iface, method, params, inv):
        p = params.unpack()
        if method == "GetCapabilities":
            caps = ["actions", "body", "body-markup", "icon-static", "persistence", "x-canonical-private-synchronous"]
            inv.return_value(GLib.Variant("(as)", (caps,)))
        elif method == "GetServerInformation":
            inv.return_value(GLib.Variant("(ssss)", ("notifyd", "local", "1.0", "1.2")))
        elif method == "Notify":
            inv.return_value(GLib.Variant("(u)", (self.notify(*p),)))
        elif method == "CloseNotification":
            self.close(p[0], 3)
            inv.return_value(None)
        elif method == "HistoryPop":
            if self.history:
                n = self.history.pop()
                n["timeout"] = max(n["timeout"], 8000) if n["timeout"] else 0
                self.show(n)
            inv.return_value(None)
        elif method == "CloseAll":
            for i in list(self.order):
                self.close(i, 2)
            self.queue.clear()
            inv.return_value(None)

    # ── notifications ────────────────────────────────────────────────────
    def notify(self, app, replaces, icon, summary, body, actions, hints, expire):
        urgency = hints.get("urgency", 1)
        urgency = urgency if isinstance(urgency, int) else 1
        tag = hints.get("x-canonical-private-synchronous") or hints.get("x-dunst-stack-tag")
        if not replaces and tag:  # same tag -> update that card in place
            replaces = next((i for i, c in self.cards.items() if c.n.get("tag") == tag), 0)
        nid = replaces if replaces and replaces in self.cards else (replaces or self.next_id)
        if nid == self.next_id:
            self.next_id += 1
        timeout = APP_TIMEOUT.get(app, TIMEOUT[urgency] if expire < 0 else expire)
        if urgency == 2:
            timeout = 0
        n = {"id": nid, "app": app, "icon": icon, "summary": summary, "body": body,
             "actions": list(zip(actions[0::2], actions[1::2])), "hints": hints,
             "urgency": urgency, "timeout": timeout, "tag": tag, "time": time.time()}
        if self.pause_level and urgency < 2:
            if app != "osd":
                self.remember(n)
            return nid
        if nid in self.cards:
            card = self.cards[nid]
            card.n = n
            card.build()
            card.start_timer()
            GLib.idle_add(self.reflow)
        else:
            self.show(n)
        return nid

    def show(self, n):
        if len(self.order) >= MAX_VISIBLE:
            self.queue.append(n)
            return
        card = Card(self, n)
        self.cards[n["id"]] = card
        self.order.insert(0, n["id"])
        card.show()
        card.start_timer()
        GLib.idle_add(self.reflow)
        GLib.timeout_add(60, self.reflow)  # again once the card knows its real height

    def remember(self, n):
        if n["app"] != "osd":
            self.history = [h for h in self.history if h["id"] != n["id"]][-HISTORY_LEN + 1:] + [n]

    def close(self, nid, reason):
        card = self.cards.pop(nid, None)
        if not card:
            self.queue = [q for q in self.queue if q["id"] != nid]
            return
        card.pause()
        self.order.remove(nid)
        self.remember(card.n)
        card.destroy()
        self.emit("NotificationClosed", "(uu)", (nid, reason))
        while self.queue and len(self.order) < MAX_VISIBLE:
            self.show(self.queue.pop(0))
        self.reflow()

    def invoke(self, nid, key):
        self.emit("ActionInvoked", "(us)", (nid, key))
        card = self.cards.get(nid)
        if card and not card.n["hints"].get("resident"):
            self.close(nid, 2)

    def focus_app(self, app):
        if app and app not in ("notify-send", "osd"):
            pat = re.escape(app)
            subprocess.Popen(["i3-msg", f'[class="(?i){pat}"] focus'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def reflow(self):
        r = focused_rect()
        y = r["y"] + MARGIN
        for nid in self.order:  # newest on top
            card = self.cards[nid]
            w, h = card.get_size()
            card.move(r["x"] + r["width"] - WIDTH - MARGIN, y)
            y += h + GAP
        return False


def main():
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    d = Daemon()
    Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.REPLACE,
                     d.on_bus, None, lambda *_: Gtk.main_quit())
    Gtk.main()


if __name__ == "__main__":
    main()
