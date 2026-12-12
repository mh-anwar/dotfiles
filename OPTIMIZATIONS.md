# Linux Performance Optimizations Playbook

Complete record of every live-verified optimization applied to this machine (**Dell Inspiron 5515**, AMD Ryzen 7 5700U / Lucienne, 30 GiB RAM, Samsung PM991a + KIOXIA BG5 DRAM-less NVMe, Intel AX210, Ubuntu / Linux 7.0), plus a **Server Deepening Checklist** for pushing headless Linux servers even further.

> **Core rule:** Never trust config files alone — always verify **live kernel/runtime state** (`/proc/cmdline`, `/proc/mounts`, `/sys/...`, `strings` on binaries, real sustained load benchmarks, per-PID `fdinfo`/CPU/ctx-switches, and grouped `journalctl` errors).

---

## 1. CPU, Power, Thermals & Boot (`GRUB` / `amd-pstate` / `RyzenAdj`)

### Applied on this laptop
- **Kernel boot flags** (`/etc/default/grub`):
  - `iommu=pt` — IOMMU pass-through for native DMA without translation overhead.
  - `preempt=full` — low-latency kernel preemption for interactive workloads.
  - `mitigations=off` — disables Zen 2 Spectre v2 (`STIBP: always-on`), Retbleed, SRSO, and VMSCAPE mitigations (8–20% gain on syscall-heavy workloads; only for trusted single-user machines).
  - `amdgpu.sg_display=1` — allows display scanout buffers in system RAM (GTT) instead of saturating the 512 MiB VRAM carveout on 3×1440p.
  - `pcie_aspm.policy=powersupersave` — aggressive PCIe link power saving (monitor NVMe SMART `unsafe_shutdowns`/`power_cycles` after suspend).
  - *Removed `nvme.poll_queues=2`*: ext4 buffered I/O doesn't use poll queues (only `io_uring` `IOPOLL`), so it only stole 2 of the PM991a's 12 MSI-X IRQ queues.
- **CPU scaling & EPP** (`/usr/local/sbin/cpu-boost-ac`, udev `90-cpu-boost-ac.rules`, `cpu-boost-ac.service`):
  - Driver: `amd-pstate-epp` (`active`).
  - On **AC**: turbo boost `1`, full `cpuinfo_max_freq`, `energy_performance_preference = performance` (`powerprofilesctl set performance`).
  - On **battery**: turbo boost `0`, `energy_performance_preference = balance_power`.
- **Silicon power-limit unlock (`ryzenadj`):**
  - Stock Dell EC clamped sustained all-core PPT to **23–25 W** (~2.8 GHz) even though `Tctl` stayed at **74 °C** (20+ °C headroom).
  - Built `FlyGoat/RyzenAdj` to `/usr/local/bin/ryzenadj` and wired into `cpu-boost-ac`:
    - **AC**: `--stapm-limit=30000 --slow-limit=32000 --fast-limit=35000 --tctl-temp=88` (+15–20% sustained multi-core throughput).
    - **Battery**: `--stapm-limit=15000 --slow-limit=18000 --fast-limit=20000 --tctl-temp=78`.
- **CPU idle governor** (`/etc/tmpfiles.d/99-deep-perf.conf`):
  - Switched `/sys/devices/system/cpu/cpuidle/current_governor` from `menu` → **`teo`** (Timer Events Oriented — lower wakeup latency under high IRQ rates).
- **Verified already optimal:** `tsc` clocksource, `kernel.nmi_watchdog = 0`, `kernel.sched_autogroup_enabled = 1`.

---

## 2. Memory, Swap, ZRAM & Hugepages

### Applied on this laptop
- **ZRAM-only swap** (`/etc/default/zramswap`, `/etc/fstab` disk swap commented out):
  - `50%` RAM (`15.3 GiB`), `ALGO=lz4` (lowest latency), `PRIORITY=100`.
  - `/etc/sysctl.d/99-zram.conf`: `vm.swappiness=150` (kernel favors compressing cold anon pages in zram over dropping hot file cache).
  - `/etc/sysctl.d/99-dev.conf`: `vm.page-cluster=0` (single-page zram reads, no useless rotational readahead).
- **DRAM-less NVMe writeback & reclaim smoothing** (`/etc/sysctl.d/99-performance.conf`):
  - `vm.dirty_background_bytes=67108864` (64 MiB), `vm.dirty_bytes=268435456` (256 MiB), `vm.dirty_writeback_centisecs=500` — prevents multi-GB dirty page flushes stalling DRAM-less NVMe.
  - `vm.vfs_cache_pressure=50` — retain dentry/inode cache longer.
  - `vm.watermark_boost_factor=0`, `vm.watermark_scale_factor=125` — smooth background reclaim.
  - `vm.compaction_proactiveness=0` — eliminates periodic `kcompactd` latency spikes.
- **THP & TLB shootdown reduction** (`/etc/tmpfiles.d/99-deep-perf.conf`):
  - `transparent_hugepage/enabled = madvise`, `defrag = madvise`.
  - `transparent_hugepage/shmem_enabled = advise` — allows 2 MiB hugepages on `/tmp` & `/dev/shm` tmpfs (browser caches, X11 SHM, IPC), reducing TLB shootdowns.
  - `transparent_hugepage/khugepaged/defrag = 0` — prevents compaction stalls.
- **Verified already optimal:** Multi-Gen LRU (`/sys/kernel/mm/lru_gen/enabled = 0x0007`, `min_ttl_ms = 1000`).
- **OOM protection:** `earlyoom` enabled (`-r 3600 -m 5 -s 10`, ordered after `zramswap.service`, avoiding `i3|Xorg|systemd|sshd|pipewire|wireplumber`); `systemd-oomd` masked.

---

## 3. Storage, NVMe & Filesystems

### Applied on this laptop
- **ext4 mount options** (`/etc/fstab`): `noatime,errors=remount-ro,commit=60` (eliminates access-time writes and reduces journal commits 12× from 5 s → 60 s).
- **NVMe I/O locality** (`/etc/udev/rules.d/80-power-and-nvme.rules`):
  - `ATTR{queue/rq_affinity}="2"` — completes NVMe I/O on the exact submitting CPU core (better L1/L2 cache locality).
  - Scheduler: `none` (NVMe native multi-queue).
  - Verified HMB: both DRAM-less drives (`nvme0`, `nvme1`) receive full 64 MiB contiguous Host Memory Buffer.
- **RAM-backed `/tmp` (16 GiB tmpfs):** holds browser HTTP caches and temporary build artifacts to minimize SSD wear.
- **Weekly TRIM:** `fstrim.timer` active.
- **Dead cache cleanup:** purged ~2.0 GiB of obsolete disk caches (`~/.cache/mozilla/.../cache2`, `google-chrome`, `BraveSoftware`, `gnome-software`).

---

## 4. GPU, Display, Vulkan & Compositor

### Applied on this laptop
- **VRAM spill fix:** `amdgpu.sg_display=1` in GRUB keeps 3×1440p scanout buffers from saturating the 512 MiB dedicated VRAM carveout.
- **Vulkan fast startup** (`/etc/environment`): `VK_DRIVER_FILES=/usr/share/vulkan/icd.d/radeon_icd.json` skips probing 8 non-AMD ICDs (`asahi`, `freedreno`, `intel`, `nouveau`, `lvp`, etc.).
- **Picom + AMDGPU** (`picom/picom.conf`, `/etc/X11/xorg.conf.d/20-amdgpu.conf`):
  - `vsync = false` in picom when `TearFree "true"` is on in Xorg (avoids double-VSync and mixed-Hz throttling), `unredir-if-possible = true`, `use-damage = true`, `glx-no-stencil = true`, `glx-no-rebind-pixmap = true`.
  - *Tradeoff noted:* `--scale-from 2560x1440` on 1080p@120Hz HDMI + `TearFree` eats ~192 MiB VRAM and prevents FreeSync from engaging on that output; kept intentionally for uniform 1440p geometry across all three 27" monitors.

---

## 5. Network, Wi-Fi & Bluetooth

### Applied on this laptop
- **TCP stack** (`/etc/sysctl.d/99-net.conf`):
  - `net.core.default_qdisc = fq` + `net.ipv4.tcp_congestion_control = bbr`
  - `net.ipv4.tcp_ecn = 1` (active ECN negotiation with BBR + `fq`)
  - `net.core.rmem_max = 16777216`, `net.core.wmem_max = 16777216`, `tcp_rmem` up to 32 MiB, `tcp_wmem` up to 16 MiB
  - `net.ipv4.tcp_slow_start_after_idle = 0`, `net.ipv4.tcp_notsent_lowat = 131072`, `net.ipv4.tcp_mtu_probing = 1`, `net.ipv4.tcp_fastopen = 3`
  - `net.core.netdev_max_backlog = 4096`, `net.core.somaxconn = 8192`
- **Intel AX210 Wi-Fi** (`/etc/modprobe.d/iwlwifi.conf`, `/usr/local/sbin/power-source-tweaks`):
  - `options iwlmvm power_scheme=1` (full active CAM firmware mode, overriding default `2` balanced).
  - `iw dev wlp2s0 set power_save off` on AC, `on` on battery.
- **DNS:** `systemd-resolved` stub with Cloudflare `1.1.1.1`/`1.0.0.1` + IPv6 + opportunistic DoT (`-LLMNR -mDNS`).
- **Bluetooth** (`/etc/bluetooth/main.conf`): `FastConnectable = true`, `AutoEnable = true`, LE connection interval `12–24`.

---

## 6. Browsers (Firefox, Brave, Google Chrome)

### Applied on this laptop
- **Firefox** (`~/.mozilla/firefox/*/user.js` — both release and dev-edition profiles):
  - **HW accel + zero-copy VA-API:** `gfx.webrender.all`, `gfx.x11-egl.force-enabled`, `widget.dmabuf.force-enabled`, `layers.gpu-process.enabled`, `media.ffmpeg.vaapi.enabled`, `media.hardware-video-decoding.force-enabled`, `media.rdd-ffmpeg.enabled`.
  - **Kill Linux a11y/speech overhead:** `accessibility.force_disabled = 1`, `media.webspeech.synth.enabled = false`.
  - **RAM cache & SSD protection:** `browser.cache.disk.enable = false`, 512 MiB RAM cache with 50 MiB max entry, `browser.sessionstore.interval = 60000` (4× fewer SSD writes).
  - **Responsiveness:** `dom.ipc.processCount.webIsolated = 4`, `dom.ipc.processPrelaunch.fission.number = 4`, `nglayout.initialpaint.delay = 0`, `network.http.max-persistent-connections-per-server = 10`, `network.http.pacing.requests.enabled = false`, telemetry disabled.
- **Brave (159) & Google Chrome (161 stable/unstable)** (`brave-flags.conf`, `chrome-flags.conf`):
  - Verified actual Chromium 159/161 flags via `strings`: `--enable-features=AcceleratedVideoDecodeLinuxGL,AcceleratedVideoDecodeLinuxZeroCopyGL,AcceleratedVideoEncoder,VaapiIgnoreDriverChecks,BackForwardCache`, `--enable-gpu-rasterization`, `--enable-zero-copy`, `--ignore-gpu-blocklist`, `--force-renderer-accessibility=off`.
  - **512 MiB RAM cache** on `/tmp` tmpfs (`--disk-cache-dir=/tmp/{brave,chrome}-cache-$USER --disk-cache-size=536870912`).
  - **Wrappers & desktop overrides** (`~/.local/bin/{brave-browser*,google-chrome*}` + `~/.local/share/applications/*.desktop`) because Ubuntu's stock Chromium wrappers ignore `*-flags.conf`.
  - Enabled Memory Saver (`high_efficiency_mode`) and disabled background apps on close in both Brave and Chrome `Local State`.

---

## 7. Desktop Daemons, Error Cleanups, Dev Tooling & Auto-Updates

### Applied on this laptop
- **Removed session-wide overhead:**
  - Removed `gtk3-nocsd` (was `LD_PRELOAD`ing `libgtk-nocsd.so.0` and spawning `ld-linux` wrappers on every process despite `GTK3_NOCSD_IGNORE=1`).
  - Added `/etc/X11/Xsession.d/99-no-a11y` + masked `at-spi-dbus-bus.service` & `gvfs-goa-volume-monitor.service` (stops Xsession overriding `NO_AT_BRIDGE=1`).
  - Disabled `speech-dispatcher` autospawn (`speech-dispatcher/speechd.conf`) and stopped its stray PipeWire stream.
  - Silenced WirePlumber `snapd` & `libcamera`/`DmaBufAllocator` errors (`wireplumber/wireplumber.conf.d/53-silence-unused.conf`).
  - Cleaned stale `/tmp/polybar_mqueue.*` FIFOs automatically in `polybar/launch.sh`; removed 4 empty legacy EasyEffects migration folders; disabled `apport-autoreport` timers; capped journald at `200M`.
- **Dev tooling & limits:**
  - `~/.cargo/config.toml`: wired `/usr/bin/clang` + `/usr/bin/mold` linker + `/usr/bin/sccache` (5–10× faster Rust links); `ccache` active for C/C++.
  - `/etc/security/limits.d/99-desktop-perf.conf`: `nofile 524288`, `memlock unlimited`, `rtprio 95`.
  - `/etc/sysctl.d/99-dev.conf`: `fs.inotify.max_user_watches=524288`, `fs.inotify.max_user_instances=1024`, `vm.max_map_count=1048576`.
- **Auto-updates (AC + unmetered only, no auto-reboot):**
  - `/etc/apt/apt.conf.d/52unattended-upgrades-local`: Ubuntu + all 3rd-party APT repos + auto-cleanup of old kernels/deps/cache.
  - `flatpak-system-update.timer` + `flatpak-user-update.timer`: daily Flatpak updates + unused runtime pruning (`Nice=15`, `IOSchedulingClass=idle`).

---

## 8. Going Even Deeper on Linux Servers (Next-Level Checklist)

Headless servers remove battery, display, and desktop constraints — you can push every layer much further:

### A. Audit First (Always Measure Live Behavior)
```bash
# 1. CPU throttling, actual frequencies, C-states, turbo residency
turbostat --Summary --interval 2 --num_iterations 5
# 2. Live syscall/CPU hotspots (flamegraph / top functions)
perf top -g
# 3. Interrupt distribution & softirq bottlenecks
mpstat -P ALL 1 3; watch -d -n1 'cat /proc/softirqs'
# 4. Storage latency histogram & queue depth
iostat -xz 1 3
# 5. Network drops, retransmits, ring buffer overflows
ethtool -S eth0 | grep -iE 'drop|err|miss|fifo|over|crc'
nstat -az TcpRetransSegs TcpExtListenOverflows TcpExtListenDrops
# 6. Hidden errors across kernel & systemd
journalctl -b -p err --no-pager; systemctl --failed; dmesg -T --level=err,crit
```

### B. CPU, Scheduler & Interrupts
- **Governor & C-states:** `cpupower frequency-set -g performance` (or `amd-pstate-epp` / `intel_pstate` with `performance` EPP); for ultra-low tail latency (DBs, proxies, HFT, game servers), cap deep C-states via `intel_idle.max_cstate=1` or `processor.max_cstate=1` (test idle power vs p99 latency).
- **Preemption model:** use `preempt=none` or `preempt=voluntary` for **maximum batch/throughput** (fewer context switches than desktop `preempt=full`), OR `preempt=full` only for real-time/low-jitter services.
- **CPU & IRQ pinning:**
  - Disable `irqbalance` only if manually pinning NIC/NVMe IRQs to dedicated cores; otherwise ensure `irqbalance` is running and NUMA-aware.
  - For dedicated latency-critical workers: `isolcpus=`, `nohz_full=`, `rcu_nocbs=` + `taskset` / systemd `CPUAffinity=` + `NUMAPolicy=local`.
- **Mitigations:** evaluate threat model — on isolated single-tenant internal nodes, `mitigations=off` (or selective `spectre_v2=off`) gives huge syscall/VM/network gains; **keep mitigations ON** for multi-tenant or untrusted code execution.

### C. Memory & NUMA
- **Static HugePages (`HugeTLB`):** for PostgreSQL (`huge_pages = on`), Redis, ClickHouse, JVMs, or VMs — preallocate 2 MiB or 1 GiB hugepages (`vm.nr_hugepages` / `default_hugepagesz=1G`) to cut page-table walks & TLB misses dramatically.
- **THP tuning:** keep `madvise` (never `always` on Redis/Postgres/MongoDB, where THP causes latency spikes and COW bloat during `fork()`). Set `vm.compaction_proactiveness=0` and `khugepaged/defrag=0`.
- **NUMA:** check `numactl --hardware`; keep `vm.zone_reclaim_mode = 0` (avoid premature local reclaim thrashing), and bind multi-instance services per NUMA node (`numactl --cpunodebind=0 --membind=0`).
- **Swap & OOM:** on servers with ample RAM, use `vm.swappiness=1` (or zram with `earlyoom`/`systemd-oomd` + cgroups v2 `MemoryHigh=` / `MemoryMax=` per service so one runaway job never OOMs the host).

### D. Network Stack & NIC Hardware Tuning
- **NIC ring buffers & offloads (`ethtool`):**
  - Maximize RX/TX ring buffers: `ethtool -G eth0 rx 4096 tx 4096` (prevents burst packet drops).
  - Verify RSS queue count matches cores: `ethtool -L eth0 combined $(nproc)`.
  - Tune interrupt coalescing (`ethtool -C eth0 adaptive-rx on` for throughput, or low `rx-usecs` for minimal latency).
  - Enable RPS/RFS if NIC has fewer queues than CPUs (`net.core.rps_sock_flow_entries`).
- **Kernel TCP/Socket tuning (high-concurrency servers):**
  - `net.core.default_qdisc = fq` + `net.ipv4.tcp_congestion_control = bbr`
  - `net.core.somaxconn = 65535`, `net.ipv4.tcp_max_syn_backlog = 65535`, `net.core.netdev_max_backlog = 16384`, `net.core.netdev_budget = 600`
  - `net.ipv4.ip_local_port_range = 1024 65535` (prevents ephemeral port exhaustion on proxies/reverse proxies)
  - `net.ipv4.tcp_tw_reuse = 1`, `net.ipv4.tcp_fin_timeout = 15`, `net.ipv4.tcp_slow_start_after_idle = 0`
  - `net.core.busy_poll = 50`, `net.core.busy_read = 50` (optional for sub-100 µs RPC/DB latency; trades CPU for p99 latency)
  - Conntrack sizing (if running Docker/iptables/nftables at scale): raise `net.netfilter.nf_conntrack_max` (e.g., `1048576`) & hash buckets, or bypass conntrack (`NOTRACK` in `raw` table) for high-PPS traffic!

### E. Storage, Filesystems & I/O
- **NVMe:** `scheduler=none`, `rq_affinity=2`, `nomerges=0` (or `2` for pure random 4K DB I/O), `read_ahead_kb=16`–`64` for random-I/O databases vs `256`–`512` for sequential/streaming workloads. Enable `nvme.poll_queues` **only** if apps actually use `io_uring` `IORING_SETUP_IOPOLL`.
- **Filesystem choice & mount options:**
  - **XFS** (preferred for high-concurrency NVMe DBs/containers): `noatime,logbufs=8,logbsize=256k,allocsize=...`
  - **ext4**: `noatime,nodiratime` (and `data=writeback,nobarrier` ONLY with battery-backed RAID/UPS — never without PLP!). Put DB WAL/journals on a separate NVMe or tuned `commit=` interval.
- **Dirty page throttling:** use fixed byte caps (`vm.dirty_background_bytes`, `vm.dirty_bytes`) scaled to actual NVMe sustained write speed (~1–2 seconds of sustained write bandwidth) instead of `%` of 128–512 GiB RAM!

### F. Process, Container, DB & Hardware Hygiene
- **cgroups v2 resource isolation:** set `CPUWeight=`, `IOWeight=`, `MemoryLow=` (protects critical DBs from cache eviction), and `MemoryMax=` on systemd units / containers.
- **Limits:** `LimitNOFILE=1048576` in systemd units (`DefaultLimitNOFILE=` in `/etc/systemd/system.conf`), plus `fs.file-max` & `fs.aio-max-nr = 1048576` (for Postgres/MySQL/io_uring).
- **Profiles:** consider `tuned` (`throughput-performance`, `latency-performance`, `network-throughput`) as a clean, auditable baseline before layering custom sysctls.
- **Hardware watchdogs:** monitor NVMe SMART (`media_errors`, `avail_spare`, `percentage_used`), ECC memory (`edac-util` / `rasdaemon`), PCIe AER counters (`lspci -vv`), and `dmesg` I/O/reset errors automatically.
