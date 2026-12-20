# HARDWARE-PROBE — Read-only identification record of online hardware

> Purpose: answer "what chip is actually on the board" and avoid flashing the wrong target (red line: do not flash firmware when the board type is unknown).
> Method: read-only identification with `esptool` (`flash-id`); nothing was written, erased, or flashed.
> Performed: 2026-12-10, Windows host.

## 1. Currently online devices

Command: `Get-CimInstance Win32_PnPEntity | ? Name -match "\(COM\d+\)"`

| Name | DeviceID |
| --- | --- |
| USB Serial Device (COM56) | `USB\VID_303A&PID_1001&MI_00\<instance>` |
| USB Serial Device (COM74) | `USB\VID_303A&PID_1001&MI_00\<instance>` |
| Standard Serial over Bluetooth link (COM10/COM11) | Bluetooth virtual serial ports, not devices in this experiment |

MG24 check: `Get-PnpDevice -PresentOnly | ? InstanceId -match "VID_2886"` → **no results** (MG24 is not currently connected).

## 2. COM74 identification

```text
$ python -m esptool --port COM74 --before default-reset --after watchdog-reset flash-id
Detecting chip type... ESP32-S3
Chip type:          ESP32-S3 (QFN56) (revision v0.2)
Features:           Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, Embedded PSRAM 8MB (AP_3v3)
Crystal frequency:  40MHz
MAC:                <mac>
Detected flash size: 8MB
exit=0
```

Conclusion: COM74 = **ESP32-S3**, no 802.15.4 → not the C5/C6 for this experiment; it is not involved.

## 3. COM56 identification

```text
$ python -m esptool --port COM56 --before default-reset --after watchdog-reset flash-id
Detecting chip type... ESP32-C5
Chip type:          ESP32-C5HR8 (revision v1.0)
Features:           Wi-Fi 6 (dual-band), BT 5 (LE), IEEE802.15.4, Single Core + LP Core, 240MHz,
                    No Embedded Flash, Embedded PSRAM 8MB (AP_3v3)
Crystal frequency:  48MHz
MAC:                <mac>
BASE MAC:           <mac>
MAC_EXT:            <mac-ext>
Detected flash size: 8MB
exit=0
```

Conclusion: COM56 = **ESP32-C5HR8 (rev v1.0)**, has IEEE 802.15.4 (Thread radio hardware present) and 8 MB flash.
This matches the "DUT = XIAO ESP32-C5, COM56" recorded in `README.md` / `experiment.yaml`.

## 4. Failure record from the first attempt (retained as-is)

The first probe with `--before no-reset` failed:

```text
$ python -m esptool --port COM74 --before no-reset flash_id
ERROR: A fatal error occurred: Failed to connect to Espressif device: Invalid head of packet (0x49):
       Possible serial noise or corruption.
```

Cause: the board was currently running the application and was not in bootloader/download mode, so `no-reset` could not synchronize. Switching to `--before default-reset --after watchdog-reset` (with watchdog reset preferred) succeeded. Both probes were read-only.

## 5. Impact on the plan (pending user confirmation)

- §5 item 6, "Matter board type confirmation": C5 has been confirmed at the chip level (C5HR8), not inferred.
- The decision tree in §5.9 requires "whether a C6 is on hand": **there is no C6 among the currently online devices** (only C5 + S3). If a C6 exists but is not connected, user confirmation is needed.
- Flashing prerequisites: the number of `config.snapshot` files = **0** (counted with `Get-ChildItem -Filter config.snapshot`); under the red line "no flashing without a config snapshot", the current conditions do not permit flashing.
- Build artifacts: `firmware-thread/build/` does not exist (`Test-Path` = False), so there is **no .bin to flash**.

## 6. P0-A acceptance probe note: the Thread interface on the HAOS side is wpan0, not lowpan0

> Recorded: 2026-12-12 04:25, measured during P0-A acceptance observation.

- The command `ping6 -I lowpan0 <addr>` fails in HAOS (core 2026.12.1, OTBR addon v3.0.1, SSH addon shell / host_network) with: `ping6: bad address 'lowpan0'`.
- Measured `ip -br link show`: the Thread interface on the HAOS side is named **wpan0** (POINTOPOINT, NOARP, UP, LOWER_UP); lowpan0 does not exist.
- Correct usage: `ping6 -c3 -I wpan0 <addr>`. Probing a Thread link-local address must bind to wpan0; otherwise the kernel chooses the source interface by route, and the semantics are not unique.
- The C5 link-local address is derived by flipping the EUI-64 U/L bit: extaddr `<eui-64>` → `<link-local>` (measured 2026-12-12 04:24 with 100% packet loss; the C5 was not on the network; this probe can be reused after the C5 joins as independent evidence of network attach).
- Measured note: in a HAOS OTBR environment, always use `-I wpan0` for ping6; `lowpan0` is the expected name on generic Linux and is always wrong on HAOS.

## 7. Additional P0-A acceptance findings (2026-12-12 05:06)

- **ESPHome OpenThread devices use a random extaddr when online, not the factory EUI-64**: the C5 factory value is `<eui-64>` (read directly with esptool), but the device identity in the OTBR logs/SRP is `<extaddr>` / link-local `<link-local>` (first byte fa = locally administered bit, random). Finding the C5 by deriving its link-local address from the EUI-64 **will necessarily fail** on this experiment stack; the correct approach is to get the ML-EID / host address from the OTBR SRP registration record. Actual-device confirmation: SRP Host name `esphome-s1-no-sleep.default.service.arpa.` + mDNS unique_id `<mac>`.
- **HA 2026.12 config flow stepping has moved to REST**: over websocket only `config_entries/flow/progress|subscribe` remains; `config_entries/flow/dialog` reports `unknown_command`. For programmatic use: `GET/POST /api/config/config_entries/flow/{flow_id}` (POST body `{"user_input": {}}` confirms discovery_confirm).

## 8. Hardware remapping after the machine change on 2026-12-14

> **This section is an addendum; §1–§7 are the measured history from the machine before the change and are retained as-is**: the `COM74` / `COM23` /
> `COM4` in them refer only to the ports at that time, not to the current ports. After the machine change, the ports for the same roles have all changed (or been merged); this section is authoritative in all cases.

### 8.1 Current measured mapping (single source of truth)

| Role | Port/Address | Evidence |
| --- | --- | --- |
| HA (Raspberry Pi, HAOS 18.4, HA 2026.12.1) | **`http://<ha-host>/` (port 80, not 8123)** | Observer `Supervisor: Connected / Health: Healthy`; login succeeded; OTBR 3.0.1 `started`, Matter Server 9.0.4 `started` |
| Thread network | `<thread-network>` ch=15 pan=`<pan-id>`, dataset_id `<dataset-id>` | `thread/list_datasets` |
| DUT ESP32-C5 | **COM56** (USB-Serial/JTAG; cannot be opened in non-download mode; normal when the firmware console is off) | `ESP-ROM:esp32c5-eco2-20250121`, MAC `<mac>`, flash 8 MB |
| C5 UART0 log | **COM76** (CH343; only the C5's D6 = UART0 TX is connected; **unidirectional log receive**) | Captured the C5 ROM output |
| S3 reset controller | **COM34** (XIAO ESP32-S3, native USB port; REPL over USB-Serial/JTAG) | `ESP-ROM:esp32s3-20210327`, MAC `<mac>` |
| S3→C5 wiring | S3 **D0 = GPIO1 → C5 BOOT** (active low); S3 **D1 = GPIO2 → C5 RESET/EN** (active low) | User confirmation + official Seeed pinout; measured that `dl` / `reset` can put the C5 into and out of download mode |

The console in the debug variant (`embedded/firmware-thread/sdkconfig.defaults.debug`) is the **UART0 primary console** (`CONFIG_ESP_CONSOLE_UART_DEFAULT=y` + `CONFIG_ESP_CONSOLE_SECONDARY_NONE=y`): application logs go to **COM76** (C5 D6 = UART0 TX) and **no longer to COM56** (USB-Serial/JTAG). Previously, `.debug` used the USB console, so COM76 could only see ROM lines.

### 8.2 Old value → new value (remap by semantics, not by blanket substitution)

| Old record | Now | Note |
| --- | --- | --- |
| `COM74` | **COM34** | S3 reset controller (ESP32-S3, native USB port) |
| `COM21` / `COM22` | **COM34** | In the old records the S3 had two ports / command ports; they are now merged into one |
| `COM23` | **COM76** | Old DAPLink captured the C5 UART0 log → now CH343, unidirectional log receive |
| `COM4` | **COM56** | C5 USB port on an earlier machine; the C5 is COM56 now (unchanged) |
| `COM75` | **HA side `/dev/ttyACM0`, 460800** | This is the **MG24 RCP** serial port, not the S3! The MG24 is now plugged into the HA host |
| `COM10` / `COM11` | Unchanged | Bluetooth virtual serial ports, unrelated to the experiment |

**Retired**: `COM74` / `COM75` / `COM21` / `COM22` / `COM23` no longer exist on this machine (the physical device behind COM75 has been moved to the HA host; see the old records in `01_mg24_rcp/` and `02_ha_otbr/`, which are retained as-is).

### 8.3 S3 controller (COM34) command set and startup banner

The firmware source is in `tools/s3-reset/`; the new firmware runs a USB-Serial/JTAG REPL (`CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y`). Startup banner:

```text
OK s3-reset ready p1=GPIO1(D0) p2=GPIO2(D1)
```

Commands available (tested):

```text
ping                 # -> pong + current mapping
map <p1> <p2>        # establish/reset GPIO mapping
hold <1|2>           # pull the corresponding pin low
rel <1|2>            # release the corresponding pin
reset                # RESET pulse 150 ms
boot                 # pull BOOT low + pulse RESET; keep BOOT low, rel 1 after esptool connects
dl [ms]              # one command to enter download mode and auto-release (default 1500 ms)
```

Recommended one-command entry into download mode: `python tools/c5ops/flash.py --s3-cmd "dl 1500"`; when BOOT must be held low while waiting for the esptool handshake, use `--s3-cmd boot`, and after flashing use `--s3-cmd "rel 1"`.

### 8.4 Where the port conventions are implemented

- Tool defaults: `tools/s3-reset/*.py` = COM34 (S3) / COM76 (log) or COM56 (C5); `tools/c5ops/flash.py` = COM56 + COM34 (`C5_PORT` / `C5_S3_PORT` can override); `tools/experiments/run_matrix.py` = COM34 / COM56 / COM76 (`--s3-port` / `--port` / `--console-port`).
- The name `tools/s3-reset/monitor_com4.py` is retained (for historical grep), while its internal default has been changed to the log port COM76.
