#!/usr/bin/env python3
"""Read-only Agent B adapter; delegate integrity checks to the preparation owner."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def consume_handoff(path: Path, project_root: Path) -> dict:
    project_root = project_root.resolve()
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))
    try:
        from valorant_prep.handoff import validate_handoff
    except ImportError as exc:
        return {"status": "HOLD_HANDOFF_CONSUMER_UNAVAILABLE", "errors": [str(exc)]}
    result = validate_handoff(path, project_root=project_root)
    if result.get("status") != "PASS":
        return result
    manifest = result["manifest"]
    # Preserve exact snapshots. Never fabricate missing audio/roster fields or
    # substitute the current mutable draft for this validated frozen revision.
    return {
        "status": "PASS",
        "validation_scope": "FROZEN_HANDOFF_INTEGRITY_ONLY",
        "analysis_started_by_adapter": False,
        "submission_id": manifest["submission_id"],
        "revision": manifest["revision"],
        "preparation_status": manifest["preparation_status"],
        "analysis_status": manifest["analysis_status"],
        "coverage_and_gaps": manifest["coverage_and_gaps"],
        "pending_agent_work": manifest["pending_agent_work"],
        "prepared_artifacts": manifest["prepared_artifacts"],
        "sources": manifest["sources"],
        "snapshots": result["snapshots"],
        "warnings": result.get("warnings", []),
        "source_media_upload": False,
        "external_publication": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[4])
    args = parser.parse_args()
    result = consume_handoff(args.path, args.project_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
