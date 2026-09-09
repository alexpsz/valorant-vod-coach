"""Observable annotation feedback, deliberately separate from prediction accuracy.

These functions inspect prepared metadata only. They do not decode audio, fit a
model, calibrate probabilities, or make an inferred identity report-eligible.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .identity import (_reference_context, _usable_anchors, active_annotations,
                       anchor_reference, cosine, eligible)


def _candidate(row):
    return (row.get("identity_state") == "INFERRED_FROM_USER_ANCHOR"
            and bool(row.get("participant_id")) and not row.get("human_confirmed_this_segment"))


def _source_types(segment, row):
    return set(segment.get("source_types", [])) | set(row.get("source_types", []))


def _reference_blockers(segments, annotations, participants, context, references):
    """Explain why a human label is not a usable reference without blaming it.

    All annotation matching, revocation and mixed-cluster decisions come from the
    inference resolver. Counts are distinct source-segment IDs within each code;
    reasons may overlap and stale IDs may belong to a previous extraction.
    """
    per_segment, _, mixed_clusters, stale = context
    valid_people = {p["participant_id"] for p in participants}
    blocked = defaultdict(lambda: defaultdict(set))
    for segment in segments:
        sid = segment["segment_id"]
        events = per_segment[sid]
        confirms = [a for a in events if a["action"] == "CONFIRM_SINGLE_SPEAKER"
                    and a.get("participant_id") in valid_people]
        names = {a["participant_id"] for a in confirms}
        rejects = {a.get("participant_id") for a in events if a["action"] == "REJECT_CANDIDATE"}
        exclusion = (any(a["action"] in {"MULTIPLE_SPEAKERS", "GAME_VOICE", "UNKNOWN"} for a in events)
                     or bool(names & rejects) or bool(names and None in rejects))
        for person in names:
            if sid in references[person]:
                continue
            reasons = blocked[person]
            if segment.get("cluster_id") in mixed_clusters:
                reasons["MIXED_CLUSTER"].add(sid)
            if len(names) > 1:
                reasons["CONFLICTING_ANNOTATIONS"].add(sid)
            if exclusion:
                reasons["REVIEW_EXCLUSION"].add(sid)
            if not eligible(segment, reference=True):
                reasons["INELIGIBLE_SAMPLE"].add(sid)
            scoped = [a for a in confirms if a["participant_id"] == person
                      and a.get("scope", "THIS_SEGMENT") == "THIS_MATCH_SIMILAR_SPEECH"]
            clean = [a for a in scoped if a.get("sample_use", "CLEAN_REFERENCE") == "CLEAN_REFERENCE"]
            if not scoped:
                reasons["SEGMENT_ONLY_SCOPE"].add(sid)
            elif not clean:
                reasons["NOT_REFERENCE_USE"].add(sid)
            elif not any(a.get("anchor_reference") == anchor_reference(segment) for a in clean):
                reasons["REFERENCE_BINDING_MISSING"].add(sid)
            if (not segment.get("embedding_model")
                    or cosine(segment.get("embedding"), segment.get("embedding")) is None):
                reasons["MISSING_EMBEDDING"].add(sid)
    stale_ids = set(stale)
    for annotation in active_annotations(annotations):
        person, sid = annotation.get("participant_id"), annotation.get("segment_id")
        if (annotation["annotation_id"] in stale_ids and annotation["action"] == "CONFIRM_SINGLE_SPEAKER"
                and person in valid_people and isinstance(sid, str) and sid):
            blocked[person]["STALE_REFERENCE"].add(sid)
    return blocked


def voice_feedback(segments, annotations, participants, speaker_map):
    """Summarize current states; percentages of correct future identities are unknown.

    Primary state counts partition the current segment set. Overlap and missing
    source are separate quality dimensions and must not be added to that total.
    Effective references count distinct usable source segments, not annotation
    events, and use the same resolver/eligibility rules as identity inference.
    """
    assigned = {row["segment_id"]: row for row in speaker_map.get("assignments", [])}
    references = defaultdict(set)
    reference_annotations = defaultdict(set)
    context = _reference_context(segments, annotations, participants)
    for segment, annotation in _usable_anchors(context[1], context[2]):
        person = annotation["participant_id"]
        references[person].add(segment["segment_id"])
        reference_annotations[person].add(annotation["annotation_id"])
    blockers = _reference_blockers(segments, annotations, participants, context, references)
    human, candidates = defaultdict(set), defaultdict(set)
    states = Counter()
    overlap = missing_source = 0
    for segment in segments:
        sid = segment["segment_id"]
        row = assigned.get(sid, {})
        person = row.get("participant_id")
        types = _source_types(segment, row)
        reason = row.get("reason")
        if row.get("human_confirmed_this_segment") and person:
            human[person].add(sid)
            category = "human_confirmed_segments"
        elif _candidate(row):
            candidates[person].add(sid)
            category = "automatic_candidates"
        elif row.get("identity_state") == "CONFLICT":
            category = "conflict"
        elif reason == "GAME_VOICE" or "GAME_VOICE" in types:
            category = "game_voice"
        elif reason == "MULTIPLE_SPEAKERS" or "MULTIPLE_SPEAKERS" in types:
            category = "multiple_speakers"
        elif "NON_SPEECH" in types:
            category = "non_speech"
        else:
            category = "unknown"
        states[category] += 1
        overlap += bool(segment.get("overlap") or reason == "MULTIPLE_SPEAKERS" or "MULTIPLE_SPEAKERS" in types)
        missing_source += bool(segment.get("quality", {}).get("missing_source"))
    primary = ["human_confirmed_segments", "automatic_candidates", "unknown",
               "conflict", "game_voice", "multiple_speakers", "non_speech"]
    people = [{"participant_id": p["participant_id"],
               "human_confirmed_segments": len(human[p["participant_id"]]),
               "effective_references": len(references[p["participant_id"]]),
               "effective_reference_annotations": len(reference_annotations[p["participant_id"]]),
               "automatic_candidates": len(candidates[p["participant_id"]]),
               "candidate_segment_ids": sorted(candidates[p["participant_id"]]),
               "reference_segment_ids": sorted(references[p["participant_id"]]),
               "reference_blockers": [{"code": code, "count": len(ids), "segment_ids": sorted(ids)}
                                      for code, ids in sorted(blockers[p["participant_id"]].items()) if ids],
               "prediction_status": "UNCALIBRATED", "accuracy": None}
              for p in participants]
    return {"schema": "voice-feedback.v1", "revision": speaker_map.get("revision"),
            "prediction_status": "UNCALIBRATED", "accuracy": None,
            "participants": people,
            "totals": {"segments": len(segments), **{key: states[key] for key in primary},
                       "effective_references": sum(len(value) for value in references.values()),
                       "overlap": overlap, "missing_source": missing_source,
                       "stale_annotations": len(speaker_map.get("stale_annotation_ids", []))},
            "counting": {"exclusive_states": primary,
                         "overlapping_dimensions": ["overlap", "missing_source"],
                         "reference_unit": "DISTINCT_USABLE_SEGMENT",
                         "reference_blocker_unit": "DISTINCT_SEGMENT_PER_REASON",
                         "reference_blocker_reasons_overlap": True},
            "evaluation": {"status": "NOT_EVALUATED", "sample_count": 0,
                           "reason": "NO_INDEPENDENT_HELDOUT_MEASUREMENT"}}


def _signature(row):
    return (row.get("identity_state"), row.get("participant_id"),
            bool(row.get("human_confirmed_this_segment")), row.get("reason"),
            tuple(sorted(row.get("reference_annotation_ids", []))),
            tuple(sorted(row.get("source_types", []))))


def annotation_impact(before_map, after_map, annotation_id, from_revision, to_revision):
    """Diff mapping states, not correctness or a counterfactual accuracy gain.

    Reassignment is counted separately from additions and withdrawals. Confirming
    a candidate withdraws it from the *automatic* pool and is explicitly labeled
    CONFIRMED_CANDIDATE, so the UI need not present successful review as failure.
    A text-only correction leaves this identity-state diff empty.
    """
    before = {r["segment_id"]: r for r in (before_map or {}).get("assignments", [])}
    after = {r["segment_id"]: r for r in (after_map or {}).get("assignments", [])}
    counts = Counter()
    changes = []
    for sid in sorted(before.keys() | after.keys()):
        old, new = before.get(sid, {}), after.get(sid, {})
        if _signature(old) == _signature(new):
            continue
        was_candidate, is_candidate = _candidate(old), _candidate(new)
        if was_candidate and is_candidate and old.get("participant_id") != new.get("participant_id"):
            kind = "REASSIGNED_CANDIDATE"
            counts["reassigned_candidates"] += 1
        elif not was_candidate and is_candidate:
            kind = "ADDED_CANDIDATE"
            counts["added_candidates"] += 1
        elif was_candidate and not is_candidate:
            kind = "CONFIRMED_CANDIDATE" if new.get("human_confirmed_this_segment") else "WITHDRAWN_CANDIDATE"
            counts["withdrawn_candidates"] += 1
        elif (old.get("identity_state"), old.get("participant_id")) != (new.get("identity_state"), new.get("participant_id")):
            kind = "IDENTITY_STATE_CHANGED"
        elif old.get("reference_annotation_ids", []) != new.get("reference_annotation_ids", []):
            kind = "REFERENCE_CHANGED"
        else:
            kind = "REVIEW_STATE_CHANGED"
        evidence = new.get("evidence_reference") or old.get("evidence_reference") or {}
        changes.append({"segment_id": sid, "from_state": old.get("identity_state"),
                        "to_state": new.get("identity_state"),
                        "from_participant_id": old.get("participant_id"),
                        "to_participant_id": new.get("participant_id"), "change_type": kind,
                        "source_id": evidence.get("source_id"),
                        "source_window_ms": evidence.get("source_window_ms")})
    return {"schema": "annotation-impact.v1", "annotation_id": annotation_id,
            "from_revision": from_revision, "to_revision": to_revision,
            "added_candidates": counts["added_candidates"],
            "withdrawn_candidates": counts["withdrawn_candidates"],
            "reassigned_candidates": counts["reassigned_candidates"],
            "changes": changes, "prediction_status": "UNCALIBRATED",
            "accuracy_delta": None, "scope": "PREPARED_SOURCE_TIMELINES"}
