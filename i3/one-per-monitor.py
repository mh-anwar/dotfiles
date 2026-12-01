#!/usr/bin/env python3
"""One window per monitor: if a new tiled window opens on a monitor that
already has one, move it to the next empty monitor to the right
(eDP -> DisplayPort-0 -> HDMI-A-0). If none is free, it stays put.
Floating windows and the dashboard workspace (0) are left alone."""
import json
import subprocess


def msg(*args):
    return json.loads(subprocess.run(["i3-msg", *args], capture_output=True, text=True).stdout)


def tiled_windows(node):
    """Tiled (non-floating) client windows under node."""
    if node.get("window") and not node.get("nodes"):
        return [node["id"]]
    out = []
    for child in node.get("nodes", []):
        out += tiled_windows(child)
    return out


def workspaces(node):
    if node.get("type") == "workspace":
        yield node
    for child in node.get("nodes", []):
        yield from workspaces(child)


def handle(con_id):
    tree = msg("-t", "get_tree")
    ws_by_name = {w["name"]: w for w in workspaces(tree) if not w["name"].startswith("__")}
    src = next((w for w in ws_by_name.values() if con_id in tiled_windows(w)), None)
    if not src or src["name"] == "0" or len(tiled_windows(src)) < 2:
        return  # floating, dashboard, or alone on its monitor

    visible = {w["output"]: w["name"] for w in msg("-t", "get_workspaces") if w["visible"]}
    outputs = sorted((o for o in msg("-t", "get_outputs") if o["active"]), key=lambda o: o["rect"]["x"])
    names = [o["name"] for o in outputs]
    src_out = next((o for o, n in visible.items() if n == src["name"]), None)
    if src_out not in names:
        return

    for out in names[names.index(src_out) + 1:]:
        target = ws_by_name.get(visible.get(out))
        if target and target["name"] != "0" and not tiled_windows(target):
            subprocess.run(["i3-msg", f'[con_id={con_id}] move container to workspace "{target["name"]}", focus'],
                           capture_output=True)
            return


def main():
    import os
    me = os.getpid()
    for pid in subprocess.run(["pgrep", "-f", r"python3 \S*one-per-monitor\.py$"], capture_output=True, text=True).stdout.split():
        if int(pid) != me:
            subprocess.run(["kill", pid])
    proc = subprocess.Popen(["i3-msg", "-t", "subscribe", "-m", '["window"]'],
                            stdout=subprocess.PIPE, text=True)
    for line in proc.stdout:
        try:
            ev = json.loads(line)
            if ev.get("change") == "new":
                handle(ev["container"]["id"])
        except Exception:
            pass


if __name__ == "__main__":
    main()
