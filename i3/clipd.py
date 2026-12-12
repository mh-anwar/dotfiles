#!/usr/bin/env python3
"""Tiny clipboard history daemon (replaces CopyQ).

Watches the CLIPBOARD selection and keeps the last 100 entries, newest
first, in ~/.local/share/clipboard/history.json. Text entries are plain
strings; images are {"img": "<file>.png", "w": .., "h": ..} with the PNG
in ~/.local/share/clipboard/img/. Copies from password managers
(KeePassXC etc.) are skipped. Read by rofi/scripts/clipboard.py
($mod+c, the polybar clipboard icon, and the Clipboard tab in $mod+d).

Also keeps the clipboard alive: when the app you copied from closes (or drops
the selection), the last copied text/image is put back so paste still works.
Never done after a password-manager copy, nor for anything not in the history.
"""
import hashlib
import json
import os
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

MAX = 100
MAX_LEN = 200_000  # ignore giant text blobs
DIR = os.path.expanduser("~/.local/share/clipboard")
IMG_DIR = os.path.join(DIR, "img")
FILE = os.path.join(DIR, "history.json")
SECRET_HINTS = {"x-kde-passwordManagerHint", "x-kde-passwordmanagerhint"}
TEXT_TARGETS = {"UTF8_STRING", "STRING", "TEXT", "text/plain", "text/plain;charset=utf-8"}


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


def prune_images(items):
    """Delete PNGs no longer referenced by the history."""
    keep = {e["img"] for e in items if isinstance(e, dict)}
    try:
        for name in os.listdir(IMG_DIR):
            if name.endswith(".png") and name not in keep:
                os.remove(os.path.join(IMG_DIR, name))
    except OSError:
        pass


def push(entry):
    items = load()
    if items and key(items[0]) == key(entry):
        return
    items = [entry] + [e for e in items if key(e) != key(entry)]
    items = items[:MAX]
    save(items)
    prune_images(items)


# The entry currently on the clipboard (None after a secret / unsupported copy),
# re-asserted if its owner goes away.
last = None
last_restore = 0.0


def on_text(_clip, text):
    global last
    if text and text.strip() and len(text) <= MAX_LEN:
        push(text)
        last = text
    else:
        last = None


def on_image(_clip, pixbuf):
    if pixbuf is None:
        return
    digest = hashlib.sha1(pixbuf.get_pixels()).hexdigest()[:16]
    name = digest + ".png"
    path = os.path.join(IMG_DIR, name)
    if not os.path.exists(path):
        os.makedirs(IMG_DIR, mode=0o700, exist_ok=True)
        pixbuf.savev(path, "png", [], [])
        os.chmod(path, 0o600)
    entry = {"img": name, "w": pixbuf.get_width(), "h": pixbuf.get_height(),
             "t": int(time.time())}
    push(entry)
    global last
    last = entry


clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)


def on_targets(_clip, atoms, _n=None):
    global last
    names = {a.name() for a in (atoms or [])}
    if names & SECRET_HINTS:
        last = None  # never restore anything over / after a password copy
        return
    has_text = bool(names & TEXT_TARGETS)
    has_image = any(n.startswith("image/") for n in names)
    if has_image and not has_text:
        clip.request_image(on_image)
    elif has_text:
        clip.request_text(on_text)
    elif names:
        last = None  # something we don't keep (files, rich-only data): leave it be


def restore():
    """Put `last` back on the clipboard (we become the owner). Our own ownership
    change is then captured as a no-op, so this can't loop; also rate-limited."""
    global last_restore
    now = time.monotonic()
    if last is None or now - last_restore < 1.0:
        return
    if not any(key(e) == key(last) for e in load()):
        return  # removed from history (Alt+Delete / cleared): don't resurrect it
    last_restore = now
    if isinstance(last, dict):
        try:
            clip.set_image(GdkPixbuf.Pixbuf.new_from_file(os.path.join(IMG_DIR, last["img"])))
        except GLib.Error:
            return
    else:
        clip.set_text(last, -1)


def check_empty():
    def got(_clip, atoms, _n=None):
        if not atoms:
            restore()
    clip.request_targets(got)
    return False


def on_change(_clip, event):
    if event.owner is None or event.reason in (Gdk.OwnerChange.DESTROY, Gdk.OwnerChange.CLOSE):
        # Owner closed / cleared the selection. Give the app a moment in case it
        # hands it over itself, then restore only if it's really empty.
        GLib.timeout_add(250, check_empty)
        return
    clip.request_targets(on_targets)


if __name__ == "__main__":
    # Single instance: abstract socket name as a lock
    import socket
    lock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        lock.bind("\0clipd-" + os.environ.get("USER", "u"))
    except OSError:
        sys.exit(0)
    clip.connect("owner-change", on_change)
    Gtk.main()
