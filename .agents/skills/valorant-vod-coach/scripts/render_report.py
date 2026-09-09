#!/usr/bin/env python3
"""Validate review.json and deterministically render a Chinese Markdown report."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable


SKILL_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = {
    "daily-review": SKILL_ROOT / "templates" / "daily-report.md",
    "deep-dive": SKILL_ROOT / "templates" / "deep-dive-report.md",
}
SCHEMA_PATH = SKILL_ROOT / "schemas" / "review.schema.json"
REVIEW_SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

TOP_FIELDS = {
    "schema_version", "review_id", "title", "language", "report_profile", "generated_at",
    "source", "method", "coverage_summary", "round_ledger", "candidate_events", "review_set",
    "evidence_windows", "evidence_boundaries", "executive_summary", "strengths", "patterns",
    "training_tasks", "events", "communications", "rubric_summary", "score_progression",
    "unresolved_questions", "evidence_index", "reproducibility",
}
CLAIM_STATUSES = {"OBSERVED", "INFERRED", "UNVERIFIED"}
COVERAGE_STATUSES = {"ASSESSED", "PARTIALLY_ASSESSED", "NOT_ASSESSED"}
RUBRIC_LABELS = {
    "engagement_geometry": "交战位置",
    "crosshair_preplacement": "准星预置",
    "fire_discipline": "射击纪律",
    "post_kill_reset": "击杀后复位",
    "target_serialization": "目标序列化",
    "trade_network": "补枪网络",
    "health_resource_management": "血量与资源管理",
}
RATING_ZH = {
    "STRENGTH": "强项", "MIXED": "表现混合", "PRIORITY": "优先改进",
    "INSUFFICIENT_EVIDENCE": "证据不足",
}
QUALITY_ZH = {"POSITIVE": "正向", "MIXED": "混合", "NEGATIVE": "负向", "UNRATED": "不评级"}


class ReviewValidationError(ValueError):
    """The review violates a structural or evidence-governance gate."""


class OutputPathHold(ValueError):
    """The requested report path is outside the authorized run directory."""


def fail(message: str) -> None:
    raise ReviewValidationError(message)


def _schema_type_matches(value: Any, expected: str) -> bool:
    checks = {
        "object": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
        "string": lambda item: isinstance(item, str),
        "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
        "number": lambda item: isinstance(item, (int, float)) and not isinstance(item, bool),
        "boolean": lambda item: isinstance(item, bool),
        "null": lambda item: item is None,
    }
    return expected in checks and checks[expected](value)


def _schema_ref(root: dict[str, Any], ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        fail(f"unsupported schema ref: {ref}")
    current: Any = root
    for token in ref[2:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        current = current[token]
    return as_object(current, f"schema ref {ref}")


def _schema_matches(value: Any, schema: dict[str, Any], root: dict[str, Any]) -> bool:
    try:
        _validate_schema(value, schema, root, "$if")
        return True
    except ReviewValidationError:
        return False


def _validate_schema(value: Any, schema: dict[str, Any], root: dict[str, Any], path: str) -> None:
    """Validate the JSON-Schema subset used by review.schema.json with stdlib only."""
    if "$ref" in schema:
        _validate_schema(value, _schema_ref(root, schema["$ref"]), root, path)
        return
    if "const" in schema and value != schema["const"]:
        fail(f"{path} must equal {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        fail(f"{path} must be one of {schema['enum']!r}")
    expected = schema.get("type")
    if expected is not None:
        expected_types = expected if isinstance(expected, list) else [expected]
        if not any(_schema_type_matches(value, name) for name in expected_types):
            fail(f"{path} has invalid type; expected {expected_types!r}")

    if isinstance(value, dict):
        required = schema.get("required", [])
        missing = sorted(set(required) - set(value))
        if missing:
            fail(f"{path} missing schema fields: {', '.join(missing)}")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extras = sorted(set(value) - set(properties))
            if extras:
                fail(f"{path} contains unsupported fields: {', '.join(extras)}")
        for key, child_schema in properties.items():
            if key in value:
                _validate_schema(value[key], child_schema, root, f"{path}.{key}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            fail(f"{path} requires at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            fail(f"{path} allows at most {schema['maxItems']} items")
        if schema.get("uniqueItems"):
            canonical = [json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for item in value]
            if len(canonical) != len(set(canonical)):
                fail(f"{path} requires unique items")
        if "items" in schema:
            for index, item in enumerate(value):
                _validate_schema(item, schema["items"], root, f"{path}[{index}]")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            fail(f"{path} is shorter than minLength")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            fail(f"{path} does not match required pattern")
        if schema.get("format") == "date-time":
            try:
                parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                fail(f"{path} is not an ISO date-time: {exc}")
            if parsed.tzinfo is None:
                fail(f"{path} date-time must include a timezone")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            fail(f"{path} is below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            fail(f"{path} exceeds maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            fail(f"{path} must be greater than {schema['exclusiveMinimum']}")

    for child_schema in schema.get("allOf", []):
        if "if" in child_schema:
            branch = child_schema.get("then") if _schema_matches(value, child_schema["if"], root) else child_schema.get("else")
            if branch is not None:
                _validate_schema(value, branch, root, path)
        else:
            _validate_schema(value, child_schema, root, path)


def as_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        fail(f"{path} must be an object")
    return value


def as_array(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        fail(f"{path} must be an array")
    return value


def nonempty(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        fail(f"{path} must be a non-empty string")
    return value.strip()


def integer(value: Any, path: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        fail(f"{path} must be an integer >= {minimum}")
    return value


def fields(obj: dict[str, Any], required: Iterable[str], path: str) -> None:
    missing = sorted(set(required) - set(obj))
    if missing:
        fail(f"{path} missing fields: {', '.join(missing)}")


def id_set(items: list[dict[str, Any]], key: str, path: str) -> set[str]:
    result = [nonempty(item.get(key), f"{path}[{index}].{key}") for index, item in enumerate(items)]
    if len(result) != len(set(result)):
        fail(f"{path}.{key} contains duplicate ids")
    return set(result)


def timespan(value: Any, duration_ms: int, path: str) -> dict[str, int]:
    item = as_object(value, path)
    fields(item, ("start_ms", "key_ms", "end_ms"), path)
    start = integer(item["start_ms"], f"{path}.start_ms")
    key = integer(item["key_ms"], f"{path}.key_ms")
    end = integer(item["end_ms"], f"{path}.end_ms")
    if not start <= key <= end:
        fail(f"{path} must satisfy start_ms <= key_ms <= end_ms")
    if end > duration_ms:
        fail(f"{path}.end_ms exceeds source.duration_ms")
    return {"start_ms": start, "key_ms": key, "end_ms": end}


def spans_overlap(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return left["start_ms"] <= right["end_ms"] and right["start_ms"] <= left["end_ms"]


def references(value: Any, known: set[str], path: str, minimum: int = 0) -> list[str]:
    items = [nonempty(item, f"{path}[{index}]") for index, item in enumerate(as_array(value, path))]
    if len(items) < minimum:
        fail(f"{path} requires at least {minimum} references")
    if len(items) != len(set(items)):
        fail(f"{path} contains duplicate references")
    missing = sorted(set(items) - known)
    if missing:
        fail(f"{path} contains dangling references: {', '.join(missing)}")
    return items


def validate_speaker_identities(review: dict[str, Any]) -> None:
    """One identity gate shared with corpus acceptance; no media or file writes.

    This validates a traceable evidence record, not the truth of a human label or
    calibration result. Agent B must verify the referenced frozen handoff/artifacts.
    Content audibility, acoustic source type and identity are independent fields.
    """
    registry = review.get("speaker_identity")
    evidence = {row.get("evidence_id"): row for row in review.get("evidence_index", []) if isinstance(row, dict)}
    anchors, policies, assignments = {}, {}, {}
    if registry is not None:
        _validate_schema(registry, REVIEW_SCHEMA["$defs"]["speakerIdentity"], REVIEW_SCHEMA, "review.speaker_identity")
        for key, id_key, target in (("anchors", "anchor_id", anchors), ("policies", "policy_id", policies), ("assignments", "assignment_id", assignments)):
            id_set(registry[key], id_key, f"speaker_identity.{key}")
            target.update((row[id_key], row) for row in registry[key])
        participants = set(registry["participants"])
        for anchor in anchors.values():
            if anchor["match_id"] != registry["match_id"] or anchor["participant_id"] not in participants:
                fail("speaker anchor has wrong match/participant scope")
            ref = evidence.get(anchor["evidence_ref"])
            if not ref or ref.get("kind") != "USER_CONFIRMATION":
                fail("speaker anchor requires a resolving USER_CONFIRMATION evidence ref")
            declaration = ref.get("speaker_confirmation", {})
            if any(declaration.get(key) != anchor[key] for key in ("participant_id", "match_id", "scope")) or not declaration.get("annotation_id"):
                fail("speaker anchor disagrees with its original human declaration")
        for policy in policies.values():
            refs = references(policy["validation_evidence_refs"], set(evidence), "speaker policy validation refs")
            if policy["acceptance_status"] == "VALIDATED":
                if not refs:
                    fail("validated speaker policy needs acceptance evidence")
                for ref in refs:
                    item = evidence[ref]
                    if item.get("kind") != "POLICY_VALIDATION" or item.get("integrity_status") != "HASHED" or not item.get("artifact") or not re.fullmatch(r"[a-f0-9]{64}", item.get("sha256") or ""):
                        fail("validated speaker policy needs hashed POLICY_VALIDATION artifacts")
                    record = item.get("policy_validation", {})
                    if any(record.get(key) != policy[key] for key in ("policy_id", "version", "model_id", "config_fingerprint", "acceptance_status")):
                        fail("speaker policy disagrees with referenced acceptance record")
        id_set(list(assignments.values()), "segment_id", "speaker_identity.assignments")
        for row in assignments.values():
            if row["match_id"] != registry["match_id"] or (row["participant_id"] is not None and row["participant_id"] not in participants):
                fail("speaker assignment has wrong match/participant scope")
            segment = evidence.get(row["segment_evidence_ref"])
            if not segment or segment.get("kind") != "AUDIO_SEGMENT":
                fail("speaker assignment needs a resolving AUDIO_SEGMENT ref")
            refs = references(row["anchor_refs"], set(anchors), "speaker assignment anchor refs")
            state = row["identity_state"]
            named = state in {"MANUAL_USER_CONFIRMATION", "INFERRED_FROM_USER_ANCHOR"}
            if not named:
                if row["human_confirmed_this_segment"]:
                    fail("unverified/candidate assignment cannot claim human confirmation")
                continue
            if not refs or row["participant_id"] is None:
                fail("named speaker assignment requires anchor refs and participant")
            if row["overlap"] or row["source_type"] != "HUMAN_SPEECH":
                fail("overlap/game/unknown source cannot receive a single named speaker")
            for anchor_ref in refs:
                anchor = anchors[anchor_ref]
                anchor_evidence = evidence[anchor["evidence_ref"]]
                if not anchor["active"] or not anchor["clean_single_speaker"] or anchor["participant_id"] != row["participant_id"]:
                    fail("named speaker requires active clean matching human anchors")
                if state == "MANUAL_USER_CONFIRMATION":
                    if not row["human_confirmed_this_segment"] or anchor_evidence.get("vod_id") != segment.get("vod_id") or anchor_evidence.get("stream_index") != segment.get("stream_index") or anchor_evidence.get("source_time") != segment.get("source_time"):
                        fail("manual confirmation is restricted to its original source/stream/window")
                elif anchor["scope"] != "THIS_MATCH_SIMILAR_SPEECH":
                    fail("single-segment confirmation cannot authorize automatic propagation")
            if state == "INFERRED_FROM_USER_ANCHOR":
                policy = policies.get(row["policy_ref"])
                if row["human_confirmed_this_segment"] or not policy or policy["acceptance_status"] != "VALIDATED":
                    fail("inferred speaker requires a validated policy and is never human-confirmed")
                if row["model_id"] != policy["model_id"] or row["config_fingerprint"] != policy["config_fingerprint"]:
                    fail("inferred speaker model/config differs from validated policy")
    mixed = review.get("source", {}).get("audio", {}).get("mode") == "SINGLE_MIXED"
    for index, chain in enumerate(review.get("communications", [])):
        path = f"communications[{index}]"
        if not isinstance(chain, dict):
            fail(f"{path} must be an object")
        if chain.get("claim_status") == "OBSERVED":
            fail(f"{path}: causal communication chain cannot be OBSERVED; call.status may be OBSERVED")
        basis = chain.get("speaker_attribution_basis", "UNKNOWN")
        speaker = chain.get("speaker_label", "unknown")
        if mixed and basis == "SEPARATE_TRACK":
            fail(f"{path}: mixed audio cannot use SEPARATE_TRACK attribution")
        if basis == "UNKNOWN" and str(speaker).lower() != "unknown":
            fail(f"{path}: UNKNOWN attribution requires unknown speaker")
        if basis not in {"MANUAL_USER_CONFIRMATION", "INFERRED_FROM_USER_ANCHOR"}:
            if chain.get("speaker_identity_ref") is not None:
                row = assignments.get(chain["speaker_identity_ref"])
                if not row or row["identity_state"] not in {"UNKNOWN", "CONFLICT", "CANDIDATE_FROM_ENROLLED_REFERENCE"}:
                    fail(f"{path}: anonymous identity reference must resolve to an unconfirmed assignment")
            continue
        row = assignments.get(chain.get("speaker_identity_ref"))
        if not row or row["identity_state"] != basis:
            fail(f"{path} attributes a speaker without a resolving matching identity assignment")
        if speaker != row["participant_id"]:
            fail(f"{path}: named speaker must equal its stable participant ID")
        segment = evidence[row["segment_evidence_ref"]]
        call = chain.get("call", {})
        time = segment.get("source_time", {})
        at = call.get("at_ms")
        if row["segment_evidence_ref"] not in call.get("evidence_refs", []) or not isinstance(at, int) or not time.get("start_ms", 0) <= at <= time.get("end_ms", -1):
            fail(f"{path}: call must cite and fall within attributed audio segment")
        if segment.get("vod_id") != review.get("source", {}).get("vod_id"):
            fail(f"{path}: attributed segment belongs to another source")


def validate_review(value: Any) -> dict[str, Any]:
    _validate_schema(value, REVIEW_SCHEMA, REVIEW_SCHEMA, "review")
    review = as_object(value, "review")
    fields(review, TOP_FIELDS, "review")
    if review["schema_version"] != "1.0.0" or review["language"] != "zh-CN":
        fail("schema_version must be 1.0.0 and language must be zh-CN")
    profile = review["report_profile"]
    if profile not in TEMPLATES:
        fail("report_profile must be daily-review or deep-dive")
    nonempty(review["review_id"], "review.review_id")
    nonempty(review["title"], "review.title")
    nonempty(review["generated_at"], "review.generated_at")

    source = as_object(review["source"], "review.source")
    fields(source, ("vod_id", "source_path", "file_name", "duration_ms", "perspective", "recording_type", "video", "audio"), "review.source")
    duration_ms = integer(source["duration_ms"], "review.source.duration_ms", 1)
    vod_id = nonempty(source["vod_id"], "review.source.vod_id")
    source_path = Path(nonempty(source["source_path"], "review.source.source_path"))
    if not source_path.is_absolute():
        fail("review.source.source_path must be absolute")
    if os.path.normcase(source_path.name) != os.path.normcase(nonempty(source["file_name"], "review.source.file_name")):
        fail("review.source.file_name must match the basename of source_path")
    if source["perspective"] != "FIRST_PERSON":
        fail("this contract accepts FIRST_PERSON only; do not label it as global replay")
    audio = as_object(source["audio"], "review.source.audio")
    fields(audio, ("mode", "stream_count", "track_mapping_status", "speaker_attribution"), "review.source.audio")
    stream_count = integer(audio["stream_count"], "review.source.audio.stream_count")
    if audio["mode"] == "SINGLE_MIXED":
        if stream_count != 1 or audio["speaker_attribution"] != "UNKNOWN":
            fail("SINGLE_MIXED requires one stream and global speaker_attribution UNKNOWN")
    elif audio["mode"] == "NO_AUDIO" and stream_count != 0:
        fail("NO_AUDIO requires stream_count 0")
    elif audio["mode"] == "MULTI_TRACK" and stream_count < 2:
        fail("MULTI_TRACK requires at least two streams")

    evidence = [as_object(item, f"review.evidence_index[{index}]") for index, item in enumerate(as_array(review["evidence_index"], "review.evidence_index"))]
    if not evidence:
        fail("evidence_index must not be empty")
    evidence_ids = id_set(evidence, "evidence_id", "review.evidence_index")
    evidence_map = {item["evidence_id"]: item for item in evidence}
    for index, item in enumerate(evidence):
        path = f"review.evidence_index[{index}]"
        fields(item, ("vod_id", "round_ref", "kind", "source_time", "stream_index", "artifact", "description", "integrity_status", "sha256"), path)
        if item["vod_id"] != vod_id:
            fail(f"{path}.vod_id disagrees with review.source.vod_id")
        timespan(item["source_time"], duration_ms, f"{path}.source_time")
        nonempty(item["description"], f"{path}.description")
        if item["integrity_status"] == "HASHED":
            digest = item["sha256"]
            if not isinstance(digest, str) or re.fullmatch(r"[a-f0-9]{64}", digest) is None:
                fail(f"{path}.sha256 must be lowercase SHA-256 when HASHED")
            nonempty(item["artifact"], f"{path}.artifact")

    rounds = [as_object(item, f"review.round_ledger[{index}]") for index, item in enumerate(as_array(review["round_ledger"], "review.round_ledger"))]
    round_ids = id_set(rounds, "round_id", "review.round_ledger")
    round_map = {item["round_id"]: item for item in rounds}
    for index, item in enumerate(evidence):
        if item["round_ref"] is not None and item["round_ref"] not in round_ids:
            fail(f"review.evidence_index[{index}].round_ref is dangling")
        if item["round_ref"] is not None and not spans_overlap(item["source_time"], round_map[item["round_ref"]]["time"]):
            fail(f"review.evidence_index[{index}] does not overlap its round")
    for index, item in enumerate(rounds):
        path = f"review.round_ledger[{index}]"
        fields(item, ("round_number", "side", "time", "outcome", "coverage_status", "evidence_refs", "notes"), path)
        timespan(item["time"], duration_ms, f"{path}.time")
        if item["coverage_status"] not in COVERAGE_STATUSES:
            fail(f"{path}.coverage_status is invalid")
        minimum = 1 if item["coverage_status"] == "ASSESSED" else 0
        round_evidence = references(item["evidence_refs"], evidence_ids, f"{path}.evidence_refs", minimum)
        round_span = item["time"]
        for evidence_id in round_evidence:
            evidence_item = evidence_map[evidence_id]
            if evidence_item["round_ref"] != item["round_id"]:
                fail(f"{path}.evidence_refs contains evidence from a different round")
            if not spans_overlap(round_span, evidence_item["source_time"]):
                fail(f"{path}.evidence_refs contains non-overlapping evidence")
        nonempty(item["notes"], f"{path}.notes")

    candidates = [as_object(item, f"review.candidate_events[{index}]") for index, item in enumerate(as_array(review["candidate_events"], "review.candidate_events"))]
    candidate_ids = id_set(candidates, "candidate_id", "review.candidate_events")
    for index, item in enumerate(candidates):
        path = f"review.candidate_events[{index}]"
        fields(item, ("round_ref", "time", "trigger_types", "trigger_evidence_refs", "selection_status", "selection_reason"), path)
        timespan(item["time"], duration_ms, f"{path}.time")
        if item["round_ref"] is not None and item["round_ref"] not in round_ids:
            fail(f"{path}.round_ref is dangling")
        if item["round_ref"] is not None and not spans_overlap(item["time"], round_map[item["round_ref"]]["time"]):
            fail(f"{path}.time does not overlap its round")
        if not as_array(item["trigger_types"], f"{path}.trigger_types"):
            fail(f"{path}.trigger_types must not be empty")
        trigger_refs = references(item["trigger_evidence_refs"], evidence_ids, f"{path}.trigger_evidence_refs")
        for evidence_id in trigger_refs:
            evidence_item = evidence_map[evidence_id]
            if evidence_item["round_ref"] != item["round_ref"]:
                fail(f"{path}.trigger_evidence_refs contains evidence from a different round")
            if not spans_overlap(item["time"], evidence_item["source_time"]):
                fail(f"{path}.trigger_evidence_refs contains non-overlapping evidence")
        if item["selection_status"] not in {"SELECTED", "EXCLUDED", "DEFERRED"}:
            fail(f"{path}.selection_status is invalid")
        nonempty(item["selection_reason"], f"{path}.selection_reason")

    review_set = as_object(review["review_set"], "review.review_set")
    fields(review_set, ("review_set_id", "selection_policy", "coverage_status", "selected_candidate_refs", "excluded_candidate_refs", "deferred_candidate_refs", "frozen_config_fingerprint"), "review.review_set")
    nonempty(review_set["selection_policy"], "review.review_set.selection_policy")
    nonempty(review_set["frozen_config_fingerprint"], "review.review_set.frozen_config_fingerprint")
    if review_set["coverage_status"] not in COVERAGE_STATUSES:
        fail("review.review_set.coverage_status is invalid")
    selected = set(references(review_set["selected_candidate_refs"], candidate_ids, "review.review_set.selected_candidate_refs"))
    excluded = set(references(review_set["excluded_candidate_refs"], candidate_ids, "review.review_set.excluded_candidate_refs"))
    deferred = set(references(review_set["deferred_candidate_refs"], candidate_ids, "review.review_set.deferred_candidate_refs"))
    if selected & excluded or selected & deferred or excluded & deferred:
        fail("review_set candidate partitions overlap")
    if selected | excluded | deferred != candidate_ids:
        fail("review_set must partition every candidate exactly once")
    disposition_sets = {"SELECTED": selected, "EXCLUDED": excluded, "DEFERRED": deferred}
    for item in candidates:
        if item["candidate_id"] not in disposition_sets[item["selection_status"]]:
            fail(f"candidate {item['candidate_id']} selection_status disagrees with review_set")

    windows = [as_object(item, f"review.evidence_windows[{index}]") for index, item in enumerate(as_array(review["evidence_windows"], "review.evidence_windows"))]
    window_ids = id_set(windows, "window_id", "review.evidence_windows")
    windows_by_candidate: dict[str, list[dict[str, Any]]] = {}
    for index, item in enumerate(windows):
        path = f"review.evidence_windows[{index}]"
        fields(item, ("vod_id", "candidate_ref", "round_ref", "time", "purpose", "coverage_status", "sampling", "evidence_refs", "notes"), path)
        if item["vod_id"] != vod_id:
            fail(f"{path}.vod_id disagrees with review.source.vod_id")
        timespan(item["time"], duration_ms, f"{path}.time")
        if item["candidate_ref"] not in candidate_ids:
            fail(f"{path}.candidate_ref is dangling")
        candidate = next(candidate for candidate in candidates if candidate["candidate_id"] == item["candidate_ref"])
        if item["round_ref"] != candidate["round_ref"]:
            fail(f"{path}.round_ref disagrees with its candidate")
        if item["round_ref"] is not None and item["round_ref"] not in round_ids:
            fail(f"{path}.round_ref is dangling")
        if item["round_ref"] is not None and not spans_overlap(item["time"], round_map[item["round_ref"]]["time"]):
            fail(f"{path}.time does not overlap its round")
        if item["coverage_status"] not in COVERAGE_STATUSES:
            fail(f"{path}.coverage_status is invalid")
        minimum = 1 if item["coverage_status"] == "ASSESSED" else 0
        window_evidence = references(item["evidence_refs"], evidence_ids, f"{path}.evidence_refs", minimum)
        for evidence_id in window_evidence:
            evidence_item = evidence_map[evidence_id]
            if evidence_item["round_ref"] != item["round_ref"]:
                fail(f"{path}.evidence_refs contains evidence from a different round")
            if not spans_overlap(item["time"], evidence_item["source_time"]):
                fail(f"{path}.evidence_refs contains non-overlapping evidence")
        sampling = as_object(item["sampling"], f"{path}.sampling")
        fields(sampling, ("mode", "fps"), f"{path}.sampling")
        if sampling["mode"] in {"COARSE", "DENSE", "NATIVE_FRAMES"}:
            if isinstance(sampling["fps"], bool) or not isinstance(sampling["fps"], (int, float)) or sampling["fps"] <= 0:
                fail(f"{path}.sampling.fps must be positive for video sampling")
        elif sampling["fps"] is not None:
            fail(f"{path}.sampling.fps must be null for AUDIO_ONLY/METADATA")
        windows_by_candidate.setdefault(item["candidate_ref"], []).append(item)
    for candidate_id in selected:
        if not any(item["coverage_status"] == "ASSESSED" for item in windows_by_candidate.get(candidate_id, [])):
            fail(f"selected candidate {candidate_id} has no ASSESSED evidence window")

    events = [as_object(item, f"review.events[{index}]") for index, item in enumerate(as_array(review["events"], "review.events"))]
    if profile == "daily-review" and not 6 <= len(events) <= 12:
        fail("daily-review requires 6-12 event cards")
    event_ids = id_set(events, "event_id", "review.events")
    event_map = {item["event_id"]: item for item in events}
    event_required = (
        "vod_id", "candidate_ref", "window_refs", "title", "round_ref", "round_number", "time", "lane",
        "claim_status", "confidence", "mechanics_basis", "observation", "interpretation",
        "alternative_explanation", "counterfactual_or_next_action", "decision_quality",
        "execution_quality", "outcome", "evidence_refs",
    )
    window_map = {item["window_id"]: item for item in windows}
    for index, item in enumerate(events):
        path = f"review.events[{index}]"
        fields(item, event_required, path)
        if item["vod_id"] != vod_id:
            fail(f"{path}.vod_id disagrees with review.source.vod_id")
        timespan(item["time"], duration_ms, f"{path}.time")
        if item["candidate_ref"] not in selected:
            fail(f"{path}.candidate_ref must be in selected_candidate_refs")
        candidate = next(candidate for candidate in candidates if candidate["candidate_id"] == item["candidate_ref"])
        if item["round_ref"] != candidate["round_ref"]:
            fail(f"{path}.round_ref disagrees with its candidate")
        event_windows = references(item["window_refs"], window_ids, f"{path}.window_refs", 1)
        for window_id in event_windows:
            window = window_map[window_id]
            if window["candidate_ref"] != item["candidate_ref"] or window["coverage_status"] != "ASSESSED":
                fail(f"{path}.window_refs must belong to its candidate and be ASSESSED")
            if window["vod_id"] != item["vod_id"] or window["round_ref"] != item["round_ref"]:
                fail(f"{path}.window_refs disagree on source or round")
            if not spans_overlap(item["time"], window["time"]):
                fail(f"{path}.window_refs contains a non-overlapping window")
        if item["round_ref"] is not None and item["round_ref"] not in round_ids:
            fail(f"{path}.round_ref is dangling")
        if item["round_ref"] is not None and not spans_overlap(item["time"], round_map[item["round_ref"]]["time"]):
            fail(f"{path}.time does not overlap its round")
        if item["round_ref"] is not None and item["round_number"] != round_map[item["round_ref"]]["round_number"]:
            fail(f"{path}.round_number disagrees with round_ledger")
        if item["claim_status"] not in CLAIM_STATUSES:
            fail(f"{path}.claim_status is invalid")
        for key in ("title", "observation", "interpretation", "alternative_explanation", "counterfactual_or_next_action"):
            nonempty(item[key], f"{path}.{key}")
        event_evidence = references(item["evidence_refs"], evidence_ids, f"{path}.evidence_refs", 1)
        for evidence_id in event_evidence:
            evidence_item = evidence_map[evidence_id]
            if evidence_item["vod_id"] != item["vod_id"] or evidence_item["round_ref"] != item["round_ref"]:
                fail(f"{path}.evidence_refs disagree on source or round")
            if not spans_overlap(item["time"], evidence_item["source_time"]):
                fail(f"{path}.evidence_refs contains non-overlapping evidence")
        if item["lane"] == "FIRE_DISCIPLINE" and item["mechanics_basis"] not in {"NATIVE_FRAMES", "INPUT_TELEMETRY"} and item["claim_status"] != "UNVERIFIED":
            fail(f"{path} cannot assert fire mechanics from coarse-only sampling")

    coverage = as_object(review["coverage_summary"], "review.coverage_summary")
    count_fields = (
        "coarse_expected_nodes", "coarse_observed_nodes", "candidate_event_count", "review_set_count",
        "evidence_window_count", "event_card_count", "assessed_round_count", "not_assessed_round_count",
    )
    fields(coverage, ("coverage_status", *count_fields, "notes"), "review.coverage_summary")
    if coverage["coverage_status"] not in COVERAGE_STATUSES:
        fail("review.coverage_summary.coverage_status is invalid")
    for key in count_fields:
        integer(coverage[key], f"review.coverage_summary.{key}")
    expected_counts = {
        "candidate_event_count": len(candidates),
        "review_set_count": len(selected),
        "evidence_window_count": len(windows),
        "event_card_count": len(events),
        "assessed_round_count": sum(item["coverage_status"] == "ASSESSED" for item in rounds),
        "not_assessed_round_count": sum(item["coverage_status"] == "NOT_ASSESSED" for item in rounds),
    }
    for key, expected in expected_counts.items():
        if coverage[key] != expected:
            fail(f"coverage_summary.{key}={coverage[key]} does not match ledger count {expected}")
    if coverage["coarse_observed_nodes"] > coverage["coarse_expected_nodes"]:
        fail("coarse_observed_nodes cannot exceed coarse_expected_nodes")
    for index, note in enumerate(as_array(coverage["notes"], "review.coverage_summary.notes")):
        nonempty(note, f"review.coverage_summary.notes[{index}]")

    executive = as_object(review["executive_summary"], "review.executive_summary")
    fields(executive, ("outcome", "main_takeaway", "evidence_refs"), "review.executive_summary")
    nonempty(executive["outcome"], "review.executive_summary.outcome")
    nonempty(executive["main_takeaway"], "review.executive_summary.main_takeaway")
    references(executive["evidence_refs"], evidence_ids, "review.executive_summary.evidence_refs", 1)

    strengths = [as_object(item, f"review.strengths[{index}]") for index, item in enumerate(as_array(review["strengths"], "review.strengths"))]
    if len(strengths) > 3:
        fail("strengths may contain at most three items")
    id_set(strengths, "strength_id", "review.strengths")
    for index, item in enumerate(strengths):
        path = f"review.strengths[{index}]"
        fields(item, ("title", "status", "confidence", "summary", "evidence_refs", "alternative_explanation"), path)
        references(item["evidence_refs"], evidence_ids, f"{path}.evidence_refs", 1)
        nonempty(item["alternative_explanation"], f"{path}.alternative_explanation")

    patterns = [as_object(item, f"review.patterns[{index}]") for index, item in enumerate(as_array(review["patterns"], "review.patterns"))]
    if len(patterns) > 3:
        fail("patterns may contain at most three items")
    pattern_ids = id_set(patterns, "pattern_id", "review.patterns")
    ranks: set[int] = set()
    pattern_required = (
        "rank", "priority", "title", "status", "confidence", "summary", "opportunity_definition",
        "opportunity_refs", "support_refs", "counterexample_refs", "counterexample_search",
        "evidence_refs", "why_it_matters", "alternative_explanation", "next_action",
    )
    for index, item in enumerate(patterns):
        path = f"review.patterns[{index}]"
        fields(item, pattern_required, path)
        rank = integer(item["rank"], f"{path}.rank", 1)
        if rank > 3 or rank in ranks:
            fail("pattern ranks must be unique integers from 1 to 3")
        ranks.add(rank)
        opportunities = set(references(item["opportunity_refs"], event_ids, f"{path}.opportunity_refs", 2))
        supports = set(references(item["support_refs"], event_ids, f"{path}.support_refs", 2))
        counters = set(references(item["counterexample_refs"], event_ids, f"{path}.counterexample_refs"))
        if not supports <= opportunities or not counters <= opportunities:
            fail(f"{path} support/counterexample refs must be subsets of opportunity_refs")
        if supports & counters:
            fail(f"{path} support_refs and counterexample_refs must be disjoint")
        support_rounds = {next(event for event in events if event["event_id"] == event_id)["round_ref"] for event_id in supports}
        support_rounds.discard(None)
        if len(support_rounds) < 2:
            fail(f"{path}.support_refs must come from at least two distinct known rounds")
        counterexample_search = nonempty(item["counterexample_search"], f"{path}.counterexample_search")
        if not counters and not counterexample_search.startswith("NONE_FOUND_IN_FROZEN_UNIVERSE"):
            fail(f"{path}.counterexample_search must declare NONE_FOUND_IN_FROZEN_UNIVERSE when no counterexample refs exist")
        references(item["evidence_refs"], evidence_ids, f"{path}.evidence_refs", 1)
        for key in ("title", "summary", "opportunity_definition", "counterexample_search", "why_it_matters", "alternative_explanation", "next_action"):
            nonempty(item[key], f"{path}.{key}")

    tasks = [as_object(item, f"review.training_tasks[{index}]") for index, item in enumerate(as_array(review["training_tasks"], "review.training_tasks"))]
    if profile == "daily-review" and len(tasks) != 2:
        fail("daily-review requires exactly two training tasks")
    if len(tasks) > 2:
        fail("training_tasks may contain at most two items")
    id_set(tasks, "task_id", "review.training_tasks")
    task_ranks: set[int] = set()
    for index, item in enumerate(tasks):
        path = f"review.training_tasks[{index}]"
        fields(item, ("rank", "title", "linked_pattern_ids", "linked_event_ids", "objective", "procedure", "success_metric", "dosage", "stop_or_upgrade_rule"), path)
        rank = integer(item["rank"], f"{path}.rank", 1)
        if rank > 2 or rank in task_ranks:
            fail("training task ranks must be unique integers from 1 to 2")
        task_ranks.add(rank)
        pattern_links = references(item["linked_pattern_ids"], pattern_ids, f"{path}.linked_pattern_ids")
        event_links = references(item["linked_event_ids"], event_ids, f"{path}.linked_event_ids")
        if not pattern_links and not event_links:
            fail(f"{path} must link to a pattern or event")
        procedure = as_array(item["procedure"], f"{path}.procedure")
        if not procedure:
            fail(f"{path}.procedure must not be empty")
        for step_index, step in enumerate(procedure):
            nonempty(step, f"{path}.procedure[{step_index}]")
        for key in ("title", "objective", "success_metric", "dosage", "stop_or_upgrade_rule"):
            nonempty(item[key], f"{path}.{key}")

    validate_speaker_identities(review)
    chains = [as_object(item, f"review.communications[{index}]") for index, item in enumerate(as_array(review["communications"], "review.communications"))]
    id_set(chains, "chain_id", "review.communications")
    for index, item in enumerate(chains):
        path = f"review.communications[{index}]"
        fields(item, ("event_id", "information", "call", "response", "speaker_label", "speaker_attribution_basis", "assessment", "claim_status", "confidence", "alternative_explanation"), path)
        if item["event_id"] not in event_ids:
            fail(f"{path}.event_id is dangling")
        chain_event = event_map[item["event_id"]]
        speaker = nonempty(item["speaker_label"], f"{path}.speaker_label")
        basis = item["speaker_attribution_basis"]
        if basis == "UNKNOWN" and speaker.lower() != "unknown":
            fail(f"{path}: UNKNOWN attribution requires speaker_label unknown")
        if audio["mode"] == "SINGLE_MIXED" and basis == "SEPARATE_TRACK":
            fail(f"{path}: a single mixed stream cannot use SEPARATE_TRACK attribution")
        for stage_name in ("information", "call", "response"):
            stage = as_object(item[stage_name], f"{path}.{stage_name}")
            fields(stage, ("status", "at_ms", "description", "evidence_refs"), f"{path}.{stage_name}")
            if stage["status"] not in CLAIM_STATUSES:
                fail(f"{path}.{stage_name}.status is invalid")
            if stage["at_ms"] is not None:
                at_ms = integer(stage["at_ms"], f"{path}.{stage_name}.at_ms")
                if at_ms > duration_ms:
                    fail(f"{path}.{stage_name}.at_ms exceeds source duration")
            minimum = 1 if stage["status"] == "OBSERVED" else 0
            stage_refs = references(stage["evidence_refs"], evidence_ids, f"{path}.{stage_name}.evidence_refs", minimum)
            if stage["status"] == "OBSERVED" and stage["at_ms"] is None:
                fail(f"{path}.{stage_name}: OBSERVED requires at_ms")
            for evidence_id in stage_refs:
                evidence_item = evidence_map[evidence_id]
                if evidence_item["vod_id"] != chain_event["vod_id"] or evidence_item["round_ref"] != chain_event["round_ref"]:
                    fail(f"{path}.{stage_name}.evidence_refs disagree on source or round")
                if not spans_overlap(chain_event["time"], evidence_item["source_time"]):
                    fail(f"{path}.{stage_name}.evidence_refs do not overlap the linked event")
                if stage["status"] == "OBSERVED" and not evidence_item["source_time"]["start_ms"] <= stage["at_ms"] <= evidence_item["source_time"]["end_ms"]:
                    fail(f"{path}.{stage_name}.at_ms is outside its direct evidence")

    rubric = as_object(review["rubric_summary"], "review.rubric_summary")
    fields(rubric, RUBRIC_LABELS, "review.rubric_summary")
    for key in RUBRIC_LABELS:
        item = as_object(rubric[key], f"review.rubric_summary.{key}")
        fields(item, ("coverage_status", "rating", "summary", "evidence_refs"), f"review.rubric_summary.{key}")
        if item["coverage_status"] not in COVERAGE_STATUSES:
            fail(f"review.rubric_summary.{key}.coverage_status is invalid")
        minimum = 0 if item["coverage_status"] == "NOT_ASSESSED" or item["rating"] == "INSUFFICIENT_EVIDENCE" else 1
        references(item["evidence_refs"], evidence_ids, f"review.rubric_summary.{key}.evidence_refs", minimum)

    for index, item in enumerate(as_array(review["score_progression"], "review.score_progression")):
        path = f"review.score_progression[{index}]"
        item = as_object(item, path)
        fields(item, ("at_ms", "round_ref", "ally_score", "enemy_score", "status", "evidence_refs"), path)
        at_ms = integer(item["at_ms"], f"{path}.at_ms")
        if at_ms > duration_ms:
            fail(f"{path}.at_ms exceeds source duration")
        if item["round_ref"] is not None and item["round_ref"] not in round_ids:
            fail(f"{path}.round_ref is dangling")
        score_refs = references(item["evidence_refs"], evidence_ids, f"{path}.evidence_refs", 1 if item["status"] == "OBSERVED" else 0)
        for evidence_id in score_refs:
            evidence_item = evidence_map[evidence_id]
            if evidence_item["round_ref"] != item["round_ref"]:
                fail(f"{path}.evidence_refs contains evidence from a different round")
            if not evidence_item["source_time"]["start_ms"] <= at_ms <= evidence_item["source_time"]["end_ms"]:
                fail(f"{path}.at_ms is outside its evidence")

    boundaries = as_array(review["evidence_boundaries"], "review.evidence_boundaries")
    if not boundaries:
        fail("evidence_boundaries must not be empty")
    for index, item in enumerate(boundaries):
        path = f"review.evidence_boundaries[{index}]"
        item = as_object(item, path)
        fields(item, ("code", "status", "detail"), path)
        if item["status"] not in CLAIM_STATUSES:
            fail(f"{path}.status is invalid")
        nonempty(item["detail"], f"{path}.detail")

    for index, item in enumerate(as_array(review["unresolved_questions"], "review.unresolved_questions")):
        nonempty(item, f"review.unresolved_questions[{index}]")
    reproducibility = as_object(review["reproducibility"], "review.reproducibility")
    fields(reproducibility, ("source_fingerprint", "config_fingerprint", "tool_versions", "artifacts"), "review.reproducibility")
    return review


def timecode(ms: int) -> str:
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def inline(value: Any) -> str:
    return str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()


def refs(items: Iterable[str]) -> str:
    values = sorted(set(items))
    return ", ".join(f"`{inline(item)}`" for item in values) if values else "无"


def bullets(items: Iterable[str], empty: str) -> str:
    values = [item for item in items if item]
    return "\n".join(f"- {item}" for item in values) if values else empty


def render_provenance(review: dict[str, Any], profile: str) -> str:
    source, audio = review["source"], review["source"]["audio"]
    return (
        f"- Review ID：`{review['review_id']}`；VOD：`{source['vod_id']}` / `{source['file_name']}`\n"
        f"- 档位：`{profile}`；记录时间：`{review['generated_at']}`\n"
        f"- 视角：`{source['perspective']}`；素材：`{source['recording_type']}`\n"
        f"- 音频：`{audio['mode']}` / {audio['stream_count']} 轨；说话者归因：`{audio['speaker_attribution']}`"
    )


def render_executive(review: dict[str, Any]) -> str:
    item = review["executive_summary"]
    return f"**结果概述：** {item['outcome']}\n\n**主结论：** {item['main_takeaway']}\n\n**依据：** {refs(item['evidence_refs'])}"


def render_coverage(review: dict[str, Any], detailed: bool) -> str:
    item = review["coverage_summary"]
    lines = [
        f"- 覆盖状态：`{item['coverage_status']}`",
        f"- 粗索引节点：{item['coarse_observed_nodes']} / {item['coarse_expected_nodes']}",
        f"- 候选 / 入选 / 证据窗 / 事件卡：{item['candidate_event_count']} / {item['review_set_count']} / {item['evidence_window_count']} / {item['event_card_count']}",
        f"- 回合：已评估 {item['assessed_round_count']}；未评估 {item['not_assessed_round_count']}",
    ]
    if detailed:
        review_set = review["review_set"]
        lines.extend([
            f"- Review set：`{review_set['review_set_id']}` / `{review_set['coverage_status']}`",
            f"- 选择政策：{review_set['selection_policy']}",
            f"- 选择配置：`{review_set['frozen_config_fingerprint']}`",
        ])
    lines.extend(f"- 备注：{note}" for note in item["notes"])
    return "\n".join(lines)


def render_boundaries(review: dict[str, Any]) -> str:
    return bullets((f"`{item['status']}` `{item['code']}`：{item['detail']}" for item in sorted(review["evidence_boundaries"], key=lambda x: x["code"])), "无边界记录（不应发生）。")


def render_patterns(review: dict[str, Any]) -> str:
    blocks = []
    for item in sorted(review["patterns"], key=lambda x: (x["rank"], x["pattern_id"])):
        blocks.append(
            f"### {item['rank']}. [{item['priority']}] {item['title']}\n\n"
            f"- 状态/置信度：`{item['status']}` / `{item['confidence']}`\n"
            f"- 判断：{item['summary']}\n"
            f"- 机会定义：{item['opportunity_definition']}\n"
            f"- 机会 / 支持 / 反例：{len(item['opportunity_refs'])} / {len(item['support_refs'])} / {len(item['counterexample_refs'])}\n"
            f"- 机会：{refs(item['opportunity_refs'])}\n"
            f"- 支持：{refs(item['support_refs'])}\n"
            f"- 反例：{refs(item['counterexample_refs'])}\n"
            f"- 反例搜索：{item['counterexample_search']}\n"
            f"- 为什么重要：{item['why_it_matters']}\n"
            f"- 替代解释：{item['alternative_explanation']}\n"
            f"- 下一动作：{item['next_action']}\n"
            f"- 证据：{refs(item['evidence_refs'])}"
        )
    return "\n\n".join(blocks) if blocks else "没有满足“两次不同支持事件”门槛的重复模式。"


def render_training(review: dict[str, Any]) -> str:
    blocks = []
    for item in sorted(review["training_tasks"], key=lambda x: (x["rank"], x["task_id"])):
        procedure = "\n".join(f"  {index}. {step}" for index, step in enumerate(item["procedure"], 1))
        blocks.append(
            f"### 任务 {item['rank']}：{item['title']}\n\n"
            f"- 关联模式：{refs(item['linked_pattern_ids'])}\n"
            f"- 关联事件：{refs(item['linked_event_ids'])}\n"
            f"- 目标：{item['objective']}\n- 做法：\n{procedure}\n"
            f"- 成功指标：{item['success_metric']}\n- 剂量：{item['dosage']}\n"
            f"- 停止/升级：{item['stop_or_upgrade_rule']}"
        )
    return "\n\n".join(blocks) if blocks else "当前没有证据支持的训练任务。"


def render_events(review: dict[str, Any]) -> str:
    blocks = []
    for item in sorted(review["events"], key=lambda x: (x["time"]["key_ms"], x["event_id"])):
        span = item["time"]
        round_label = f"第 {item['round_number']} 回合" if item["round_number"] is not None else "回合未知"
        blocks.append(
            f"### {timecode(span['key_ms'])} · {round_label} · {item['title']}\n\n"
            f"- Event：`{item['event_id']}`；Candidate：`{item['candidate_ref']}`；Windows：{refs(item['window_refs'])}\n"
            f"- 分析域：`{item['lane']}`；状态/置信度：`{item['claim_status']}` / `{item['confidence']}`\n"
            f"- 窗口：`{timecode(span['start_ms'])}`–`{timecode(span['end_ms'])}`\n"
            f"- 观察：{item['observation']}\n- 解释：{item['interpretation']}\n"
            f"- 替代解释：{item['alternative_explanation']}\n"
            f"- 决策 / 执行 / 结果：`{item['decision_quality']}` / `{item['execution_quality']}` / `{item['outcome']}`\n"
            f"- 机械依据：`{item['mechanics_basis']}`\n"
            f"- 反事实/下一动作：{item['counterfactual_or_next_action']}\n"
            f"- 证据：{refs(item['evidence_refs'])}"
        )
    return "\n\n".join(blocks) if blocks else "没有已评估事件卡。"


def render_rubric(review: dict[str, Any], detailed: bool) -> str:
    if not detailed:
        rows = ["| 维度 | 覆盖 | 评级 | 摘要 | 证据 |", "|---|---|---|---|---|"]
        for key, label in RUBRIC_LABELS.items():
            item = review["rubric_summary"][key]
            rows.append(f"| {label} | `{item['coverage_status']}` | {RATING_ZH.get(item['rating'], item['rating'])} | {inline(item['summary'])} | {refs(item['evidence_refs'])} |")
        return "\n".join(rows)
    blocks = []
    for key, label in RUBRIC_LABELS.items():
        item = review["rubric_summary"][key]
        blocks.append(f"### {label}\n\n- 覆盖：`{item['coverage_status']}`；评级：`{item['rating']}`\n- 说明：{item['summary']}\n- 证据：{refs(item['evidence_refs'])}")
    return "\n\n".join(blocks)


def render_communications(review: dict[str, Any]) -> str:
    blocks = []
    for chain in sorted(review["communications"], key=lambda x: x["chain_id"]):
        stage_lines = []
        for key, label in (("information", "信息"), ("call", "报点"), ("response", "行为")):
            stage = chain[key]
            at = timecode(stage["at_ms"]) if stage["at_ms"] is not None else "时间未知"
            stage_lines.append(f"- {label}：`{stage['status']}`，{at}；{stage['description']}；证据 {refs(stage['evidence_refs'])}")
        identity_note = ""
        if chain.get("speaker_identity_ref"):
            registry = review["speaker_identity"]
            assignment = next(row for row in registry["assignments"] if row["assignment_id"] == chain["speaker_identity_ref"])
            identity_refs = [assignment["segment_evidence_ref"]]
            identity_refs.extend(row["evidence_ref"] for row in registry["anchors"] if row["anchor_id"] in assignment["anchor_refs"])
            identity_refs.extend(ref for row in registry["policies"] if row["policy_id"] == assignment["policy_ref"] for ref in row["validation_evidence_refs"])
            identity_note = f"\n- 身份映射：`{assignment['assignment_id']}`；身份依据证据：{refs(identity_refs)}"
        blocks.append(
            f"### {chain['chain_id']}（`{chain['event_id']}`）\n\n" + "\n".join(stage_lines)
            + f"\n- 说话者：`{chain['speaker_label']}`；依据：`{chain['speaker_attribution_basis']}`"
            + identity_note
            + f"\n- 评估：`{chain['claim_status']}` / `{chain['confidence']}`；{chain['assessment']}"
            + f"\n- 替代解释：{chain['alternative_explanation']}"
        )
    return "\n\n".join(blocks) if blocks else "没有满足证据门槛的信息—报点—行为链。"


def render_strengths(review: dict[str, Any]) -> str:
    return bullets((f"**{item['title']}** — `{item['status']}` / `{item['confidence']}`：{item['summary']}；证据 {refs(item['evidence_refs'])}；替代解释：{item['alternative_explanation']}" for item in sorted(review["strengths"], key=lambda x: x["strength_id"])), "没有达到证据门槛的强项条目。")


def render_unresolved(review: dict[str, Any]) -> str:
    return bullets((inline(item) for item in review["unresolved_questions"]), "当前未登记未解决问题。")


def render_source_method(review: dict[str, Any]) -> str:
    source, video, audio, method = review["source"], review["source"]["video"], review["source"]["audio"], review["method"]
    fps = video["fps_num"] / video["fps_den"]
    notes = bullets((inline(item) for item in method["notes"]), "无附加说明。")
    return (
        f"- 源：`{source['file_name']}`；时长：`{timecode(source['duration_ms'])}`\n"
        f"- 视频：{video['width']}×{video['height']}，{fps:.3f} fps\n"
        f"- 音频：`{audio['mode']}` / {audio['stream_count']} 轨 / `{audio['track_mapping_status']}`\n"
        f"- 粗索引：{method['coarse_interval_ms']} ms；密集窗：{method['dense_window_fps']} fps；上下文：-{method['window_pre_ms']} / +{method['window_post_ms']} ms\n"
        f"- 原生帧机械窗口：`{method['native_fps_mechanics_used']}`\n\n{notes}"
    )


def render_rounds(review: dict[str, Any]) -> str:
    rows = ["| Round ID | 回合 | 侧别 | 时间窗 | 结果 | 覆盖 | 证据 |", "|---|---:|---|---|---|---|---|"]
    for item in sorted(review["round_ledger"], key=lambda x: (x["time"]["start_ms"], x["round_id"])):
        span = item["time"]
        rows.append(f"| `{item['round_id']}` | {item['round_number'] if item['round_number'] is not None else '未知'} | `{item['side']}` | {timecode(span['start_ms'])}–{timecode(span['end_ms'])} | `{item['outcome']}` | `{item['coverage_status']}` | {refs(item['evidence_refs'])} |")
    return "\n".join(rows) if review["round_ledger"] else "没有建立回合账本；不得补写回合连续性。"


def render_candidates(review: dict[str, Any]) -> str:
    rows = ["| Candidate ID | 时间 | 触发 | 处置 | 原因 |", "|---|---|---|---|---|"]
    for item in sorted(review["candidate_events"], key=lambda x: (x["time"]["key_ms"], x["candidate_id"])):
        rows.append(f"| `{item['candidate_id']}` | {timecode(item['time']['key_ms'])} | {', '.join(sorted(item['trigger_types']))} | `{item['selection_status']}` | {inline(item['selection_reason'])} |")
    partition = review["review_set"]
    footer = (
        f"\n\n- 入选：{refs(partition['selected_candidate_refs'])}\n"
        f"- 排除：{refs(partition['excluded_candidate_refs'])}\n"
        f"- 延后：{refs(partition['deferred_candidate_refs'])}"
    )
    return ("\n".join(rows) if review["candidate_events"] else "没有候选事件。") + footer


def render_windows(review: dict[str, Any]) -> str:
    rows = ["| Window ID | Candidate | 时间窗 | 用途 / 采样 | 覆盖 | 证据 |", "|---|---|---|---|---|---|"]
    for item in sorted(review["evidence_windows"], key=lambda x: (x["time"]["start_ms"], x["window_id"])):
        span, sampling = item["time"], item["sampling"]
        fps = f"{sampling['fps']} fps" if sampling["fps"] is not None else "fps n/a"
        rows.append(f"| `{item['window_id']}` | `{item['candidate_ref']}` | {timecode(span['start_ms'])}–{timecode(span['end_ms'])} | `{item['purpose']}` / `{sampling['mode']}` {fps} | `{item['coverage_status']}` | {refs(item['evidence_refs'])} |")
    return "\n".join(rows) if review["evidence_windows"] else "没有已登记证据窗。"


def render_score(review: dict[str, Any]) -> str:
    if not review["score_progression"]:
        return "比分链未建立；不得依据最终比分补写缺失回合。"
    rows = ["| 时间 | Round | 我方 | 对方 | 状态 | 证据 |", "|---|---|---:|---:|---|---|"]
    for item in sorted(review["score_progression"], key=lambda x: x["at_ms"]):
        rows.append(f"| {timecode(item['at_ms'])} | `{item['round_ref'] or 'unknown'}` | {item['ally_score'] if item['ally_score'] is not None else '未知'} | {item['enemy_score'] if item['enemy_score'] is not None else '未知'} | `{item['status']}` | {refs(item['evidence_refs'])} |")
    return "\n".join(rows)


def render_trade(review: dict[str, Any]) -> str:
    items = [item for item in review["events"] if item["lane"] == "TRADE_NETWORK"]
    return bullets((f"{timecode(item['time']['key_ms'])} `{item['claim_status']}`：{item['interpretation']}；替代解释：{item['alternative_explanation']}；证据 {refs(item['evidence_refs'])}" for item in sorted(items, key=lambda x: (x["time"]["key_ms"], x["event_id"]))), "没有满足证据门槛的补枪网络事件；屏外队友状态保持未知。")


def render_deo(review: dict[str, Any]) -> str:
    rows = ["| 时间 / Event | 决策 | 执行 | 结果 |", "|---|---|---|---|"]
    for item in sorted(review["events"], key=lambda x: (x["time"]["key_ms"], x["event_id"])):
        rows.append(f"| {timecode(item['time']['key_ms'])} `{item['event_id']}` | {QUALITY_ZH.get(item['decision_quality'], item['decision_quality'])} | {QUALITY_ZH.get(item['execution_quality'], item['execution_quality'])} | {QUALITY_ZH.get(item['outcome'], item['outcome'])} |")
    return "\n".join(rows)


def cited_evidence(review: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"evidence_refs", "trigger_evidence_refs"} and isinstance(child, list):
                    found.update(str(item) for item in child)
                elif key != "evidence_index":
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(review)
    return found


def render_evidence(review: dict[str, Any], compact: bool) -> str:
    selected = cited_evidence(review) if compact else None
    rows = ["| Evidence ID | 类型 | 时间窗 | 说明 | 完整性 |", "|---|---|---|---|---|"]
    for item in sorted(review["evidence_index"], key=lambda x: (x["source_time"]["start_ms"], x["evidence_id"])):
        if selected is not None and item["evidence_id"] not in selected:
            continue
        span = item["source_time"]
        rows.append(f"| `{item['evidence_id']}` | `{item['kind']}` | {timecode(span['start_ms'])}–{timecode(span['end_ms'])} | {inline(item['description'])} | `{item['integrity_status']}` |")
    return "\n".join(rows)


def render_reproducibility(review: dict[str, Any]) -> str:
    item = review["reproducibility"]
    tools = bullets((f"`{tool['name']}`：`{tool['version']}`" for tool in sorted(item["tool_versions"], key=lambda x: (x["name"], x["version"]))), "未记录工具版本。")
    artifacts = bullets((f"`{artifact['path']}`：`{artifact['sha256']}`" for artifact in sorted(item["artifacts"], key=lambda x: x["path"])), "未登记派生物哈希。")
    return f"- Source fingerprint：`{item['source_fingerprint']}`\n- Config fingerprint：`{item['config_fingerprint']}`\n\n### 工具版本\n\n{tools}\n\n### 派生物\n\n{artifacts}"


def render_markdown(review: dict[str, Any], profile: str | None = None) -> str:
    review = validate_review(review)
    if profile is not None and profile != review["report_profile"]:
        fail("--profile must match review.report_profile; profile overrides are forbidden")
    chosen = review["report_profile"]
    if chosen not in TEMPLATES:
        fail(f"unknown profile: {chosen}")
    replacements = {
        "report_title": review["title"],
        "provenance": render_provenance(review, chosen),
        "executive": render_executive(review),
        "coverage_snapshot": render_coverage(review, False),
        "coverage_detailed": render_coverage(review, True),
        "boundaries": render_boundaries(review),
        "patterns": render_patterns(review),
        "training_tasks": render_training(review),
        "events": render_events(review),
        "rubric_compact": render_rubric(review, False),
        "rubric_detailed": render_rubric(review, True),
        "communications": render_communications(review),
        "strengths": render_strengths(review),
        "unresolved": render_unresolved(review),
        "source_and_method": render_source_method(review),
        "round_ledger": render_rounds(review),
        "candidate_audit": render_candidates(review),
        "evidence_windows": render_windows(review),
        "score_progression": render_score(review),
        "trade_network": render_trade(review),
        "decision_execution_outcome": render_deo(review),
        "evidence_index_compact": render_evidence(review, True),
        "evidence_index_full": render_evidence(review, False),
        "reproducibility": render_reproducibility(review),
    }
    rendered = TEMPLATES[chosen].read_text(encoding="utf-8")
    for key in sorted(replacements):
        rendered = rendered.replace("{{" + key + "}}", str(replacements[key]))
    leftovers = sorted(set(re.findall(r"\{\{[a-z0-9_]+\}\}", rendered)))
    if leftovers:
        fail(f"unresolved template placeholders: {', '.join(leftovers)}")
    return rendered.replace("\r\n", "\n").replace("\r", "\n").rstrip() + "\n"


def markdown_sha256(markdown: str) -> str:
    return hashlib.sha256(markdown.encode("utf-8")).hexdigest()


def _is_project_root(path: Path) -> bool:
    return (path / ".agents" / "skills" / "valorant-vod-coach" / "SKILL.md").is_file()


def infer_project_root(input_path: Path | None = None) -> Path:
    starts = [Path.cwd()]
    if input_path is not None:
        starts.append(input_path.resolve(strict=False).parent)
    starts.append(SKILL_ROOT)
    seen: set[str] = set()
    for start in starts:
        for candidate in (start, *start.parents):
            key = os.path.normcase(str(candidate.resolve(strict=False)))
            if key in seen:
                continue
            seen.add(key)
            if _is_project_root(candidate):
                return candidate.resolve(strict=False)
    raise OutputPathHold("cannot infer project root containing .agents/skills/valorant-vod-coach/SKILL.md")


def validate_output_path(
    review: dict[str, Any],
    output_path: Path,
    project_root: Path | None = None,
    input_path: Path | None = None,
) -> Path:
    root = (project_root.resolve(strict=False) if project_root is not None else infer_project_root(input_path))
    if not _is_project_root(root):
        raise OutputPathHold(f"project root is not a VALORANT_COACH root: {root}")
    allowed_root = (root / "work" / "vod-runs").resolve(strict=False)
    resolved_output = output_path.resolve(strict=False)
    try:
        relative = resolved_output.relative_to(allowed_root)
    except ValueError as exc:
        raise OutputPathHold(f"output must be inside {allowed_root}") from exc
    if not relative.parts:
        raise OutputPathHold("output must be a file below work/vod-runs")
    source_path = Path(review["source"]["source_path"]).resolve(strict=False)
    if os.path.normcase(str(resolved_output)) == os.path.normcase(str(source_path)):
        raise OutputPathHold("output path must not equal the immutable source path")
    return resolved_output


def write_markdown_report(
    review: dict[str, Any],
    output_path: Path,
    *,
    project_root: Path | None = None,
    input_path: Path | None = None,
    profile: str | None = None,
) -> tuple[Path, str]:
    """Validate, render and write only below <project>/work/vod-runs.

    Returns the resolved output path and SHA-256 of the UTF-8 Markdown.
    """
    markdown = render_markdown(review, profile)
    output = validate_output_path(review, output_path, project_root, input_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(markdown, encoding="utf-8", newline="\n")
    return output, markdown_sha256(markdown)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review_json", type=Path)
    parser.add_argument("--profile", choices=sorted(TEMPLATES))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        review = json.loads(args.review_json.read_text(encoding="utf-8"))
        validate_review(review)
        if args.validate_only:
            print("VALID")
            return 0
        if args.output:
            output, digest = write_markdown_report(
                review,
                args.output,
                project_root=args.project_root,
                input_path=args.review_json,
                profile=args.profile,
            )
            print(f"WROTE {output}")
            print(f"SHA256 {digest}")
        else:
            markdown = render_markdown(review, args.profile)
            sys.stdout.write(markdown)
        return 0
    except OutputPathHold as exc:
        print(f"HOLD_OUTPUT_PATH: {exc}", file=sys.stderr)
        return 3
    except (OSError, json.JSONDecodeError, ReviewValidationError) as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
