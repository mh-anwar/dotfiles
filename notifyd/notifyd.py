#!/usr/bin/env python3
"""notifyd: the desktop's notification daemon (replaces dunst).

Speaks org.freedesktop.Notifications and shows each notification as a graphite
card in the top-right of the focused monitor, with its action buttons INSIDE the
card (dunst could only bolt a separate tray window underneath).

  click card       run the app's default action, else focus the app; then close
  buttons          run that action (Bluetooth Confirm/Deny, …)
  ✕ / right-click  dismiss          hover          pauses the timeout
  bell-slash       mute this app, or just this kind of notification, for a while
                   (muted ones still land in history; `notifyctl mutes|unmute-all`)

Also implements dunst's `pauseLevel` / `paused` properties (org.dunstproject.cmd0) so
the dashboard's Focus toggle keeps working, plus a small control interface used by
`notifyctl` ($mod+n re-shows the last one, $mod+Shift+n dismisses all).

Pause levels: 1-99 = Focus (only critical ones show), >= 100 = screen locked (nothing
shows; critical ones wait for the unlock). Leaving a pause shows one summary card.
"""
import cairo
import html
import json
import math
import os
import re
import subprocess
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402
from collections import Counter  # noqa: E402

BUS_NAME = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
WIDTH, MARGIN, GAP, MAX_VISIBLE, ICON = 520, 16, 10, 5, 40
TIMEOUT = {0: 5000, 1: 8000, 2: 0}            # by urgency (ms); 0 = until dismissed
APP_TIMEOUT = {"blueman": 60000, "osd": 2500}
NEGATIVE = ("deny", "reject", "decline", "cancel", "dismiss", "block", "no")
HISTORY_LEN = 50
GENERIC_APPS = ("", "notify-send", "osd")
MUTE_FOR = [("15 min", 900), ("1 hour", 3600), ("8 hours", 8 * 3600)]
MUTES_FILE = os.path.expanduser("~/.local/state/notifyd/mutes.json")
LOCK_LEVEL = 100                              # pauseLevel set by i3/lock.sh: hide everything
FOCUS_LEVEL = 50                              # what `paused = true` means
IMAGE_KEYS = ("image-data", "image_data", "icon_data")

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
  <property name="paused" type="b" access="readwrite"/>
 </interface>
 <interface name="dev.notifyd.Control">
  <method name="HistoryPop"/>
  <method name="CloseAll"/>
  <method name="ListMutes"><arg direction="out" type="s"/></method>
  <method name="ClearMutes"/>
 </interface>
</node>"""

CSS = b"""
/* The window is only a canvas: corners outside the rounded card stay empty, and the card
   draws its own anti-aliased border (picom used to clip square corners through it). */
window.notif.rounded { background: transparent; }
window.notif:not(.rounded) { background: #232327; }
.card { background: #232327; border: 1px solid alpha(white, 0.14); border-radius: 10px; }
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
.mutepanel { border-top: 1px solid alpha(white, 0.08); padding-top: 8px; }
.mutelabel { color: #8b8b94; font-size: 8.5pt; font-weight: 600; }
button.chip { background: #2f2f35; color: #ececef; border: 1px solid #3a3a40;
              border-radius: 7px; padding: 2px 10px; min-height: 0; box-shadow: none;
              text-shadow: none; font-size: 9pt; }
button.chip:hover { background: #3a3a41; border-color: #4a4a52; }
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
        disp = Gdk.Display.get_default()
        g = (disp.get_primary_monitor() or disp.get_monitor(0)).get_workarea()
        return {"x": g.x, "y": g.y, "width": g.width, "height": g.height}


def safe_markup(text):
    """Body markup: keep what Pango accepts, else show it as plain text."""
    text = re.sub(r"<(/?)(a|img)\b[^>]*>", "", text or "")  # links/images: not rendered
    try:
        Pango.parse_markup(text, -1, "\0")
        return text
    except GLib.Error:
        return html.escape(text)


# Apps whose notifications are pointless while their window is on screen
# (app name prefix -> i3 window class regex)
DEDUP_SECS = 10  # identical summary+body within this window is shown once
QUIET_WHEN_VISIBLE = {"signal": r"(?i)signal"}


def window_visible(class_re):
    """True if a window of that class is on a workspace currently shown on any monitor."""
    try:
        tree = json.loads(subprocess.run(["i3-msg", "-t", "get_tree"], capture_output=True,
                                         text=True, timeout=1).stdout)
    except Exception:
        return False

    def walk(node, ws_visible):
        if node.get("type") == "workspace":
            ws_visible = node["name"] in shown
        props = node.get("window_properties") or {}
        if ws_visible and re.search(class_re, props.get("class", "")):
            return True
        return any(walk(c, ws_visible) for c in node.get("nodes", []) + node.get("floating_nodes", []))

    try:
        out = subprocess.run(["i3-msg", "-t", "get_workspaces"], capture_output=True, text=True, timeout=1).stdout
        shown = {w["name"] for w in json.loads(out) if w["visible"]}
    except Exception:
        return False
    return walk(tree, False)


def kind_of(n):
    """What 'this kind' means: the app's category hint, else its summary minus numbers."""
    cat = n["hints"].get("category")
    return cat if isinstance(cat, str) and cat else re.sub(r"\d+", "#", n["summary"]).strip().lower()


def icon_pixbuf(pb):
    """Scale to fit the ICON square, keeping the aspect ratio."""
    w, h = pb.get_width(), pb.get_height()
    k = ICON / max(w, h, 1)
    return pb.scale_simple(max(1, round(w * k)), max(1, round(h * k)), GdkPixbuf.InterpType.BILINEAR)


def unpack_hints(v):
    """a{sv} -> dict, but raw image data (often hundreds of KB) becomes a small icon-sized
    pixbuf straight from the variant's bytes, never a Python list of ints."""
    hints = {}
    for i in range(v.n_children()):
        entry = v.get_child_value(i)
        key, val = entry.get_child_value(0).get_string(), entry.get_child_value(1).get_variant()
        if key in IMAGE_KEYS:
            if "_pixbuf" in hints or val.get_type_string() != "(iiibiiay)":
                continue
            try:
                w, h, stride, alpha, bps = (val.get_child_value(j).unpack() for j in range(5))
                raw = val.get_child_value(6).get_data_as_bytes()
                pb = GdkPixbuf.Pixbuf.new_from_bytes(raw, GdkPixbuf.Colorspace.RGB, alpha, bps, w, h, stride)
                hints["_pixbuf"] = icon_pixbuf(pb)
            except (GLib.Error, TypeError, ValueError):
                pass
        else:
            hints[key] = val.unpack()
    return hints


def pixbuf_from_hints(hints, app_icon):
    if hints.get("_pixbuf"):
        return hints["_pixbuf"]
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
        if vis and self.get_screen().is_composited():
            self.set_visual(vis)
            self.set_app_paintable(True)
            self.get_style_context().add_class("rounded")
        else:
            self._shaped_size = (0, 0)
            self.connect("size-allocate", self._apply_shape)
            self.connect("realize", lambda *_: self._apply_shape(self, self.get_allocation()))
        self.timer = None
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                        | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("button-press-event", self.on_click)
        self.connect("enter-notify-event", self.on_enter)
        self.connect("leave-notify-event", self.on_leave)
        self.build()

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

        close = Gtk.Button(label="✕", valign=Gtk.Align.START, tooltip_text="Dismiss")
        close.get_style_context().add_class("close")
        close.connect("clicked", lambda *_: self.daemon.close(n["id"], 2))
        row.pack_end(close, False, False, 0)
        self.panel = None
        if n["app"] != "osd" and not n.get("internal"):
            mute = Gtk.Button(valign=Gtk.Align.START, tooltip_text="Mute for a while",
                              image=Gtk.Image.new_from_icon_name("notifications-disabled-symbolic",
                                                                 Gtk.IconSize.MENU))
            for c in ("close", "mute"):
                mute.get_style_context().add_class(c)
            mute.connect("clicked", lambda *_: self.toggle_panel())
            row.pack_end(mute, False, False, 0)
            self.panel = self.mute_panel()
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
            if n.get("internal"):  # compact: Undo sits on the same line as the text
                bar.set_valign(Gtk.Align.CENTER)
                row.pack_end(bar, False, False, 0)
            else:
                outer.pack_start(bar, False, False, 0)
        if self.panel:
            outer.pack_start(self.panel, False, False, 0)
        self.frame.pack_start(outer, True, True, 0)
        self.add(self.frame)
        self.frame.show_all()
        if self.panel:
            self.panel.hide()

    def mute_panel(self):
        n = self.n
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_end=4)
        box.get_style_context().add_class("mutepanel")
        scopes = []
        if n["app"] not in GENERIC_APPS:
            scopes.append(("app", f"Mute all from {n['app']}"))
        short = n["summary"] if len(n["summary"]) <= 48 else n["summary"][:47] + "…"
        scopes.append(("kind", f"Mute “{short}”" if short else "Mute this kind"))
        for i, (scope, text) in enumerate(scopes):
            lbl = self.label(GLib.markup_escape_text(text), "mutelabel", lines=1)
            lbl.set_margin_top(6 if i else 0)
            box.pack_start(lbl, False, False, 0)
            line = Gtk.Box(spacing=6)
            for name, secs in MUTE_FOR:
                b = Gtk.Button(label=name)
                b.get_style_context().add_class("chip")
                b.connect("clicked", lambda _b, sc=scope, t=secs, l=name: self.daemon.mute(self.n, sc, t, l))
                line.pack_start(b, False, False, 0)
            box.pack_start(line, False, False, 0)
        return box

    def toggle_panel(self):
        if self.panel.get_visible():
            self.panel.hide()
            self.resize(WIDTH, 1)  # shrink back to the card's natural height
        else:
            self.panel.show()
            self.pause()
        GLib.idle_add(self.daemon.reflow)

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
        if ev.detail != Gdk.NotifyType.INFERIOR and self.n["timeout"] > 0 \
                and not (self.panel and self.panel.get_visible()):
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
        self.held: list[dict] = []         # critical ones that arrived while locked
        self.missed: dict[int, dict] = {}  # hidden while paused, for the summary card
        self.pause_level = 0
        self.mutes: list[dict] = self.load_mutes()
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
        if prop == "pauseLevel":
            return GLib.Variant("u", self.pause_level)
        if prop == "paused":
            return GLib.Variant("b", self.pause_level > 0)
        return None

    def on_set(self, _c, _s, _p, _i, prop, value):
        if prop == "pauseLevel":
            self.set_pause(value.unpack())
            return True
        if prop == "paused":
            on = value.unpack()
            self.set_pause((self.pause_level or FOCUS_LEVEL) if on else 0)
            return True
        return False

    def set_pause(self, level):
        was, self.pause_level = self.pause_level, level
        if was >= LOCK_LEVEL > level:  # unlocked: critical ones held back by the lock
            held, self.held = self.held, []
            for n in held:
                self.missed.pop(n["id"], None)
                self.show(n)
        if was and not level:
            self.summarize_missed()
            self.reflow()

    def on_call(self, _c, _sender, _path, _iface, method, params, inv):
        p = params.unpack() if method != "Notify" else ()
        if method == "GetCapabilities":
            caps = ["actions", "body", "body-markup", "icon-static", "persistence", "x-canonical-private-synchronous"]
            inv.return_value(GLib.Variant("(as)", (caps,)))
        elif method == "GetServerInformation":
            inv.return_value(GLib.Variant("(ssss)", ("notifyd", "local", "1.0", "1.2")))
        elif method == "Notify":
            args = [params.get_child_value(i).unpack() for i in (0, 1, 2, 3, 4, 5, 7)]
            hints = unpack_hints(params.get_child_value(6))
            inv.return_value(GLib.Variant("(u)", (self.notify(*args[:6], hints, args[6]),)))
        elif method == "CloseNotification":
            self.close(p[0], 3)
            inv.return_value(None)
        elif method == "HistoryPop":
            if self.history:
                n = self.history.pop()
                n["timeout"] = max(n["timeout"], 8000) if n["timeout"] else 0
                self.show(n)
            inv.return_value(None)
        elif method == "ListMutes":
            self.prune_mutes()
            inv.return_value(GLib.Variant("(s)", (json.dumps(self.mutes),)))
        elif method == "ClearMutes":
            self.mutes = []
            self.save_mutes()
            inv.return_value(None)
        elif method == "CloseAll":
            self.queue.clear()  # first, or closing a card would pull the next one in
            for i in list(self.order):
                self.close(i, 2)
            inv.return_value(None)

    # ── notifications ────────────────────────────────────────────────────
    def notify(self, app, replaces, icon, summary, body, actions, hints, expire):
        urgency = hints.get("urgency", 1)
        urgency = urgency if isinstance(urgency, int) else 1
        tag = hints.get("x-canonical-private-synchronous") or hints.get("x-dunst-stack-tag")
        if not replaces and tag:  # same tag -> update that one in place (shown, queued or held)
            replaces = next((p["id"] for p in self.pending() if p.get("tag") == tag), 0)
        nid = replaces or self.next_id
        if self.next_id <= nid < 0xFFFFFFFF:
            self.next_id = nid + 1
        timeout = APP_TIMEOUT.get(app, TIMEOUT[urgency] if expire < 0 else expire)
        if urgency == 2:
            timeout = 0
        n = {"id": nid, "app": app, "icon": icon, "summary": summary, "body": body,
             "actions": list(zip(actions[0::2], actions[1::2])), "hints": hints,
             "urgency": urgency, "timeout": timeout, "tag": tag, "time": time.time()}
        shown = nid in self.cards
        if not replaces and app != "osd" and any(  # same message twice (e.g. Claude app + its web tab)
                p["summary"] == summary and p["body"] == body and n["time"] - p["time"] < DEDUP_SECS
                for p in self.pending() if not p.get("internal")):
            return nid
        quiet =next((c for a, c in QUIET_WHEN_VISIBLE.items() if app.lower().startswith(a)), None)
        if not shown and ((quiet and urgency < 2 and window_visible(quiet)) or self.muted(n)):
            self.unqueue(nid)
            self.remember(n)  # you're looking at it already / muted; still in history ($mod+n)
            return nid
        locked = self.pause_level >= LOCK_LEVEL
        if not shown and (locked or (self.pause_level and urgency < 2)):
            self.unqueue(nid)
            if app != "osd":
                self.remember(n)
                self.missed[nid] = n
                if urgency == 2:  # only reachable when locked: show it after the unlock
                    self.held.append(n)
            return nid
        self.show(n)
        return nid

    def pending(self):
        """Every notification that is shown, queued, or held back by the lock."""
        return [c.n for c in self.cards.values()] + self.queue + self.held

    def unqueue(self, nid):
        found = any(q["id"] == nid for q in self.queue + self.held)
        self.queue = [q for q in self.queue if q["id"] != nid]
        self.held = [q for q in self.held if q["id"] != nid]
        return found

    def show(self, n):
        nid = n["id"]
        card = self.cards.get(nid)
        if card:  # replace the visible card in place (never orphan its window)
            card.n = n
            card.build()
            card.start_timer()
            GLib.idle_add(self.reflow)
            return
        for i, q in enumerate(self.queue):  # replace a queued one in place
            if q["id"] == nid:
                self.queue[i] = n
                return
        if len(self.order) >= MAX_VISIBLE:
            self.queue.append(n)
            return
        card = Card(self, n)
        self.cards[nid] = card
        self.order.insert(0, nid)
        card.show()
        card.start_timer()
        GLib.idle_add(self.reflow)
        GLib.timeout_add(60, self.reflow)  # again once the card knows its real height

    def show_internal(self, summary, body, actions, handler, timeout=5000):
        self.show({"id": self.next_id, "app": "notify-send", "icon": "", "summary": summary,
                   "body": body, "hints": {}, "actions": actions, "urgency": 0, "timeout": timeout,
                   "tag": None, "time": time.time(), "internal": handler})
        self.next_id += 1

    def summarize_missed(self):
        missed, self.missed = list(self.missed.values()), {}
        if not missed:
            return
        apps = Counter(m["app"] if m["app"] not in GENERIC_APPS else "other" for m in missed)
        body = ", ".join(f"{a} ({c})" if c > 1 else a for a, c in apps.most_common(4))
        if len(apps) > 4:
            body += ", …"
        ids = [m["id"] for m in missed]

        def show_them(key):
            if key != "show":
                return
            recent = [h for h in self.history if h["id"] in ids][-MAX_VISIBLE:]
            self.history = [h for h in self.history if h not in recent]
            for h in recent:
                h["timeout"] = max(h["timeout"], 8000) if h["timeout"] else 0
                self.show(h)
        count = len(missed)
        self.show_internal(f"{count} notification{'s' if count != 1 else ''} while paused",
                           GLib.markup_escape_text(body), [("show", "Show")], show_them, 10000)

    def remember(self, n):
        if n["app"] != "osd" and not n.get("internal"):
            self.history = [h for h in self.history if h["id"] != n["id"]][-HISTORY_LEN + 1:] + [n]

    def close(self, nid, reason):
        card = self.cards.pop(nid, None)
        if not card:
            if reason == 3:  # the app took it back: don't count it in the summary
                self.missed.pop(nid, None)
            if self.unqueue(nid):
                self.emit("NotificationClosed", "(uu)", (nid, reason))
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
        card = self.cards.get(nid)
        if card and card.n.get("internal"):  # our own "Muted … / Undo" card
            card.n["internal"](key)
            self.close(nid, 2)
            return
        self.emit("ActionInvoked", "(us)", (nid, key))
        if card and not card.n["hints"].get("resident"):
            self.close(nid, 2)

    # ── mutes ────────────────────────────────────────────────────────────
    @staticmethod
    def load_mutes():
        try:
            with open(MUTES_FILE) as f:
                return [m for m in json.load(f) if m["until"] > time.time()]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def save_mutes(self):
        os.makedirs(os.path.dirname(MUTES_FILE), exist_ok=True)
        with open(MUTES_FILE, "w") as f:
            json.dump(self.mutes, f)

    def prune_mutes(self):
        live = [m for m in self.mutes if m["until"] > time.time()]
        if len(live) != len(self.mutes):
            self.mutes = live
            self.save_mutes()

    @staticmethod
    def matches(m, n):
        return n["app"] == m["app"] and (m["scope"] == "app" or kind_of(n) == m["kind"])

    def muted(self, n):
        if n["app"] == "osd" or n.get("internal"):
            return False
        self.prune_mutes()
        return any(self.matches(m, n) for m in self.mutes)

    def mute(self, n, scope, secs, label):
        m = {"scope": scope, "app": n["app"], "kind": kind_of(n), "until": time.time() + secs,
             "what": n["app"] if scope == "app" else (n["summary"] or n["app"])}
        self.mutes = [x for x in self.mutes
                      if not (x["scope"] == m["scope"] and x["app"] == m["app"] and x["kind"] == m["kind"])]
        self.mutes.append(m)
        self.save_mutes()
        for i in [i for i, c in self.cards.items() if self.matches(m, c.n)]:
            self.close(i, 2)
        self.queue = [q for q in self.queue if not self.matches(m, q)]

        def undo(key):
            if key == "undo" and m in self.mutes:
                self.mutes.remove(m)
                self.save_mutes()
        self.show_internal(f"Muted {m['what']} for {label}", "", [("undo", "Undo")], undo)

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
