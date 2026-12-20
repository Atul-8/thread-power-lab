# esphome-lightsleep-noiot — Control: evidence that light sleep is ineffective (OpenThread component removed)

- Configuration: ESPHome + light sleep, but **without the `openthread:` component**, and without api/mdns/ota
- Measured (90 s window): **avg 3.09 mA**
- Purpose: to show that 3–4 mA is not caused by Thread, but by the ESPHome main loop not giving the CPU a sufficiently long idle window.
