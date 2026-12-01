#!/usr/bin/env python3
"""Popups (pwvucontrol, Clipboard, Deadlines…): dim what's behind them, close on click-out.

While one of POPUPS has focus, every other client window gets the X property
_POPUP_DIM=1, and picom's rule `_POPUP_DIM@ = 1` darkens it. When focus leaves the
popup (or it closes), the property is removed. Nothing becomes transparent: the
popup stays fully opaque, the rest of the screen just gets darker.

Clicking outside a popup (focus moving to any other window) closes it, like a menu.
"""
import json
import subprocess

POPUPS = {"pwvucontrol", "pavucontrol", "clipboard", "deadlines"}  # WM_CLASS, lower-case
NEVER_DIM = {"polybar"}  # bars stay readable
PROP = "_POPUP_DIM"
dimmed: set[int] = set()
open_popup: int | None = None  # X window id of the popup that last had focus


def msg(*args):
    return json.loads(subprocess.run(["i3-msg", *args], capture_output=True, text=True).stdout)


def windows(node):
    """(x11 window id, class) for every client window in the tree."""
    if node.get("window"):
        cls = (node.get("window_properties") or {}).get("class", "")
        yield node["window"], cls.lower(), node.get("focused", False)
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        yield from windows(child)


def xprop(*args):
    subprocess.run(["xprop", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def undim():
    for w in dimmed:
        xprop("-id", str(w), "-remove", PROP)
    dimmed.clear()


def update():
    global open_popup
    wins = list(windows(msg("-t", "get_tree")))
    focused = next((w for w, _, f in wins if f), None)
    popup = next((w for w, cls, f in wins if f and cls in POPUPS), None)
    # Click-out: focus left the popup for another window -> close the popup.
    if open_popup and focused and focused != open_popup and open_popup in {w for w, _, _ in wins}:
        subprocess.run(["i3-msg", f"[id={open_popup}] kill"], stdout=subprocess.DEVNULL)
    open_popup = popup
    if popup is None:
        undim()
        return
    want = {w for w, cls, _ in wins if w != popup and cls not in POPUPS | NEVER_DIM}
    for w in dimmed - want:
        xprop("-id", str(w), "-remove", PROP)
    for w in want - dimmed:
        xprop("-id", str(w), "-f", PROP, "32c", "-set", PROP, "1")
    dimmed.clear()
    dimmed.update(want)


def main():
    # Clean slate on (re)start: drop stale marks from a previous run.
    for w, _, _ in windows(msg("-t", "get_tree")):
        xprop("-id", str(w), "-remove", PROP)
    proc = subprocess.Popen(["i3-msg", "-t", "subscribe", "-m", '["window"]'],
                            stdout=subprocess.PIPE, text=True)
    for line in proc.stdout:
        try:
            change = json.loads(line).get("change")
        except ValueError:
            continue
        if change in ("focus", "new", "close", "floating", "move"):
            update()


if __name__ == "__main__":
    try:
        main()
    finally:
        undim()
