"""Human references and conservative, match-local candidate inference."""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict

POLICY_VERSION = "speaker-match.v2"


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return None
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in [*a, *b]):
        return None
    den = math.sqrt(sum(v*v for v in a) * sum(v*v for v in b))
    return sum(x*y for x, y in zip(a, b)) / den if den else None


def anchor_reference(segment):
    return {key: segment.get(key) for key in
            ("source_id", "stream_index", "source_window_ms", "source_fingerprint", "evidence_version")}


def eligible(segment, reference=False):
    q = segment.get("quality", {})
    duration = (segment["source_window_ms"][1] - segment["source_window_ms"][0]) / 1000
    return (not segment.get("overlap", True) and not q.get("missing_source", True)
            and q.get("single_speaker") is True and q.get("reference_eligible") is True
            and not q.get("severe_masking", False)
            and not set(segment.get("source_types", [])) & {"GAME_VOICE", "NON_SPEECH", "MULTIPLE_SPEAKERS"}
            and (2 <= duration <= 8 if reference else duration >= 1.5))


def active_annotations(annotations):
    """Append-only history. Revocation is terminal; reconfirm with a new event."""
    ids = [a.get("annotation_id") for a in annotations]
    if any(not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("ANNOTATION_IDS_MUST_BE_UNIQUE")
    removed = set()
    for a in annotations:
        target = a.get("supersedes")
        if target:
            targets = target if isinstance(target, list) else [target]
            removed.update(targets)
        if a.get("action") == "REVOKE" and a.get("target_annotation_id"):
            removed.add(a["target_annotation_id"])
    return [a for a in annotations if a["annotation_id"] not in removed and a["action"] != "REVOKE"]


def _reference_context(segments, annotations, participants):
    """Resolve anchors once for inference and truthful UI reference counts."""
    valid_people = {p["participant_id"] for p in participants}
    by_id = {s["segment_id"]: s for s in segments}
    active = active_annotations(annotations)
    per_segment = defaultdict(list)
    stale = []
    for a in active:
        s = by_id.get(a.get("segment_id"))
        if s is None and a.get("anchor_reference"):
            matches = [candidate for candidate in segments if anchor_reference(candidate) == a["anchor_reference"]]
            s = matches[0] if len(matches) == 1 else None
        if s is None or (a.get("anchor_reference") is not None and a["anchor_reference"] != anchor_reference(s)):
            stale.append(a["annotation_id"])
            continue
        per_segment[s["segment_id"]].append(a)
    anchors = []
    mixed_clusters = set()
    cluster_people = defaultdict(set)
    for s in segments:
        events = per_segment[s["segment_id"]]
        names = {a.get("participant_id") for a in events if a["action"] == "CONFIRM_SINGLE_SPEAKER" and a.get("participant_id") in valid_people}
        cluster = s.get("cluster_id")
        if cluster:
            cluster_people[cluster].update(names)
        rejected = {a.get("participant_id") for a in events if a["action"] == "REJECT_CANDIDATE"}
        blocked = (any(a["action"] in {"MULTIPLE_SPEAKERS", "GAME_VOICE", "UNKNOWN"} for a in events)
                   or bool(names & rejected) or bool(names and None in rejected))
        if blocked and cluster:
            mixed_clusters.add(cluster)
        if len(names) == 1 and not blocked and eligible(s, reference=True):
            for a in events:
                if (a["action"] == "CONFIRM_SINGLE_SPEAKER" and
                    a.get("scope", "THIS_SEGMENT") == "THIS_MATCH_SIMILAR_SPEECH" and
                    a.get("sample_use", "CLEAN_REFERENCE") == "CLEAN_REFERENCE" and
                    a.get("anchor_reference") == anchor_reference(s)):
                    anchors.append((s, a))
    mixed_clusters.update(c for c, people in cluster_people.items() if len(people) > 1)
    return per_segment, anchors, mixed_clusters, stale


def _usable_anchors(anchors):
    # Human confirmation binds to this source segment. A diarization group can
    # contain other people without invalidating this independently checked anchor.
    return [(s, a) for s, a in anchors
            if s.get("embedding_model") and cosine(s.get("embedding"), s.get("embedding")) is not None]


def effective_references(segments, annotations, participants):
    """Return actual usable references, not all human-confirmed segments.

    A reference can be usable without having a compatible target yet. Source and
    acoustic-version compatibility are still checked for each target by inference.
    """
    _, anchors, _, _ = _reference_context(segments, annotations, participants)
    return _usable_anchors(anchors)


def build_speaker_map(segments, annotations, participants, revision, config=None):
    config = config or {}
    threshold = float(config.get("similarity_threshold", .82))
    margin_min = float(config.get("similarity_margin", .10))
    if not -1 <= threshold <= 1 or not 0 <= margin_min <= 2:
        raise ValueError("INVALID_MATCH_POLICY")
    # No caller boolean can manufacture acceptance. Real evaluated-policy support
    # must be added with a verifiable heldout registry and acceptance tests.
    policy = {"version": POLICY_VERSION, "acceptance_status": "UNVALIDATED",
              "named_inference_allowed": False, "similarity_threshold": threshold,
              "minimum_margin": margin_min, "threshold_status": "CANDIDATE_NOT_CALIBRATED",
              "reference_unit": "HUMAN_CONFIRMED_SEGMENT", "matching_unit": "SEGMENT_EMBEDDING",
              "cluster_identity_propagation": False}
    valid_people = {p["participant_id"] for p in participants}
    per_segment, anchors, mixed_clusters, stale = _reference_context(segments, annotations, participants)
    usable_anchors = _usable_anchors(anchors)
    assignments = []
    for s in segments:
        events = per_segment[s["segment_id"]]
        confirms = [a for a in events if a["action"] == "CONFIRM_SINGLE_SPEAKER" and a.get("participant_id") in valid_people]
        names = {a["participant_id"] for a in confirms}
        blocks = [a for a in events if a["action"] in {"MULTIPLE_SPEAKERS", "GAME_VOICE", "UNKNOWN"}]
        rejects = {a.get("participant_id") for a in events if a["action"] == "REJECT_CANDIDATE"}
        row = {"segment_id": s["segment_id"], "participant_id": None, "identity_state": "UNKNOWN",
               "claim_status": "UNVERIFIED", "reference_annotation_ids": [],
               "human_confirmed_this_segment": False, "named_report_eligible": False,
               "evidence_reference": anchor_reference(s), "policy_version": POLICY_VERSION,
               "source_types": s.get("source_types", ["UNKNOWN"]),
               "cluster_identity_mixed": s.get("cluster_id") in mixed_clusters}
        if rejects:
            row["rejected_participant_ids"] = sorted(p for p in rejects if p is not None)
            row["reason"] = "REJECT_CANDIDATE"
        corrections = [a for a in events if a["action"] == "CORRECT_TEXT"]
        if corrections:
            row["text_corrected"] = corrections[-1].get("text_corrected", corrections[-1].get("text", ""))
            row["text_correction_annotation_id"] = corrections[-1]["annotation_id"]
        if len(names) > 1 or (names and blocks) or names & rejects or (names and None in rejects):
            row.update(identity_state="CONFLICT", reason="CONTRADICTORY_ACTIVE_ANNOTATIONS")
        elif blocks:
            row["reason"] = blocks[-1]["action"]
            if blocks[-1]["action"] == "GAME_VOICE":
                row["source_types"] = ["GAME_VOICE"]
        elif len(names) == 1:
            row.update(participant_id=next(iter(names)), identity_state="USER_CONFIRMED_ANCHOR",
                       claim_status="USER_DECLARED", human_confirmed_this_segment=True,
                       named_report_eligible=not s.get("overlap", True) and not s.get("quality", {}).get("missing_source", True),
                       reference_annotation_ids=[a["annotation_id"] for a in confirms])
        elif eligible(s) and s.get("embedding") and s.get("embedding_model"):
            scored = defaultdict(list)
            for ref, a in usable_anchors:
                person = a["participant_id"]
                # Replay is a separate recording clock and may contain replayed
                # voices. No cross-source inference in the initial policy.
                if person in rejects or None in rejects or ref["source_id"] != s["source_id"]:
                    continue
                if ref.get("embedding_model") != s["embedding_model"] or ref.get("acoustic_version") != s.get("acoustic_version"):
                    continue
                score = cosine(ref.get("embedding"), s["embedding"])
                if score is not None:
                    scored[person].append((score, a["annotation_id"]))
            ranked = sorted(((max(values)[0], person, max(values)[1]) for person, values in scored.items()), reverse=True)
            if ranked:
                best, person, aid = ranked[0]
                second = ranked[1][0] if len(ranked) > 1 else None
                margin = best-second if second is not None else None
                row.update(top1={"participant_id": person, "similarity": best},
                           top2={"participant_id": ranked[1][1], "similarity": second} if second is not None else None,
                           margin=margin, embedding_model=s["embedding_model"])
                if best >= threshold and (margin is None or margin >= margin_min):
                    row.update(participant_id=person, identity_state="INFERRED_FROM_USER_ANCHOR",
                               claim_status="INFERRED", reference_annotation_ids=[aid],
                               reason="UNVALIDATED_POLICY_CANDIDATE_ONLY")
                else:
                    row["reason"] = "LOW_SIMILARITY_OR_COMPETING_REFERENCE"
        assignments.append(row)
    counts = dict(Counter(a["identity_state"] for a in assignments))
    counts["human_confirmed_segments"] = sum(a["human_confirmed_this_segment"] for a in assignments)
    counts["human_reference_annotations"] = len(anchors)
    counts["automatic_candidates"] = counts.get("INFERRED_FROM_USER_ANCHOR", 0)
    counts["automatic_inferred_segments"] = counts["automatic_candidates"]
    return {"revision": revision, "policy": policy, "assignments": assignments, "counts": counts,
            "stale_annotation_ids": stale, "mixed_cluster_ids": sorted(mixed_clusters),
            "dependency_digest": hashlib.sha256(json.dumps([segments, annotations, participants, policy], sort_keys=True).encode()).hexdigest(),
            "dependent_analysis_requires_refresh": bool(annotations), "external_publication": False}


def recommend_segments(segments, speaker_map=None):
    assigned = {a["segment_id"]: a for a in (speaker_map or {}).get("assignments", [])}
    handled_clusters = {s.get("cluster_id") for s in segments
                        if assigned.get(s["segment_id"], {}).get("identity_state") in
                        {"USER_CONFIRMED_ANCHOR", "INFERRED_FROM_USER_ANCHOR"}}
    groups = defaultdict(list)
    for s in segments:
        row = assigned.get(s["segment_id"], {})
        if not eligible(s, reference=True) or row.get("reason") in {"UNKNOWN", "GAME_VOICE", "MULTIPLE_SPEAKERS", "REJECT_CANDIDATE"}:
            continue
        cluster = s.get("cluster_id")
        if not cluster or cluster in handled_clusters:
            continue
        groups[cluster].append(s)
    result = []
    for cluster in sorted(groups):
        members = groups[cluster]
        def rank(s):
            sims = [cosine(s.get("embedding"), x.get("embedding")) for x in members if x is not s and s.get("embedding_model") == x.get("embedding_model")]
            sims = [x for x in sims if x is not None]
            typicality = sum(sims)/len(sims) if sims else 0
            duration = (s["source_window_ms"][1] - s["source_window_ms"][0])/1000
            return typicality, -abs(duration-4), s["segment_id"]
        result.append(max(members, key=rank)["segment_id"])
    return result
