# c5ops — C5 烧录/复位/诊断操作集（经 S3 BOOT/RESET 控制器）

> 依赖：pyserial、pywin32（stability）。
> 端口（2026-12-14 实测）：S3 控制器 **COM34**（XIAO ESP32-S3 原生 USB，REPL 走 USB-Serial/JTAG）；
> C5 DUT **COM56**；C5 UART0 日志 **COM76**（CH343，单向）。端口可用 `--s3-port` / `--port`
> 或环境变量 `C5_S3_PORT` / `C5_PORT` 覆盖。

## S3 控制器命令集（tools/s3-reset 固件，实测可用）

```
ping                 # -> pong + 当前映射
map <p1> <p2>        # 建立/重设 GPIO 映射
hold <1|2>           # 拉低对应脚
rel <1|2>            # 释放对应脚
reset                # RESET 脉冲 150 ms
boot                 # 拉低 BOOT + 脉冲 RESET；BOOT 保持低，等 esptool 连上后再 rel 1
dl [ms]              # 一条命令进下载模式并自动释放（默认 1500 ms）
```

启动横幅：`OK s3-reset ready p1=GPIO1(D0) p2=GPIO2(D1)`。
接线：S3 **D0 = GPIO1 → C5 BOOT**（低有效）；S3 **D1 = GPIO2 → C5 RESET/EN**（低有效）。

## flash.py — S3 流程烧录（整夜实战验证的时序）

```
python tools/c5ops/flash.py --image-dir experiments/esphome-s1-no-sleep/build [--erase] [--drain]
python tools/c5ops/flash.py --s3-cmd dl 1500      # 一键进下载模式（BOOT 拉低 + RESET 脉冲，自动释放）
python tools/c5ops/flash.py --s3-cmd reset        # 单发 S3 命令
python tools/c5ops/flash.py --s3-cmd "hold 1"
python tools/c5ops/flash.py --s3-cmd "boot"       # BOOT 保持低，烧完手动 rel 1
```

时序：dl 1500（等价 hold 1 → reset）→ usb-reset probe（穿透运行中固件）→ settle 8s → no-reset erase/write → rel 1 → reset。
- 手动分步时用 `hold 1` + `reset`；需要 BOOT 一直压低等 esptool 握手时用 `boot` + `rel 1`。
- `--drain`：当前固件在流式写 USJ 日志时必须加（分时排水防 CDC 停摆，esptool 调用前自动让位）
- `--erase`：跨固件换烧必加
- offsets 固定 esphome 布局 0x2000/0x8000/0x9000/0x10000；matter 固件 0xc000/0x1d000/0x20000 需按各自 flash_args
- esptool v5.6：`--after no-reset` 连字符；全局参数必须在子命令之前

## stability.py — USB 稳定性探针（区分崩溃循环 vs 健康运行）

```
python tools/c5ops/stability.py --seconds 30
```
verdict：STABLE（absent=0）/ CRASH_LOOP_SUSPECT（transitions≥3）/ AMBIGUOUS。

## port_gate.py — drain 线程暂停门（esptool 需要独占 COM56 时）

```
python tools/c5ops/port_gate.py lock|unlock
```
