#!/usr/bin/env python3
"""Record the poll-phase relation of a capture session (results/README.md gate 2).

Gate 2 asks for one of two things: the capture start is aligned to a poll boundary, or the
sampling rate is not an integer ratio of the poll period. The meter measures current only -- it
has no GPIO pass-through -- so a poll boundary cannot be observed from the data itself. What a
capture *can* honestly record is the second half of the sentence: the archive is averaged over
many polls inside the window, which is what `mode = "multi-poll-average"` means here.

The block written to `<session>/meta.json` (and mirrored into `<session>/experiment.json`):

    "phase": {"mode": "multi-poll-average", "poll_s": 10.0, "offset_s": null,
              "polls_in_window": 180, "note": "..."}

`poll-aligned` is only written when the operator supplies `--phase-offset` (seconds from the poll
boundary to the first sample); `offset_s` stays `null` otherwise instead of an invented 0.0.

poll period priority: `--poll-s` > `experiment.yaml → variants.<variant>.poll_ms` > hard error.
A variant with `poll_ms: 0` (th0 FTD, th6 sleep-only) has no poll period, so the operator must say
it out loud rather than have one guessed.

    python tools/capture/phase.py --session _scratch/pb-out/sessions/<id> --poll-s 10
    python tools/capture/phase.py --session <id> --poll-s 10 --phase-offset 0.35
    python tools/capture/validate_results.py --check-session <id> --require-phase --sleepy
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "experiment.yaml"
MODE_AVERAGE = "multi-poll-average"
MODE_ALIGNED = "poll-aligned"


class PhaseError(RuntimeError):
    pass


def load_json(path: Path) -> dict | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def session_experiment(session: Path) -> dict:
    """The `experiment` block of a session: experiment.json first, meta.json.experiment second."""
    block = load_json(session / "experiment.json")
    if isinstance(block, dict) and block:
        return block
    meta = load_json(session / "meta.json") or {}
    nested = meta.get("experiment")
    return nested if isinstance(nested, dict) else {}


def variant_of(session: Path) -> str | None:
    experiment = session_experiment(session)
    variant = experiment.get("variant")
    if isinstance(variant, str) and variant:
        return variant
    name = str(experiment.get("name") or session.name)
    prefix = name.split("-r")[0]
    return prefix or None


def load_contract(contract_path: Path | None = None) -> dict:
    path = Path(contract_path) if contract_path else CONTRACT
    if not path.is_file():
        raise PhaseError(f"missing contract {path}")
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        raise PhaseError(f"cannot read {path}: {exc}") from exc
    return payload if isinstance(payload, dict) else {}


def variant_poll_s(variant: str | None, contract: dict) -> float | None:
    """poll_ms of that variant in seconds, or None when the variant polls (or is unknown)."""
    if not variant:
        return None
    variants = contract.get("variants")
    if not isinstance(variants, dict):
        return None
    entry = variants.get(variant)
    if not isinstance(entry, dict):
        return None
    try:
        poll_ms = float(entry.get("poll_ms"))
    except (TypeError, ValueError):
        return None
    return poll_ms / 1000.0 if poll_ms > 0 else None


def window_s(session: Path, contract: dict) -> float:
    """Measurement window of the session (experiment.window.measurement_s, else the contract)."""
    experiment = session_experiment(session)
    window = experiment.get("window")
    if isinstance(window, dict):
        try:
            value = float(window.get("measurement_s"))
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    timing = contract.get("timing")
    if isinstance(timing, dict):
        try:
            value = float(timing.get("window_s"))
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    raise PhaseError(f"{session.name}: no measurement window (experiment.window.measurement_s "
                     f"nor experiment.yaml timing.window_s); cannot count polls in the window")


def resolve_poll_s(session: Path, cli_poll_s: float | None,
                   contract_path: Path | None = None) -> tuple[float, str]:
    """(poll_s, source). --poll-s wins, then the variant's poll_ms, then it is an error."""
    if cli_poll_s is not None:
        if cli_poll_s <= 0:
            raise PhaseError(f"--poll-s {cli_poll_s:g} is not positive")
        return float(cli_poll_s), "cli --poll-s"
    contract = load_contract(contract_path)
    variant = variant_of(session)
    from_contract = variant_poll_s(variant, contract)
    if from_contract is not None:
        return from_contract, f"experiment.yaml variants.{variant}.poll_ms"
    raise PhaseError(
        f"{session.name}: cannot resolve the poll period - variant {variant!r} has no poll_ms "
        f"(th0 FTD / th6 sleep-only do not poll) and no --poll-s was given; pass --poll-s "
        f"(th2 = 10, th3 = 60)")


def build_phase(poll_s: float, window: float, phase_offset: float | None, source: str) -> dict:
    polls_in_window = int(window // poll_s)
    if phase_offset is None:
        note = (f"no GPIO marker on the meter (current only): the {window:g} s window holds "
                f"{polls_in_window} polls of {poll_s:g} s and the phase is averaged by covering "
                f"whole polls instead of aligning the start to a poll boundary; "
                f"poll_s from {source}")
        mode = MODE_AVERAGE
        offset = None
    else:
        note = (f"operator supplied the poll-boundary offset: the first archived sample sits "
                f"{phase_offset:+.3f} s after a poll boundary; poll_s from {source}")
        mode = MODE_ALIGNED
        offset = float(phase_offset)
    return {
        "mode": mode,
        "poll_s": round(float(poll_s), 6),
        "offset_s": offset,
        "polls_in_window": polls_in_window,
        "note": note,
    }


def write_json(path: Path, payload: dict, indent: int) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=indent, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def write_phase(session: Path, poll_s: float | None = None, phase_offset: float | None = None,
                contract_path: Path | None = None, dry_run: bool = False) -> dict:
    """Write the phase block into meta.json + experiment.json; idempotent for equal inputs."""
    session = Path(session)
    if not session.is_dir():
        raise PhaseError(f"no such session directory: {session}")
    meta_path = session / "meta.json"
    meta = load_json(meta_path)
    if meta is None:
        raise PhaseError(f"{meta_path} is missing or not readable JSON; a capture session needs it")
    resolved, source = resolve_poll_s(session, poll_s, contract_path)
    block = build_phase(resolved, window_s(session, load_contract(contract_path)), phase_offset,
                        source)
    if dry_run:
        return block
    meta["phase"] = block
    write_json(meta_path, meta, indent=1)
    experiment_path = session / "experiment.json"
    experiment = load_json(experiment_path)
    if experiment is None:
        experiment = {}
    experiment["phase"] = block
    write_json(experiment_path, experiment, indent=2)
    return block


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", type=Path, required=True, help="power-bench session directory")
    parser.add_argument("--poll-s", type=float, default=None,
                        help="poll period in seconds (wins over experiment.yaml variants.*.poll_ms)")
    parser.add_argument("--phase-offset", type=float, default=None,
                        help="seconds from a poll boundary to the first sample (=> poll-aligned)")
    parser.add_argument("--contract", type=Path, default=None, help="experiment.yaml")
    parser.add_argument("--dry-run", action="store_true", help="print the block, write nothing")
    args = parser.parse_args(argv)

    try:
        block = write_phase(args.session, args.poll_s, args.phase_offset, args.contract,
                            dry_run=args.dry_run)
    except PhaseError as exc:
        print(f"FAIL phase: {exc}", file=sys.stderr)
        return 2
    print(f"phase {block['mode']} poll_s={block['poll_s']:g} offset_s={block['offset_s']} "
          f"polls_in_window={block['polls_in_window']}"
          + (" (dry-run, nothing written)" if args.dry_run else f" -> {args.session}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
