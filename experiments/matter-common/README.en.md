# matter-common — Matter overlay (Thread)

Three application overlays, substituted into the esp-matter sensors example at build time by `tools/build/build_matter.sh --overlay <dir>`:

| Directory | Configuration | Firmware |
|---|---|---|
| `app-s2/` | Matter online (commissioned, subscription active), `otLinkSetPollPeriod(120000)` | `deliverables/2026-12-17-lowpower/firmware/matter-online/` |
| `app-s2-ds/` | Matter deep sleep, 7 s awake + 113 s asleep, 160 MHz | `deliverables/2026-12-17-lowpower/firmware/matter-ds-160/` |
| `app-s3-ds/` | Same as above, 80 MHz | `deliverables/2026-12-17-lowpower/firmware/matter-ds-80/` |

Measured (15×120 s segments ≈1800 s):

| Configuration | avg | Floor | Per 120 s |
|---|---|---|---|
| Online | 23.767 mA | 24.035 mA | 792 µAh |
| Deep sleep 160 MHz | **2.160 mA** | 0.157 mA | 72 µAh |
| Deep sleep 80 MHz | **1.932 mA** | 0.155 mA | 64 µAh |

Key implementation points:

1. **Keep rx-on when not commissioned** (`FabricCount()==0` → rx-on + poll 1 s); otherwise PASE cannot complete in time, and commissioning will inevitably fail;
2. Switch to sleepy only after commissioning (poll 120 s), and call `esp_deep_sleep_start()` after the report completes (fixed 7 s window;
   measured `ReportData` completes at 7.61 s; 6 s loses the report);
3. HA shows offline during deep sleep (subscriptions do not survive a restart); this is an inherent trade-off of chip deep sleep; being "reachable while asleep" requires ICD (not enabled).

Build: `bash tools/build/build_matter_s2ds.sh` (or s3ds); images are in `experiments/matter-s{2,3}-sleep/build61ds/`.
