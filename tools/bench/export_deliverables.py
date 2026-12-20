#!/usr/bin/env python3
"""Export firmware images + sources for the 7 delivery experiments (cross-verification kit)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = ROOT.parent / "_scratch"
OUT = ROOT / "firmware"

ESP = [
    ("esphome-online", SCRATCH / "esphome-d", ROOT / "experiments" / "esphome-d-mtd160-p1s",
     "ESPHome light-sleep + API online (MTD, poll 120 s)"),
    ("esphome-ds-160", SCRATCH / "esphome-ds", ROOT / "experiments" / "esphome-deep-sleep-120s",
     "ESPHome deep_sleep 6 s awake + 114 s sleep, 160 MHz"),
    ("esphome-ds-80", SCRATCH / "esphome-ds80", ROOT / "experiments" / "esphome-deep-sleep-80mhz",
     "ESPHome deep_sleep 6 s awake + 114 s sleep, 80 MHz"),
    ("pure-sleep", SCRATCH / "esphome-pure", ROOT / "experiments" / "esphome-pure-sleep",
     "ESPHome deep_sleep, no wake within the window (pure sleep floor)"),
]

MATTER = [
    ("matter-online", ROOT / "experiments" / "matter-s2-sleep" / "build61",
     ROOT / "experiments" / "matter-common" / "app-s2", "Matter commissioned, subscription active (no ICD)"),
    ("matter-ds-160", ROOT / "experiments" / "matter-s2-sleep" / "build61ds",
     ROOT / "experiments" / "matter-common" / "app-s2-ds", "Matter deep_sleep 7 s + 113 s, 160 MHz"),
    ("matter-ds-80", ROOT / "experiments" / "matter-s3-sleep" / "build61ds",
     ROOT / "experiments" / "matter-common" / "app-s3-ds", "Matter deep_sleep 7 s + 113 s, 80 MHz"),
]

FLASH_ESP = ("--flash-mode dio --flash-freq 80m --flash-size 4MB\n"
             "0x2000 bootloader/bootloader.bin\n0x8000 partition_table/partition-table.bin\n"
             "0x9000 ota_data_initial.bin\n0x10000 app.bin\n")
FLASH_MATTER = ("--flash-mode dio --flash-freq 80m --flash-size 4MB\n"
                "0x2000 bootloader/bootloader.bin\n0xc000 partition_table/partition-table.bin\n"
                "0x1d000 ota_data_initial.bin\n0x20000 sensors.bin\n")


def copy_images(name: str, src: Path, layout: str) -> bool:
    dst = OUT / name
    if not src.is_dir():
        print(f"  !! missing artifact dir {src}")
        return False
    (dst / "bootloader").mkdir(parents=True, exist_ok=True)
    (dst / "partition_table").mkdir(parents=True, exist_ok=True)
    if layout == "esphome":
        shutil.copy2(src / "bootloader/bootloader.bin", dst / "bootloader/bootloader.bin")
        shutil.copy2(src / "partition_table/partition-table.bin", dst / "partition_table/partition-table.bin")
        shutil.copy2(src / "ota_data_initial.bin", dst / "ota_data_initial.bin")
        shutil.copy2(src / "app.bin", dst / "app.bin")
        (dst / "flash_args").write_text(FLASH_ESP, encoding="utf-8")
    else:
        shutil.copy2(src / "bootloader/bootloader.bin", dst / "bootloader/bootloader.bin")
        shutil.copy2(src / "partition_table/partition-table.bin", dst / "partition_table/partition-table.bin")
        shutil.copy2(src / "ota_data_initial.bin", dst / "ota_data_initial.bin")
        shutil.copy2(src / "sensors.bin", dst / "sensors.bin")
        (dst / "flash_args").write_text(FLASH_MATTER, encoding="utf-8")
    return True


def copy_sources(dst_name: str, exp_dir: Path) -> None:
    dst = OUT / dst_name / "source"
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(exp_dir.iterdir()):
        if item.is_file() and item.suffix in (".yaml", ".h", ".cpp", ".txt", ".csv", ".defaults", ".projbuild"):
            shutil.copy2(item, dst / item.name)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    index = []
    for name, src, exp_dir, note in ESP:
        if copy_images(name, src, "esphome"):
            copy_sources(name, exp_dir)
            (OUT / name / "FORMAT.txt").write_text(f"esphome\n{note}\n", encoding="utf-8")
            index.append({"experiment": name, "format": "esphome", "note": note,
                          "source": str(exp_dir.relative_to(ROOT))})
    for name, src, exp_dir, note in MATTER:
        if copy_images(name, src, "matter"):
            copy_sources(name, exp_dir)
            (OUT / name / "FORMAT.txt").write_text(f"matter\n{note}\n", encoding="utf-8")
            index.append({"experiment": name, "format": "matter", "note": note,
                          "source": str(exp_dir.relative_to(ROOT))})
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"exported {len(index)} firmware sets to {OUT}")


if __name__ == "__main__":
    main()
