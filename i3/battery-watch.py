#!/usr/bin/env python3
"""Battery watchdog + discharge meter for the third-party pack (fitted 2026-12-05).

Daemon (no args): polls BAT0 every 20 s, logs to ~/.local/share/battery-watch/log.csv,
sends a critical notification when readings look unsafe, and measures each
unplugged session (energy delivered = integral of V*I).

`battery-watch.py report` prints the current/last discharge session.
The pack doesn't expose temperature, so heat/swelling must still be checked by hand.
"""
import fcntl, json, os, subprocess, sys, time

BAT = "/sys/class/power_supply/BAT0"
AC = "/sys/class/power_supply/AC/online"
DIR = os.path.expanduser("~/.local/share/battery-watch")
LOG = f"{DIR}/log.csv"
SESS = f"{DIR}/session.json"      # live / last discharge session
HIST = f"{DIR}/sessions.jsonl"    # finished sessions
POLL = 20

# Dell 4S Li-poly pack, 15 V nominal, 3.6 Ah
V_MAX = 17.6          # 4.40 V/cell: over-charge
V_MIN = 12.0          # 3.00 V/cell: over-discharge (only flagged above 10 %)
I_CHG_MAX = 3.2       # A: normal is ~1.8 A
I_DIS_MAX = 5.0       # A: laptop flat-out draws ~3 A
JUMP = 8              # % change within one poll


def save_json(path, data, **kw):
    """Atomic write: temp file in the same dir + fsync + rename, so a crash or
    full disk mid-write never leaves a truncated/corrupt file behind."""
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, **kw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def load_json(path, default=None):
    """Read JSON; a missing or corrupt file gives `default` instead of crashing."""
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def rd(name, path=BAT):
    try:
        with open(f"{path}/{name}" if name else path) as f:
            return f.read().strip()
    except OSError:
        return None


def sample():
    if rd("present") != "1":
        return None
    try:
        return {
            "t": time.time(),
            "status": rd("status"),
            "pct": int(rd("capacity")),
            "v": int(rd("voltage_now")) / 1e6,
            "i": abs(int(rd("current_now"))) / 1e6,
            "q": int(rd("charge_now")) / 1e6,
            "ac": rd(None, AC) == "1",
        }
    except (TypeError, ValueError):
        return None


_last_alert = {}


def alert(kind, msg):
    if time.time() - _last_alert.get(kind, 0) < 600:
        return
    _last_alert[kind] = time.time()
    subprocess.run(["notify-send", "-u", "critical", "-a", "Battery watch",
                    "⚠ Battery: " + kind, msg + "\nIf it's hot, swollen or smells: unplug and shut down."])
    with open(f"{DIR}/alerts.log", "a") as f:
        f.write(f"{time.strftime('%F %T')} {kind}: {msg}\n")


_streak = {}


def sustained(kind, bad, msg, n=3):
    """Alert only after n bad readings in a row (~1 min): one-off glitches are ignored."""
    _streak[kind] = _streak.get(kind, 0) + 1 if bad else 0
    if _streak[kind] >= n:
        alert(kind, msg)


def check(s, prev):
    sustained("over-voltage", s["v"] > V_MAX, f"{s['v']:.2f} V (limit {V_MAX} V)")
    sustained("voltage sag", s["v"] < V_MIN and s["pct"] > 10, f"{s['v']:.2f} V at {s['pct']}%: cells may be weak")
    sustained("charge current high", s["status"] == "Charging" and s["i"] > I_CHG_MAX, f"{s['i']:.2f} A (normal ≈1.8 A)")
    sustained("discharge current high", s["status"] == "Discharging" and s["i"] > I_DIS_MAX, f"{s['i']:.2f} A")
    sustained("charging without charger", s["status"] == "Charging" and not s["ac"],
              "pack says Charging but AC is unplugged")
    # The gauge snapping to 100% when a charge finishes on AC is just it re-learning, not a fault.
    recal = bool(prev) and (s["pct"] > prev["pct"] and s["ac"]          # gauge re-learning while charging
                            or s["ac"] != prev["ac"])                   # plug/unplug re-reads the gauge
    if prev and not recal and abs(s["pct"] - prev["pct"]) >= JUMP and s["t"] - prev["t"] < 3 * POLL:
        alert("charge level jump", f"{prev['pct']}% → {s['pct']}% in {s['t'] - prev['t']:.0f} s")


def save(sess):
    save_json(SESS, sess)


def summary(se):
    hrs = (se["end_t"] - se["start_t"]) / 3600
    drop = se["start_pct"] - se["end_pct"]
    out = {
        "start": time.strftime("%F %H:%M", time.localtime(se["start_t"])),
        "running": se.get("running", False),
        "duration_h": round(hrs, 2),
        "pct": f"{se['start_pct']}% → {se['end_pct']}%",
        "energy_Wh": round(se["wh"], 2),
        "avg_W": round(se["wh"] / hrs, 1) if hrs else None,
        "min_V": round(se["min_v"], 2),
    }
    if drop >= 30 and se["wh"] / max(hrs, 1e-9) > 2:  # small or mostly-asleep drains give nonsense
        full = se["wh"] / (drop / 100)
        out["est_full_Wh"] = round(full, 1)
        out["est_health_%"] = round(full / 54 * 100)
        out["est_runtime_h_at_this_load"] = round(full / (se["wh"] / hrs), 1) if hrs else None
    return out


def daemon():
    os.makedirs(DIR, exist_ok=True)
    lock = open(f"{DIR}/.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit(0)  # already running
    if os.path.exists(LOG) and os.path.getsize(LOG) > 5_000_000:  # ~2 weeks; keep one old copy
        os.replace(LOG, LOG + ".1")
    new = not os.path.exists(LOG)
    log = open(LOG, "a", buffering=1)
    if new:
        log.write("time,status,pct,volts,amps,charge_Ah,ac\n")
    sess = load_json(SESS)
    if not isinstance(sess, dict):
        sess = None
    prev = None
    missing = 0
    while True:
        s = sample()
        if s is None:
            missing += 1
            if missing == 15:  # ~5 min; single failed sysfs reads happen
                alert("pack not detected", "BAT0 stopped reporting")
            time.sleep(POLL)
            continue
        missing = 0
        log.write(f"{time.strftime('%F %T')},{s['status']},{s['pct']},{s['v']:.3f},{s['i']:.3f},{s['q']:.3f},{int(s['ac'])}\n")
        check(s, prev)

        if not s["ac"]:
            if not (sess and sess.get("running")):
                sess = {"running": True, "start_t": s["t"], "start_pct": s["pct"],
                        "end_t": s["t"], "end_pct": s["pct"], "wh": 0.0, "min_v": s["v"]}
            else:
                dt = s["t"] - sess["end_t"]
                if dt < 5 * POLL:  # skip gaps (suspend)
                    sess["wh"] += s["v"] * s["i"] * dt / 3600
                else:
                    sess.setdefault("gaps_s", 0)
                    sess["gaps_s"] += dt
                sess["end_t"], sess["end_pct"] = s["t"], s["pct"]
                sess["min_v"] = min(sess["min_v"], s["v"])
            save(sess)
        elif sess and sess.get("running"):
            sess["running"] = False
            save(sess)
            sm = summary(sess)
            with open(HIST, "a") as f:
                f.write(json.dumps(sm) + "\n")
            if sess["end_t"] - sess["start_t"] > 600:
                subprocess.run(["notify-send", "-a", "Battery watch", "Discharge measured",
                                f"{sm['pct']} in {sm['duration_h']} h, {sm['energy_Wh']} Wh delivered"
                                + (f"\n≈{sm['est_full_Wh']} Wh full ({sm['est_health_%']}% health)" if "est_full_Wh" in sm else "")])
        prev = s
        time.sleep(POLL)


if __name__ == "__main__":
    if sys.argv[1:] == ["report"]:
        se = load_json(SESS)
        if not isinstance(se, dict):
            print("No discharge session yet.")
        else:
            for k, v in summary(se).items():
                print(f"{k:28} {v}")
    else:
        daemon()
