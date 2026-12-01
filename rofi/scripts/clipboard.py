#!/usr/bin/env python3
"""Rofi script mode: last 100 clipboard entries (from i3/clipd.py).

Click / Enter / Ctrl+C copies the entry back to the clipboard.
Alt+Delete removes the highlighted entry.
"""
import json
import os
import subprocess
import sys
import time

FILE = os.path.expanduser("~/.local/share/clipboard/history.json")
IMG_DIR = os.path.expanduser("~/.local/share/clipboard/img")


def load():
    try:
        with open(FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save(items):
    tmp = FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(items, f)
    os.replace(tmp, FILE)


def label(e):
    if isinstance(e, dict):
        when = time.strftime("%b %d %H:%M", time.localtime(e.get("t", 0))) if e.get("t") else ""
        return f"Image · {e.get('w', '?')}×{e.get('h', '?')}" + (f" · {when}" if when else "")
    text = e
    one = " ⏎ ".join(l.strip() for l in text.strip().splitlines() if l.strip())
    one = " ".join(one.split())
    return one[:200] + ("…" if len(one) > 200 else "")


def copy(e):
    if isinstance(e, dict):
        subprocess.Popen(
            ["xclip", "-selection", "clipboard", "-t", "image/png", "-i",
             os.path.join(IMG_DIR, e["img"])],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return
    text = e
    p = subprocess.Popen(
        ["xclip", "-selection", "clipboard", "-quiet"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    p.stdin.write(text.encode())
    p.stdin.close()


retv = int(os.environ.get("ROFI_RETV", "0") or 0)
info = os.environ.get("ROFI_INFO", "")
items = load()

if info.isdigit() and int(info) < len(items):
    i = int(info)
    if retv in (1, 10, 11):  # Enter / click / Ctrl+C
        copy(items[i])
        subprocess.Popen(["notify-send", "-t", "1500", "-a", "Clipboard",
                          "Copied", label(items[i])[:80]])
        sys.exit(0)
    if retv == 12:  # Alt+Delete (kb-custom-3) -> remove and redraw
        gone = items.pop(i)
        save(items)
        if isinstance(gone, dict):
            try:
                os.remove(os.path.join(IMG_DIR, gone["img"]))
            except OSError:
                pass

out = ["\0prompt\x1fClipboard", "\0no-custom\x1ftrue", "\0use-hot-keys\x1ftrue",
       "\0message\x1fClick, Enter or Ctrl+C to copy  ·  Alt+Delete to remove"]
if not items:
    out.append("Nothing copied yet\0nonselectable\x1ftrue")
for i, e in enumerate(items):
    row = f"{label(e)}\0info\x1f{i}"
    if isinstance(e, dict):  # thumbnail (needs -show-icons)
        row += f"\x1ficon\x1f{os.path.join(IMG_DIR, e['img'])}"
    else:
        row += "\x1ficon\x1ftext-x-generic"
    out.append(row)
print("\n".join(out))
