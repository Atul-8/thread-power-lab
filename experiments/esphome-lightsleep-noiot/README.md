# esphome-lightsleep-noiot — 对照：light sleep 不生效的证据（去掉 OpenThread 组件）

- 形态：ESPHome + light sleep，但**不含 `openthread:` 组件**，也不含 api/mdns/ota
- 实测（90 s 窗口）：**avg 3.09 mA**
- 用途：证明 3–4 mA 不是 Thread 造成的，而是 ESPHome 主循环让 CPU 没有足够长的空闲窗口。
