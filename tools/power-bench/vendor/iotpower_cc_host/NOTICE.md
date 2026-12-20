# vendored: IoT Power CC host (MIT)

Source: upstream `iotpower_cc_host` checkout
Commit: `420326742e6de1dcbd72e2bbe3d7bb7c44568cca`
License: MIT (see the upstream README; only `src/` + selected docs were copied)
Upstream README: `README.md` in this directory.

Local patch (2026-12-10), applied for the Thread power bench:

- `src/core/aggregate.py`: default bucket = `SAMPLE_RATE_HZ // 10` (1000 samples),
  i.e. a **10 Hz** archive instead of the upstream 1 Hz.
- `src/core/journal.py`: `time` column carries milliseconds, so the 10 rows per
  second are distinguishable.
- `src/core/report.py`: per-minute roll-up groups 600 rows (10 Hz × 60 s).

Do not patch further without re-checking the upstream tests; re-vendoring must
re-apply this patch.