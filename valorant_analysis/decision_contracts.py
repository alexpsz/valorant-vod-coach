"""Decision-case reference and dependency checks, never tactical certification.

All clocks are source-local integer milliseconds. Confirmation fields are named
review declarations: checking their presence does not verify visual semantics.
"""
from __future__ import annotations

from .contracts import (CLAIM_STATUSES, identifier, integer,
                        reference_id, require, window)

CASE_SCHEMA = "valorant-decision-case.v1"
RUNTIME_SCHEMA = "valorant-decision-runtime.v1"
NATIVE_KINDS = {"TEMPORAL_ORDER", "FIRST_SHOT", "STOP_SHOT", "TARGET_SWITCH",
                "POST_KILL_RESET", "MECHANICS"}
KINDS = NATIVE_KINDS | {"LOCAL_OBSERVATION", "TACTICAL_COMPARISON", "MISSED_SUPPORT",
    "REASONABLE_HOLD", "POSSIBLE_ROLE", "CONTRIBUTION", "EXECUTION", "OUTCOME",
    "TRAINING", "NO_VISIBLE_EVENT", "AUDIBLE_CONTENT", "NO_CALLOUT"}
REQUIRED_PREMISES = {
    "MISSED_SUPPORT": {"information_available", "original_task_releasable", "route_safe",
                       "resources_available", "opportunity_window", "arrival_time"},
    "REASONABLE_HOLD": {"original_task", "threat_or_objective", "resources_available"},
    "CONTRIBUTION": {"actual_effect", "task_or_objective"},
}
STOP_REASONS = {"SUPPORTED_WITHIN_SCOPE", "UNKNOWN_IMMATERIAL", "SOURCE_UNAVAILABLE",
    "UNREADABLE", "BUDGET_EXHAUSTED", "AUTHORIZATION_BOUNDARY", "NO_NEW_RELEVANT_EVIDENCE"}


def nonempty(value, label):
    require(isinstance(value, str) and bool(value.strip()), "HOLD_INVALID_CASE", f"{label} is required")
    return value


def rows(value, key):
    require(isinstance(value, list), "HOLD_INVALID_CASE", f"{key} must be a list")
    result = {}
    for row in value:
        require(isinstance(row, dict), "HOLD_INVALID_CASE", f"{key} entries must be objects")
        rid = reference_id(row.get(key), key)
        require(rid not in result, "HOLD_DUPLICATE_REFERENCE", f"Duplicate {key}")
        result[rid] = row
    return result


def references(value, available, label, *, allow_empty=True):
    require(isinstance(value, list) and (allow_empty or bool(value))
            and all(isinstance(v, str) and v in available for v in value)
            and len(value) == len(set(value)), "HOLD_DANGLING_REFERENCE", f"Invalid {label}")
    return [available[v] for v in value]


def interval(value, label):
    require(isinstance(value, list) and len(value) == 2 and all(integer(v) for v in value)
            and 0 <= value[0] <= value[1], "HOLD_INVALID_TIME", f"Invalid {label} interval")
    return value


def confirmed_review(value, label):
    require(isinstance(value, dict) and value.get("status") == "CONFIRMED",
            "HOLD_SEMANTIC_REVIEW_REQUIRED", f"{label} needs an explicit semantic review declaration")
    nonempty(value.get("reviewer"), f"{label} reviewer")
    nonempty(value.get("findings"), f"{label} findings")


def _premise_closure(ids, premises):
    """Resolve dependency declarations, rejecting cycles instead of hiding them."""
    found, active = {}, set()

    def visit(pid):
        require(pid not in active, "HOLD_DEPENDENCY_CYCLE", "Premise dependency cycle")
        if pid in found:
            return
        active.add(pid)
        premise = premises[pid]
        for dependency in references(premise.get("premise_ids", []), premises, "premise dependencies"):
            visit(dependency["premise_id"])
        active.remove(pid)
        found[pid] = premise

    for premise in references(ids, premises, "premise dependencies"):
        visit(premise["premise_id"])
    return list(found.values())


def resolve_evidence(refs, packets, source_id, span):
    require(isinstance(refs, list) and refs, "HOLD_DANGLING_EVIDENCE", "Evidence references are required")
    result, seen = [], set()
    for ref in refs:
        require(isinstance(ref, dict), "HOLD_DANGLING_EVIDENCE", "Evidence reference must be an object")
        key = (ref.get("packet_id"), ref.get("evidence_id"))
        require(all(isinstance(v, str) for v in key) and key not in seen,
                "HOLD_DANGLING_EVIDENCE", "Duplicate or invalid evidence reference")
        seen.add(key)
        packet = packets.get(key[0])
        require(packet is not None and packet["source_id"] == source_id,
                "HOLD_INVALID_SOURCE", "Evidence packet/source does not match")
        image = next((e for e in packet["images"] if e["evidence_id"] == key[1]), None)
        require(image is not None, "HOLD_DANGLING_EVIDENCE", "Evidence ID is not registered in its packet")
        require(span[0] <= image["actual_source_ms"] < span[1], "HOLD_INVALID_TIME",
                "Referenced actual PTS lies outside the observation window")
        result.append(image)
    return result


def _observation_support(obs, identities, packets, sources):
    source = sources.get(obs.get("source_id"))
    require(source is not None, "HOLD_INVALID_SOURCE", "Observation source is not registered")
    span = window(obs.get("window_ms"), source["duration_ms"])
    require(obs.get("status") in CLAIM_STATUSES, "HOLD_INVALID_CASE", "Invalid observation epistemic status")
    nonempty(obs.get("statement"), "observation statement")
    identity = identities.get(obs.get("identity_id"))
    require(identity is not None and identity["source_id"] == source["source_id"]
            and identity["participant_id"] == obs.get("subject_id")
            and identity["window_ms"][0] <= span[0] < span[1] <= identity["window_ms"][1],
            "HOLD_IDENTITY_MISMATCH", "Observation subject/source/time must match its identity record")
    if obs["status"] == "OBSERVED":
        require(identity["status"] == "CONFIRMED", "HOLD_IDENTITY_UNVERIFIED", "Uncertain identity cannot become an observed named fact")
    kind = obs.get("kind")
    require(kind in KINDS, "HOLD_INVALID_CASE", "Unknown observation kind")
    images = resolve_evidence(obs.get("evidence_refs"), packets, source["source_id"], span)
    for image in images:
        require(image.get("event_id") in {None, obs.get("event_id")}
                and image.get("round_id") in {None, obs.get("round_id")},
                "HOLD_EVENT_MISMATCH", "Observation contradicts registered event/round metadata")
    if obs["status"] != "UNVERIFIED":
        require(obs.get("view_declaration", {}).get("viewed") is True
                and obs["view_declaration"].get("readable") is True,
                "HOLD_VIEW_DECLARATION_REQUIRED", "Supported observation requires separate viewed/readable declarations")
        nonempty(obs["view_declaration"].get("reviewer"), "observation viewer")
        require(all(packets[r["packet_id"]].get("claim_eligibility") != "UNVERIFIED_ONLY"
                    for r in obs["evidence_refs"]), "HOLD_LEGACY_EVIDENCE_UNVERIFIED", "Legacy evidence stays unverified")
        if kind in NATIVE_KINDS:
            require(all(e["sampling"] == "NATIVE" for e in images), "HOLD_NATIVE_EVIDENCE_REQUIRED", "Enumerated mechanics require native evidence")
            require(len({e['actual_source_ms'] for e in images}) >= 2,
                    'HOLD_NATIVE_EVIDENCE_REQUIRED', 'A single native frame cannot establish a temporal observation')
        require(kind not in {"AUDIBLE_CONTENT", "NO_CALLOUT"}, "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED", "Image references cannot establish audio facts")
    return images


def validate_case(case, state, packets, participants):
    """Validate a complete revision; unknown dependencies block only their judgments.

    Returns computed judgment eligibility. Never accepts user-supplied eligibility.
    """
    require(isinstance(case, dict) and case.get("schema_version") == CASE_SCHEMA,
            "HOLD_INVALID_CASE", "Unsupported decision case schema")
    identifier(case.get("case_id"), "case_id")
    identifier(case.get("event_id"), "event_id")
    reference_id(case.get("round_id"), "round_id")
    require(integer(case.get("revision")) and case["revision"] >= 1, "HOLD_INVALID_REVISION", "Positive revision required")
    nonempty(case.get("revision_reason"), "revision reason")
    sources = {s["source_id"]: s for s in state["sources"]}
    source = sources.get(case.get("source_id"))
    require(source is not None and source["role"] == "pov", "HOLD_INFORMATION_LEAK", "Decision clock must be its POV source")
    decision = case.get("decision_ms")
    require(integer(decision) and 0 <= decision < source["duration_ms"], "HOLD_INVALID_TIME", "Invalid decision cutoff")
    exposure = case.get("exposure", {})
    require(exposure.get("mode") in {"AUDIT_ONLY_EXPOSURE_UNKNOWN", "DECLARED_PREDECISION_CONTEXT", "PRIOR_EXPOSURE_RECONSTRUCTION"},
            "HOLD_EXPOSURE_SCOPE", "Declare material exposure; runtime does not provide an access sandbox")
    nonempty(exposure.get("context_id"), "context id")
    nonempty(case.get("interpretation_version"), "interpretation version/model/prompt fingerprint")
    identities = rows(case.get("identities"), "identity_id")
    for ident in identities.values():
        sid = ident.get("source_id")
        require(sid in sources and ident.get("participant_id") in participants,
                "HOLD_IDENTITY_MISMATCH", "Identity must reference a frozen participant/source")
        span = window(ident.get("window_ms"), sources[sid]["duration_ms"])
        require(ident.get("status") in {"CONFIRMED", "INFERRED", "UNKNOWN"}, "HOLD_IDENTITY_UNVERIFIED", "Invalid identity status")
        resolve_evidence(ident.get("evidence_refs"), packets, sid, span)
        if ident["status"] == "CONFIRMED":
            confirmed_review(ident.get("review"), "identity")
    require(any(i["participant_id"] == case.get("subject_id") and i["source_id"] == source["source_id"]
                and i["window_ms"][0] <= decision < i["window_ms"][1] for i in identities.values()),
            "HOLD_IDENTITY_MISMATCH", "Decision subject has no identity at its cutoff")
    observations = rows(case.get("observations"), "observation_id")
    require(observations, "HOLD_EVIDENCE_REQUIRED", "Case needs a real registered observation")
    image_map = {}
    for oid, obs in observations.items():
        require(obs.get("event_id") == case["event_id"] and obs.get("round_id") == case["round_id"],
                "HOLD_EVENT_MISMATCH", "Observation belongs to another case event/round")
        image_map[oid] = _observation_support(obs, identities, packets, sources)
    information = rows(case.get("information"), "information_id")
    for info in information.values():
        obs = observations.get(info.get("observation_id"))
        require(obs is not None and obs["source_id"] == source["source_id"],
                "HOLD_INFORMATION_LEAK", "Player information must originate in the focal POV")
        require(info.get("channel") in {"VISUAL", "AUDIO"} and info.get("layer") == "PLAYER_CHANNEL",
                "HOLD_INFORMATION_LEAK", "Channel availability never establishes noticing, understanding or intent")
        require(info.get("status") in {"AVAILABLE", "UNKNOWN"}, "HOLD_INFORMATION_LEAK", "Invalid information status")
        arrival = interval(info.get("available_ms"), "information availability")
        require(arrival[1] < source["duration_ms"], "HOLD_INVALID_TIME", "Availability exceeds source")
        if info["status"] == "AVAILABLE":
            require(info["channel"] == "VISUAL", "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED", "Audio availability needs a calibrated audio adapter")
            require(obs["status"] != "UNVERIFIED" and obs["window_ms"][1] <= decision + 1
                    and max(e["actual_source_ms"] for e in image_map[obs["observation_id"]]) <= arrival[0]
                    and arrival[1] <= decision, "HOLD_INFORMATION_LEAK", "Future, uncertain or replay information is not player-available at cutoff")
    if exposure["mode"] == "DECLARED_PREDECISION_CONTEXT":
        require(state["phase"] == "POV" and not state.get("replay_previously_exposed"),
                "HOLD_EXPOSURE_SCOPE", "Prior exposure requires a reconstruction declaration")
        for obs in observations.values():
            require(obs["source_id"] == source["source_id"] and obs["window_ms"][1] <= decision + 1,
                    "HOLD_EXPOSURE_SCOPE", "Declared predecision context contains future/replay observations")
            for ref in obs["evidence_refs"]:
                require(packets[ref["packet_id"]]["window_ms"][1] <= decision + 1,
                        "HOLD_EXPOSURE_SCOPE", "Delivered packet extends beyond cutoff")
    relations = rows(case.get("relations"), "relation_id")
    for relation in relations.values():
        _validate_relation(relation, observations, identities, sources, image_map)
    premises = rows(case.get("premises"), "premise_id")
    for premise in premises.values():
        require(premise.get("status") in {"KNOWN", "UNKNOWN", "CONFLICTED"}, "HOLD_INVALID_CASE", "Invalid premise status")
        nonempty(premise.get("name"), "premise name")
        support = references(premise.get("observation_ids"), observations, "premise observations")
        require(premise.get("source_id") in sources, "HOLD_INVALID_SOURCE", "Premise needs a source-local validity interval")
        window(premise.get("valid_window_ms"), sources[premise["source_id"]]["duration_ms"])
        if premise["status"] == "KNOWN":
            require(support and all(o["status"] != "UNVERIFIED" and o["source_id"] == premise["source_id"] for o in support),
                    "HOLD_UNKNOWN_PREMISE", "Known premise needs supported same-source observations")
            nonempty(premise.get("value"), "known premise value")
    _premise_closure(list(premises), premises)
    options = rows(case.get("options"), "option_id")
    for option in options.values():
        nonempty(option.get("action"), "candidate action")
        references(option.get("premise_ids"), premises, "option premises")
        require(option.get("feasibility") in {"CONDITIONAL", "UNKNOWN", "TIME_IMPOSSIBLE", "TIME_POSSIBLE"},
                "HOLD_OPTION_OVERCLAIM", "Time feasibility is conditional and cannot establish safety or optimality")
        nonempty(option.get("conditions"), "option conditions")
        timing = option.get("timing")
        require(timing is not None or option["feasibility"] in {"CONDITIONAL", "UNKNOWN"},
                "HOLD_OPTION_OVERCLAIM", "Time feasibility requires supported interval arithmetic")
        if timing is not None:
            _validate_timing(timing, option, premises, source["source_id"])
    judgments = rows(case.get("judgments"), "judgment_id")
    require(judgments, "HOLD_INVALID_CASE", "Case needs a scoped judgment or explicit unverified judgment")
    eligibility = {}
    for jid, judgment in judgments.items():
        eligibility[jid] = _validate_judgment(judgment, case, observations, information, premises, options, relations, image_map)
    report = rows(case.get("report_mapping"), "statement_id")
    for entry in report.values():
        referenced = references(entry.get("judgment_ids"), judgments, "report judgments", allow_empty=False)
        nonempty(entry.get("text"), "report statement")
        require(all(eligibility[j["judgment_id"]]["status"] == "SUPPORTED_WITHIN_SCOPE" for j in referenced),
                "HOLD_JUDGMENT_BLOCKED", "Report statement depends on blocked judgment")
        # Controlled mapping removes an avoidable avenue for added facts. A human/
        # agent still reviews whether the underlying statement is truthful/useful.
        require(entry["text"] == "\n".join(j["statement"] for j in referenced),
                "HOLD_REPORT_MAPPING", "Mapped text must preserve exact judgment statements and qualifications")
    return {"judgments": eligibility, "report_statement_count": len(report),
            "semantic_validation": "REQUIRES_CONTENT_REVIEW", "coaching_acceptance": "NOT_ASSESSED"}


def _validate_relation(rel, observations, identities, sources, image_map):
    require(rel.get("status") in {"CONFIRMED", "UNVERIFIED", "CONFLICTED"}, "HOLD_INVALID_RELATION", "Invalid relation status")
    anchors = rows(rel.get("anchors"), "anchor_id")
    segments = rows(rel.get("segments"), "segment_id")
    require(segments, "HOLD_INVALID_RELATION", "Relation needs bounded segments, never a global offset")
    seen_basis, seen_frames = set(), set()
    source_pair = None
    for segment in segments.values():
        left, right = segment.get("left_source_id"), segment.get("right_source_id")
        require(left in sources and right in sources and left != right, "HOLD_INVALID_SOURCE", "Relation requires distinct registered sources")
        if source_pair is None:
            source_pair = (left, right)
        require(source_pair == (left, right), "HOLD_INVALID_RELATION", "Relation segments must keep the same oriented source pair")
        window(segment.get("left_window_ms"), sources[left]["duration_ms"])
        window(segment.get("right_window_ms"), sources[right]["duration_ms"])
        require(integer(segment.get("error_ms")) and segment["error_ms"] >= 0,
                "HOLD_INVALID_TIME", "Mapping uncertainty must be nonnegative integer milliseconds")
        require(segment.get("discontinuity") is False, "HOLD_DISCONTINUITY", "Split segments at every seek/speed discontinuity")
        if rel["status"] == "CONFIRMED":
            require(segment.get("mapping_kind") == "LINEAR_WITHIN_SEGMENT", "HOLD_INVALID_RELATION", "Declare the bounded segment mapping model")
            confirmed_review(segment.get("review"), "segment continuity and mapping")
    segment_list = list(segments.values())
    for index, first in enumerate(segment_list):
        for second in segment_list[index + 1:]:
            for side in ("left", "right"):
                a, b = first[f"{side}_window_ms"], second[f"{side}_window_ms"]
                require(a[1] <= b[0] or b[1] <= a[0], "HOLD_RELATION_OVERLAP", "Segments overlap on a source clock; split or disambiguate the mapping")
    for anchor in anchors.values():
        left, right = observations.get(anchor.get("left_observation_id")), observations.get(anchor.get("right_observation_id"))
        segment = segments.get(anchor.get("segment_id"))
        require(left is not None and right is not None and segment is not None,
                "HOLD_DANGLING_REFERENCE", "Anchor observations/segment do not resolve")
        require(left["source_id"] == segment["left_source_id"] and right["source_id"] == segment["right_source_id"]
                and left["event_id"] == right["event_id"] and left["round_id"] == right["round_id"]
                and left["subject_id"] == right["subject_id"], "HOLD_EVENT_MISMATCH", "Anchor identity/event/source mismatch")
        require(anchor.get("kind") in {"ROUND_SCORE", "OBJECTIVE", "KILL_SEQUENCE", "UTILITY", "PLAYER_STATE"},
                "HOLD_WEAK_ANCHOR", "Scene similarity is not a strong independent anchor")
        basis = tuple(sorted((o["source_id"], e["sha256"], e["actual_source_ms"])
                             for o in (left, right) for e in image_map[o["observation_id"]]))
        require(basis not in seen_basis, "HOLD_DUPLICATE_ANCHOR", "Renamed anchors reuse the same evidence basis")
        seen_basis.add(basis)
        # An anchor with a renamed/subset/superset evidence list is still not an
        # independent sample. Disjoint frames are necessary, not semantic proof.
        frame_basis = {(o["source_id"], e["sha256"]) for o in (left, right)
                       for e in image_map[o["observation_id"]]}
        require(not frame_basis.intersection(seen_frames), "HOLD_DUPLICATE_ANCHOR", "Independent anchors must not reuse evidence frames")
        seen_frames.update(frame_basis)
        _mapped_overlap(left["window_ms"], right["window_ms"], segment)
        if rel["status"] == "CONFIRMED":
            require(all(o["status"] != "UNVERIFIED" and identities[o["identity_id"]]["status"] == "CONFIRMED" for o in (left, right)),
                    "HOLD_IDENTITY_UNVERIFIED", "Confirmed relation requires confirmed identities and supported observations")
            confirmed_review(anchor.get("review"), "anchor semantic identity")
    if rel["status"] == "CONFIRMED":
        confirmed_review(rel.get("event_review"), "same-event relationship")
        require(rel.get("conflicts") == [], "HOLD_RELATION_CONFLICT", "Conflicted relation cannot be confirmed")
        for sid in segments:
            group = [a for a in anchors.values() if a["segment_id"] == sid]
            require(len(group) >= 2 and len({a["kind"] for a in group}) >= 2,
                    "HOLD_WEAK_ANCHOR", "Every confirmed segment needs two independent strong anchor kinds")
    links = rows(rel.get("observation_links", []), "link_id")
    if rel["status"] == "CONFIRMED":
        require(links, "HOLD_RELATION_REQUIRED", "Confirmed relation must bind exact observation pairs")
    seen_pairs = set()
    for link in links.values():
        left = observations.get(link.get("left_observation_id"))
        right = observations.get(link.get("right_observation_id"))
        segment = segments.get(link.get("segment_id"))
        require(left is not None and right is not None and segment is not None,
                "HOLD_DANGLING_REFERENCE", "Observation link must resolve both observations and its segment")
        pair = (left["observation_id"], right["observation_id"])
        require(pair not in seen_pairs, "HOLD_DUPLICATE_REFERENCE", "Duplicate observation pair")
        seen_pairs.add(pair)
        require(left["source_id"] == segment["left_source_id"] and right["source_id"] == segment["right_source_id"]
                and left["event_id"] == right["event_id"] and left["round_id"] == right["round_id"],
                "HOLD_EVENT_MISMATCH", "Observation link event/round/source mismatch")
        require(link.get("relationship") in {"SAME_EVENT", "SAME_SUBJECT_EVENT"},
                "HOLD_INVALID_RELATION", "Declare event linkage separately from subject identity")
        if link["relationship"] == "SAME_SUBJECT_EVENT":
            require(left["subject_id"] == right["subject_id"], "HOLD_IDENTITY_MISMATCH", "Same-subject link names different participants")
        _within_segment(left["window_ms"], right["window_ms"], segment)
        if rel["status"] == "CONFIRMED":
            require(all(o["status"] != "UNVERIFIED" and identities[o["identity_id"]]["status"] == "CONFIRMED"
                        for o in (left, right)), "HOLD_IDENTITY_UNVERIFIED", "Confirmed observation links need supported, identity-bound observations")
            confirmed_review(link.get("review"), "exact observation event linkage")


def _within_segment(left, right, segment):
    a, b = segment["left_window_ms"], segment["right_window_ms"]
    require(a[0] <= left[0] < left[1] <= a[1] and b[0] <= right[0] < right[1] <= b[1],
            "HOLD_RELATION_RANGE", "Observation is outside mapping segment")


def _mapped_overlap(left, right, segment):
    _within_segment(left, right, segment)
    a, b = segment["left_window_ms"], segment["right_window_ms"]
    # Integer cross multiplication avoids float rounding at uncertainty boundaries.
    scale, width, err = b[1] - b[0], a[1] - a[0], segment["error_ms"]
    lo, hi = b[0] * width + (left[0] - a[0]) * scale, b[0] * width + (left[1] - a[0]) * scale
    require(lo - err * width < right[1] * width and hi + err * width > right[0] * width,
            "HOLD_RELATION_TIME_CONFLICT", "Anchor timing contradicts its declared segment mapping")


def _validate_timing(timing, option, premises, source_id):
    require(isinstance(timing, dict), "HOLD_INVALID_CASE", "Timing must be an object")
    require(timing.get("source_id") == source_id, "HOLD_INFORMATION_LEAK", "Option timing must use the focal POV clock")
    values = {}
    for key in ("information_ms", "preparation_ms", "travel_or_effect_ms", "opportunity_end_ms"):
        values[key] = interval(timing.get(key), key)
    direct = references(timing.get("premise_ids"), premises, "timing premises", allow_empty=False)
    support = _premise_closure([p["premise_id"] for p in direct], premises)
    require(all(p["source_id"] == source_id for p in support),
            "HOLD_INVALID_SOURCE", "Timing arithmetic requires source-local intervals")
    # Bind every numeric quantity to a named premise; a list of unrelated facts is insufficient.
    for key, value in values.items():
        require(any(p.get("name") == key and p.get("interval_ms") == value for p in support),
                "HOLD_UNKNOWN_PREMISE", f"Timing quantity {key} lacks its exact supporting interval")
    info, prep, travel, end = (values[k] for k in ("information_ms", "preparation_ms", "travel_or_effect_ms", "opportunity_end_ms"))
    slack = [end[0] - info[1] - prep[1] - travel[1], end[1] - info[0] - prep[0] - travel[0]]
    require(timing.get("slack_ms") == slack, "HOLD_INVALID_TIME", "Conditional slack interval arithmetic is inconsistent")
    if option["feasibility"] == "TIME_IMPOSSIBLE":
        require(slack[1] < 0, "HOLD_OPTION_OVERCLAIM", "Impossible requires all supported bounds to miss the action-specific opportunity")
    if option["feasibility"] == "TIME_POSSIBLE":
        require(slack[0] >= 0, "HOLD_OPTION_OVERCLAIM", "Possible across bounds requires nonnegative minimum slack")
    nonempty(timing.get("opportunity_definition"), "action-specific opportunity definition")


def _validate_judgment(j, case, observations, information, premises, options, relations, image_map):
    require(j.get("dimension") in {"DECISION", "EXECUTION", "OUTCOME", "TRAINING"}, "HOLD_INVALID_CASE", "Separate decision, execution, outcome and training")
    require(j.get("kind") in KINDS and j.get("status") in CLAIM_STATUSES,
            "HOLD_INVALID_CASE", "Invalid judgment kind/status")
    nonempty(j.get("statement"), "judgment statement")
    nonempty(j.get("scope"), "judgment scope")
    require(j.get("strength") in {"SCOPED", "CONDITIONAL", "STRONG"}, "HOLD_INVALID_CASE", "Invalid judgment strength")
    support = references(j.get("observation_ids"), observations, "judgment observations", allow_empty=False)
    contrary = references(j.get("contrary_observation_ids", []), observations, "contrary observations")
    needed = references(j.get("premise_ids"), premises, "judgment premises")
    infos = references(j.get("information_ids"), information, "judgment information")
    candidates = references(j.get("option_ids"), options, "judgment alternatives")
    links = references(j.get("relation_ids"), relations, "judgment relations")
    # Option dependencies are transitive. Moving an unknown/future premise into an
    # option must not bypass the information or judgment gates.
    needed_by_id = {p["premise_id"]: p for p in needed}
    for candidate in candidates:
        candidate_ids = list(candidate["premise_ids"])
        if candidate.get("timing") is not None:
            candidate_ids.extend(candidate["timing"]["premise_ids"])
        for pid in candidate_ids:
            needed_by_id[pid] = premises[pid]
    needed = _premise_closure(list(needed_by_id), premises)
    if j["kind"] in {"TACTICAL_COMPARISON", "MISSED_SUPPORT", "REASONABLE_HOLD", "POSSIBLE_ROLE", "CONTRIBUTION", "TRAINING"}:
        require(j["status"] != "OBSERVED", "HOLD_INVALID_CASE", "Tactical or training interpretation cannot be OBSERVED")
    if j["status"] == "INFERRED":
        nonempty(j.get("alternative"), "plausible alternative explanation")
    blocked = []
    if j["status"] == "UNVERIFIED" or any(o["status"] == "UNVERIFIED" for o in support):
        blocked.append("UNVERIFIED_OBSERVATION")
    conditional_ids = j.get("conditional_premise_ids", [])
    references(conditional_ids, {p["premise_id"]: p for p in needed}, "conditional premises")
    if conditional_ids:
        require(j["strength"] == "CONDITIONAL", "HOLD_OPTION_OVERCLAIM", "Only explicitly conditional judgments may retain hypothetical premises")
        condition_text = nonempty(j.get("conditions"), "adjacent judgment conditions")
        require(condition_text in j["statement"], "HOLD_REPORT_MAPPING", "Conditional qualifications must remain in the published statement")
    if any(p["status"] == "CONFLICTED" or (p["status"] == "UNKNOWN" and p["premise_id"] not in conditional_ids) for p in needed):
        blocked.append("UNKNOWN_OR_CONFLICTED_PREMISE")
    if j["strength"] == "STRONG" and not REQUIRED_PREMISES.get(j["kind"], set()).issubset({p["name"] for p in needed}):
        blocked.append("MISSING_CRITICAL_PREMISE")
    if j["kind"] == "POSSIBLE_ROLE" and j["strength"] == "STRONG":
        blocked.append("POSSIBLE_ROLE_IS_NOT_ESTABLISHED_CONTRIBUTION")
    if j["kind"] in {"CONTRIBUTION", "REASONABLE_HOLD"} and j["strength"] == "STRONG" and any(o["kind"] == "POSSIBLE_ROLE" for o in support):
        blocked.append("POSSIBLE_ROLE_IS_NOT_ESTABLISHED_CONTRIBUTION")
    if j["kind"] in NATIVE_KINDS and j["status"] != "UNVERIFIED":
        require(all(e["sampling"] == "NATIVE" for o in support for e in image_map[o["observation_id"]]),
                "HOLD_NATIVE_EVIDENCE_REQUIRED", "Kind-enumerated mechanics cannot bypass native requirements with a boolean")
        native_points = {(o["source_id"], e["actual_source_ms"]) for o in support for e in image_map[o["observation_id"]]}
        require(len(native_points) >= 2, "HOLD_NATIVE_EVIDENCE_REQUIRED", "A single native frame cannot establish a temporal mechanic")
    if j["kind"] in {"AUDIBLE_CONTENT", "NO_CALLOUT"}:
        blocked.append("AUDIO_EVIDENCE_UNIMPLEMENTED")
    if j["kind"] == "NO_VISIBLE_EVENT":
        # Finite frame references alone do not prove absence between samples.
        blocked.append("CONTINUOUS_ABSENCE_COVERAGE_UNVERIFIED")
    if j["dimension"] == "DECISION":
        require(all(o["source_id"] == case["source_id"] and o["window_ms"][1] <= case["decision_ms"] + 1 for o in support + contrary),
                "HOLD_INFORMATION_LEAK", "Decision judgment cannot depend on future or replay observations")
        if any(i["status"] != "AVAILABLE" for i in infos):
            blocked.append("INFORMATION_UNAVAILABLE")
        if j["kind"] in {"MISSED_SUPPORT", "REASONABLE_HOLD", "TACTICAL_COMPARISON"} and (not infos or not candidates):
            blocked.append("INFORMATION_AND_OPTION_COMPARISON_REQUIRED")
        for premise in needed:
            require(premise["source_id"] == case["source_id"]
                    and premise["valid_window_ms"][0] <= case["decision_ms"] < premise["valid_window_ms"][1],
                    "HOLD_STALE_PREMISE", "Decision premise expired or belongs to another clock")
            require(all(observations[o]["source_id"] == case["source_id"]
                        and observations[o]["window_ms"][1] <= case["decision_ms"] + 1 for o in premise["observation_ids"]),
                    "HOLD_INFORMATION_LEAK", "Decision premise depends on future/replay information")
        for candidate in candidates:
            timing = candidate.get("timing")
            if timing is not None:
                require(timing["information_ms"][1] <= case["decision_ms"], "HOLD_INFORMATION_LEAK", "Option starts from information after the decision cutoff")
                require(any(i["status"] == "AVAILABLE" and i["available_ms"] == timing["information_ms"] for i in infos),
                        "HOLD_INFORMATION_LEAK", "Option information interval must bind actual player-channel availability")
        if any(o["kind"] == "OUTCOME" for o in support):
            blocked.append("OUTCOME_DOES_NOT_ESTABLISH_DECISION_QUALITY")
    if j["kind"] == "MISSED_SUPPORT" and j["strength"] == "STRONG":
        require(j["dimension"] == "DECISION", "HOLD_INVALID_CASE", "Missed-support attribution is an information-bound decision judgment")
        feasible = []
        for candidate in candidates:
            timing = candidate.get("timing")
            if timing is None or candidate["feasibility"] != "TIME_POSSIBLE":
                continue
            arrival = [sum(timing[k][i] for k in ("information_ms", "preparation_ms", "travel_or_effect_ms")) for i in (0, 1)]
            if any(p["name"] == "arrival_time" and p["status"] == "KNOWN" and p.get("interval_ms") == arrival for p in needed):
                feasible.append(candidate)
        if not feasible:
            blocked.append("SUPPORTED_SUPPORT_ARRIVAL_REQUIRED")
    effective = {o["observation_id"]: o for o in support + contrary}
    for premise in needed:
        effective.update((oid, observations[oid]) for oid in premise["observation_ids"])
    effective.update((i["observation_id"], observations[i["observation_id"]]) for i in infos)
    if j["status"] == "OBSERVED" and any(o["status"] != "OBSERVED" for o in effective.values()):
        blocked.append("INFERRED_SUPPORT_CANNOT_BECOME_OBSERVED")
    if len({o["source_id"] for o in effective.values()}) > 1:
        require(links and all(r["status"] == "CONFIRMED" for r in links), "HOLD_RELATION_REQUIRED", "Cross-source judgment requires confirmed event/identity relationships")
        graph = {oid: set() for oid in effective}
        for rel in links:
            for link in rel["observation_links"]:
                a, b = link["left_observation_id"], link["right_observation_id"]
                if a in graph and b in graph:
                    graph[a].add(b)
                    graph[b].add(a)
        reached, pending = set(), [next(iter(graph))]
        while pending:
            oid = pending.pop()
            if oid not in reached:
                reached.add(oid)
                pending.extend(graph[oid] - reached)
        require(reached == set(graph), "HOLD_RELATION_REQUIRED", "Exact supporting observations must form a connected confirmed event relation; range coverage is insufficient")
    if j.get("order") is not None:
        require(j["kind"] in NATIVE_KINDS, "HOLD_NATIVE_EVIDENCE_REQUIRED", "Explicit temporal ordering requires a native-timing judgment kind")
        order = j["order"]
        before = observations.get(order.get("before_observation_id"))
        after = observations.get(order.get("after_observation_id"))
        require(before in support and after in support and before != after, "HOLD_DANGLING_REFERENCE", "Ordering must bind two supporting observations")
        # Source-local uncertainty ranges are represented by the observation windows.
        if before["source_id"] == after["source_id"]:
            require(before["window_ms"][1] <= after["window_ms"][0], "HOLD_UNCERTAIN_ORDER", "Overlapping uncertainty intervals cannot establish order")
        else:
            proofs = []
            for rel in links:
                for segment in rel["segments"]:
                    if segment["left_source_id"] == before["source_id"] and segment["right_source_id"] == after["source_id"]:
                        a, b = segment["left_window_ms"], segment["right_window_ms"]
                        if not (a[0] <= before["window_ms"][0] < before["window_ms"][1] <= a[1]
                                and b[0] <= after["window_ms"][0] < after["window_ms"][1] <= b[1]):
                            continue
                        width, scale = a[1] - a[0], b[1] - b[0]
                        latest = (b[0] + segment["error_ms"]) * width + (before["window_ms"][1] - a[0]) * scale
                        proofs.append(latest <= after["window_ms"][0] * width)
                    elif segment["right_source_id"] == before["source_id"] and segment["left_source_id"] == after["source_id"]:
                        a, b = segment["left_window_ms"], segment["right_window_ms"]
                        if not (b[0] <= before["window_ms"][0] < before["window_ms"][1] <= b[1]
                                and a[0] <= after["window_ms"][0] < after["window_ms"][1] <= a[1]):
                            continue
                        width, scale = a[1] - a[0], b[1] - b[0]
                        earliest_after = (b[0] - segment["error_ms"]) * width + (after["window_ms"][0] - a[0]) * scale
                        proofs.append(before["window_ms"][1] * width <= earliest_after)
            require(proofs and all(proofs), "HOLD_UNCERTAIN_ORDER", "All applicable declared mappings must establish the order; do not select only a favorable bound")
    return {"status": "BLOCKED" if blocked else "SUPPORTED_WITHIN_SCOPE", "blocked_by": sorted(set(blocked)),
            "semantic_review": "REQUIRED"}


def union_duration(windows):
    total, end = 0, -1
    for start, stop in sorted(windows):
        total += max(0, stop - max(start, end))
        end = max(end, stop)
    return total
