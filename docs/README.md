# docs — 文档索引（唯一文档根）

| 文档 | 内容 |
|---|---|
| [`EXPERIMENTS.md`](EXPERIMENTS.md) | 7 个实验的定义、构建方法、单变量控制（当前口径） |
| [`../results/README.md`](../results/README.md) | 结果表 + 采集方法与精度 + 结论 + 限制（唯一结果来源） |
| [`../firmware/README.md`](../firmware/README.md) | 固件与源码的存放规则、烧录命令 |
| [`HARDWARE-PROBE.md`](HARDWARE-PROBE.md) | 硬件事实：板子、传感器、供电与仪表的实测特性 |
| [`LOWPOWER-SOURCES.md`](LOWPOWER-SOURCES.md) | 省电手段的来源与取舍（官方文档 / 已验证做法） |

约定：

- **文档只放 `docs/`**；数据只放 `results/`；固件只放 `firmware/`；构建输入（YAML / C++）只放 `experiments/`。
- 结果数字只在 `results/README.md` 维护，其它文档引用而不复制（避免多处不一致）。

## 项目入口

- [thread-power-lab — Thread 低功耗实验](../README.zh-CN.md)

## 实验

- [esphome-d-mtd160-p1s — ESPHome 在线格（MTD + native API）](../experiments/esphome-d-mtd160-p1s/README.md)
- [esphome-deep-sleep-120s — ESPHome 深睡 160 MHz](../experiments/esphome-deep-sleep-120s/README.md)
- [esphome-deep-sleep-80mhz — ESPHome 深睡 80 MHz](../experiments/esphome-deep-sleep-80mhz/README.md)
- [esphome-lightsleep-noiot — 对照：light sleep 不生效的证据（去掉 OpenThread 组件）](../experiments/esphome-lightsleep-noiot/README.md)
- [esphome-mtd-nodapi-120s — 对照：去掉 API/mDNS/日志后仍不睡](../experiments/esphome-mtd-nodapi-120s/README.md)
- [esphome-pure-sleep — 纯睡眠对照（唤醒后不再唤醒）](../experiments/esphome-pure-sleep/README.md)
- [matter-common — Matter 覆盖层（Thread）](../experiments/matter-common/README.md)
- [matter-s2-sleep — Matter 深睡 160 MHz](../experiments/matter-s2-sleep/README.md)

## 工具

- [c5ops — C5 烧录/复位/诊断操作集（经 S3 BOOT/RESET 控制器）](../tools/c5ops/README.md)
- [ha — HA 访问工具（登录流，无明文凭据入库）](../tools/ha/README.md)
- [power-bench — 上位机电流采集与核算](../tools/power-bench/README.md)

## 第三方文档

- [IoT Power CC 累计功耗监测（自研上位机）](../tools/power-bench/vendor/iotpower_cc_host/README.md)
- [IoT Power CC 通信协议（自研解码记录）](../tools/power-bench/vendor/iotpower_cc_host/docs/protocol.md)
- [一次测量 = 一个会话（Session）：什么时候开始、什么时候结束、数据在哪、怎么分析](../tools/power-bench/vendor/iotpower_cc_host/docs/session-guide.md)
- [用户手册：功耗检测软件怎么用](../tools/power-bench/vendor/iotpower_cc_host/docs/user-guide.md)

## 许可与致谢

- [参考与第三方代码声明（ATTRIBUTION）](../ATTRIBUTION.md)

