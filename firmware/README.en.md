# firmware — Firmware and Source Code (Single Firmware Root)

All 7 sets include source, the bootloader, partition table, flash_args, and FORMAT.txt for third-party cross-verification, but no flashable application image: both app.bin (ESPHome) and sensors.bin (Matter) embed a Thread dataset and must be rebuilt from source with the user's own dataset. See [`../results/README.en.md`](../results/README.en.md) for results.

## Directory Rules

```
firmware/
├── README.md          this file
├── index.json         manifest of the 7 sets (experiment name / format / image name / source directory / corresponding data; app.bin and sensors.bin are not included)
└── <experiment-name>/
    ├── bootloader/bootloader.bin
    ├── partition_table/partition-table.bin
    ├── ota_data_initial.bin
    ├── app.bin         (ESPHome family, not included); sensors.bin (Matter family, not included)
    ├── flash_args      esptool offsets
    ├── FORMAT.txt      esphome | matter + mode description
    └── source/         source project (YAML / C++ / sdkconfig fragments)
```

## Flashing

```bash
# ESPHome family
esptool.py --chip esp32c5 -p <PORT> -b 460800 write_flash \
  --flash-mode dio --flash-freq 80m --flash-size 4MB \
  0x2000 bootloader/bootloader.bin 0x8000 partition_table/partition-table.bin \
  0x9000 ota_data_initial.bin 0x10000 app.bin

# Matter family
esptool.py --chip esp32c5 -p <PORT> -b 460800 write_flash \
  --flash-mode dio --flash-freq 80m --flash-size 4MB \
  0x2000 bootloader/bootloader.bin 0xc000 partition_table/partition-table.bin \
  0x1d000 ota_data_initial.bin 0x20000 sensors.bin
```

Before flashing either stack, build the application image from source with the user's own Thread dataset (app.bin for ESPHome, sensors.bin for Matter), then flash.

- The repository's Thread dataset fields are placeholders and must be filled in with the user's own dataset: edit `source/tlv.yaml` for ESPHome and the `s_thread_dataset_tlvs` array for Matter;
- Matter requires commissioning on first power-up: test setup code `20202021`, discriminator 3840 (HA → Add integration → Matter → use pairing code);
- After power-up, ESPHome is automatically discovered by the ESPHome integration (mDNS + native API).

## Regeneration

- ESPHome: run `esphome compile base.yaml` in the corresponding `experiments/esphome-*/`, and take the artifacts from `.esphome/build/*/build/`;
- Matter: `bash tools/build/build_matter_s2ds.sh` (160 MHz) / `build_matter_s3ds.sh` (80 MHz);
  artifacts are in `experiments/matter-s{2,3}-sleep/build61ds/` (build directories are not committed);
- Export to this directory: `python tools/bench/export_deliverables.py` (idempotent; overwrites experiments with the same name).
