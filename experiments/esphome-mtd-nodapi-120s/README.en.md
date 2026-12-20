# esphome-mtd-nodapi-120s — Control: still does not sleep after removing API/mDNS/logging

- Configuration: MTD + light sleep, `ot_poll: 120s`, api / mdns / ota removed, `logger: baud_rate: 0`
- Measured (120 s window): **avg 4.10 mA**
- Purpose: together with the previous entry, to lock in the conclusion that ESPHome light sleep cannot achieve low-power operation.
