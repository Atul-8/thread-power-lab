#!/usr/bin/env python3
"""Fill the STAGE2 report table (and print matrix rows) from the results CSVs.

One command turns `results/*_samples.csv` into:
  * the "## 3. 结果" table of docs/STAGE2-REPORT.md (rows regenerated in place)
  * ready-to-paste matrix rows for results/README.md

    python tools/analysis/fill_report.py                    # rewrite the report table
    python tools/analysis/fill_report.py --dry-run          # show what would be written
    python tools/analysis/fill_report.py --report docs/STAGE2-REPORT.md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "capture"))
import summarize  # noqa: E402

APP_OF = {"esphome": "ESPHome", "matter": "Matter"}
NOTES = {
    "esphome-s1": "ESPHome FTD 基线（BME680 真读数）",
    "matter-s1": "基线：BLE 关、240 MHz、无电源管理",
    "esphome-s2": "MTD + poll 10 s",
    "matter-s2": "固定 80 MHz（IDF 电源管理 DFS），BLE 关",
    "esphome-s3": "MTD + poll 60 s，地址稳定性验证",
    "matter-s3": "80 MHz + 自动 light sleep，BLE 关",
}


def cell_token(path: Path) -> str:
    return path.name.split("_")[0]


def table_rows(infos: list[dict]) -> list[str]:
    lines = ["| exp | avg_mA | min/max | V | e_report_uAh | days(1600mAh) | idle/active | 说明 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for info in infos:
        token = info["exp"]
        lines.append(
            "| {exp} | {avg} | {lo} / {hi} | {vlo:.2f}–{vhi:.2f} | {energy} | {days} | "
            "{idle:.2f} % / {active:.2f} %（表内口径） | {note} |".format(
                exp=token, avg=f"{info['avg_mA']:.3f}", lo=f"{info['min_mA']:.3f}",
                hi=f"{info['max_mA']:.3f}", vlo=info["v_min"], vhi=info["v_max"],
                energy=f"{info['e_report_uAh']:.1f}", days=f"{info['days_1600mah']:.2f}",
                idle=info["idle_share_pct"], active=info["active_share_pct"],
                note=NOTES.get(token, "")))
    return lines


def rewrite(report: Path, rows: list[str], dry_run: bool) -> bool:
    text = report.read_text(encoding="utf-8")
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip().startswith("## 3. ")) + 1
    except StopIteration:
        print(f"{report}: section '## 3. ' not found", file=sys.stderr)
        return False
    header = None
    for index in range(start, len(lines)):
        if lines[index].startswith("| exp |"):
            header = index
            break
    if header is None:
        print(f"{report}: result table not found under section 3", file=sys.stderr)
        return False
    end = header
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    new_lines = lines[:header] + rows + lines[end:]
    if not dry_run:
        report.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, default=ROOT / "docs" / "STAGE2-REPORT.md")
    parser.add_argument("--results-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    files = sorted(args.results_dir.glob("*_samples.csv"))
    if not files:
        print("no results CSV yet", file=sys.stderr)
        return 1
    infos = [summarize.summarise(path) for path in files]
    rows = table_rows(infos)
    ok = rewrite(args.report, rows, args.dry_run)
    if not ok:
        return 1
    print(f"{'would fill' if args.dry_run else 'filled'} {args.report.relative_to(ROOT)} "
          f"with {len(infos)} cell(s)")
    print("\nmatrix rows for results/README.md:")
    for path, info in zip(files, infos):
        token = cell_token(path)
        app = "esphome" if token.startswith("esphome") else "matter"
        stage = token.split("-")[1]
        print("| " + " | ".join([token, app, stage, "**OK**", f"{info['avg_mA']:.3f}",
                                 f"{info['e_report_uAh']:.1f}", f"{info['days_1600mah']:.1f}",
                                 NOTES.get(token, "")]) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
