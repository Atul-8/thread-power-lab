# esphome-mtd-nodapi-120s — 对照：去掉 API/mDNS/日志后仍不睡

- 形态：MTD + light sleep，`ot_poll: 120s`，去掉 api / mdns / ota，`logger: baud_rate: 0`
- 实测（120 s 窗口）：**avg 4.10 mA**
- 用途：与上一条一起锁定 ESPHome light sleep 无法低功耗这一结论。
