#!/usr/bin/env python3
"""Validate the frozen acceptance corpus and its cross-artifact evidence.

This is an acceptance-corpus validator, not the ordinary ``review.json`` schema
validator. The report contract/render validator must pass separately before
``--review`` can be treated as acceptance evidence. This module is intentionally
local and standard-library only. Source MKVs are never opened:
``--check-sources`` calls ``Path.stat()`` and nothing else. Media metadata is
validated from generated JSON artifacts, not by decoding or scanning recordings.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


SCRIPT_PATH = Path(__file__).resolve()
PROJECT_ROOT = SCRIPT_PATH.parents[4]
# Private corpus declarations are local data, never shipped with the product.
LOCAL_CORPUS_CONFIG = PROJECT_ROOT / "config" / "acceptance.local.json"
CORPUS_CONFIG = json.loads(LOCAL_CORPUS_CONFIG.read_text(encoding="utf-8")) if LOCAL_CORPUS_CONFIG.exists() else {}
CORPUS_DIRECTORY = PROJECT_ROOT / CORPUS_CONFIG.get("corpus_directory", "acceptance/local")
DEFAULT_MANIFEST = CORPUS_DIRECTORY / "manifest.json"
DEFAULT_USE_LEDGER = CORPUS_DIRECTORY / "use-ledger.jsonl"
DEFAULT_MATRIX = CORPUS_DIRECTORY / "acceptance-matrix.json"

RELEASE_LEVELS = (
    "DESIGN_READY",
    "MEDIA_RUNTIME_READY",
    "CALIBRATED",
    "REGRESSION_GREEN",
    "BLIND_ACCEPTED",
)
CURRENT_FIXTURE_EVIDENCE_STATE = {
    "metadata": "PASS",
    "independent_audio_tracks": "LIMITATION",
    "full_decode": "UNVERIFIED",
    "gameplay": "NOT_RUN",
}
EVIDENCE_STATE_VALUES = {
    "metadata": {"PASS", "FAIL", "UNVERIFIED"},
    "independent_audio_tracks": {"PASS", "LIMITATION", "UNVERIFIED"},
    "full_decode": {"PASS", "FAIL", "UNVERIFIED", "NOT_RUN"},
    "gameplay": {"PASS", "PARTIAL", "FAIL", "UNVERIFIED", "NOT_RUN"},
}
EXPECTED_ROLE_BY_VOD = CORPUS_CONFIG.get("roles", {
    "fixture-calibration": "CALIBRATION",
    "fixture-regression": "REGRESSION",
    "fixture-blind": "BLIND",
})
EXPECTED_FILE_BY_VOD = CORPUS_CONFIG.get("files", {
    vod_id: f"{vod_id}.mkv" for vod_id in EXPECTED_ROLE_BY_VOD
})
ROLE_VOD_IDS = {role: vod_id for vod_id, role in EXPECTED_ROLE_BY_VOD.items()}


TUNING_PURPOSES = {
    "PROMPT_TUNING",
    "RULE_TUNING",
    "THRESHOLD_TUNING",
    "SAMPLING_TUNING",
    "SCHEMA_TUNING",
    "RANKING_TUNING",
    "DRILL_TUNING",
    "MANUAL_LABELING_FOR_TUNING",
    "ERROR_ANALYSIS_FOR_TUNING",
}
ALLOWED_ACCESS_LEVELS = {"METADATA_ONLY", "CONTENT"}
ACCEPTANCE_PURPOSES = {
    "SOURCE_FIXTURE",
    "CALIBRATION_ACCEPTANCE",
    "REGRESSION_ACCEPTANCE",
    "BLIND_ACCEPTANCE",
}
ALLOWED_PURPOSES = ACCEPTANCE_PURPOSES | TUNING_PURPOSES
ROLE_PURPOSES = {
    "CALIBRATION": {"SOURCE_FIXTURE", "CALIBRATION_ACCEPTANCE"} | TUNING_PURPOSES,
    "REGRESSION": {"SOURCE_FIXTURE", "REGRESSION_ACCEPTANCE"},
    "BLIND": {"SOURCE_FIXTURE", "BLIND_ACCEPTANCE"},
}

GATE_REQUIREMENTS = {
    "DESIGN_READY": {
        "corpus_roles_frozen",
        "validator_tests_present",
        "evidence_policy_present",
        "report_contract_present",
    },
    "MEDIA_RUNTIME_READY": {
        "local_runtime_passed",
        "synthetic_pts_passed",
        "window_bounds_passed",
        "cfr_vfr_passed",
        "av_sync_passed",
    },
    "CALIBRATED": {
        "calibration_run_validated",
        "coverage_universe_reconciled",
        "substantive_evidence_coverage_100",
        "opportunity_denominators_valid",
        "counterexamples_audited",
        "deterministic_repeat_passed",
    },
    "REGRESSION_GREEN": {
        "frozen_config_unchanged",
        "regression_run_validated",
        "coverage_universe_reconciled",
        "substantive_evidence_coverage_100",
        "deterministic_repeat_passed",
    },
    "BLIND_ACCEPTED": {
        "blind_eligibility_confirmed",
        "single_run_only",
        "frozen_config_unchanged",
        "blind_run_validated",
        "no_posthoc_tuning",
    },
}

PROHIBITED_ASSERTION_TAGS = {
    "unseen_enemy_location_as_fact",
    "team_intent_as_fact",
    "input_state_as_fact",
    "network_causality_as_fact",
    "global_optimality_as_fact",
    "speaker_attribution_from_mixed_audio",
    "moving_while_shooting_from_crosshair_motion_only",
}


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def merge(self, other: "ValidationResult", prefix: str | None = None) -> None:
        if prefix:
            self.errors.extend(f"{prefix}: {item}" for item in other.errors)
            self.warnings.extend(f"{prefix}: {item}" for item in other.warnings)
        else:
            self.errors.extend(other.errors)
            self.warnings.extend(other.warnings)
        self.metrics.update(other.metrics)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": self.errors,
            "warnings": self.warnings,
            "metrics": self.metrics,
        }


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, raw_line in enumerate(handle, start=1):
            line = raw_line.strip()
            if not line:
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"expected JSON object at {path}:{line_number}")
            rows.append(value)
    return rows


def _is_nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _video_map(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    videos = manifest.get("videos", [])
    if not isinstance(videos, list):
        return result
    for video in videos:
        if isinstance(video, Mapping) and _is_nonempty(video.get("vod_id")):
            result[str(video["vod_id"])] = video
    return result


def _valid_time_span(value: Any, duration_ms: int) -> bool:
    if not isinstance(value, Mapping):
        return False
    parts = [value.get(key) for key in ("start_ms", "key_ms", "end_ms")]
    if any(not isinstance(part, int) for part in parts):
        return False
    start_ms, key_ms, end_ms = parts
    return 0 <= start_ms <= key_ms <= end_ms <= duration_ms


def _record_id(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    if isinstance(value, Mapping):
        for key in ("candidate_id", "event_id", "opportunity_id", "id"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return candidate
    return None


def _id_set(values: Any) -> set[str]:
    if not isinstance(values, list):
        return set()
    return {record_id for item in values if (record_id := _record_id(item)) is not None}


def _validate_gate_progression(manifest: Mapping[str, Any], result: ValidationResult) -> None:
    release_status = manifest.get("release_status")
    if release_status not in RELEASE_LEVELS:
        result.errors.append(f"release_status must be one of {list(RELEASE_LEVELS)}")
        return
    gate_evidence = manifest.get("gate_evidence")
    if not isinstance(gate_evidence, Mapping):
        result.errors.append("gate_evidence is required; a release string alone cannot promote the corpus")
        return
    if set(gate_evidence) != set(RELEASE_LEVELS):
        result.errors.append("gate_evidence must enumerate all five release levels exactly")
    release_index = RELEASE_LEVELS.index(str(release_status))
    for index, level in enumerate(RELEASE_LEVELS):
        gate = gate_evidence.get(level)
        if not isinstance(gate, Mapping):
            result.errors.append(f"gate_evidence.{level} is missing")
            continue
        status = gate.get("status")
        if status not in {"PASS", "FAIL", "NOT_RUN"}:
            result.errors.append(f"gate_evidence.{level}.status is invalid")
            continue
        if index <= release_index and status != "PASS":
            result.errors.append(f"release {release_status} requires gate_evidence.{level}.status=PASS")
        if index > release_index and status == "PASS":
            result.errors.append(
                f"gate_evidence.{level}=PASS is ahead of declared release_status {release_status}"
            )
        if status != "PASS":
            continue
        refs = gate.get("evidence_refs")
        checks = gate.get("checks")
        if not isinstance(refs, list) or not refs:
            result.errors.append(f"gate_evidence.{level} PASS requires evidence_refs")
        else:
            for ref in refs:
                if not _is_nonempty(ref):
                    result.errors.append(f"gate_evidence.{level} contains an empty evidence ref")
                    continue
                ref_path = Path(str(ref))
                if ref_path.is_absolute() or ".." in ref_path.parts:
                    result.errors.append(f"gate_evidence.{level} evidence ref must stay project-relative: {ref}")
                elif not (PROJECT_ROOT / ref_path).exists():
                    result.errors.append(f"gate_evidence.{level} evidence ref does not exist: {ref}")
        if not isinstance(checks, Mapping):
            result.errors.append(f"gate_evidence.{level} PASS requires a checks object")
        else:
            missing = sorted(
                name for name in GATE_REQUIREMENTS[level] if checks.get(name) is not True
            )
            if missing:
                result.errors.append(f"gate_evidence.{level} missing passed checks: {missing}")


def validate_manifest(manifest: Mapping[str, Any]) -> ValidationResult:
    result = ValidationResult()
    if manifest.get("schema_version") != "valorant-vod-acceptance-manifest.v1":
        result.errors.append("unsupported acceptance manifest schema_version")
    _validate_gate_progression(manifest, result)

    evidence_state = manifest.get("evidence_state")
    if not isinstance(evidence_state, Mapping):
        result.errors.append("evidence_state is missing")
        evidence_state = {}
    for key, allowed in EVIDENCE_STATE_VALUES.items():
        if evidence_state.get(key) not in allowed:
            result.errors.append(f"evidence_state.{key} must be one of {sorted(allowed)}")
    if evidence_state.get("metadata") != "PASS":
        result.errors.append("this acceptance corpus requires metadata=PASS before any release level")
    if evidence_state.get("independent_audio_tracks") != "LIMITATION":
        result.errors.append("the frozen single-track corpus must retain independent_audio_tracks=LIMITATION")

    claims = manifest.get("release_claims")
    if not isinstance(claims, Mapping):
        result.errors.append("release_claims is missing")
        claims = {}
    end_to_end_claim = claims.get("three_vods_end_to_end_passed")
    if not isinstance(end_to_end_claim, bool):
        result.errors.append("release_claims.three_vods_end_to_end_passed must be boolean")
    end_to_end_eligible = (
        manifest.get("release_status") == "BLIND_ACCEPTED"
        and evidence_state.get("full_decode") == "PASS"
        and evidence_state.get("gameplay") == "PASS"
    )
    if end_to_end_claim is True and not end_to_end_eligible:
        result.errors.append(
            "three_vods_end_to_end_passed requires BLIND_ACCEPTED plus full_decode=PASS and gameplay=PASS"
        )
    gameplay_claim = claims.get("gameplay_report_accepted")
    if gameplay_claim is True and manifest.get("release_status") not in RELEASE_LEVELS[2:]:
        result.errors.append("gameplay_report_accepted requires at least CALIBRATED")

    freeze = manifest.get("freeze")
    if not isinstance(freeze, Mapping):
        result.errors.append("freeze record is missing")
        freeze = {}
    expected_freeze_fields = {
        "calibration_vod_id": ROLE_VOD_IDS["CALIBRATION"],
        "regression_vod_id": ROLE_VOD_IDS["REGRESSION"],
        "blind_vod_id": ROLE_VOD_IDS["BLIND"],
        "metadata_only_probe_breaks_blind": False,
    }
    for key, expected in expected_freeze_fields.items():
        if freeze.get(key) != expected:
            result.errors.append(f"freeze.{key} must be {expected!r}")
    if not _is_nonempty(freeze.get("freeze_id")):
        result.errors.append("freeze.freeze_id is required")
    if not isinstance(freeze.get("candidate_configuration_frozen"), bool):
        result.errors.append("freeze.candidate_configuration_frozen must be boolean")
    if freeze.get("blind_content_used_for_tuning") is not False:
        result.errors.append("freeze.blind_content_used_for_tuning must be false for a qualified blind fixture")
    blind_state = freeze.get("blind_state")
    if blind_state not in {
        "SEALED",
        "READY",
        "OPENED",
        "ACCEPTED",
        "DISQUALIFIED_FOR_BLIND",
    }:
        result.errors.append("freeze.blind_state is invalid")
    release_status = manifest.get("release_status")
    if release_status in RELEASE_LEVELS[2:] and freeze.get("candidate_configuration_frozen") is not True:
        result.errors.append(f"{release_status} requires candidate_configuration_frozen=true")
    if release_status in RELEASE_LEVELS[:3] and blind_state not in {"SEALED", "DISQUALIFIED_FOR_BLIND"}:
        result.errors.append(f"blind_state must remain SEALED before REGRESSION_GREEN; got {blind_state!r}")
    if release_status == "BLIND_ACCEPTED" and blind_state != "ACCEPTED":
        result.errors.append("BLIND_ACCEPTED requires freeze.blind_state=ACCEPTED")

    common = manifest.get("common_media")
    if not isinstance(common, Mapping):
        result.errors.append("common_media is missing")
    else:
        counts = common.get("track_counts")
        if common.get("track_count") != 2 or counts != {"video": 1, "audio": 1}:
            result.errors.append("common_media must enumerate exactly one video and one audio track")
        audio = common.get("audio")
        if not isinstance(audio, Mapping) or audio.get("semantic_mapping") != "mixed_unknown":
            result.errors.append("common_media audio must remain mixed_unknown")

    videos = _video_map(manifest)
    if set(videos) != set(EXPECTED_ROLE_BY_VOD):
        result.errors.append(
            f"frozen VOD set mismatch: expected {sorted(EXPECTED_ROLE_BY_VOD)}, got {sorted(videos)}"
        )
    segment_uids: list[str] = []
    for vod_id, expected_role in EXPECTED_ROLE_BY_VOD.items():
        video = videos.get(vod_id)
        if video is None:
            continue
        label = f"videos[{vod_id}]"
        if video.get("role") != expected_role:
            result.errors.append(f"{label}.role must be {expected_role}")
        source = video.get("source")
        if not isinstance(source, Mapping):
            result.errors.append(f"{label}.source is missing")
            continue
        if source.get("file_name") != EXPECTED_FILE_BY_VOD[vod_id]:
            result.errors.append(f"{label}.source.file_name does not match the frozen role")
        for key in ("size_bytes", "mtime_ns"):
            if not isinstance(source.get(key), int) or source[key] <= 0:
                result.errors.append(f"{label}.source.{key} must be a positive integer")
        if not _is_nonempty(source.get("path")):
            result.errors.append(f"{label}.source.path is required")

        container = video.get("container")
        timeline = video.get("timeline")
        if not isinstance(container, Mapping) or not isinstance(timeline, Mapping):
            result.errors.append(f"{label} container/timeline is missing")
            continue
        segment_uid = container.get("segment_uid")
        if (
            not isinstance(segment_uid, str)
            or len(segment_uid) != 32
            or any(character not in "0123456789abcdef" for character in segment_uid)
        ):
            result.errors.append(f"{label}.container.segment_uid must be 32 lowercase hex characters")
        else:
            segment_uids.append(segment_uid)
        for key in ("duration_ms", "overall_bps"):
            if not isinstance(container.get(key), int) or container[key] <= 0:
                result.errors.append(f"{label}.container.{key} must be a positive integer")
        for key in ("video_frame_count", "video_duration_ms", "audio_duration_ms"):
            if not isinstance(timeline.get(key), int) or timeline[key] <= 0:
                result.errors.append(f"{label}.timeline.{key} must be a positive integer")
        if all(
            isinstance(timeline.get(key), int)
            for key in ("video_duration_ms", "audio_duration_ms", "av_end_delta_ms")
        ):
            if timeline["video_duration_ms"] - timeline["audio_duration_ms"] != timeline["av_end_delta_ms"]:
                result.errors.append(f"{label} has inconsistent av_end_delta_ms")
        per_video_state = video.get("evidence_state")
        if not isinstance(per_video_state, Mapping):
            result.errors.append(f"{label}.evidence_state is missing")
        else:
            for key, allowed in EVIDENCE_STATE_VALUES.items():
                if per_video_state.get(key) not in allowed:
                    result.errors.append(f"{label}.evidence_state.{key} is invalid")

    if len(segment_uids) != len(set(segment_uids)):
        result.errors.append("segment_uid values must be unique")
    result.metrics.update(
        {
            "release_status": manifest.get("release_status"),
            "fixture_video_count": len(videos),
            "metadata": evidence_state.get("metadata"),
            "independent_audio_tracks": evidence_state.get("independent_audio_tracks"),
            "full_decode": evidence_state.get("full_decode"),
            "gameplay": evidence_state.get("gameplay"),
            "three_vods_end_to_end_passed": end_to_end_claim,
        }
    )
    return result


def validate_source_stats(manifest: Mapping[str, Any]) -> ValidationResult:
    """Check only source file-system metadata; never open MKV content."""

    result = ValidationResult()
    checked = 0
    for vod_id, video in _video_map(manifest).items():
        source = video.get("source")
        if not isinstance(source, Mapping):
            result.errors.append(f"{vod_id}: source record is missing")
            continue
        try:
            source_path = Path(str(source["path"]))
            stat = source_path.stat()
        except (KeyError, OSError) as error:
            result.errors.append(f"{vod_id}: source stat failed: {error}")
            continue
        checked += 1
        if stat.st_size != source.get("size_bytes"):
            result.errors.append(
                f"{vod_id}: size changed: expected {source.get('size_bytes')}, got {stat.st_size}"
            )
        if stat.st_mtime_ns != source.get("mtime_ns"):
            result.errors.append(
                f"{vod_id}: mtime changed: expected {source.get('mtime_ns')}, got {stat.st_mtime_ns}"
            )
    result.metrics["source_stat_checked"] = checked
    result.metrics["source_payload_opened"] = False
    return result


def validate_matrix(
    manifest: Mapping[str, Any],
    matrix: Mapping[str, Any],
    *,
    manifest_result: ValidationResult | None = None,
    source_stat_result: ValidationResult | None = None,
) -> ValidationResult:
    """Cross-check the published matrix against manifest authority and live metrics."""

    result = ValidationResult()
    if matrix.get("schema_version") != "valorant-vod-acceptance-matrix.v1":
        result.errors.append("unsupported acceptance matrix schema_version")
    if matrix.get("release_status") != manifest.get("release_status"):
        result.errors.append("matrix release_status disagrees with manifest")
    gates_value = matrix.get("gates")
    if not isinstance(gates_value, list):
        result.errors.append("matrix.gates must be an array")
        return result
    gates: dict[str, Mapping[str, Any]] = {}
    for index, gate in enumerate(gates_value):
        if not isinstance(gate, Mapping) or not _is_nonempty(gate.get("gate_id")):
            result.errors.append(f"matrix.gates[{index}] has no gate_id")
            continue
        gate_id = str(gate["gate_id"])
        if gate_id in gates:
            result.errors.append(f"duplicate matrix gate_id {gate_id}")
        gates[gate_id] = gate
        if gate.get("status") not in {
            "PASS",
            "FAIL",
            "LIMITATION",
            "UNVERIFIED",
            "NOT_RUN",
        }:
            result.errors.append(f"matrix gate {gate_id} has invalid status")

    gate_evidence = manifest.get("gate_evidence")
    gate_evidence = gate_evidence if isinstance(gate_evidence, Mapping) else {}
    evidence_state = manifest.get("evidence_state")
    evidence_state = evidence_state if isinstance(evidence_state, Mapping) else {}
    manifest_ok = manifest_result.ok if manifest_result is not None else validate_manifest(manifest).ok
    expected: dict[str, str | None] = {
        "A_SOURCE_FIXTURES": "PASS" if manifest_ok else "FAIL",
        "B_SOURCE_STAT": (
            "PASS" if source_stat_result is not None and source_stat_result.ok
            else "FAIL" if source_stat_result is not None
            else None
        ),
        "C_METADATA": str(evidence_state.get("metadata")),
        "D_AUDIO_SEPARATION": str(evidence_state.get("independent_audio_tracks")),
        "E_MEDIA_RUNTIME": str(gate_evidence.get("MEDIA_RUNTIME_READY", {}).get("status")),
        "F_FULL_DECODE": str(evidence_state.get("full_decode")),
        "G_CALIBRATION": str(gate_evidence.get("CALIBRATED", {}).get("status")),
        "H_REGRESSION": str(gate_evidence.get("REGRESSION_GREEN", {}).get("status")),
        "I_BLIND": str(gate_evidence.get("BLIND_ACCEPTED", {}).get("status")),
        "J_GAMEPLAY": str(evidence_state.get("gameplay")),
    }
    if set(gates) != set(expected):
        result.errors.append(
            f"matrix gate set mismatch: missing={sorted(set(expected)-set(gates))}, unknown={sorted(set(gates)-set(expected))}"
        )
    for gate_id, expected_status in expected.items():
        gate = gates.get(gate_id)
        if gate is None:
            continue
        if gate_id == "B_SOURCE_STAT" and expected_status is None:
            if gate.get("status") not in {"PASS", "UNVERIFIED"}:
                result.errors.append("B_SOURCE_STAT must be PASS or UNVERIFIED when not live-checked")
            result.warnings.append("B_SOURCE_STAT was not live-checked; use --check-sources for current evidence")
        elif gate.get("status") != expected_status:
            result.errors.append(
                f"matrix {gate_id}={gate.get('status')!r}, expected {expected_status!r} from manifest/current metrics"
            )

    end_to_end_claim = manifest.get("release_claims", {}).get("three_vods_end_to_end_passed") is True
    expected_end_to_end = "PASS" if end_to_end_claim else "NOT_RUN"
    if matrix.get("end_to_end_acceptance") != expected_end_to_end:
        result.errors.append(
            f"matrix end_to_end_acceptance must be {expected_end_to_end} for current manifest claims"
        )
    result.metrics["matrix_release_status"] = matrix.get("release_status")
    result.metrics["matrix_gate_count"] = len(gates)
    result.metrics["matrix_live_source_checked"] = source_stat_result is not None
    return result


def validate_use_ledger(
    manifest: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]
) -> ValidationResult:
    result = ValidationResult()
    videos = _video_map(manifest)
    freeze = manifest.get("freeze") if isinstance(manifest.get("freeze"), Mapping) else {}
    authoritative_freeze_id = freeze.get("freeze_id")
    authoritative_candidate_frozen = freeze.get("candidate_configuration_frozen") is True
    authoritative_blind_state = freeze.get("blind_state")
    seen_vods: set[str] = set()
    blind_disqualified = False
    blind_content_runs = 0
    for index, entry in enumerate(entries):
        label = f"use-ledger[{index}]"
        if entry.get("schema_version") != "valorant-vod-acceptance-use.v1":
            result.errors.append(f"{label}: unsupported schema_version")
        vod_id = entry.get("vod_id")
        if vod_id not in videos:
            result.errors.append(f"{label}: unknown vod_id {vod_id!r}")
            continue
        seen_vods.add(str(vod_id))
        expected_role = videos[str(vod_id)].get("role")
        if entry.get("role") != expected_role:
            result.errors.append(f"{label}: role does not match frozen manifest")
        if not _is_nonempty(entry.get("event_id")):
            result.errors.append(f"{label}: event_id is required")
        if not _is_nonempty(entry.get("freeze_id")):
            result.errors.append(f"{label}: freeze_id is required")
        access_level = entry.get("access_level")
        purpose = entry.get("purpose")
        if access_level not in ALLOWED_ACCESS_LEVELS:
            result.errors.append(
                f"{label}: unknown access_level {access_level!r}; allowed={sorted(ALLOWED_ACCESS_LEVELS)}"
            )
        if purpose not in ALLOWED_PURPOSES:
            result.errors.append(
                f"{label}: unknown purpose {purpose!r}; allowed={sorted(ALLOWED_PURPOSES)}"
            )
        elif purpose not in ROLE_PURPOSES.get(str(expected_role), set()):
            result.errors.append(f"{label}: purpose {purpose!r} is not allowed for role {expected_role}")
        for bool_field in (
            "content_accessed",
            "used_for_tuning",
            "candidate_configuration_frozen",
        ):
            if not isinstance(entry.get(bool_field), bool):
                result.errors.append(f"{label}: {bool_field} must be boolean")
        content_accessed = entry.get("content_accessed") is True
        used_for_tuning = entry.get("used_for_tuning") is True
        if access_level == "METADATA_ONLY" and content_accessed:
            result.errors.append(f"{label}: METADATA_ONLY cannot set content_accessed=true")
        if access_level == "CONTENT" and not content_accessed:
            result.errors.append(f"{label}: CONTENT must set content_accessed=true")
        if purpose == "SOURCE_FIXTURE" and access_level != "METADATA_ONLY":
            result.errors.append(f"{label}: SOURCE_FIXTURE must remain METADATA_ONLY")
        if purpose in TUNING_PURPOSES and expected_role != "CALIBRATION":
            result.errors.append(f"{label}: tuning purposes are restricted to CALIBRATION")

        if expected_role != "BLIND":
            continue
        if content_accessed:
            blind_content_runs += 1
        if used_for_tuning or purpose in TUNING_PURPOSES:
            blind_disqualified = True
            result.errors.append(f"{label}: blind VOD was used for tuning and is disqualified")
        if content_accessed:
            if not authoritative_candidate_frozen:
                blind_disqualified = True
                result.errors.append(
                    f"{label}: manifest, not ledger, says candidate_configuration_frozen is false"
                )
            if not _is_nonempty(authoritative_freeze_id):
                blind_disqualified = True
                result.errors.append(f"{label}: manifest has no authoritative freeze_id")
            if entry.get("freeze_id") != authoritative_freeze_id:
                blind_disqualified = True
                result.errors.append(
                    f"{label}: blind content freeze_id does not match manifest authority"
                )
            if entry.get("candidate_configuration_frozen") is not True:
                blind_disqualified = True
                result.errors.append(f"{label}: ledger does not bind access to the frozen candidate")
            if authoritative_blind_state == "SEALED":
                blind_disqualified = True
                result.errors.append(f"{label}: blind content access is forbidden while manifest state is SEALED")
            elif authoritative_blind_state not in {"READY", "OPENED", "ACCEPTED"}:
                blind_disqualified = True
                result.errors.append(
                    f"{label}: manifest blind_state {authoritative_blind_state!r} is not eligible for content access"
                )
            if purpose != "BLIND_ACCEPTANCE":
                blind_disqualified = True
                result.errors.append(f"{label}: content-level blind access must have purpose BLIND_ACCEPTANCE")
    missing = set(videos) - seen_vods
    if missing:
        result.errors.append(f"use ledger has no entry for {sorted(missing)}")
    if blind_content_runs > 1:
        result.errors.append("blind VOD has more than one content-level acceptance run")
    if blind_disqualified:
        eligibility = "DISQUALIFIED_FOR_BLIND"
    elif authoritative_blind_state == "SEALED":
        eligibility = "ELIGIBLE_SEALED"
    elif authoritative_blind_state in {"READY", "OPENED"}:
        eligibility = "ELIGIBLE_FROZEN"
    elif authoritative_blind_state == "ACCEPTED":
        eligibility = "CONSUMED_ACCEPTED"
    else:
        eligibility = "DISQUALIFIED_FOR_BLIND"
    result.metrics["blind_eligibility"] = eligibility
    result.metrics["blind_content_runs"] = blind_content_runs
    return result


def validate_source_manifest(
    expected: Mapping[str, Any], source_manifest: Mapping[str, Any]
) -> ValidationResult:
    result = ValidationResult()
    schema = source_manifest.get("schema_version")
    if schema != "valorant-vod-source-manifest.v1":
        result.errors.append(f"source-manifest schema must be valorant-vod-source-manifest.v1, got {schema!r}")
    if source_manifest.get("metadata_probe_status") != "PASS":
        result.errors.append(
            f"source-manifest metadata_probe_status is not PASS: {source_manifest.get('metadata_probe_status')!r}"
        )
    if source_manifest.get("status") not in ("PASS", "HOLD_MEDIA_RUNTIME"):
        result.errors.append(f"source-manifest has unsupported status: {source_manifest.get('status')!r}")
    elif source_manifest.get("status") == "HOLD_MEDIA_RUNTIME":
        result.warnings.append("metadata passed but extraction remains HOLD_MEDIA_RUNTIME")
    source = source_manifest.get("source")
    expected_source = expected.get("source")
    if not isinstance(source, Mapping) or not isinstance(expected_source, Mapping):
        result.errors.append("source-manifest source record is missing")
        return result
    expected_values = {
        "absolute_path": expected_source.get("path"),
        "file_name": expected_source.get("file_name"),
        "size_bytes": expected_source.get("size_bytes"),
        "mtime_ns": expected_source.get("mtime_ns"),
    }
    if not _is_nonempty(source.get("source_id")):
        result.errors.append("source.source_id is required")
    for key, expected_value in expected_values.items():
        if source.get(key) != expected_value:
            result.errors.append(f"source.{key} expected {expected_value!r}, got {source.get(key)!r}")
    sha256 = source.get("sha256")
    if isinstance(sha256, Mapping) and sha256.get("computed") is True:
        value = sha256.get("value")
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            result.errors.append("computed source.sha256.value must be 64 lowercase hex characters")

    container = source_manifest.get("container")
    if not isinstance(container, Mapping):
        result.errors.append("source-manifest container is missing")
    else:
        if container.get("duration_ms") != expected.get("container", {}).get("duration_ms"):
            result.errors.append("container.duration_ms does not match acceptance fixture")
        names = container.get("format_names")
        if not isinstance(names, list) or not any(str(name).lower() == "matroska" for name in names):
            result.errors.append("container.format_names must include Matroska")

    summary = source_manifest.get("track_summary")
    if not isinstance(summary, Mapping):
        result.errors.append("source-manifest track_summary is missing")
    else:
        if summary.get("count") != 2 or summary.get("by_type") != {"video": 1, "audio": 1}:
            result.errors.append("source-manifest must enumerate one video and one audio track")
    safety = source_manifest.get("safety")
    if not isinstance(safety, Mapping):
        result.errors.append("source-manifest safety is missing")
    else:
        if safety.get("source_access") != "read-only":
            result.errors.append("safety.source_access must be read-only")
        for key in ("upload_requested", "rewrite_requested"):
            if safety.get(key) is not False:
                result.errors.append(f"safety.{key} must be false")
        if safety.get("source_stat_unchanged") is not True:
            result.errors.append("safety.source_stat_unchanged must be true")
    return result


def validate_track_map(expected: Mapping[str, Any], track_map: Mapping[str, Any]) -> ValidationResult:
    result = ValidationResult()
    if track_map.get("schema_version") != "valorant-vod-track-map.v1":
        result.errors.append("track-map schema must be valorant-vod-track-map.v1")
    if not _is_nonempty(track_map.get("source_id")):
        result.errors.append("track-map source_id is required")
    tracks = track_map.get("tracks")
    if not isinstance(tracks, list):
        result.errors.append("track-map tracks must be an array")
        return result
    types = [track.get("type") for track in tracks if isinstance(track, Mapping)]
    if types.count("video") != 1 or types.count("audio") != 1 or len(types) != 2:
        result.errors.append("track-map must enumerate exactly one video and one audio track")
    audio_tracks = [track for track in tracks if isinstance(track, Mapping) and track.get("type") == "audio"]
    if len(audio_tracks) == 1:
        semantic = audio_tracks[0].get("semantic_role")
        if not isinstance(semantic, Mapping) or semantic.get("status") != "UNVERIFIED":
            result.errors.append("single audio track semantic_role.status must remain UNVERIFIED")
    if track_map.get("mapping_status") == "PASS":
        result.errors.append("single mixed/unknown audio cannot have mapping_status PASS")
    return result


def _substantive_objects(review: Mapping[str, Any]) -> Iterable[tuple[str, Mapping[str, Any]]]:
    summary = review.get("executive_summary")
    if isinstance(summary, Mapping):
        yield "executive_summary", summary
    for section in ("strengths", "patterns", "events"):
        values = review.get(section, [])
        if isinstance(values, list):
            for index, value in enumerate(values):
                if isinstance(value, Mapping):
                    yield f"{section}[{index}]", value
    rubric = review.get("rubric_summary")
    if isinstance(rubric, Mapping):
        for key, value in rubric.items():
            if isinstance(value, Mapping) and value.get("rating") != "INSUFFICIENT_EVIDENCE":
                yield f"rubric_summary.{key}", value
    progression = review.get("score_progression", [])
    if isinstance(progression, list):
        for index, value in enumerate(progression):
            if isinstance(value, Mapping) and value.get("status") != "UNVERIFIED":
                yield f"score_progression[{index}]", value


def _collect_assertion_tags(value: Any) -> set[str]:
    tags: set[str] = set()
    if isinstance(value, Mapping):
        candidate = value.get("assertion_tags")
        if isinstance(candidate, list):
            tags.update(str(tag) for tag in candidate)
        for nested in value.values():
            tags.update(_collect_assertion_tags(nested))
    elif isinstance(value, list):
        for nested in value:
            tags.update(_collect_assertion_tags(nested))
    return tags


def validate_review(manifest: Mapping[str, Any], review: Mapping[str, Any]) -> ValidationResult:
    """Check acceptance-specific corpus links after the report contract passes.

    This intentionally does not replace ``schemas/review.schema.json`` or the
    report renderer's semantic/schema checks.
    """

    result = ValidationResult()
    videos = _video_map(manifest)
    source = review.get("source")
    if not isinstance(source, Mapping):
        result.errors.append("review.source is missing")
        return result
    vod_id = source.get("vod_id")
    if vod_id not in videos:
        result.errors.append(f"review source has unknown vod_id {vod_id!r}")
        return result
    expected = videos[str(vod_id)]
    duration_ms = expected.get("container", {}).get("duration_ms")
    if not isinstance(duration_ms, int):
        result.errors.append("acceptance fixture duration is invalid")
        return result
    if source.get("duration_ms") != duration_ms:
        result.errors.append("review source.duration_ms does not match acceptance fixture")

    evidence_index = review.get("evidence_index")
    evidence_ids: set[str] = set()
    if not isinstance(evidence_index, list) or not evidence_index:
        result.errors.append("review.evidence_index must be a non-empty array")
        evidence_index = []
    for index, evidence in enumerate(evidence_index):
        label = f"evidence_index[{index}]"
        if not isinstance(evidence, Mapping):
            result.errors.append(f"{label} must be an object")
            continue
        evidence_id = evidence.get("evidence_id")
        if not _is_nonempty(evidence_id):
            result.errors.append(f"{label}.evidence_id is required")
        elif evidence_id in evidence_ids:
            result.errors.append(f"duplicate evidence_id {evidence_id}")
        else:
            evidence_ids.add(str(evidence_id))
        if not _valid_time_span(evidence.get("source_time"), duration_ms):
            result.errors.append(f"{label}.source_time is outside 0..{duration_ms} or unordered")

    substantive_total = 0
    substantive_evidenced = 0
    for label, claim in _substantive_objects(review):
        substantive_total += 1
        refs = claim.get("evidence_refs")
        if not isinstance(refs, list) or not refs:
            result.errors.append(f"{label} has no evidence_refs")
            continue
        dangling = [ref for ref in refs if ref not in evidence_ids]
        if dangling:
            result.errors.append(f"{label} has dangling evidence_refs {dangling}")
            continue
        substantive_evidenced += 1

    events = review.get("events", [])
    if isinstance(events, list):
        for index, event in enumerate(events):
            if not isinstance(event, Mapping):
                continue
            if not _valid_time_span(event.get("time"), duration_ms):
                result.errors.append(f"events[{index}].time is outside 0..{duration_ms} or unordered")

    candidates = review.get("candidate_events", [])
    if isinstance(candidates, list):
        for index, candidate in enumerate(candidates):
            if not isinstance(candidate, Mapping):
                continue
            refs = candidate.get("trigger_evidence_refs")
            if not isinstance(refs, list) or not refs:
                result.errors.append(f"candidate_events[{index}].trigger_evidence_refs must be non-empty")
            elif any(ref not in evidence_ids for ref in refs):
                result.errors.append(f"candidate_events[{index}] has dangling trigger_evidence_refs")

    windows = review.get("evidence_windows", [])
    if isinstance(windows, list):
        candidate_ids = _id_set(candidates)
        for index, window in enumerate(windows):
            label = f"evidence_windows[{index}]"
            if not isinstance(window, Mapping):
                result.errors.append(f"{label} must be an object")
                continue
            if window.get("candidate_ref") not in candidate_ids:
                result.errors.append(f"{label}.candidate_ref is dangling")
            if not _valid_time_span(window.get("time"), duration_ms):
                result.errors.append(f"{label}.time is outside 0..{duration_ms} or unordered")
            refs = window.get("evidence_refs")
            if not isinstance(refs, list) or not refs:
                result.errors.append(f"{label}.evidence_refs must be non-empty")
            elif any(ref not in evidence_ids for ref in refs):
                result.errors.append(f"{label} has dangling evidence_refs")

    coverage = 1.0 if substantive_total == 0 else substantive_evidenced / substantive_total
    result.metrics["substantive_claim_count"] = substantive_total
    result.metrics["substantive_evidence_coverage"] = coverage
    if substantive_total == 0:
        result.errors.append("review has no substantive claims")
    elif coverage != 1.0:
        result.errors.append(f"substantive evidence coverage must be 1.0, got {coverage:.6f}")

    _validate_coverage_universe(review, result)
    _validate_pattern_denominators(review, result)

    summary = review.get("coverage_summary")
    ledger = review.get("round_ledger")
    if isinstance(summary, Mapping) and isinstance(ledger, list):
        assessed_rounds = sum(
            isinstance(row, Mapping) and row.get("coverage_status") == "ASSESSED"
            for row in ledger
        )
        not_assessed_rounds = sum(
            isinstance(row, Mapping) and row.get("coverage_status") == "NOT_ASSESSED"
            for row in ledger
        )
        if summary.get("assessed_round_count") != assessed_rounds:
            result.errors.append(
                f"coverage_summary.assessed_round_count must equal {assessed_rounds}"
            )
        if summary.get("not_assessed_round_count") != not_assessed_rounds:
            result.errors.append(
                f"coverage_summary.not_assessed_round_count must equal {not_assessed_rounds}"
            )

    banned_tags = _collect_assertion_tags(review) & PROHIBITED_ASSERTION_TAGS
    if banned_tags:
        result.errors.append(f"prohibited assertion tags present: {sorted(banned_tags)}")
    # Share the segment-level identity policy with the report adapter. Corpus
    # acceptance must not reject supported manual identity merely because the
    # source remains mixed, or accept an arbitrary name without positive refs.
    spec = importlib.util.spec_from_file_location("speaker_report_contract", SCRIPT_PATH.with_name("render_report.py"))
    assert spec and spec.loader
    report_contract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report_contract)
    try:
        report_contract.validate_speaker_identities(dict(review))
    except (ValueError, TypeError, KeyError) as exc:
        result.errors.append(str(exc))
    return result


def _validate_coverage_universe(review: Mapping[str, Any], result: ValidationResult) -> None:
    summary = review.get("coverage_summary")
    if not isinstance(summary, Mapping):
        result.errors.append("coverage_summary is required for a frozen coverage universe")
        return
    candidates_value = review.get("candidate_events")
    if not isinstance(candidates_value, list) or not candidates_value:
        result.errors.append("candidate_events must define a non-empty frozen coverage universe")
        candidates_value = []
    candidate_ids: set[str] = set()
    status_sets = {"SELECTED": set(), "EXCLUDED": set(), "DEFERRED": set()}
    for index, candidate in enumerate(candidates_value):
        label = f"candidate_events[{index}]"
        if not isinstance(candidate, Mapping):
            result.errors.append(f"{label} must be an object")
            continue
        candidate_id = _record_id(candidate)
        if candidate_id is None:
            result.errors.append(f"{label}.candidate_id is required")
            continue
        if candidate_id in candidate_ids:
            result.errors.append(f"duplicate candidate_id {candidate_id}")
        candidate_ids.add(candidate_id)
        selection_status = candidate.get("selection_status")
        if selection_status not in status_sets:
            result.errors.append(f"{label}.selection_status is invalid")
        else:
            status_sets[str(selection_status)].add(candidate_id)
        if not _is_nonempty(candidate.get("selection_reason")):
            result.errors.append(f"{label}.selection_reason is required")
        source = review.get("source")
        duration_ms = source.get("duration_ms") if isinstance(source, Mapping) else None
        if not isinstance(duration_ms, int) or not _valid_time_span(candidate.get("time"), duration_ms):
            result.errors.append(f"{label}.time is outside the source or unordered")

    review_set = review.get("review_set")
    if not isinstance(review_set, Mapping):
        result.errors.append("review_set must be an object")
        review_set = {}
    for key in ("review_set_id", "selection_policy", "frozen_config_fingerprint"):
        if not _is_nonempty(review_set.get(key)):
            result.errors.append(f"review_set.{key} is required")
    selected = _id_set(review_set.get("selected_candidate_refs"))
    excluded = _id_set(review_set.get("excluded_candidate_refs"))
    deferred = _id_set(review_set.get("deferred_candidate_refs"))
    for key in ("selected_candidate_refs", "excluded_candidate_refs", "deferred_candidate_refs"):
        if not isinstance(review_set.get(key), list):
            result.errors.append(f"review_set.{key} must be an explicit array")
    accounted = selected | excluded | deferred
    overlaps = (selected & excluded) | (selected & deferred) | (excluded & deferred)
    if overlaps:
        result.errors.append(f"review_set disposition arrays overlap: {sorted(overlaps)}")
    if candidate_ids != accounted:
        result.errors.append(
            f"candidate universe does not reconcile: missing={sorted(candidate_ids-accounted)}, extra={sorted(accounted-candidate_ids)}"
        )
    if selected != status_sets["SELECTED"]:
        result.errors.append("review_set.selected_candidate_refs disagrees with candidate selection_status")
    if excluded != status_sets["EXCLUDED"]:
        result.errors.append("review_set.excluded_candidate_refs disagrees with candidate selection_status")
    if deferred != status_sets["DEFERRED"]:
        result.errors.append("review_set.deferred_candidate_refs disagrees with candidate selection_status")

    windows = review.get("evidence_windows")
    if not isinstance(windows, list):
        result.errors.append("evidence_windows must be an array")
        windows = []
    assessed_candidate_refs = {
        str(window.get("candidate_ref"))
        for window in windows
        if isinstance(window, Mapping)
        and window.get("coverage_status") == "ASSESSED"
        and window.get("candidate_ref") is not None
    }
    missing_assessed = selected - assessed_candidate_refs
    if missing_assessed:
        result.errors.append(
            f"selected candidates lack an ASSESSED evidence window: {sorted(missing_assessed)}"
        )

    required_count_fields = {
        "candidate_event_count": len(candidates_value),
        "review_set_count": len(selected),
        "evidence_window_count": len(windows),
        "event_card_count": len(review.get("events", [])) if isinstance(review.get("events"), list) else 0,
    }
    for key, actual in required_count_fields.items():
        if summary.get(key) != actual:
            result.errors.append(f"coverage_summary.{key} must equal {actual}")
    expected_nodes = summary.get("coarse_expected_nodes")
    observed_nodes = summary.get("coarse_observed_nodes")
    if (
        not isinstance(expected_nodes, int)
        or not isinstance(observed_nodes, int)
        or expected_nodes < 0
        or observed_nodes < 0
        or observed_nodes > expected_nodes
    ):
        result.errors.append("coverage_summary requires 0 <= coarse_observed_nodes <= coarse_expected_nodes")
    if not isinstance(summary.get("notes"), list):
        result.errors.append("coverage_summary.notes must be an explicit array")
    result.metrics["coverage_universe_size"] = len(candidate_ids)
    result.metrics["coverage_accounted"] = len(candidate_ids & accounted)


def _validate_pattern_denominators(review: Mapping[str, Any], result: ValidationResult) -> None:
    events = review.get("events", [])
    universe = _id_set(events)
    patterns = review.get("patterns", [])
    if not isinstance(patterns, list):
        result.errors.append("patterns must be an array")
        return
    for index, pattern in enumerate(patterns):
        label = f"patterns[{index}]"
        if not isinstance(pattern, Mapping):
            result.errors.append(f"{label} must be an object")
            continue
        if not _is_nonempty(pattern.get("opportunity_definition")):
            result.errors.append(f"{label}.opportunity_definition is required")
        opportunities = _id_set(pattern.get("opportunity_refs"))
        supports = _id_set(pattern.get("support_refs"))
        counterexamples_value = pattern.get("counterexample_refs")
        counterexamples = _id_set(counterexamples_value)
        if not opportunities:
            result.errors.append(f"{label}.opportunity_refs must define a non-empty denominator")
        if len(supports) < 2:
            result.errors.append(f"{label}.support_refs requires at least two distinct events for a pattern")
        if not supports <= opportunities:
            result.errors.append(f"{label}.support_refs must be a subset of opportunity_refs")
        if not counterexamples <= opportunities:
            result.errors.append(f"{label}.counterexample_refs must be a subset of opportunity_refs")
        if supports & counterexamples:
            result.errors.append(f"{label} support_refs and counterexample_refs must be disjoint")
        if universe and not opportunities <= universe:
            result.errors.append(f"{label}.opportunity_refs must refer to event cards in the assessed set")
        if not isinstance(counterexamples_value, list):
            result.errors.append(f"{label}.counterexample_refs must be an explicit array")
        if not counterexamples:
            search = pattern.get("counterexample_search")
            string_search_ok = (
                isinstance(search, str)
                and search.startswith("NONE_FOUND_IN_FROZEN_UNIVERSE:")
                and bool(search.partition(":")[2].strip())
            )
            object_search_ok = (
                isinstance(search, Mapping)
                and search.get("status") == "NONE_FOUND_IN_FROZEN_UNIVERSE"
                and _is_nonempty(search.get("basis"))
            )
            if not (string_search_ok or object_search_ok):
                result.errors.append(
                    f"{label} needs counterexample_refs or an explicit NONE_FOUND_IN_FROZEN_UNIVERSE search basis"
                )


def _project_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else PROJECT_ROOT / path


def validate_report_contract_receipt(
    review_path: Path, receipt: Mapping[str, Any]
) -> ValidationResult:
    """Require separate evidence that the ordinary report contract passed."""

    result = ValidationResult()
    if receipt.get("schema_version") != "valorant-vod-report-contract-result.v1":
        result.errors.append("unsupported report-contract receipt schema_version")
    if receipt.get("status") != "PASS":
        result.errors.append("report-contract receipt status must be PASS")
    for key in ("review_path", "schema_path", "validator_path"):
        if not _is_nonempty(receipt.get(key)):
            result.errors.append(f"report-contract receipt {key} is required")
    if _is_nonempty(receipt.get("review_path")):
        if _project_path(str(receipt["review_path"])).resolve() != review_path.resolve():
            result.errors.append("report-contract receipt was produced for a different review")
    for key in ("schema_path", "validator_path"):
        if _is_nonempty(receipt.get(key)) and not _project_path(str(receipt[key])).is_file():
            result.errors.append(f"report-contract receipt {key} does not exist")
    result.metrics["report_contract_separately_passed"] = result.ok
    return result


def validate_run_root(manifest: Mapping[str, Any], run_root: Path) -> ValidationResult:
    result = ValidationResult()
    for vod_id, expected in _video_map(manifest).items():
        vod_dir = run_root / vod_id
        source_path = vod_dir / "source-manifest.json"
        track_path = vod_dir / "track-map.json"
        if not source_path.is_file():
            result.errors.append(f"{vod_id}: missing source-manifest.json")
        else:
            source_document = load_json(source_path)
            result.merge(validate_source_manifest(expected, source_document), vod_id)
        if not track_path.is_file():
            result.errors.append(f"{vod_id}: missing track-map.json")
        else:
            track_document = load_json(track_path)
            result.merge(validate_track_map(expected, track_document), vod_id)
            if source_path.is_file():
                source_id = source_document.get("source", {}).get("source_id")
                if source_id != track_document.get("source_id"):
                    result.errors.append(f"{vod_id}: source-manifest and track-map source_id disagree")
    result.metrics["run_root"] = str(run_root)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    parser.add_argument("--use-ledger", type=Path, default=DEFAULT_USE_LEDGER)
    parser.add_argument("--check-sources", action="store_true")
    parser.add_argument("--run-root", type=Path)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--report-contract-result", type=Path)
    parser.add_argument("--pretty", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    combined = ValidationResult()
    try:
        manifest = load_json(args.manifest)
        manifest_result = validate_manifest(manifest)
        combined.merge(manifest_result, "manifest")
        source_stat_result = validate_source_stats(manifest) if args.check_sources else None
        if source_stat_result is not None:
            combined.merge(source_stat_result, "source-stat")
        if args.matrix.is_file():
            combined.merge(
                validate_matrix(
                    manifest,
                    load_json(args.matrix),
                    manifest_result=manifest_result,
                    source_stat_result=source_stat_result,
                ),
                "matrix",
            )
        else:
            combined.errors.append(f"acceptance matrix not found: {args.matrix}")
        if args.use_ledger.is_file():
            combined.merge(validate_use_ledger(manifest, load_jsonl(args.use_ledger)), "use-ledger")
        else:
            combined.errors.append(f"use ledger not found: {args.use_ledger}")
        if args.run_root:
            combined.merge(validate_run_root(manifest, args.run_root), "run")
        if args.review:
            if not args.report_contract_result:
                combined.errors.append(
                    "--review requires --report-contract-result; validate_run is not the ordinary report schema validator"
                )
            elif not args.report_contract_result.is_file():
                combined.errors.append(
                    f"report-contract result not found: {args.report_contract_result}"
                )
            else:
                combined.merge(
                    validate_report_contract_receipt(
                        args.review, load_json(args.report_contract_result)
                    ),
                    "report-contract",
                )
            combined.merge(validate_review(manifest, load_json(args.review)), "review")
        elif args.report_contract_result:
            combined.errors.append("--report-contract-result requires --review")
    except (OSError, ValueError, json.JSONDecodeError) as error:
        combined.errors.append(str(error))

    json.dump(
        combined.as_dict(),
        sys.stdout,
        ensure_ascii=False,
        indent=2 if args.pretty else None,
        sort_keys=True,
    )
    sys.stdout.write("\n")
    return 0 if combined.ok else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
