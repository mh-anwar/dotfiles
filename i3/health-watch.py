#!/usr/bin/env python3
"""Hardware health watchdog: one critical notification when something is going badly wrong.

Daemon (no args), autostarted from i3. Checks every 30 s:
  fan      - fan stopped while the CPU is hot / fan maxed for a long time while idle
  heat     - CPU, GPU or SSD near their limits
  memory   - RAM almost gone (system about to freeze), swap nearly full
  disk     - root filesystem nearly full
  ssd      - SMART via udisks (no root): new media errors, spare dropping, critical warning
  kernel   - live kernel log: I/O errors, NVMe resets, machine-check/EDAC (CPU/RAM) errors,
             OOM kills, GPU hangs, thermal shutdowns
Each kind of alert repeats at most every 30 min. Everything is logged to
~/.local/share/health-watch/log.txt.

`health-watch.py status` prints current readings and the SSD baseline.
"""
import json, os, re, shutil, subprocess, sys, threading, time

DIR = os.path.expanduser("~/.local/share/health-watch")
LOG = f"{DIR}/log.txt"
STATE = f"{DIR}/ssd-baseline.json"
POLL = 30
SSD_EVERY = 1800
REPEAT = 1800

CPU_HOT = 95        # Tctl °C (Ryzen 5700U throttles ~95-100)
CPU_WARM = 85       # fan should be spinning above this (Dell EC often waits until ~80)
FAN_STOP_MIN = 3    # ...for this long before alerting
GPU_HOT = 95
FAN_MAX = 4500      # RPM; max reported 4726
FAN_MAX_IDLE_MIN = 10
MEM_AVAIL_MIN = 0.05
PSI_FULL = 20       # % of time all tasks stalled on memory (avg10)
SWAP_MAX = 0.85
DISK_FREE_MIN = 0.04

KERNEL = [
    ("ssd",    r"nvme.*(I/O error|timeout|reset controller|resetting controller|controller is down|media error|critical|probe failure)|critical medium error|I/O error, dev nvme|EXT4-fs error", "SSD / filesystem error"),
    ("cpuram", r"\[Hardware Error\]|\bmce: |Machine check|EDAC \w+: .*\b(CE|UE|error)\b", "CPU / RAM hardware error"),
    ("oom",    r"Out of memory: Killed process|oom-kill", "Out of memory: a process was killed"),
    ("gpu",    r"amdgpu.*(ring .* timeout|GPU reset|hang)", "GPU hang / reset"),
    ("thermal", r"critical temperature|thermal.*(shutdown|critical)|cpu clock throttled", "Thermal emergency"),
]

_last = {}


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


def busiest():
    """'Signal 35%' — the process using the most CPU right now (2 s sample), or ''."""
    def ticks():
        out = {}
        for pid in os.listdir("/proc"):
            try:
                with open(f"/proc/{pid}/stat") as f:
                    st = f.read()
                name = st[st.index("(") + 1:st.rindex(")")]
                f = st[st.rindex(")") + 2:].split()
                out[pid] = (name, int(f[11]) + int(f[12]))
            except (OSError, ValueError, IndexError):
                continue
        return out
    a = ticks()
    time.sleep(2)
    b = ticks()
    use = {}
    for pid, (name, t) in b.items():
        if pid in a:
            use[name] = use.get(name, 0) + t - a[pid][1]
    if not use:
        return ""
    name, t = max(use.items(), key=lambda x: x[1])
    pct = t / os.sysconf("SC_CLK_TCK") / 2 * 100  # % of one core
    return f"{name} {pct:.0f}%" if pct >= 10 else ""


def log(msg):
    os.makedirs(DIR, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + msg + "\n")


def alert(kind, title, body):
    log(f"[{kind}] {title}: {body}")
    if time.time() - _last.get(kind, 0) < REPEAT:
        return
    _last[kind] = time.time()
    subprocess.run(["notify-send", "-u", "critical", "-a", "Health watch",
                    "-i", "dialog-warning", title, body])


def hwmon():
    """{(chip, label): value} for temps (°C) and fans (RPM)."""
    out = {}
    base = "/sys/class/hwmon"
    for h in os.listdir(base):
        p = f"{base}/{h}"
        try:
            chip = open(f"{p}/name").read().strip()
        except OSError:
            continue
        for f in os.listdir(p):
            m = re.fullmatch(r"(temp|fan)(\d+)_input", f)
            if not m:
                continue
            try:
                v = int(open(f"{p}/{f}").read())
            except (OSError, ValueError):
                continue
            try:
                lab = open(f"{p}/{m[1]}{m[2]}_label").read().strip()
            except OSError:
                lab = f"{m[1]}{m[2]}"
            out[(chip, lab)] = v / 1000 if m[1] == "temp" else v
    return out


def meminfo():
    d = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":")
        d[k] = int(v.split()[0])
    try:
        psi = float(re.search(r"full avg10=([\d.]+)", open("/proc/pressure/memory").read())[1])
    except (OSError, TypeError):
        psi = 0.0
    return d, psi


def cpu_busy():
    """Fraction of CPU busy since the previous call."""
    f = [int(x) for x in open("/proc/stat").readline().split()[1:]]
    idle, total = f[3] + f[4], sum(f)
    prev = getattr(cpu_busy, "prev", (idle, total))
    cpu_busy.prev = (idle, total)
    dt = total - prev[1]
    return 1 - (idle - prev[0]) / dt if dt else 0.0


def smart():
    """{drive model: attrs} from udisks (works without root)."""
    out = {}
    try:
        tree = subprocess.run(["busctl", "--system", "tree", "--list", "org.freedesktop.UDisks2"],
                              capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.TimeoutExpired):
        return out
    for path in tree:
        if "/drives/" not in path:
            continue
        try:
            r = subprocess.run(["busctl", "--system", "--json=short", "call", "org.freedesktop.UDisks2", path,
                                "org.freedesktop.UDisks2.NVMe.Controller", "SmartGetAttributes", "a{sv}", "0"],
                               capture_output=True, text=True, timeout=15)
            attrs = {k: v["data"] for k, v in json.loads(r.stdout)["data"][0].items()}
            w = subprocess.run(["busctl", "--system", "--json=short", "get-property", "org.freedesktop.UDisks2",
                                path, "org.freedesktop.UDisks2.NVMe.Controller", "SmartCriticalWarning"],
                               capture_output=True, text=True, timeout=10)
            attrs["critical_warning"] = json.loads(w.stdout)["data"]
        except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired):
            continue
        out[path.rsplit("/", 1)[1]] = attrs
    return out


def check_ssd():
    base = load_json(STATE, {})
    if not isinstance(base, dict):
        base = {}
    cur = smart()
    for drive, a in cur.items():
        name = drive.split("_NVMe_")[-1].rsplit("_", 1)[0].replace("_", " ")
        b = base.get(drive)
        if a.get("critical_warning"):
            alert(f"ssd-crit-{drive}", f"SSD {name}: drive reports a critical warning",
                  ", ".join(a["critical_warning"]) + " — back up now.")
        if a["avail_spare"] <= a["spare_thresh"] + 10:
            alert(f"ssd-spare-{drive}", f"SSD {name}: spare blocks almost used up",
                  f"{a['avail_spare']}% left (fails at {a['spare_thresh']}%). Back up and replace.")
        if b:
            if a["media_errors"] > b["media_errors"]:
                alert(f"ssd-err-{drive}", f"SSD {name}: new media errors",
                      f"{b['media_errors']} → {a['media_errors']}. The drive is finding bad blocks — back up.")
            if a["avail_spare"] < b["avail_spare"]:
                alert(f"ssd-spare2-{drive}", f"SSD {name}: spare blocks dropping",
                      f"{b['avail_spare']}% → {a['avail_spare']}%. Back up.")
        # baseline only ratchets forward, so each new problem alerts once
        base[drive] = {k: a[k] for k in ("media_errors", "avail_spare", "percent_used", "unsafe_shutdowns")}
        base[drive]["checked"] = time.strftime("%F %T")
    if cur:
        os.makedirs(DIR, exist_ok=True)
        save_json(STATE, base, indent=1)


def kernel_follow():
    pats = [(k, re.compile(p, re.I), t) for k, p, t in KERNEL]
    while True:
        try:
            p = subprocess.Popen(["journalctl", "-k", "-f", "-n", "0", "-o", "cat"],
                                 stdout=subprocess.PIPE, text=True)
            for line in p.stdout:
                # module lists / stack traces of an unrelated kernel warning name modules like
                # edac_mce_amd or nvme: not errors themselves
                if line.startswith((" ", "\t")) or "Modules linked in" in line:
                    continue
                for kind, rx, title in pats:
                    if rx.search(line):
                        alert(f"kernel-{kind}", title, line.strip()[:200])
                        break
        except OSError:
            pass
        time.sleep(30)


def daemon():
    threading.Thread(target=kernel_follow, daemon=True).start()
    fan_max_since = None
    fan_stop_since = None
    next_ssd = time.time() + 60
    cpu_busy()
    while True:
        time.sleep(POLL)
        s = hwmon()
        busy = cpu_busy()
        cpu = s.get(("k10temp", "Tctl"))
        fans = [v for (c, l), v in s.items() if l.lower().endswith("fan") or l.startswith("fan")]
        fan = max(fans) if fans else None

        if cpu is not None and cpu >= CPU_HOT:
            alert("cpu-hot", "CPU overheating", f"{cpu:.0f} °C. Check what's running and that the vents are clear.")
        if cpu is not None and fan is not None and fan == 0 and cpu >= CPU_WARM:
            fan_stop_since = fan_stop_since or time.time()
            if time.time() - fan_stop_since > FAN_STOP_MIN * 60:
                alert("fan-stopped", "Fan isn't spinning", f"CPU at {cpu:.0f} °C but the fan has read 0 RPM for {FAN_STOP_MIN}+ min.")
        else:
            fan_stop_since = None
        if fan is not None and fan >= FAN_MAX and busy < 0.15:
            fan_max_since = fan_max_since or time.time()
            if time.time() - fan_max_since > FAN_MAX_IDLE_MIN * 60 \
                    and time.time() - _last.get("fan-max", 0) >= REPEAT:
                top = busiest()
                cause = (f"Busiest app: {top} of a core — likely the cause." if top
                         else "Nothing busy — dust or a sensor fault?")
                alert("fan-max", "Fan at full speed while idle",
                      f"{fan} RPM for {FAN_MAX_IDLE_MIN}+ min, CPU {busy:.0%} overall. {cause}")
        else:
            fan_max_since = None
        gpu = s.get(("amdgpu", "edge"))
        if gpu is not None and gpu >= GPU_HOT:
            alert("gpu-hot", "GPU overheating", f"{gpu:.0f} °C.")
        for (chip, lab), v in s.items():
            if chip == "nvme" and lab == "Composite" and v >= 78:
                alert("ssd-hot", "SSD overheating", f"{v:.0f} °C (limit ~83 °C).")

        m, psi = meminfo()
        avail = m["MemAvailable"] / m["MemTotal"]
        if avail < MEM_AVAIL_MIN or psi > PSI_FULL:
            alert("mem", "Running out of memory",
                  f"{m['MemAvailable'] // 1024} MB free, system stalled {psi:.0f}% of the time. Close something big.")
        if m["SwapTotal"] and 1 - m["SwapFree"] / m["SwapTotal"] > SWAP_MAX:
            alert("swap", "Swap almost full",
                  f"{(m['SwapTotal'] - m['SwapFree']) // 1048576} GB used. Something may be leaking memory.")

        du = shutil.disk_usage("/")
        if du.free / du.total < DISK_FREE_MIN:
            alert("disk", "Disk almost full", f"{du.free // 2**30} GB left on /.")

        if time.time() >= next_ssd:
            next_ssd = time.time() + SSD_EVERY
            check_ssd()


def status():
    s = hwmon()
    for (c, l), v in sorted(s.items()):
        print(f"{c:10} {l:12} {v:g}")
    m, psi = meminfo()
    print(f"mem avail {m['MemAvailable'] // 1024} MB, psi full {psi}")
    for d, a in smart().items():
        print(d, {k: a[k] for k in ("media_errors", "avail_spare", "percent_used", "unsafe_shutdowns", "critical_warning")})
    base = load_json(STATE)
    print("baseline:", json.dumps(base, indent=1) if base else "none yet")


if __name__ == "__main__":
    if sys.argv[1:] == ["status"]:
        status()
    else:
        import fcntl
        os.makedirs(DIR, exist_ok=True)
        lock = open(f"{DIR}/.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit(0)
        daemon()
