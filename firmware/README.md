# firmware — 固件与源码（唯一固件根）

7 套均含源码、bootloader、分区表、flash_args 与 FORMAT.txt，供第三方交叉验证；但不含可烧录的应用镜像——app.bin（ESPHome 系）与 sensors.bin（Matter 系）都内嵌 Thread 网络 dataset，需用用户自己的 dataset 从源码重建。结果见 [`../results/README.md`](../results/README.md)。

## 目录规则

```
firmware/
├── README.md          本文件
├── index.json         7 套的清单（实验名 / 格式 / 镜像名 / 源码目录 / 对应数据；app.bin 与 sensors.bin 均不入库）
└── <实验名>/
    ├── bootloader/bootloader.bin
    ├── partition_table/partition-table.bin
    ├── ota_data_initial.bin
    ├── app.bin         （ESPHome 系，不入库）；sensors.bin（Matter 系，不入库）
    ├── flash_args      esptool 偏移
    ├── FORMAT.txt      esphome | matter + 形态说明
    └── source/         源工程（YAML / C++ / sdkconfig 片段）
```

## 烧录

```bash
# ESPHome 系
esptool.py --chip esp32c5 -p <PORT> -b 460800 write_flash \
  --flash-mode dio --flash-freq 80m --flash-size 4MB \
  0x2000 bootloader/bootloader.bin 0x8000 partition_table/partition-table.bin \
  0x9000 ota_data_initial.bin 0x10000 app.bin

# Matter 系
esptool.py --chip esp32c5 -p <PORT> -b 460800 write_flash \
  --flash-mode dio --flash-freq 80m --flash-size 4MB \
  0x2000 bootloader/bootloader.bin 0xc000 partition_table/partition-table.bin \
  0x1d000 ota_data_initial.bin 0x20000 sensors.bin
```

两种栈烧录前都必须先用用户自己的 Thread dataset 从源码构建应用镜像（ESPHome 系为 app.bin，Matter 系为 sensors.bin），然后再烧录。

- 仓库中的 Thread dataset 字段均为占位符，必须填入用户自己的 dataset：ESPHome 改 `source/tlv.yaml`，Matter 改 `s_thread_dataset_tlvs` 数组；
- Matter 首次上电需 commissioning：测试设置码 `20202021`、discriminator 3840（HA → 添加集成 → Matter → 用配对码）；
- ESPHome 上电后由 ESPHome 集成自动发现（mDNS + native API）。

## 重新生成

- ESPHome：在对应 `experiments/esphome-*/` 下 `esphome compile base.yaml`，产物取 `.esphome/build/*/build/`；
- Matter：`bash tools/build/build_matter_s2ds.sh`（160 MHz）/ `build_matter_s3ds.sh`（80 MHz），
  产物在 `experiments/matter-s{2,3}-sleep/build61ds/`（构建目录不入库）；
- 导出到本目录：`python tools/bench/export_deliverables.py`（幂等，覆盖同名实验）。
