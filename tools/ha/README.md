# ha — HA 访问工具（登录流，无明文凭据入库）

> 凭据通过环境变量提供，绝不写入仓库或打印。

## ha_login.py — 主入口（status/addons/token/diagnostics）

## matter_query.py — Matter 设备查询

```
python tools/ha/matter_query.py states          # matter 相关实体
python tools/ha/matter_query.py node            # node 端点/簇结构
python tools/ha/matter_query.py value 1/1026/0  # 单属性值（如 MeasuredValue）
```

## otbr_restart.py — OTBR addon 重启（清 SRP 旧租约）

```
python tools/ha/otbr_restart.py [--wait 60]
```
场景：设备重烧后 SRP 重注册报 Duplicated（OTBR 持有旧租约）→ 重启清租约 → 设备重注册 → HA 实体恢复。实测两次闭环（13:5x、17:0x）。

## 已知坑
- supervisor REST POST 对 login-flow token 401 → 用 WS supervisor/api
- addon options POST 是整体替换（必须带全量键）
- WS 帧走 supervisor/api；HA core matter commission 命令：{"type":"matter/commission","code":"...","network_only":true}
