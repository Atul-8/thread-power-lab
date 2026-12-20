# Four low-power cells: upstream basis and determination

> Scope: `esphome-s2-sleep` / `esphome-s3-static-ip-sleep` / `matter-s2-sleep` / `matter-s3-static-ip-sleep`.
> Sensor hard constraints (BME680 @0x76, GPIO9/10, 100 kHz, 8X/4X/4X, IIR 3X, 320 °C/150 ms, 120 s) were not changed this time; see
> [DECISIONS.md](DECISIONS.md) D1 and `tools/check/check_sensor_parity.py`.

## 0. Correction to the "basis" of D3 in `DECISIONS.md` (important)

D3 originally said "the esp-matter v1.6.1 tree in this repository (including connectedhomeip) **has no** ICD/SLEEPY support (no relevant symbols in Kconfig or source)" — **that claim does not hold**; measured locally:

| Evidence | Location (local path) |
| --- | --- |
| `menuconfig ENABLE_ICD_SERVER`, `depends on OPENTHREAD_MTD`, default n | `esp-matter/connectedhomeip/connectedhomeip/config/esp32/components/chip/Kconfig:414` |
| ICD parameter entries `ICD_FAST_POLL_INTERVAL_MS` / `ICD_SLOW_POLL_INTERVAL_MS` / `ICD_IDLE_MODE_INTERVAL_SEC` / `ICD_ACTIVE_MODE_INTERVAL_MS` / `ICD_ACTIVE_MODE_THRESHOLD_MS` / `ENABLE_ICD_LIT` | same file, 417–470 |
| ICD management implementation (`src/app/icd/server/ICDManager.cpp` etc.) | `connectedhomeip/src/app/icd/server/` |
| esp-matter's own ICD application example | `esp-matter/examples/icd_app` (`sdkconfig.defaults` contains `CONFIG_OPENTHREAD_MTD=y` + `CONFIG_ENABLE_ICD_SERVER=y`) |
| esp-matter wrapper `esp_matter_icd_configuration.cpp` (`s_enable_icd_server = CHIP_CONFIG_ENABLE_ICD_SERVER`) | `esp-matter/components/esp_matter/` |

### 0.1 Key limitation of this board (ESP32-C5): the upstream ICD example does not support C5

`esp-matter/examples/icd_app/README.md:3` original text:

> This example creates a Matter ICD device using the ESP Matter data model.
> **Currently it is available for ESP32-H2 and ESP32-C6.**

Local measurement agrees with this: after enabling `CONFIG_OPENTHREAD_MTD=y` + `CONFIG_ENABLE_ICD_SERVER=y` on the ESP32-C5, the device boots and prints `Setting OpenThread device type to SLEEPY END DEVICE`, but **self-resets every ~1.3 s** (`rst:0x3 RTC_SW_HPSYS`, 23 `OpenThread started` occurrences within 30 s, NVS `reboot-count` keeps growing, `chipDie`/panic both empty); the same holds after commissioning (with a fabric present). The hand-written `otThreadSetLinkMode(rx-off)` route instead triggers `Chip stack locking error at data-model-provider/Provider.cpp:68` → `chipDie`.

Therefore the Matter-side S2/S3 are **not measurable** on this board; this is not a configuration-tuning problem.

The corrected conclusion: **Matter-level ICD/SED is upstream-supported in this tree; it is simply not enabled in `examples/sensors`**; S2/S3 not enabling it now is a choice, not a missing capability (see the decision items in §4).

## 1. Upstream basis

### 1.1 ESPHome (esphome side)

| Conclusion | Basis |
| --- | --- |
| `device_type: MTD` + `poll_period` is an **officially supported** sleep path (the schema allows `poll_period` only for MTD; an FTD configuration errors out directly) | <https://github.com/esphome/esphome/blob/dev/esphome/components/openthread/__init__.py> |
| Official action `openthread.set_poll_period` (change the poll at runtime) | same as above (`automation.register_apply_action("openthread.set_poll_period", ...)`) |
| Full semantics of the poll taking effect: `mRxOnWhenIdle = (poll_period == 0)` → an MTD with a poll is a SED; it also calls `otLinkSetPollPeriod()`, sets the child timeout to `max(4×poll, 240 s)`, and derives child supervision from the poll | <https://github.com/esphome/esphome/blob/dev/esphome/components/openthread/openthread.cpp> |
| Component documentation (ESPHome 2026.11.3, matching the local `esphome version`) | <https://esphome.io/components/openthread/> |
| TODO in the component source: SSED (synchronized sleepy end device) is not yet supported | comments in `__init__.py` / `openthread.cpp` |

Local verification (`~/esphome-venv/lib/python3.12/site-packages/esphome`, i.e. the 2026.11.3 actually used for compilation):
the `CONF_POLL_PERIOD` validation, `set_poll_period`, and `link_mode_config.mRxOnWhenIdle = this->poll_period_ == 0;` in `openthread.cpp` are all present.

### 1.2 Matter / esp-matter (Matter side)

| Conclusion | Basis |
| --- | --- |
| Upstream implementation of Matter SED on ESP32 = `CONFIG_OPENTHREAD_MTD=y` + `CONFIG_ENABLE_ICD_SERVER=y` (+ ICD parameters), with the ICD Manager taking over the poll cadence | <https://github.com/project-chip/connectedhomeip/blob/master/config/esp32/components/chip/Kconfig> (`menuconfig ENABLE_ICD_SERVER`, `depends on OPENTHREAD_MTD`) |
| Espressif's official ICD example (the standard Matter SED approach, including fast/slow poll and active/idle mode parameters) | <https://github.com/espressif/esp-matter/tree/main/examples/icd_app> |
| `examples/sensors` (the host example for the 6 cells in this experiment) **does not include** ICD and defaults to an always-on router/relay role | local `esp-matter/examples/sensors/sdkconfig.defaults*` (no ICD entries); the dependency `depends on OPENTHREAD_MTD` defaults to n |

### 1.3 OpenThread API semantics (to judge whether the Matter changes hold up)

| API | Official semantics | Basis |
| --- | --- | --- |
| `otLinkSetPollPeriod(instance, ms)` | “Set/clear **user-specified/external data poll period for sleepy end device**”; **changes only the poll period, not the child timeout** (changing that requires a separate call to `otThreadSetChildTimeout()`); the minimum non-zero value is `OPENTHREAD_CONFIG_MAC_MINIMUM_POLL_PERIOD` (10 ms); 0 = clear | <https://github.com/openthread/openthread/blob/main/include/openthread/link.h> |
| `otThreadSetLinkMode()` | determines `mRxOnWhenIdle`; local OpenThread source: in `Mac::UpdateIdleMode()`, `shouldSleep = !mRxOnWhenIdle` (it never sleeps while rx-on is always on); `DataPollSender::StartPolling()` contains `OT_ASSERT(!Mle::IsRxOnWhenIdle())`; `SetExternalPollPeriod()` reschedules only when polling has already started (`mEnabled`) | <https://github.com/openthread/openthread/blob/main/include/openthread/thread.h> (local comparison implementation at `~/.espressif/v6.1/esp-idf/components/openthread/openthread/src/core/`) |

Corollary (the direct reason for this round's fix): **if only `otLinkSetPollPeriod()` is called while the link mode is still `RxOnWhenIdle=true`, the poll timer never starts at all and the radio stays in continuous receive → there is no power saving**. For the change to "hold up", the link mode must also be set to rx-off (unless the ICD Manager is enabled, in which case it does that).

## 2. Determination and compilation results for the four cells

| Cell | Approach used (specific fields/functions) | Upstream basis | Determination | Compilation result |
| --- | --- | --- | --- | --- |
| `esphome-s2-sleep` | `openthread: device_type: MTD` + `poll_period: 10s` (ESPHome automatically performs link-mode rx-off + `otLinkSetPollPeriod` + child timeout/supervision derivation) | esphome `openthread/__init__.py`, `openthread.cpp`; <https://esphome.io/components/openthread/> | **upstream-verified** | see §3 |
| `esphome-s3-static-ip-sleep` | Same as S2, `poll_period: 60s` (this round fixes the issue where `ot_poll: 10s` in `project.yaml` overrides the 60s in `base.yaml`) | same as above; address stability uses a stable EUI-64 + SLAAC (decisions D4); ESPHome has no Thread static address configuration option | **upstream-verified** | see §3 |
| `matter-s2-sleep` | `CONFIG_OPENTHREAD_FTD=n / MTD=y` + in `app_main`, `otThreadSetLinkMode(rx-off)` → `otLinkSetPollPeriod(1000)` → `otThreadSetChildTimeout(max(4·poll,240))`; all three steps are inside `ThreadStackMgr().LockThreadStack()` | each API has official documentation: <https://github.com/openthread/openthread/blob/main/include/openthread/link.h>, <https://github.com/openthread/openthread/blob/main/include/openthread/thread.h>; local OpenThread `mac.cpp`/`data_poll_sender.cpp` proves that rx-off is a prerequisite; isomorphic to the ESPHome MTD implementation | **custom** (esp-matter `examples/sensors` has no SED path; this cell is a self-defined "MTD + rx-off + poll" combination; **Matter-level ICD is not enabled**, so it cannot be called a "Matter SED") | see §3 |
| `matter-s3-static-ip-sleep` | Same as S2, poll 60000 ms | same as above | **custom** (same as above) | see §3 |

Definition of the determination: `upstream-verified` = official component documentation/source directly supports this configuration approach; `documented-but-adapted` = every API used has official documentation, but no official example takes this path (the combination and timing are defined by this repository); `custom` = no official example to follow, combined by this repository itself (`matter-s2/s3` fall into this class).

> Note: the reason for `custom` is **not** "esp-matter has no ICD/SED" — §0 already proves it **has** them (`CONFIG_ENABLE_ICD_SERVER` + `examples/icd_app`). The reason is that this cell deliberately implements only a Thread-layer SED and does not enable Matter-layer ICD (see the decision items in §4).


## 3. This round's changes and compilation verification

Changed files:

- `experiments/esphome-s3-static-ip-sleep/project.yaml`: `ot_poll: 10s` → `60s`.
  Evidence: before the change, `esphome config` resolved `poll_period: 10s` (the top-level substitution overrides the definition inside the package), which is inconsistent with the S3 design (60 s).
- `experiments/matter-common/app-s2/app_main.cpp`, `app-s3/app_main.cpp`:
  1. Add `otThreadSetLinkMode()` (`mRxOnWhenIdle=false, mDeviceType=false, mNetworkData=false`) — without it the poll does not take effect (§1.3);
  2. Keep `otLinkSetPollPeriod(1000 / 60000)`;
  3. Add `otThreadSetChildTimeout(max(4×poll,240 s))` (`link.h` explicitly states that the poll does not change the child timeout);
  4. Move all three calls into the `ThreadStackMgr().LockThreadStack()` critical section (the original implementation called the OT API directly after `UnlockThreadStack()`, concurrently with the OpenThread task — a thread-safety defect);
  5. The sensor and sampling configuration was not changed by a single character.

Compilation (WSL Ubuntu-24.04; Matter uses IDF 6.1.1 + esp-matter v1.6.1, ESPHome uses 2026.11.3):

| Cell | Command | Result |
| --- | --- | --- |
| esphome-s2 | `esphome compile project.yaml` | ✅ `INFO Successfully compiled program.` |
| esphome-s3 | same as above (rebuilt after changing to 60 s) | ✅ `INFO Successfully compiled program.`; code generation produced `main.cpp:163 set_poll_period(60000)` |
| matter-s2 | `build_matter.sh --job lowpower-s2 --overlay app-s2 --extra-defaults-file sdkconfig.defaults.mtd` | ✅ `MATTER BUILD DONE: job=lowpower-s2 size=1679824 bytes` |
| matter-s3 | same as above with `--job lowpower-s3 --overlay app-s3` | ✅ `MATTER BUILD DONE: job=lowpower-s3 size=1680304 bytes` |

Build source = `f50bfc2` (HEAD: ESPHome BME680 driver + the `ScheduleLambda` fix + this SED change). All four cells compiled successfully; `tools/check/check_sensor_parity.py` → `PARITY OK` (including overlay identity: app-s2/app-s3 are byte-for-byte identical to app/ except for `app_main.cpp`).

### 3.1 Notes

- **Compile-time pitfall (fixed)**: in OpenThread in IDF 6.1, `otThreadSetChildTimeout()` returns `void`; receiving it as `otError` fails immediately under `-Werror`; changed to not capture the return value and to read it back with `otThreadGetChildTimeout()` for logging.
- **Overwrite warning**: `.tmp/make_s2_overlay.sh` / `make_s3_overlay.sh` generate the old "poll-only" version; re-running them wipes out this round's SED block (this has already happened once). Before re-running, add the SED block to the scripts.
- **Build mutual exclusion**: `build_matter.sh` previously shared `$SRC_DIR/sdkconfig` and `$SRC_DIR/main/*` across all jobs, so the two cells' builds could not be interleaved (the s1 build was once interrupted by deleting the shared sdkconfig). The script now uses a per-job `-D SDKCONFIG="$BUILD_DIR/sdkconfig"`; overwriting `main/` still requires serialization, so this round ran as "wait for other build_matter.sh runs to exit before building".

## 4. Still open / decisions needed

1. **Matter-level ICD (true Matter SED) is not enabled**: the upstream standard approach is `CONFIG_ENABLE_ICD_SERVER=y` + `CONFIG_ICD_*` (see §1.2, `examples/icd_app`). Enabling it changes the device-HA interaction model (active/idle mode, ICD check-in, subscription cadence), so switching to this path for real requires verifying on the DUT that HA entities stay online. Current choice: do the Thread-layer SED first (verifiable, isomorphic to the ESPHome side), with Matter ICD as the next-stage A/B.
2. **The latency effect of rx-off on the HA side has not been verified on the device**: at poll=1 s (S2) the effect should be small; at poll=60 s (S3), downlink commands from HA have a worst-case delay of 60 s, while the 120 s report is initiated by the device and is unaffected. Need to confirm on the Matter side that the pairing/subscription flow does not time out.
3. ~~The overlay depended on the existing contents of `examples/sensors/main/drivers/`~~ — **resolved**: `app-s2` / `app-s3` now each carry 15 driver files (commit 9cb54fb regenerated them from `app/`), and `cp -R "$OVERLAY/drivers/."` no longer depends on leftovers from the previous overlay.
   Note: those regeneration scripts (`.tmp/make_s2_overlay.sh` / `.tmp/make_s3_overlay.sh`) **do not contain** this round's SED block; re-running them would roll `app_main.cpp` back to the "poll-only" version. Before re-running, add it to the scripts; otherwise this amounts to reverting the §3 fix.
4. **The "Matter Sleepy End Device (SED)" wording in documents such as `matter-s2-sleep/README.md`** has been changed in this round to "Thread-layer SED (MTD child + rx-off + data poll)".
