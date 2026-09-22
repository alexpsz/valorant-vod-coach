"""Local case revisions and bounded evidence requests shared by CLI/API hosts.

No shell, media decoding, networking or semantic acceptance occurs in this module.
The surrounding runtime remains responsible for its whole-run POV/replay gate.
"""
from __future__ import annotations

import copy
from pathlib import Path

from .contracts import (AnalysisError, canonical_sha256, identifier, inside, integer,
    now, read_json, require, sha256, window, work_path, write_json)
from .decision_contracts import (CASE_SCHEMA, RUNTIME_SCHEMA, STOP_REASONS, nonempty,
    union_duration, validate_case)
from . import runtime

RECEIPT_CATEGORIES = ("cases", "requests", "results", "pages", "stops")
MAX_PAGE_BYTES = 32 * 1024 * 1024
MAX_PAGE_PIXELS = 40_000_000


def derived_id(base, suffix):
    """Keep public 80-character IDs usable as parents of deterministic IDs."""
    identifier(base)
    candidate = base + suffix
    if len(candidate) > 80:
        candidate = base[:32] + "." + canonical_sha256([base, suffix])[:32]
    return identifier(candidate)


def _registry_receipts(enabled):
    return [r for history in enabled["cases"].values() for r in history] + [
        r for category in RECEIPT_CATEGORIES[1:] for r in enabled[category]]


def _journal_check(state):
    """Detect omitted/rehashed receipts and interrupted saves, not hostile disk control.

    Independent exclusive checkpoints retain each committed registry prefix. A
    complete coordinated rewrite of every local anchor is outside this integrity
    model; these files are not cryptographic remote attestation.
    """
    directory = Path(state["run_path"]).parent / "decision-runtime"
    enabled = _enabled(state)
    files = sorted((directory / "journal").glob("*.json"))
    actual = {str(p.resolve()) for category in RECEIPT_CATEGORIES
              for p in (directory / category).glob("*.json")}
    if enabled is None:
        require(not files and not actual, "HOLD_DECISION_CHANGED", "Decision history cannot be removed from the run")
        return
    require(files, "HOLD_DECISION_CHANGED", "Decision registry has no committed checkpoint")
    previous, previous_registry, contexts = None, None, {}
    for ordinal, path in enumerate(files, 1):
        checkpoint = read_json(path)
        require(checkpoint.get("schema_version") == "valorant-decision-checkpoint.v1"
                and path.name == f"{ordinal:08d}.json" and checkpoint.get("sequence") == ordinal
                and checkpoint.get("run_id") == state["run_id"]
                and checkpoint.get("previous_sha256") == previous,
                "HOLD_DECISION_CHANGED", "Decision checkpoint chain is broken")
        current = checkpoint["registry"]
        for receipt in _registry_receipts(current):
            contexts.setdefault(receipt["path"], current)
        if previous_registry is not None:
            for cid, history in previous_registry["cases"].items():
                require(current["cases"].get(cid, [])[:len(history)] == history,
                        "HOLD_DECISION_CHANGED", "Case history cannot be deleted or rewritten")
            for category in RECEIPT_CATEGORIES[1:]:
                old = previous_registry[category]
                require(current[category][:len(old)] == old,
                        "HOLD_DECISION_CHANGED", "Decision receipts are append-only")
        previous, previous_registry = sha256(path), current
    require(previous_registry == enabled, "HOLD_DECISION_CHANGED", "Registry differs from its durable checkpoint; inspect interrupted operation")
    registered = [str(Path(r["path"]).resolve()) for r in _registry_receipts(enabled)]
    require(len(registered) == len(set(registered)) and set(registered) == actual,
            "HOLD_DECISION_CHANGED", "Decision receipt inventory is missing, duplicated or unregistered")
    return contexts


def _save_registry(state):
    directory = Path(state["run_path"]).parent / "decision-runtime/journal"
    files = sorted(directory.glob("*.json"))
    sequence = len(files) + 1
    write_json(directory / f"{sequence:08d}.json", {
        "schema_version": "valorant-decision-checkpoint.v1", "run_id": state["run_id"],
        "sequence": sequence, "previous_sha256": sha256(files[-1]) if files else None,
        "registry": copy.deepcopy(_enabled(state))}, exclusive=True)
    runtime._save(state)


def _root(project_root):
    return Path(project_root or runtime.DEFAULT_ROOT).resolve()


def _enabled(state):
    return state.get("decision_runtime")


def _enable(state):
    if "decision_runtime" not in state:
        state["decision_runtime"] = {"schema_version": RUNTIME_SCHEMA, "cases": {},
            "requests": [], "results": [], "pages": [], "stops": [], "enabled_at": now(),
            "acceptance": "NOT_ASSESSED"}
    return state["decision_runtime"]


def _packets(state):
    result = {}
    for receipt in state["packets"]:
        p = Path(receipt["path"])
        require(inside(p, Path(state["run_path"]).parent) and sha256(p) == receipt["sha256"],
                "HOLD_EVIDENCE_CHANGED", "Registered packet hash changed")
        result[receipt["packet_id"]] = read_json(p)
    return result


def _participants(state):
    handoff = read_json(state["handoff"]["path"])
    context = handoff["prepared_artifacts"]["match-context"]
    require(sha256(context["path"]) == context["sha256"], "HOLD_INVALID_HANDOFF", "Frozen participant context changed")
    return {p["participant_id"] for p in read_json(context["path"])["participants"]}


def _receipt(state, category, rid, record):
    identifier(rid)
    path = Path(state["run_path"]).parent / "decision-runtime" / category / (rid + ".json")
    record = {**copy.deepcopy(record), "run_id": state["run_id"], "created_at": now()}
    write_json(path, record, exclusive=True)
    return {"path": str(path), "sha256": sha256(path)}, record


def _read_receipt(state, receipt):
    p = Path(receipt["path"])
    require(inside(p, Path(state["run_path"]).parent / "decision-runtime") and sha256(p) == receipt["sha256"],
            "HOLD_DECISION_CHANGED", "Decision receipt is missing, changed or outside this run")
    record = read_json(p)
    require(record.get("run_id") == state["run_id"], "HOLD_INVALID_RUN", "Decision receipt belongs to another run")
    return record


def _check(run_path, root):
    checked = runtime.check_run(run_path, root, check_review_revisions=False)
    require(checked["status"] == "PASS", checked["status"], "; ".join(checked["errors"]))


def case_snapshot(state):
    """Pure, non-mutating snapshot for frozen judgments/review dependencies."""
    enabled = _enabled(state)
    if enabled is None:
        return {"schema_version": RUNTIME_SCHEMA, "status": "NOT_ENABLED", "cases": {}}
    cases = {cid: {"revision": history[-1]["revision"], "sha256": history[-1]["sha256"]}
             for cid, history in enabled["cases"].items()}
    snapshot = {"schema_version": RUNTIME_SCHEMA, "status": "ENABLED", "cases": cases}
    snapshot["sha256"] = canonical_sha256(snapshot)
    return snapshot


def freeze_cases(state):
    """Use inside freeze_pov's existing lock; never changes the phase itself."""
    validate_state(state, Path(state["project_root"]))
    return case_snapshot(state)


def validate_state(state, project_root=None):
    """Non-recursive hook for runtime.check_run. Raises AnalysisError on failure.

    Older states without a case registry remain unmodified and unaccepted. Case
    revisions are checked in their original phase so later replay does not erase
    a historical predecision declaration.
    """
    contexts = _journal_check(state)
    enabled = _enabled(state)
    if enabled is None:
        return {"status": "NOT_ENABLED", "coaching_acceptance": "NOT_ASSESSED"}
    require(enabled.get("schema_version") == RUNTIME_SCHEMA and enabled.get("acceptance") == "NOT_ASSESSED",
            "HOLD_INVALID_CASE", "Invalid decision runtime schema/acceptance")
    packets, participants = _packets(state), _participants(state)
    packet_hashes = {p["packet_id"]: p["sha256"] for p in state["packets"]}
    for cid, history in enabled["cases"].items():
        identifier(cid)
        require(isinstance(history, list) and history, "HOLD_INVALID_REVISION", "Case history is empty")
        previous, previous_case = None, None
        for revision, receipt in enumerate(history, 1):
            record = _read_receipt(state, receipt)
            case = record["case"]
            require(record.get("schema_version") == "valorant-decision-revision.v1",
                    "HOLD_INVALID_CASE", "Unsupported case revision receipt")
            require(receipt.get("revision") == revision and case["revision"] == revision and case["case_id"] == cid
                    and case.get("previous_revision_sha256") == previous,
                    "HOLD_INVALID_REVISION", "Case revision chain is broken")
            if previous_case is not None:
                require(all(case[k] == previous_case[k] for k in ("event_id", "round_id", "source_id", "subject_id", "decision_ms")),
                        "HOLD_EVENT_MISMATCH", "Historical case identity changed")
            require(record["created_phase"] in {"POV", "REPLAY"} and record.get("external_publication") is False,
                    "HOLD_INVALID_CASE", "Invalid case phase/publication")
            cited = _case_packet_ids(case)
            require(record["handoff_sha256"] == state["handoff"]["sha256"]
                    and record["packet_hashes"] == {k: packet_hashes[k] for k in cited}
                    and record["input_fingerprint"] == canonical_sha256(case),
                    "HOLD_DECISION_CHANGED", "Case dependency fingerprint changed")
            historical = {**state, "phase": record["created_phase"]}
            checked = validate_case(case, historical, packets, participants)
            require(checked == record["validation"], "HOLD_DECISION_CHANGED", "Case validation no longer matches its frozen revision")
            previous = receipt["sha256"]
            previous_case = case
    requests, results, pages = {}, {}, {}
    prior = []
    for receipt in enabled["requests"]:
        record = _read_receipt(state, receipt)
        context = contexts[receipt["path"]]
        bound = context["cases"].get(record["case_id"], [])
        require(bound and bound[-1]["sha256"] == record["case_sha256"],
                "HOLD_INVALID_REVISION", "Question must bind the latest case at its original commit")
        require(record["request_id"] not in requests, "HOLD_DUPLICATE_REFERENCE", "Duplicate request")
        expected = _prepare_request(state, record, prior, historical=True)
        _same_semantics(record, expected)
        requests[record["request_id"]] = record
        prior.append(record)
    for receipt in enabled["results"]:
        record = _read_receipt(state, receipt)
        require(record["result_id"] not in results, "HOLD_DUPLICATE_REFERENCE", "Duplicate result")
        results[record["result_id"]] = record
    prior_pages = []
    for receipt in enabled["pages"]:
        record = _read_receipt(state, receipt)
        require(record["page_id"] not in pages and record["request_id"] in requests,
                "HOLD_DANGLING_REFERENCE", "Page request or identity mismatch")
        subset = record["result_ids"]
        require(isinstance(subset, list) and subset and len(subset) == len(set(subset))
                and all(rid in results for rid in subset), "HOLD_DANGLING_REFERENCE", "Page result snapshot is invalid")
        request_count = record["request_count"]
        context = contexts[receipt["path"]]
        context_results = [_read_receipt(state, r) for r in context["results"]]
        require(subset == [r["result_id"] for r in context_results if r["status"] == "EXTRACTED" and r["request_id"] == record["request_id"]]
                and integer(request_count) and request_count == len(context["requests"]) and request_count > 0,
                "HOLD_PAGE_STALE", "Page must retain its complete original result and budget snapshot")
        expected = _build_page(state, record, [results[rid] for rid in subset], prior_pages, prior[:request_count])
        _same_semantics(record, expected)
        pages[record["page_id"]] = record
        prior_pages.append(record)
    for receipt in enabled["results"]:
        record = _read_receipt(state, receipt)
        available_pages = {_read_receipt(state, r)["page_id"]: _read_receipt(state, r)
                           for r in contexts[receipt["path"]]["pages"]}
        _same_semantics(record, _prepare_result(state, record, available_pages))
    for receipt in enabled["stops"]:
        record = _read_receipt(state, receipt)
        bound = contexts[receipt["path"]]["cases"].get(record["case_id"], [])
        require(bound and bound[-1]["sha256"] == record["case_sha256"],
                "HOLD_INVALID_REVISION", "Stop must bind the latest case at its original commit")
        _same_semantics(record, _prepare_stop(state, record, historical=True))
    # Stored receipts are immutable; recomputing the budget catches registry edits
    # that duplicate/rename requests but retain the same source-event identity.
    _budget([_read_receipt(state, r) for r in enabled["requests"]])
    return {"status": "PASS", "case_count": len(enabled["cases"]), "coaching_acceptance": "NOT_ASSESSED",
            "semantic_validation": "REQUIRES_CONTENT_REVIEW"}


def _same_semantics(record, expected):
    require(record == {**expected, "run_id": record["run_id"], "created_at": record["created_at"]},
            "HOLD_DECISION_CHANGED", "Receipt semantics do not match registered dependencies")


def _case_packet_ids(case):
    return {r["packet_id"] for item in case["observations"] + case["identities"] for r in item["evidence_refs"]}


def check_cases(run_path, project_root=None):
    root = _root(project_root)
    try:
        _check(run_path, root)
        state = runtime.load_run(run_path, root)
        result = validate_state(state, root)
        return {**result, "snapshot": case_snapshot(state)}
    except (AnalysisError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"status": getattr(exc, "code", "HOLD_INVALID_CASE"), "errors": [str(exc)],
                "coaching_acceptance": "NOT_ASSESSED"}


def submit_case(run_path, case, project_root=None, *, expected_run_sha256=None):
    root = _root(project_root)
    _check(run_path, root)
    with runtime._locked(run_path, root) as state:
        _expected_run(state, expected_run_sha256)
        require(state["phase"] in {"POV", "REPLAY"}, "HOLD_POV_FROZEN", "Frozen POV cannot be revised until the existing replay gate opens")
        validate_state(state, root)
        case = copy.deepcopy(case)
        registry = _enable(state)
        cid = identifier(case.get("case_id"), "case_id")
        history = registry["cases"].get(cid, [])
        require(case.get("revision") == len(history) + 1,
                "HOLD_INVALID_REVISION", "Submit the next consecutive revision; never overwrite")
        require(case.get("previous_revision_sha256") == (history[-1]["sha256"] if history else None),
                "HOLD_INVALID_REVISION", "New revision must bind the exact previous hash")
        if history:
            previous = _read_receipt(state, history[-1])["case"]
            require(all(case.get(k) == previous[k] for k in ("event_id", "round_id", "source_id", "subject_id", "decision_ms")),
                    "HOLD_EVENT_MISMATCH", "Revision cannot silently replace the case event/subject/cutoff")
        packets = _packets(state)
        validation = validate_case(case, state, packets, _participants(state))
        cited = {r["packet_id"] for o in case["observations"] for r in o["evidence_refs"]}
        cited.update(r["packet_id"] for i in case["identities"] for r in i["evidence_refs"])
        record = {"schema_version": "valorant-decision-revision.v1", "case": case, "validation": validation,
            "created_phase": state["phase"], "handoff_sha256": state["handoff"]["sha256"],
            "packet_hashes": {p["packet_id"]: p["sha256"] for p in state["packets"] if p["packet_id"] in cited},
            "input_fingerprint": canonical_sha256(case), "external_publication": False}
        receipt, record = _receipt(state, "cases", derived_id(cid, f".r{case['revision']}"), record)
        receipt.update({"case_id": cid, "revision": case["revision"]})
        registry["cases"].setdefault(cid, []).append(receipt)
        _save_registry(state)
        return {**record, "receipt": receipt, "snapshot": case_snapshot(state)}


def _latest_case(state, case_id):
    enabled = _enabled(state)
    history = enabled and enabled["cases"].get(case_id)
    require(history, "HOLD_DANGLING_REFERENCE", "Case is not registered")
    return _read_receipt(state, history[-1])["case"], history[-1]


def _physical_source(source):
    return canonical_sha256([str(Path(source["path"]).resolve()), source["fingerprint"]])


def _bound_revision(state, value, historical=False):
    if not historical:
        return _latest_case(state, value.get("case_id"))
    history = (_enabled(state) or {}).get("cases", {}).get(value.get("case_id"), [])
    revision = value.get("case_revision")
    require(integer(revision) and 0 < revision <= len(history), "HOLD_INVALID_REVISION", "Bound case revision is missing")
    receipt = history[revision - 1]
    require(receipt["sha256"] == value.get("case_sha256"), "HOLD_DECISION_CHANGED", "Bound case hash differs")
    return _read_receipt(state, receipt)["case"], receipt


def _event_keys(state, case):
    packets = _packets(state)
    sources = {s["source_id"]: s for s in state["sources"]}
    anchors = set()
    for obs in case["observations"]:
        for ref in obs["evidence_refs"]:
            frame = next(e for e in packets[ref["packet_id"]]["images"] if e["evidence_id"] == ref["evidence_id"])
            anchors.add(canonical_sha256([_physical_source(sources[frame["source_id"]]),
                                         frame["stream_index"], frame["actual_pts_ms"]]))
    # No caller event, round, case, packet or evidence label forms the physical key.
    identity = canonical_sha256([_physical_source(sources[case["source_id"]]), case["decision_ms"]])
    return identity, sorted(anchors)


def _budget(requests):
    native = [r for r in requests if r["sampling"] == "NATIVE" and r["modality"] == "VISUAL"]
    groups = []
    for request in native:
        merged, retained = [request], []
        for group in groups:
            if any(request["event_identity"] == old["event_identity"]
                   or set(request["event_anchor_keys"]) & set(old["event_anchor_keys"])
                   or (request["physical_source_key"] == old["physical_source_key"]
                       and max(request["window_ms"][0], old["window_ms"][0]) <= min(request["window_ms"][1], old["window_ms"][1]))
                   for old in group):
                merged += group
            else:
                retained.append(group)
        groups = retained + [merged]
    totals, all_sources = {}, {}
    for group in groups:
        sources = {}
        for request in group:
            sources.setdefault(request["physical_source_key"], []).append(request["window_ms"])
            all_sources.setdefault(request["physical_source_key"], []).append(request["window_ms"])
        duration = sum(union_duration(spans) for spans in sources.values())
        for request in group:
            totals[request["event_identity"]] = duration
    total = sum(union_duration(spans) for spans in all_sources.values())
    require(all(value <= 5000 for value in totals.values()), "HOLD_NATIVE_EVENT_BUDGET", "Native physical-event budget exceeds 5000 ms, including aliases and overlapping windows")
    require(total <= 30000, "HOLD_NATIVE_RUN_BUDGET", "Native whole-run budget exceeds 30000 ms")
    return {"total_ms": total, "events": totals, "event_limit_ms": 5000, "run_limit_ms": 30000,
            "accounting": "SOURCE_LOCAL_UNION_CROSS_SOURCE_SUM_CONSERVATIVE_EVENT_GROUPS"}


def _prepare_request(state, value, prior, historical=False):
    fields = ("request_id", "case_id", "event_id", "source_id", "window_ms", "modality", "sampling", "question", "purpose", "page_size")
    request = {k: copy.deepcopy(value.get(k)) for k in fields}
    identifier(request["request_id"], "request_id")
    case, case_receipt = _bound_revision(state, value, historical)
    require(request["event_id"] == case["event_id"], "HOLD_EVENT_MISMATCH", "Evidence request must retain case event")
    source = runtime._source(state, request["source_id"])
    phase = value.get("phase") if historical else state["phase"]
    require((source["role"] == "pov" and phase in {"POV", "REPLAY"})
            or (source["role"] == "replay" and phase == "REPLAY"),
            "HOLD_POV_REQUIRED", "Evidence requests obey whole-run freeze/open-replay gates")
    require(phase != "REPLAY" or state["phase"] == "REPLAY", "HOLD_POV_REQUIRED", "Replay request cannot precede replay access")
    window(request["window_ms"], source["duration_ms"])
    require(request["modality"] in {"VISUAL", "AUDIO"} and request["sampling"] in {"LOCATOR_ONLY", "DENSE", "NATIVE"},
            "HOLD_EVIDENCE_SCOPE", "Unsupported modality/sampling")
    nonempty(request["question"], "evidence question")
    require(request["purpose"] in {"VERIFY_OBSERVATION", "DISTINGUISH_EXPLANATIONS", "CLOSE_CONTEXT"},
            "HOLD_EVIDENCE_SCOPE", "Unsupported evidence purpose")
    observations = copy.deepcopy(value.get("observation_ids", []))
    require(isinstance(observations, list) and all(isinstance(o, str) for o in observations)
            and len(observations) == len(set(observations))
            and set(observations).issubset({o["observation_id"] for o in case["observations"]}),
            "HOLD_DANGLING_REFERENCE", "Request observation IDs must resolve")
    explanations = copy.deepcopy(value.get("explanation_ids", []))
    require(isinstance(explanations, list) and all(isinstance(e, str) and e.strip() for e in explanations)
            and len(explanations) == len(set(explanations)), "HOLD_EVIDENCE_SCOPE", "Invalid explanation candidates")
    if request["purpose"] == "DISTINGUISH_EXPLANATIONS":
        require(len(explanations) >= 2, "HOLD_EVIDENCE_SCOPE", "Distinguishing explanations requires two candidates")
    require(integer(request["page_size"]) and 1 <= request["page_size"] <= 120,
            "HOLD_PAGE_SIZE", "Evidence pages contain 1 to 120 images")
    event_identity, anchors = _event_keys(state, case)
    require(anchors, "HOLD_EVENT_IDENTITY_UNVERIFIED", "A question needs registered physical case anchors")
    request.update({"schema_version": "valorant-evidence-request.v1", "case_revision": case["revision"],
        "case_sha256": case_receipt["sha256"], "event_identity": event_identity, "event_anchor_keys": anchors,
        "physical_source_key": _physical_source(source), "observation_ids": observations, "explanation_ids": explanations,
        "status": "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED" if request["modality"] == "AUDIO" else "REQUESTED",
        "source_fingerprint": copy.deepcopy(source["fingerprint"]), "phase": phase,
        "media_execution": "NOT_STARTED", "source_media_upload": False})
    require(all(r["request_id"] != request["request_id"] for r in prior), "HOLD_OUTPUT_EXISTS", "Request ID already exists")
    budget = _budget(prior + [request])
    request["native_budget"] = {**budget, "event_ms": budget["events"].get(event_identity, 0)}
    return request


def _expected_run(state, expected_run_sha256):
    if expected_run_sha256 is not None:
        require(sha256(state["run_path"]) == expected_run_sha256, "HOLD_STALE_API_STEP", "Run changed since this exact API step was prepared")


def request_evidence(run_path, request, project_root=None, *, expected_run_sha256=None):
    root = _root(project_root)
    _check(run_path, root)
    with runtime._locked(run_path, root) as state:
        _expected_run(state, expected_run_sha256)
        validate_state(state, root)
        prior = [_read_receipt(state, r) for r in (_enabled(state) or {}).get("requests", [])]
        request = _prepare_request(state, request, prior)
        receipt, record = _receipt(state, "requests", request["request_id"], request)
        _enable(state)["requests"].append(receipt)
        _save_registry(state)
        return record


def _request(state, request_id):
    for receipt in (_enabled(state) or {}).get("requests", []):
        record = _read_receipt(state, receipt)
        if record["request_id"] == request_id:
            return record
    raise AnalysisError("HOLD_DANGLING_REFERENCE", "Evidence request is not registered")


def get_evidence_request(run_path, request_id, project_root=None):
    root = _root(project_root)
    _check(run_path, root)
    state = runtime.load_run(run_path, root)
    request = _request(state, request_id)
    results = [_read_receipt(state, r) for r in _enabled(state)["results"]]
    return {**request, "results": [r for r in results if r["request_id"] == request_id]}


def _prepare_result(state, value, pages):
    result = {k: copy.deepcopy(value.get(k)) for k in ("result_id", "request_id", "status", "reason")}
    identifier(result["result_id"], "result_id")
    request = _request(state, result["request_id"])
    require(result["status"] in {"EXTRACTED", "HOLD", "UNAVAILABLE", "VIEW_DECLARATION"},
            "HOLD_EVIDENCE_SCOPE", "Invalid evidence result status")
    nonempty(result["reason"], "result reason")
    result.update(schema_version="valorant-evidence-result.v1", request_sha256=canonical_sha256(request))
    if result["status"] == "EXTRACTED":
        require(request["status"] == "REQUESTED" and request["modality"] == "VISUAL",
                "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED", "Unsupported request cannot be claimed extracted")
        packets, ids = _packets(state), value.get("packet_ids")
        require(isinstance(ids, list) and ids and all(isinstance(pid, str) and pid in packets for pid in ids)
                and len(ids) == len(set(ids)), "HOLD_DANGLING_EVIDENCE", "Extracted result must bind registered packets")
        for pid in ids:
            packet = packets[pid]
            require(packet["source_id"] == request["source_id"]
                    and request["window_ms"][0] <= packet["window_ms"][0] < packet["window_ms"][1] <= request["window_ms"][1],
                    "HOLD_INVALID_SOURCE", "Result packet source/window exceeds request")
            require(all(e["sampling"] == request["sampling"] for e in packet["images"]),
                    "HOLD_EVIDENCE_SCOPE", "Result sampling differs from request")
        tool = value.get("tool_identity", {})
        nonempty(tool.get("name"), "result tool name")
        nonempty(tool.get("version"), "result tool version")
        require(integer(value.get("elapsed_ms")) and value["elapsed_ms"] >= 0,
                "HOLD_EVIDENCE_SCOPE", "Record elapsed milliseconds")
        spans = [packets[pid]["window_ms"] for pid in ids]
        result.update(packet_ids=copy.deepcopy(ids), tool_identity=copy.deepcopy(tool), elapsed_ms=value["elapsed_ms"],
            packet_hashes={r["packet_id"]: r["sha256"] for r in state["packets"] if r["packet_id"] in ids},
            requested_window_ms=request["window_ms"], registered_windows_ms=spans,
            window_coverage="REGISTERED_REQUEST_WINDOW" if union_duration(spans) == request["window_ms"][1] - request["window_ms"][0] else "PARTIAL_REGISTERED_WINDOW",
            viewed="NOT_DECLARED", readability="NOT_DECLARED")
    elif result["status"] == "VIEW_DECLARATION":
        page = pages.get(value.get("page_id"))
        require(page is not None and page["request_id"] == request["request_id"],
                "HOLD_DANGLING_REFERENCE", "View declaration must bind a delivered page")
        require(isinstance(value.get("viewed"), bool) and isinstance(value.get("readable"), bool),
                "HOLD_VIEW_DECLARATION_REQUIRED", "Record viewed and readable separately")
        require(not value["readable"] or value["viewed"], "HOLD_VIEW_DECLARATION_REQUIRED", "Unread media cannot be declared readable")
        nonempty(value.get("reviewer"), "actual viewer")
        result.update({k: value[k] for k in ("page_id", "viewed", "readable", "reviewer")})
        result["page_sha256"] = canonical_sha256(page)
    return result


def record_evidence_result(run_path, result, project_root=None):
    root = _root(project_root)
    _check(run_path, root)
    with runtime._locked(run_path, root) as state:
        validate_state(state, root)
        registry = _enabled(state)
        require(registry is not None, "HOLD_DANGLING_REFERENCE", "No registered question")
        pages = {_read_receipt(state, r)["page_id"]: _read_receipt(state, r) for r in registry["pages"]}
        result = _prepare_result(state, result, pages)
        require(all(_read_receipt(state, r)["result_id"] != result["result_id"] for r in registry["results"]),
                "HOLD_OUTPUT_EXISTS", "Result ID exists")
        receipt, record = _receipt(state, "results", result["result_id"], result)
        registry["results"].append(receipt)
        _save_registry(state)
        return record


def _frame_key(frame):
    return (frame["source_id"], frame["stream_index"], frame["actual_pts_ms"], frame["sha256"])


def _page_frames(state, results, request):
    require(results and all(r["status"] == "EXTRACTED" and r["request_id"] == request["request_id"] for r in results),
            "HOLD_EVIDENCE_REQUIRED", "Paging requires extracted results for this exact question")
    packet_ids = sorted({pid for result in results for pid in result["packet_ids"]})
    packets, distinct = _packets(state), {}
    for pid in packet_ids:
        for frame in packets[pid]["images"]:
            distinct.setdefault(_frame_key(frame), {**frame, "packet_id": pid})
    frames = sorted(distinct.values(), key=lambda e: (e["actual_pts_ms"], e["stream_index"], e["evidence_id"]))
    return frames, [g for pid in packet_ids for g in packets[pid].get("gaps", [])]


def _image_metadata(frame):
    frame = copy.deepcopy(frame)
    try:
        from PIL import Image
        with Image.open(frame["path"]) as image:
            frame["width"], frame["height"] = image.size
        frame["dimensions_status"] = "DECODED_HEADER"
    except (ImportError, OSError, ValueError):
        frame.update(width=None, height=None, dimensions_status="UNVERIFIED")
    frame["size_bytes"] = Path(frame["path"]).stat().st_size
    # Unknown dimensions consume a whole default pixel allowance. They can be
    # delivered as one metadata item without claiming visual readability.
    frame["pixel_budget_charge"] = frame["width"] * frame["height"] if frame["width"] else MAX_PAGE_PIXELS
    return frame


def _build_page(state, value, results, previous_pages, requests):
    original = _request(state, value.get("request_id"))
    require(original["modality"] == "VISUAL", "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED", "Image paging cannot deliver audio evidence")
    size, cursor = value.get("page_size", original["page_size"]), value.get("cursor", 0)
    require(integer(size) and 1 <= size <= min(120, original["page_size"])
            and integer(cursor) and cursor >= 0, "HOLD_PAGE_SIZE", "Invalid page size/cursor")
    max_bytes, max_pixels = value.get("max_bytes", MAX_PAGE_BYTES), value.get("max_pixels", MAX_PAGE_PIXELS)
    require(integer(max_bytes) and 0 < max_bytes <= MAX_PAGE_BYTES
            and integer(max_pixels) and 0 < max_pixels <= MAX_PAGE_PIXELS,
            "HOLD_PAGE_SIZE", "Page budgets must be positive and within hard limits")
    frames, gaps = _page_frames(state, results, original)
    snapshot = canonical_sha256(frames)
    if cursor:
        require(value.get("snapshot_sha256") == snapshot, "HOLD_PAGE_STALE", "Continuation must bind the exact prior page snapshot")
    require(cursor < len(frames), "HOLD_PAGE_CURSOR", "Cursor is outside actual evidence")
    selected, byte_count, pixel_count = [], 0, 0
    for item in frames[cursor:cursor + size]:
        frame = _image_metadata(item)
        if byte_count + frame["size_bytes"] > max_bytes or pixel_count + frame["pixel_budget_charge"] > max_pixels:
            require(selected, "HOLD_PAGE_ITEM_TOO_LARGE", "A frame exceeds this page budget; scope was not shortened")
            break
        selected.append(frame)
        byte_count += frame["size_bytes"]
        pixel_count += frame["pixel_budget_charge"]
    previous = next((p for p in reversed(previous_pages) if p["request_id"] == original["request_id"]), None)
    overlap = sorted(set(_frame_key(e) for e in selected) & set(_frame_key(e) for e in (previous or {}).get("images", [])))
    next_cursor = cursor + len(selected) if cursor + len(selected) < len(frames) else None
    return {"schema_version": "valorant-evidence-page.v1",
        "page_id": derived_id(original["request_id"], ".p" + str(len(previous_pages) + 1)),
        "request_id": original["request_id"], "request_sha256": canonical_sha256(original),
        "snapshot_sha256": snapshot, "result_ids": [r["result_id"] for r in results],
        "request_count": len(requests), "cursor": cursor, "next_cursor": next_cursor,
        "page_size": size, "image_count": len(selected), "total_image_count": len(frames),
        "max_bytes": max_bytes, "max_pixels": max_pixels, "size_bytes": byte_count, "pixel_count": pixel_count,
        "images": selected, "gaps": gaps,
        "pts_range_ms": [selected[0]["actual_pts_ms"], selected[-1]["actual_pts_ms"]],
        "source_range_ms": [selected[0]["actual_source_ms"], selected[-1]["actual_source_ms"]],
        "source_window_ms": original["window_ms"], "previous_page_id": previous["page_id"] if previous else None,
        "overlap_previous": bool(overlap), "overlap_frame_count": len(overlap),
        "delivery": "PATHS_AND_METADATA_RETURNED", "viewed": "NOT_DECLARED", "readability": "NOT_DECLARED",
        "native_budget": _budget(requests)}


def evidence_page(run_path, request, project_root=None):
    """Deliver a bounded actual-PTS page; extraction, delivery and viewing differ."""
    root = _root(project_root)
    _check(run_path, root)
    with runtime._locked(run_path, root) as state:
        validate_state(state, root)
        original = _request(state, request.get("request_id"))
        registry = _enabled(state)
        results = [_read_receipt(state, r) for r in registry["results"]]
        extracted = [r for r in results if r["request_id"] == original["request_id"] and r["status"] == "EXTRACTED"]
        pages = [_read_receipt(state, r) for r in registry["pages"]]
        requests = [_read_receipt(state, r) for r in registry["requests"]]
        record = _build_page(state, request, extracted, pages, requests)
        receipt, record = _receipt(state, "pages", record["page_id"], record)
        registry["pages"].append(receipt)
        _save_registry(state)
        return record


def _prepare_stop(state, value, historical=False):
    case, receipt = _bound_revision(state, value, historical)
    identifier(value.get("stop_id"), "stop_id")
    require(value.get("reason") in STOP_REASONS, "HOLD_STOP_REASON", "Invalid stopping reason")
    nonempty(value.get("explanation"), "stopping explanation and scope")
    require(isinstance(value.get("unresolved_dependencies"), list)
            and all(isinstance(x, str) and x.strip() for x in value["unresolved_dependencies"]),
            "HOLD_STOP_REASON", "Record remaining unknowns")
    return {"schema_version": "valorant-decision-stop.v1",
        **{k: copy.deepcopy(value[k]) for k in ("stop_id", "case_id", "reason", "explanation", "unresolved_dependencies")},
        "case_revision": case["revision"], "case_sha256": receipt["sha256"],
        "status": "STOPPED_WITHIN_RECORDED_SCOPE", "coaching_acceptance": "NOT_ASSESSED"}


def stop_case(run_path, request, project_root=None, *, expected_run_sha256=None):
    root = _root(project_root)
    _check(run_path, root)
    with runtime._locked(run_path, root) as state:
        _expected_run(state, expected_run_sha256)
        validate_state(state, root)
        record = _prepare_stop(state, request)
        saved, record = _receipt(state, "stops", request["stop_id"], record)
        _enabled(state)["stops"].append(saved)
        _save_registry(state)
        return record
