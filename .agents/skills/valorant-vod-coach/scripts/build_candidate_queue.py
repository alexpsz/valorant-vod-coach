#!/usr/bin/env python3
"""Preserve reviewed event candidates and add deterministic control windows.

Automatic discoveries remain candidates, never gameplay facts. This script does
not select report events and does not infer deaths, mistakes, or round outcomes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


DEFAULT_PROJECT_ROOT = Path(__file__).absolute().parents[4]


class CandidateError(ValueError):
    pass


def _within_run_root(path: Path, project_root: Path) -> bool:
    try:
        candidate = path.resolve(strict=False)
        allowed = (project_root / "work" / "vod-runs").resolve(strict=False)
        return os.path.normcase(os.path.commonpath([str(candidate), str(allowed)])) == os.path.normcase(str(allowed))
    except (OSError, ValueError):
        return False


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise CandidateError(f"{path}:{number}: expected an object")
        rows.append(item)
    return rows


def _read_candidates(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, list) or not all(isinstance(x, dict) for x in payload):
        raise CandidateError("candidates input must be an array of objects")
    return payload


def build_queue(
    ledger: list[dict[str, Any]],
    provided: list[dict[str, Any]],
    minimum_controls: int = 4,
    round_interval: int = 4,
) -> list[dict[str, Any]]:
    if minimum_controls < 0 or round_interval < 1:
        raise CandidateError("invalid control-window policy")
    ranges: list[tuple[str, int, int, str]] = []
    for row in ledger:
        rid = row.get("round_id")
        start, end = row.get("t_start_ms"), row.get("t_end_ms")
        kind = str(row.get("kind", ""))
        if not isinstance(rid, str) or not isinstance(start, int) or not isinstance(end, int) or end <= start:
            raise CandidateError("ledger contains an invalid interval")
        ranges.append((rid, start, end, kind))
    if not ranges:
        raise CandidateError("ledger is empty")

    result: list[dict[str, Any]] = []
    ids: set[str] = set()
    for ordinal, raw in enumerate(provided, start=1):
        cid = str(raw.get("candidate_id") or "").strip()
        anchor = raw.get("anchor_ms")
        ctype = str(raw.get("candidate_type") or "").strip()
        method = str(raw.get("discovery_method") or "").strip()
        refs = raw.get("source_refs", [])
        if not cid or cid in ids:
            raise CandidateError(f"candidate {ordinal} has a missing or duplicate id")
        if not isinstance(anchor, int) or not any(start <= anchor <= end for _, start, end, _ in ranges):
            raise CandidateError(f"{cid}: anchor is outside the ledger")
        if not ctype or not method or not isinstance(refs, list):
            raise CandidateError(f"{cid}: incomplete candidate provenance")
        ids.add(cid)
        result.append(
            {
                "candidate_id": cid,
                "anchor_ms": anchor,
                "candidate_type": ctype,
                "discovery_method": method,
                "status": "CANDIDATE_UNVERIFIED",
                "source_refs": refs,
            }
        )

    rounds = [entry for entry in ranges if entry[3] == "ROUND"]
    selected = rounds[::round_interval]
    if len(selected) < minimum_controls:
        all_ranges = rounds or ranges
        if all_ranges:
            indices = [round(i * (len(all_ranges) - 1) / max(minimum_controls - 1, 1)) for i in range(minimum_controls)]
            selected = [all_ranges[i] for i in dict.fromkeys(indices)]
    for rid, start, end, _ in selected:
        cid = f"control-{rid}"
        if cid in ids:
            continue
        ids.add(cid)
        result.append(
            {
                "candidate_id": cid,
                "anchor_ms": start + (end - start) // 2,
                "candidate_type": "LOW_SALIENCE_CONTROL",
                "discovery_method": "DETERMINISTIC_COVERAGE_POLICY",
                "status": "CANDIDATE_UNVERIFIED",
                "source_refs": [rid],
            }
        )
    return sorted(result, key=lambda x: (x["anchor_ms"], x["candidate_id"]))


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
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--minimum-controls", type=int, default=4)
    parser.add_argument("--round-interval", type=int, default=4)
    parser.add_argument("--project-root", type=Path, default=DEFAULT_PROJECT_ROOT)
    args = parser.parse_args()
    try:
        if not _within_run_root(args.output, args.project_root.expanduser().absolute()):
            raise CandidateError(
                f"HOLD_OUTPUT_PATH: output must stay under {args.project_root / 'work' / 'vod-runs'}"
            )
        rows = build_queue(
            _read_jsonl(args.ledger), _read_candidates(args.candidates),
            args.minimum_controls, args.round_interval
        )
        _atomic_jsonl(args.output, rows)
    except (OSError, json.JSONDecodeError, CandidateError) as exc:
        status = "HOLD_OUTPUT_PATH" if str(exc).startswith("HOLD_OUTPUT_PATH:") else "HOLD"
        print(json.dumps({"status": status, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"status": "PASS", "candidates": len(rows), "output": str(args.output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
