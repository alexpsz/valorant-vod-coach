"""Small shared contracts for local harness and API analysis execution.

These checks establish identity and evidence references, never tactical truth.
Source recordings are only stat'ed; hashes are for bounded derived artifacts.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from datetime import datetime, timezone

RUN_SCHEMA = "valorant-analysis-run.v1"
PACKET_SCHEMA = "valorant-evidence-packet.v1"
CLAIM_STATUSES = {"OBSERVED", "INFERRED", "UNVERIFIED"}
SCOPES = {"daily-review", "deep-dive", "paired-complete-share", "team-tactical-review", "case-review"}
HARNESSES = {"generic", "codex", "antigravity", "claude-code"}


class AnalysisError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def now():
    return datetime.now(timezone.utc).isoformat()


def require(condition, code, message):
    if not condition:
        raise AnalysisError(code, message)


def identifier(value, label="identifier"):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", value)
            and value not in {".", ".."}, "HOLD_INVALID_ID", f"Invalid {label}")
    return value


def reference_id(value, label="reference ID"):
    """References may be namespaced; they are never used as filesystem names."""
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,240}", value),
            "HOLD_INVALID_ID", f"Invalid {label}")
    return value


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def window(value, duration, label="window_ms"):
    require(isinstance(value, (list, tuple)) and len(value) == 2
            and all(integer(v) for v in value) and integer(duration)
            and 0 <= value[0] < value[1] <= duration,
            "HOLD_INVALID_TIME", f"{label} must be integer source milliseconds within the source")
    return list(value)


def inside(path, root):
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except (OSError, ValueError):
        return False


def work_path(path, project_root, *, exists=True):
    p = Path(path).resolve(strict=exists)
    require(inside(p, Path(project_root) / "work/vod-runs"), "HOLD_OUTPUT_PATH",
            "Analysis artifacts must stay inside project work/vod-runs")
    return p


def read_json(path):
    p = Path(path)
    require(p.is_file() and p.stat().st_size <= 16 * 1024 * 1024,
            "HOLD_INVALID_ARTIFACT", "Missing or oversized JSON artifact")
    return json.loads(p.read_text(encoding="utf-8"))


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def stat_identity(path):
    st = Path(path).stat()
    return {"size_bytes": st.st_size, "mtime_ns": st.st_mtime_ns}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def canonical_sha256(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def write_json(path, value, *, exclusive=False):
    """Publish complete bytes atomically. Exclusive publication never replaces a file."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".analysis-", suffix=".tmp", dir=p.parent)
    temp = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(json_bytes(value))
            file.flush()
            os.fsync(file.fileno())
        if exclusive:
            try:
                os.link(temp, p)
            except FileExistsError as exc:
                raise AnalysisError("HOLD_OUTPUT_EXISTS", "Artifact already exists; use a new identifier") from exc
        else:
            os.replace(temp, p)
    finally:
        temp.unlink(missing_ok=True)


def validate_claims(claims, evidence, source_id, source_duration, packet_window):
    require(isinstance(claims, list), "HOLD_INVALID_CLAIM", "claims must be a list")
    by_id = {e["evidence_id"]: e for e in evidence}
    seen = set()
    for claim in claims:
        require(isinstance(claim, dict), "HOLD_INVALID_CLAIM", "Claim must be an object")
        cid = reference_id(claim.get("claim_id"), "claim_id")
        require(cid not in seen, "HOLD_INVALID_CLAIM", "Duplicate claim_id")
        seen.add(cid)
        require(claim.get("status") in CLAIM_STATUSES, "HOLD_INVALID_CLAIM", "Invalid epistemic claim status")
        require(claim.get("source_id") == source_id, "HOLD_INVALID_CLAIM", "Claim source differs from packet")
        span = window(claim.get("window_ms"), source_duration, "claim window")
        require(packet_window[0] <= span[0] <= span[1] <= packet_window[1],
                "HOLD_INVALID_TIME", "Claim is outside its packet window")
        require(isinstance(claim.get("statement"), str) and claim["statement"].strip(),
                "HOLD_INVALID_CLAIM", "Claim needs a substantive statement")
        refs = claim.get("evidence_ids")
        require(isinstance(refs, list) and refs and all(isinstance(r, str) and r in by_id for r in refs)
                and len(refs) == len(set(refs)), "HOLD_DANGLING_EVIDENCE", "Claim citations must resolve uniquely")
        cited = [by_id[r] for r in refs]
        require(all(span[0] <= e["actual_source_ms"] < span[1] for e in cited),
                "HOLD_INVALID_TIME", "Cited evidence lies outside claim window")
        kind = claim.get("kind")
        require(kind in {"VISUAL_OBSERVATION", "TEMPORAL_ORDER", "MECHANICS", "TACTICAL_INFERENCE", "AUDIBLE_CONTENT"},
                "HOLD_INVALID_CLAIM", "Invalid claim kind")
        if claim["status"] != "UNVERIFIED" and kind in {"MECHANICS", "TEMPORAL_ORDER"}:
            require(all(e["sampling"] == "NATIVE" for e in cited), "HOLD_NATIVE_EVIDENCE_REQUIRED",
                    "Sub-second mechanics and ordering need checked native evidence")
        if kind == "AUDIBLE_CONTENT" and claim["status"] != "UNVERIFIED":
            raise AnalysisError("HOLD_AUDIO_EVIDENCE_REQUIRED", "Image packets cannot establish audible content")
        if kind == "TACTICAL_INFERENCE":
            require(claim["status"] != "OBSERVED", "HOLD_INVALID_CLAIM", "Tactical interpretation cannot be OBSERVED")
        if claim["status"] == "INFERRED":
            require(isinstance(claim.get("alternative"), str) and claim["alternative"].strip(),
                    "HOLD_INVALID_CLAIM", "An inference needs a plausible alternative")
    return claims
