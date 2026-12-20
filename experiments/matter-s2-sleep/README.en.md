# matter-s2-sleep — Matter deep sleep at 160 MHz

- Application layer: Matter (esp-matter + connectedhomeip, Thread only, no BT/WiFi)
- Configuration: deep sleep, 7 s awake + 113 s asleep (120 s period), otLinkSetPollPeriod(120000), txpower 0 dBm, CPU at 160 MHz
- Overlay source: experiments/matter-common/app-s2-ds/
- Build artifacts: build61ds/ (sensors.bin + bootloader + partition_table + ota_data + flash_args)
- Delivered firmware: deliverables/2026-12-17-lowpower/firmware/matter-ds-160/
- Measured (15×120 s segments ≈1800 s, 10 Hz archive): **avg 2.160 mA**, floor 0.157 mA, peak 311.5 mA, ≈72 µAh per 120 s

## Build

```bash
wsl -d Ubuntu_26.04__CompileWork -e bash -lc 'bash tools/build/build_matter_s2ds.sh'
```

## Acceptance criteria and deviations

- For deep-sleep cells, the criterion is "floor current": > 1 mA means not asleep;
- ReportData completes 7.61 s after wake-up (measured on the serial console); a 6 s window drops the report, so 7 s was finalized;
- Keep rx-on when not commissioned (FabricCount()==0); otherwise commissioning will inevitably fail;
- Archive at 10 Hz (the 100 Hz path is unstable).
