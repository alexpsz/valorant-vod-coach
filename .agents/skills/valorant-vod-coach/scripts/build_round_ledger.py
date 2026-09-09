#!/usr/bin/env python3
"""Build a deterministic, gap-explicit round ledger from reviewed intervals.

This script does not detect VALORANT rounds. It converts human- or tool-supplied
intervals into a ledger and inserts explicit UNASSIGNED ranges so no match time is
silently omitted.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


KINDS = {"ROUND", "MENU_LOADING_POSTMATCH", "UNASSIGNED"}
BOUNDARIES = {"CONFIRMED", "PROVISIONAL", "NOT_APPLICABLE", "UNKNOWN"}
OUTCOMES = {"WIN", "LOSS", "DRAW", "UNKNOWN", "NOT_APPLICABLE"}
DEFAULT_PROJECT_ROOT = Path(__file__).absolute().parents[4]


class LedgerError(ValueError):
    pass


def _within_run_root(path: Path, project_root: Path) -> bool:
    try:
        candidate = path.resolve(strict=False)
        allowed = (project_root / "work" / "vod-runs").resolve(strict=False)
        return os.path.normcase(os.path.commonpath([str(candidate), str(allowed)])) == os.path.normcase(str(allowed))
    except (OSError, ValueError):
        return False


def _read_segments(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, list):
        raise LedgerError("segments input must be a JSON array")
    if not all(isinstance(item, dict) for item in payload):
        raise LedgerError("every segment must be a JSON object")
    return payload


def build_ledger(
    segments: list[dict[str, Any]], match_start_ms: int, match_end_ms: int
) -> list[dict[str, Any]]:
    if match_start_ms < 0 or match_end_ms <= match_start_ms:
        raise LedgerError("invalid match interval")

    prepared: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for ordinal, raw in enumerate(segments, start=1):
        segment_id = str(raw.get("round_id") or raw.get("segment_id") or "").strip()
        if not segment_id:
            raise LedgerError(f"segment {ordinal} has no stable id")
        if segment_id in used_ids:
            raise LedgerError(f"duplicate segment id: {segment_id}")
        used_ids.add(segment_id)

        kind = str(raw.get("kind", "ROUND")).upper()
        boundary = str(raw.get("boundary_status", "UNKNOWN")).upper()
        outcome = str(raw.get("outcome_status", "UNKNOWN")).upper()
        if kind not in KINDS:
            raise LedgerError(f"{segment_id}: invalid kind {kind}")
        if boundary not in BOUNDARIES:
            raise LedgerError(f"{segment_id}: invalid boundary_status {boundary}")
        if outcome not in OUTCOMES:
            raise LedgerError(f"{segment_id}: invalid outcome_status {outcome}")

        start = raw.get("t_start_ms")
        end = raw.get("t_end_ms")
        if not isinstance(start, int) or not isinstance(end, int) or end <= start:
            raise LedgerError(f"{segment_id}: invalid time range")
        if start < match_start_ms or end > match_end_ms:
            raise LedgerError(f"{segment_id}: range is outside the match interval")
        refs = raw.get("evidence_refs", [])
        if not isinstance(refs, list) or not all(isinstance(x, str) for x in refs):
            raise LedgerError(f"{segment_id}: evidence_refs must be string array")

        prepared.append(
            {
                "round_id": segment_id,
                "t_start_ms": start,
                "t_end_ms": end,
                "kind": kind,
                "boundary_status": boundary,
                "outcome_status": outcome,
                "evidence_refs": refs,
            }
        )

    prepared.sort(key=lambda item: (item["t_start_ms"], item["t_end_ms"], item["round_id"]))
    ledger: list[dict[str, Any]] = []
    cursor = match_start_ms
    unknown_ordinal = 1
    for item in prepared:
        if item["t_start_ms"] < cursor:
            raise LedgerError(f"overlapping segment at {item['round_id']}")
        if item["t_start_ms"] > cursor:
            ledger.append(
                {
                    "round_id": f"unassigned-{unknown_ordinal:03d}",
                    "t_start_ms": cursor,
                    "t_end_ms": item["t_start_ms"],
                    "kind": "UNASSIGNED",
                    "boundary_status": "UNKNOWN",
                    "outcome_status": "UNKNOWN",
                    "evidence_refs": [],
                }
            )
            unknown_ordinal += 1
        ledger.append(item)
        cursor = item["t_end_ms"]
    if cursor < match_end_ms:
        ledger.append(
            {
                "round_id": f"unassigned-{unknown_ordinal:03d}",
                "t_start_ms": cursor,
                "t_end_ms": match_end_ms,
                "kind": "UNASSIGNED",
                "boundary_status": "UNKNOWN",
                "outcome_status": "UNKNOWN",
                "evidence_refs": [],
            }
        )
    return ledger


def _atomic_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as handle:
            temporary = handle.name
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--segments", required=True, type=Path)
    parser.add_argument("--match-start-ms", required=True, type=int)
    parser.add_argument("--match-end-ms", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--project-root", type=Path, default=DEFAULT_PROJECT_ROOT)
    args = parser.parse_args()
    try:
        if not _within_run_root(args.output, args.project_root.expanduser().absolute()):
            raise LedgerError(
                f"HOLD_OUTPUT_PATH: output must stay under {args.project_root / 'work' / 'vod-runs'}"
            )
        rows = build_ledger(
            _read_segments(args.segments), args.match_start_ms, args.match_end_ms
        )
        _atomic_jsonl(args.output, rows)
    except (OSError, json.JSONDecodeError, LedgerError) as exc:
        status = "HOLD_OUTPUT_PATH" if str(exc).startswith("HOLD_OUTPUT_PATH:") else "HOLD"
        print(json.dumps({"status": status, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"status": "PASS", "segments": len(rows), "output": str(args.output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
