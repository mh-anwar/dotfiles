#!/usr/bin/env python3
"""Automatic audio routing policy:
- Output priority:
    1. USB Apple EarPods (when plugged in)
    2. Zyfer Bluetooth headset (when connected)
    (Switches on connect/plug/unplug; respects manual switches while the same
    preferred output stays connected.)
- Input priority:
    1. Any plugged-in USB mic (incl. USB Apple EarPods)
    2. 3.5mm jack mic (Headset / Mic2 when plugged in)
    3. Built-in laptop mic (Mic1)
    Never lets a Bluetooth mic (bluez_input.*) steal default input.
"""
import ctypes
import json
import os
import select
import signal
import subprocess
import sys
import time

_prctl = ctypes.CDLL("libc.so.6", use_errno=True).prctl


def die_with_parent():
    """Ensure child pactl subscribe dies immediately when audio-policy exits."""
    _prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG

ZYFER_SINK = "bluez_output.AC:BF:71:83:51:BA"
EARPODS_SINK_PREFIX = "alsa_output.usb-Apple"
JACK_MICS = (
    "alsa_input.pci-0000_04_00.6.HiFi__Headset__source",
    "alsa_input.pci-0000_04_00.6.HiFi__Mic2__source",
)
BUILTIN_MIC = "alsa_input.pci-0000_04_00.6.HiFi__Mic1__source"
SKIP_SINKS = {"audiorelay-virtual-mic-sink", "easyeffects_sink"}
SKIP_SOURCES = {"audiorelay-virtual-mic-sink", "easyeffects_source"}


def run_json(*args):
    p = subprocess.run(["pactl", "-f", "json", *args], capture_output=True, text=True)
    if p.returncode != 0 or not p.stdout.strip():
        return None
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return None


def pactl(*args):
    subprocess.run(["pactl", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def port_availability(dev):
    ap = dev.get("active_port")
    for p in dev.get("ports") or ():
        if p.get("name") == ap:
            return p.get("availability")
    return None


def pick_output(sinks):
    """Return preferred auto-switch output (EarPods > Zyfer), or None."""
    earpods = None
    zyfer = None
    for s in sinks:
        name = s.get("name", "")
        if name in SKIP_SINKS:
            continue
        if name.startswith(EARPODS_SINK_PREFIX) and port_availability(s) != "not available":
            earpods = earpods or name
        elif name == ZYFER_SINK:
            zyfer = name
    return earpods or zyfer


def pick_mic(sources):
    """Return (plugged_mic_or_None, best_mic_or_None)."""
    usb = []
    jack = None
    builtin = None
    for s in sources:
        name = s.get("name", "")
        if name.endswith(".monitor") or name in SKIP_SOURCES:
            continue
        avail = port_availability(s)
        if name.startswith("alsa_input.usb-") and avail != "not available":
            usb.append(name)
        elif name in JACK_MICS and avail == "available":
            jack = jack or name
        elif name == BUILTIN_MIC:
            builtin = name
    plugged = usb[0] if usb else jack
    return plugged, plugged or builtin


def move_playback_to(sink_name, sinks):
    skip_ids = {s["index"] for s in sinks if s.get("name") in SKIP_SINKS}
    inputs = run_json("list", "sink-inputs") or []
    for si in inputs:
        if si.get("sink") in skip_ids:
            continue
        props = si.get("properties") or {}
        if props.get("application.id") == "com.github.wwmm.easyeffects":
            continue
        pactl("move-sink-input", str(si["index"]), sink_name)


def move_direct_recordings_to(source_name, sources):
    """Move recording streams that aren't intentionally on EasyEffects/AudioRelay."""
    skip_ids = {s["index"] for s in sources if s.get("name") in SKIP_SOURCES or s.get("name", "").endswith(".monitor")}
    outputs = run_json("list", "source-outputs") or []
    for so in outputs:
        if so.get("source") in skip_ids:
            continue
        props = so.get("properties") or {}
        if props.get("node.name", "").startswith(("ee_", "input.audiorelay")):
            continue
        pactl("move-source-output", str(so["index"]), source_name)


def single_instance():
    pidfile = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "audio-policy.pid")
    try:
        old = int(open(pidfile).read().strip())
        if old != os.getpid():
            os.kill(old, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    try:
        with open(pidfile, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass


def main():
    single_instance()
    last_pref_sink = object()
    last_plugged_mic = object()

    def reconcile(initial=False):
        nonlocal last_pref_sink, last_plugged_mic
        info = run_json("info")
        sinks = run_json("list", "sinks")
        sources = run_json("list", "sources")
        if not info or sinks is None or sources is None:
            return

        # 1. Output: EarPods (when plugged in) > Zyfer (when connected)
        pref_sink = pick_output(sinks)
        cur_sink = info.get("default_sink_name", "")
        if pref_sink and (initial or pref_sink != last_pref_sink):
            if cur_sink != pref_sink:
                pactl("set-default-sink", pref_sink)
                move_playback_to(pref_sink, sinks)
        last_pref_sink = pref_sink

        # 2. Input: USB mic (incl. EarPods) > 3.5mm jack > built-in Mic1; never BT mic
        plugged, best = pick_mic(sources)
        cur_src = info.get("default_source_name", "")
        mic_changed = (plugged != last_plugged_mic)
        bt_stole = cur_src.startswith("bluez_input.")

        if best and (initial or mic_changed or bt_stole):
            if cur_src != best:
                pactl("set-default-source", best)
                move_direct_recordings_to(best, sources)
        last_plugged_mic = plugged

    reconcile(initial=True)

    cur_proc = None

    def on_term(*_):
        if cur_proc and cur_proc.poll() is None:
            cur_proc.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)

    while True:
        proc = subprocess.Popen(
            ["pactl", "subscribe"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            preexec_fn=die_with_parent,
        )
        cur_proc = proc
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        for line in proc.stdout:
            if not any(k in line for k in (" on sink ", " on source ", " on card ", " on server")):
                continue
            deadline = time.monotonic() + 0.35
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                r, _, _ = select.select([fd], [], [], rem)
                if not r:
                    break
                if not proc.stdout.readline():
                    break
            reconcile()
        proc.wait()
        time.sleep(2)


if __name__ == "__main__":
    main()
