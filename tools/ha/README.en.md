# ha — HA access tools (login flow, no plaintext credentials checked in)

> Credentials are provided via environment variables and are never written to the repository or printed.

## ha_login.py — main entry point (status/addons/token/diagnostics)

## matter_query.py — Matter device queries

```
python tools/ha/matter_query.py states          # Matter-related entities
python tools/ha/matter_query.py node            # node endpoint/cluster structure
python tools/ha/matter_query.py value 1/1026/0  # single attribute value (e.g. MeasuredValue)
```

## otbr_restart.py — OTBR add-on restart (clears stale SRP leases)

```
python tools/ha/otbr_restart.py [--wait 60]
```
Scenario: after the device is reflashed, SRP re-registration reports Duplicated (OTBR holds the stale lease) → restart clears the lease → the device re-registers → HA entities recover. Verified end to end twice (13:5x, 17:0x).

## Known pitfalls
- supervisor REST POST returns 401 for the login-flow token → use WS supervisor/api
- addon options POST is a full replacement (must include all keys)
- WS frames go through supervisor/api; HA core matter commission command: {"type":"matter/commission","code":"...","network_only":true}
