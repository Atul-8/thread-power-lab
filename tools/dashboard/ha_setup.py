#!/usr/bin/env python3
"""Create the Home Assistant side of the bench dashboard (idempotent).

HA 的「概览」是新的 Home 面板（不是 Lovelace storage 看板），**不接受自定义卡片**——实测
`lovelace/config` 对 `home` 返回 config_not_found。所以这里做两件事：
  1) 建区域「台架」并把「Thread 功耗台架」设备放进去 → 概览里出现「台架」区域卡；
  2) 建一个侧栏 storage 看板 `power-bench`（标题「功耗台架」），放实体卡 + 电流曲线 + 口径说明。

前置：`tools/dashboard/mqtt_publish.py` 已经在发 discovery（实体存在），
环境变量 HA_URL / HA_USER / HA_PASS 已设置。

    python tools/dashboard/ha_setup.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ha"))

import ha_login  # noqa: E402

P = "sensor.thread_gong_hao_tai_jia_"
ENTITIES = [
    {"entity": P + "dang_qian_she_bei_bian_ti", "name": "当前变体"},
    {"entity": P + "jie_duan", "name": "阶段"},
    {"entity": P + "cai_ji_jin_du", "name": "进度"},
    {"entity": P + "yi_cai_shi_chang", "name": "已采时长"},
    {"entity": P + "shi_shi_dian_liu", "name": "实时电流"},
    {"entity": P + "huan_xing_feng_zhi", "name": "唤醒峰值"},
    {"entity": P + "mu_xian_dian_ya", "name": "母线电压"},
    {"entity": P + "dang_qian_hui_hua", "name": "会话"},
    {"entity": P + "gu_jian_jing_xiang_md5", "name": "固件 md5"},
    {"entity": P + "geng_xin_shi_jian", "name": "更新时间"},
]

VIEW = {
    "title": "功耗台架",
    "path": "bench",
    "icon": "mdi:speedometer",
    "cards": [
        {"type": "entities", "title": "Thread 功耗台架 · 当前运行", "state_color": True,
         "entities": ENTITIES},
        {"type": "history-graph", "title": "电流曲线（最近 2 小时）", "hours_to_show": 2,
         "entities": [{"entity": P + "shi_shi_dian_liu", "name": "实时电流"},
                      {"entity": P + "huan_xing_feng_zhi", "name": "峰值"}]},
        {"type": "markdown", "title": "口径",
         "content": ("**契约**：纯 Thread（无 WiFi/BLE）· poll 120 s · 上报 120 s · "
                     "供电 USB 5 V ±0.2 V · 归档 100 Hz\n\n"
                     "**五门禁**：≥100 Hz、相位记录、供电压、raw I_min<0.05 mA、按 120 s 周期分析")},
    ],
}


async def main() -> None:
    token = ha_login.token()

    areas = (await ha_login._ws(token, [{"type": "config/area_registry/list"}]))[0].get("result") or []
    area = next((item for item in areas if item.get("name") == "台架"), None)
    if area is None:
        created = (await ha_login._ws(token, [{"type": "config/area_registry/create",
                                               "name": "台架", "icon": "mdi:speedometer"}]))[0]
        area = created.get("result") or {}
        print("area created:", area.get("area_id"))
    else:
        print("area exists:", area.get("area_id"))

    devices = (await ha_login._ws(token, [{"type": "config/device_registry/list"}]))[0].get("result") or []
    bench = next((item for item in devices if "thread_power_lab_bench" in str(item.get("identifiers"))), None)
    if bench and area:
        await ha_login._ws(token, [{"type": "config/device_registry/update",
                                    "device_id": bench["id"], "area_id": area["area_id"]}])
        print("device assigned:", bench.get("name"), "->", area.get("name"))
    else:
        print("bench device not found (is mqtt_publish.py running?)")

    dashboards = (await ha_login._ws(token, [{"type": "lovelace/dashboards/list"}]))[0].get("result") or []
    if not any(item.get("url_path") == "power-bench" for item in dashboards):
        await ha_login._ws(token, [{"type": "lovelace/dashboards/create", "url_path": "power-bench",
                                    "title": "功耗台架", "icon": "mdi:speedometer",
                                    "show_in_sidebar": True, "require_admin": False}])
        print("dashboard created: power-bench")

    saved = (await ha_login._ws(token, [{"type": "lovelace/config/save", "url_path": "power-bench",
                                         "config": {"title": "功耗台架", "views": [VIEW]}}]))[0]
    print("dashboard config saved:", saved.get("success"), saved.get("error") or "")


if __name__ == "__main__":
    asyncio.run(main())
