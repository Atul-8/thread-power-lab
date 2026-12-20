# matter-s2-sleep — Matter 深睡 160 MHz

- 应用层：Matter（esp-matter + connectedhomeip，纯 Thread，无 BT/WiFi）
- 形态：深睡 7 s 醒 + 113 s 睡（120 s 周期），otLinkSetPollPeriod(120000)，txpower 0 dBm，CPU 160 MHz
- 覆盖层源码：experiments/matter-common/app-s2-ds/
- 构建产物：uild61ds/（sensors.bin + bootloader + partition_table + ota_data + flash_args）
- 交付固件：deliverables/2026-12-17-lowpower/firmware/matter-ds-160/
- 实测（15×120 s 分段 ≈1800 s，10 Hz 归档）：**avg 2.160 mA**，地板 0.157 mA，峰值 311.5 mA，每 120 s ≈72 µAh

## 构建

`ash
wsl -d Ubuntu_26.04__CompileWork -e bash -lc 'bash tools/build/build_matter_s2ds.sh'
`

## 判据与偏差

- 深睡格以「地板电流」为准：> 1 mA 即判未睡；
- ReportData 在唤醒后 7.61 s 完成（串口实测），6 s 窗会丢上报，故定稿 7 s；
- 未配网时保持 rx-on（FabricCount()==0），否则 commissioning 必然失败；
- 归档 10 Hz（100 Hz 路径不稳定）。
