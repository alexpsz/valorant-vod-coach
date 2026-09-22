"""Common evidence runtime for coding harnesses and explicitly started API cases.

No network, model execution, source decoding, automatic tactical acceptance or
publication occurs here. The immutable preparation submission stays unchanged.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import json
import math
from importlib import import_module
from fractions import Fraction
from pathlib import Path
import uuid

from valorant_prep.handoff import validate_handoff
from . import contracts as contract_implementation
from .contracts import (AnalysisError, HARNESSES, PACKET_SCHEMA, RUN_SCHEMA, SCOPES,
    canonical_sha256, identifier, inside, integer, now, read_json, reference_id, require, sha256, stat_identity,
    validate_claims, window, work_path, write_json)

DEFAULT_ROOT = Path(__file__).resolve().parents[1]


def _root(project_root):
    return Path(project_root or DEFAULT_ROOT).resolve()


def _rule_files(root):
    skill = root / ".agents/skills/valorant-vod-coach"
    required = [root / "AGENTS.md", skill / "SKILL.md"]
    required += sorted((skill / "references").glob("*.md"))
    required += sorted((skill / "schemas").glob("*.json"))
    required += sorted((skill / "configs").glob("*.json"))
    required += sorted((skill / "scripts").glob("*.py"))
    required += [root / "docs/design/templates/agent-analysis-handoff.prompt.md"]
    require(all(p.is_file() for p in required), "HOLD_RULES_UNAVAILABLE", "Required harness rules are missing")
    records = [{"path": str(p.relative_to(root)), "sha256": sha256(p)} for p in required]
    # Bind the implementation actually imported by this process. Tests and
    # installed launchers may use a project data root separate from Python code;
    # requiring copies of these modules in that data root would be misleading.
    implementations = [("valorant_analysis.runtime", Path(__file__).resolve()),
                       ("valorant_analysis.contracts", Path(contract_implementation.__file__).resolve())]
    for module in ("decision_contracts", "decision_runtime", "decision_media", "harness_cli"):
        imported = import_module("valorant_analysis." + module)
        implementations.append((imported.__name__, Path(imported.__file__).resolve()))
    for name, path in implementations:
        require(path.is_file(), "HOLD_RULES_UNAVAILABLE", "Imported analysis implementation is unavailable")
        records.append({"module": name, "path": str(path), "sha256": sha256(path)})
    return records


def _scope(handoff, explicit):
    if explicit is not None:
        require(explicit in SCOPES, "HOLD_SCOPE", "Unsupported explicit analysis scope")
        return explicit
    requested = handoff.get("requested_output", "AUTO")
    mapping = {"AUTO": None, "PERSONAL": "daily-review", "TEAM": "team-tactical-review",
               "COMPLETE": "paired-complete-share"}
    if isinstance(requested, str) and requested in SCOPES:
        require(requested != "case-review", "HOLD_SCOPE", "Case review needs an explicit execution scope")
        return requested
    if isinstance(requested, str) and requested in mapping and mapping[requested]:
        return mapping[requested]
    return "paired-complete-share" if any(s["role"] == "replay" for s in handoff["sources"]) else "daily-review"


def start_run(handoff_path, project_root=None, *, mode="harness", harness="generic", scope=None,
              replay_exposed=False):
    root = _root(project_root)
    require(mode in {"harness", "api"}, "HOLD_MODE", "Execution mode must be harness or api")
    require(harness in HARNESSES, "HOLD_HARNESS", "Unsupported harness")
    require(isinstance(replay_exposed, bool), "HOLD_REPLAY_SCOPE", "Replay exposure must be explicitly boolean")
    path = work_path(handoff_path, root)
    checked = validate_handoff(path, root)
    require(checked["status"] == "PASS", "HOLD_INVALID_HANDOFF", "; ".join(checked["errors"]))
    handoff = checked["manifest"]
    submission = identifier(handoff["submission_id"], "submission_id")
    selected_scope = _scope(handoff, scope)
    require(selected_scope != "paired-complete-share" or any(s["role"] == "replay" for s in handoff["sources"]),
            "HOLD_SCOPE", "A paired complete review requires a replay source")
    run_id = "run-" + uuid.uuid4().hex
    directory = work_path(path.parent.parent.parent / "analysis" / submission / run_id, root, exists=False)
    directory.mkdir(parents=True, exist_ok=False)
    run_path = directory / "analysis-run.json"
    binding = {"schema_version": RUN_SCHEMA, "run_id": run_id, "created_at": now(),
        "project_root": str(root), "run_path": str(run_path), "execution_mode": mode,
        "harness": harness, "scope": selected_scope, "scope_explicit": scope is not None,
        "requested_output": copy.deepcopy(handoff.get("requested_output")),
        "handoff": {"path": str(path), "sha256": sha256(path), "submission_id": submission,
                    "revision": handoff["revision"]},
        "sources": copy.deepcopy(handoff["sources"]), "rules": _rule_files(root),
        "coaching_contract": "coaching-first.v2", "replay_previously_exposed": replay_exposed,
        "replay_judgment_provenance": "RECONSTRUCTION_WITH_PRIOR_EXPOSURE" if replay_exposed else "POV_FIRST_REQUIRED",
        "network_authorized": False, "source_media_upload": False, "external_publication": False,
        "preparation_gaps": copy.deepcopy(handoff["coverage_and_gaps"]),
        "acceptance": "NOT_ASSESSED"}
    write_json(directory / "run-binding.json", binding, exclusive=True)
    state = {**binding, "binding_sha256": sha256(directory / "run-binding.json"),
        "analysis_status": "STARTED_AWAITING_EVIDENCE", "phase": "POV", "packets": [],
        "pov_assessment": None, "content_reviews": [], "updated_at": now()}
    write_json(run_path, state, exclusive=True)
    return state


def load_run(run_path, project_root=None):
    root = _root(project_root)
    path = work_path(run_path, root)
    require(path.name == "analysis-run.json", "HOLD_INVALID_RUN", "Use the exact analysis-run.json path")
    state = read_json(path)
    require(isinstance(state, dict) and state.get("schema_version") == RUN_SCHEMA,
            "HOLD_INVALID_RUN", "Unsupported run schema")
    binding_path = path.parent / "run-binding.json"
    require(sha256(binding_path) == state.get("binding_sha256"), "HOLD_RUN_CHANGED", "Run binding has changed")
    binding = read_json(binding_path)
    require(all(state.get(k) == v for k, v in binding.items()), "HOLD_RUN_CHANGED", "Frozen run fields have changed")
    require(Path(state["project_root"]).resolve() == root and Path(state["run_path"]).resolve() == path,
            "HOLD_INVALID_RUN", "Run belongs to a different project/path")
    require(state.get("phase") in {"POV", "POV_FROZEN", "REPLAY"}
            and state.get("analysis_status") in {"STARTED_AWAITING_EVIDENCE", "EVIDENCE_REGISTERED", "CONTENT_REVIEW_RECORDED"},
            "HOLD_INVALID_RUN", "Unsupported execution state")
    handoff_path = work_path(state["handoff"]["path"], root)
    require(sha256(handoff_path) == state["handoff"]["sha256"], "HOLD_INVALID_HANDOFF", "Frozen handoff changed")
    checked = validate_handoff(handoff_path, root)
    require(checked["status"] == "PASS", "HOLD_INVALID_HANDOFF", "; ".join(checked["errors"]))
    require(state["sources"] == checked["manifest"]["sources"], "HOLD_RUN_CHANGED", "Run source bindings differ")
    require(state["rules"] == _rule_files(root), "HOLD_RULES_CHANGED", "Rules changed; start a new analysis run")
    frozen_path = path.parent / "pov-assessment.frozen.json"
    require(not frozen_path.exists() or state.get("pov_assessment") is not None,
            "HOLD_POV_ASSESSMENT_CHANGED", "Frozen POV history cannot be removed from the run")
    if state.get("pov_assessment"):
        receipt = state["pov_assessment"]
        p = work_path(receipt["path"], root)
        require(p == frozen_path and state["phase"] != "POV" and sha256(p) == receipt["sha256"],
                "HOLD_POV_ASSESSMENT_CHANGED", "Frozen POV assessment is missing or changed")
        frozen = read_json(p)
        initial = {entry["packet_id"]: entry["sha256"] for entry in state["packets"]
                   if entry.get("assessment_phase") == "INITIAL_POV"}
        require(frozen.get("schema_version") == "valorant-pov-assessment.v1"
                and frozen.get("run_id") == state["run_id"] and initial
                and frozen.get("packet_hashes") == initial,
                "HOLD_POV_ASSESSMENT_CHANGED", "Initial POV packets no longer match the frozen judgment")
        snapshot = frozen.get("decision_cases", {})
        for cid, expected in snapshot.get("cases", {}).items():
            history = state.get("decision_runtime", {}).get("cases", {}).get(cid, [])
            revision = expected.get("revision")
            require(integer(revision) and 0 < revision <= len(history)
                    and history[revision - 1].get("sha256") == expected.get("sha256"),
                    "HOLD_POV_ASSESSMENT_CHANGED", "Frozen decision-case revisions are missing or changed")
    if state["phase"] != "POV":
        require(state.get("pov_assessment") is not None, "HOLD_POV_REQUIRED", "Replay needs a frozen POV assessment")
    review_paths = [str(Path(r["path"]).resolve()) for r in state["content_reviews"]]
    require(len(review_paths) == len(set(review_paths)) and set(review_paths) == {
        str(p.resolve()) for p in (path.parent / "content-reviews").glob("*.json")},
        "HOLD_REVIEW_CHANGED", "Recorded content review history cannot be removed or duplicated")
    return state


@contextmanager
def _locked(run_path, root):
    path = work_path(run_path, root)
    lock = path.parent / ".analysis-writer.lock"
    try:
        file = lock.open("x", encoding="utf-8")
    except FileExistsError as exc:
        raise AnalysisError("HOLD_RUN_BUSY", "Another writer owns this run; a crashed writer lock needs inspection") from exc
    try:
        file.write(now())
        file.close()
        yield load_run(path, root)
    finally:
        file.close()
        lock.unlink(missing_ok=True)


def _save(state):
    state["updated_at"] = now()
    write_json(state["run_path"], state)


def _source(state, source_id):
    source = next((s for s in state["sources"] if s["source_id"] == source_id), None)
    require(source is not None, "HOLD_INVALID_SOURCE", "Source must belong to the frozen handoff")
    require(integer(source.get("duration_ms")) and source["duration_ms"] >= 0,
            "HOLD_SOURCE_DURATION", "Source duration is unavailable")
    return source


def _ledger_rows(path):
    if path.suffix.lower() == ".jsonl":
        require(path.stat().st_size <= 64 * 1024 * 1024, "HOLD_INVALID_ARTIFACT", "Ledger is oversized")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    value = read_json(path)
    return value if isinstance(value, list) else value.get("windows", value.get("rows", [value]))


def _probe_binding(request, source, root):
    """Explicitly bind legacy extractor IDs and stream choices to the prepared source."""
    aliases = {source["source_id"]}
    stream_index = request.get("video_stream_index")
    artifacts = []
    manifest_path = request.get("source_manifest_path")
    require(manifest_path, "HOLD_SOURCE_BINDING_REQUIRED", "Declare source_manifest_path to bind source clocks and identity")
    manifest, track = None, None
    if manifest_path:
        p = work_path(manifest_path, root)
        manifest = read_json(p)
        record = manifest.get("source", {})
        source_path = record.get("absolute_path", record.get("path", record.get("source_path", "")))
        require(Path(source_path).resolve() == Path(source["path"]).resolve(),
                "HOLD_INVALID_SOURCE", "Extraction manifest belongs to another source")
        recorded = record.get("fingerprint", record)
        require(all(recorded.get(k) == source["fingerprint"][k] for k in ("size_bytes", "mtime_ns")),
                "HOLD_SOURCE_CHANGED", "Extraction source stat identity differs")
        require(manifest.get("metadata_probe_status") == "PASS", "HOLD_INVALID_SOURCE", "Extraction probe was not accepted")
        require(integer(manifest.get("container", {}).get("start_ms"))
                and manifest["container"].get("duration_ms") == source["duration_ms"],
                "HOLD_SOURCE_CLOCK", "Probe must bind integer source origin and the frozen duration")
        aliases.add(manifest.get("source_id", record.get("source_id")))
        artifacts.append({"path": str(p), "sha256": sha256(p)})
    if request.get("track_map_path"):
        p = work_path(request["track_map_path"], root)
        track = read_json(p)
        require(track.get("status") == "PASS", "HOLD_STREAM", "Track map did not pass")
        if track.get("source_id"):
            require(track["source_id"] in aliases, "HOLD_INVALID_SOURCE", "Track map source differs")
        artifacts.append({"path": str(p), "sha256": sha256(p)})
    return aliases, stream_index, artifacts, manifest, track


def _producer_identity(row, sampling, manifest, track, root, allow_legacy=False):
    scripts = root / ".agents/skills/valorant-vod-coach/scripts"
    names = (["extract_dense_evidence.py", "extract_evidence.py"] if sampling == "DENSE"
             else ["extract_evidence.py"] if sampling == "NATIVE" else ["build_coarse_index.py"])
    files = [{"path": str(scripts / name), "sha256": sha256(scripts / name)} for name in names]
    identity = row.get("producer_identity")
    if not identity:
        require(allow_legacy is True, "HOLD_PRODUCER_IDENTITY_UNAVAILABLE",
                "Historical unstamped evidence requires explicit allow_legacy_evidence and UNVERIFIED dependent claims")
        return files, {}, "LEGACY_GENERATION_IDENTITY_UNAVAILABLE_CURRENT_PRODUCER_PINNED"
    require(isinstance(identity, dict) and identity.get("schema_version") == "valorant-media-producer-identity.v1"
            and identity.get("producer") == {"DENSE": "dense", "NATIVE": "native", "LOCATOR_ONLY": "coarse"}[sampling],
            "HOLD_PRODUCER_IDENTITY", "Unsupported media producer identity")
    script = identity.get("script", {})
    require(script.get("path") == str(Path(files[0]["path"]).relative_to(root)).replace("\\", "/")
            and script.get("sha256") == files[0]["sha256"],
            "HOLD_PRODUCER_CHANGED", "Generating code changed; regenerate dependent evidence")
    helpers = identity.get("helpers")
    require(isinstance(helpers, list) and helpers, "HOLD_PRODUCER_IDENTITY", "Producer helper identities are missing")
    for helper in helpers:
        relative = Path(helper["path"])
        p = (root / relative).resolve(strict=True)
        require(not relative.is_absolute() and inside(p, scripts) and p.suffix == ".py"
                and sha256(p) == helper.get("sha256"), "HOLD_PRODUCER_CHANGED", "Generating helper changed")
        files.append({"path": str(p), "sha256": helper["sha256"]})
    require(any(Path(h["path"]).name == "media_provenance.py" for h in helpers),
            "HOLD_PRODUCER_IDENTITY", "Producer provenance helper identity is required")
    require(identity.get("fingerprint_sha256") == canonical_sha256({k: v for k, v in identity.items() if k != "fingerprint_sha256"}),
            "HOLD_PRODUCER_IDENTITY", "Extraction identity digest disagrees")
    require(identity.get("source_manifest_sha256") == canonical_sha256(manifest),
            "HOLD_PRODUCER_IDENTITY", "Extraction must bind the declared source probe")
    if sampling != "LOCATOR_ONLY":
        require(track is not None and identity.get("track_map_sha256") == canonical_sha256(track),
                "HOLD_PRODUCER_IDENTITY", "Extraction must bind the declared track map")
    recorded = manifest["source"]
    source_fields = ("absolute_path", "size_bytes", "mtime_ns", "filesystem_device", "filesystem_inode")
    require(identity.get("source_fingerprint") == {k: recorded[k] for k in source_fields},
            "HOLD_PRODUCER_IDENTITY", "Producer source stat identity differs from its probe")
    config = identity.get("extraction_config", {})
    require(integer(config.get("video_stream_index")), "HOLD_PRODUCER_IDENTITY", "Producer stream choice must be explicit")
    if row.get("video_stream_index") is not None:
        require(config["video_stream_index"] == row["video_stream_index"], "HOLD_PRODUCER_IDENTITY", "Producer stream differs")
    if sampling == "DENSE":
        require(config.get("fps") == row.get("sampling", {}).get("fps"),
                "HOLD_PRODUCER_IDENTITY", "Dense sampling config differs")
    tools = identity.get("tools", {})
    require(isinstance(tools, dict) and set(tools) == {"ffmpeg", "ffprobe"},
            "HOLD_PRODUCER_IDENTITY", "Extraction requires both tool identities")
    for tool in tools.values():
        _check_tool_identity(tool)
    return files, copy.deepcopy(tools), "VERIFIED_GENERATION_IDENTITY"


def _check_tool_identity(tool):
    require(isinstance(tool, dict) and isinstance(tool.get("selected_path"), str)
            and tool["selected_path"] and not tool["selected_path"].startswith(("\\\\", "//"))
            and Path(tool["selected_path"]).is_absolute() and isinstance(tool.get("version_line"), str)
            and tool["version_line"].strip(), "HOLD_PRODUCER_IDENTITY", "Invalid local producer executable identity")
    require(stat_identity(tool["selected_path"]) == tool.get("file_fingerprint"),
            "HOLD_PRODUCER_CHANGED", "Media tool identity changed since extraction")


def _import_evidence(request, source, root, span):
    aliases, selected_stream, inputs, manifest, track = _probe_binding(request, source, root)
    origin = manifest["container"]["start_ms"]
    paths = request.get("ledger_paths", request.get("evidence_paths"))
    require(isinstance(paths, list) and paths and len(paths) <= 100,
            "HOLD_EVIDENCE_REQUIRED", "Declare at least one extracted evidence ledger")
    selected = request.get("evidence_ids")
    require(selected is None or (isinstance(selected, list) and all(isinstance(i, str) for i in selected)),
            "HOLD_INVALID_ID", "evidence_ids must be a list")
    images, seen, producer_files, tool_identities, provenance = [], set(), {}, {}, set()
    for declared in paths:
        ledger = work_path(declared, root)
        require(ledger.suffix.lower() in {".json", ".jsonl"}, "HOLD_INVALID_ARTIFACT", "Evidence input must be a JSON ledger")
        ledger_hash = sha256(ledger)
        inputs.append({"path": str(ledger), "sha256": ledger_hash})
        for ordinal, row in enumerate(_ledger_rows(ledger)):
            require(isinstance(row, dict) and row.get("source_id") in aliases,
                    "HOLD_INVALID_SOURCE", "Ledger source is not bound to this packet")
            require(row.get("schema_version") in {"valorant-vod-evidence-window.v1", "valorant-vod-coarse-index-row.v1"},
                    "HOLD_INVALID_ARTIFACT", "Unsupported extracted evidence ledger schema")
            if row.get("source_fingerprint"):
                recorded = row["source_fingerprint"]
                require(all(recorded.get(k) == source["fingerprint"][k] for k in ("size_bytes", "mtime_ns")),
                        "HOLD_SOURCE_CHANGED", "Ledger source fingerprint differs")
            else:
                require(request.get("source_manifest_path"), "HOLD_SOURCE_BINDING_REQUIRED",
                        "Legacy ledger needs its source_manifest_path")
            scope = row.get("evidence_scope")
            sampling = {"LOCATOR_ONLY": "LOCATOR_ONLY", "NATIVE_VISUAL_FRAMES": "NATIVE",
                        "DENSE_CAUSAL_VISUAL_FRAMES": "DENSE"}.get(scope)
            require(sampling is not None, "HOLD_EVIDENCE_SCOPE", "Unsupported ledger evidence scope")
            files, tools, basis = _producer_identity(row, sampling, manifest, track, root, request.get("allow_legacy_evidence", False))
            producer_files.update({p["path"]: p for p in files})
            tool_identities.update({t["selected_path"]: t for t in tools.values()})
            provenance.add(basis)
            if sampling == "DENSE":
                require(row.get("source_start_ms") == origin, "HOLD_SOURCE_CLOCK", "Dense ledger source origin differs")
            if sampling != "LOCATOR_ONLY":
                require(row.get("status", "PASS") == "PASS", "HOLD_EVIDENCE_INTEGRITY", "Extraction did not pass")
                integrity = row.get("coverage_integrity", {})
                expected_integrity = ("VERIFIED_COMPLETE_AGAINST_FFPROBE_PTS" if sampling == "NATIVE"
                                      else "VERIFIED_DENSE_SAMPLING_AGAINST_FFPROBE_PTS")
                require(isinstance(integrity, dict) and integrity.get("status") == expected_integrity,
                        "HOLD_EVIDENCE_INTEGRITY", "Frame coverage was not checked")
            assets = row.get("assets", [row.get("asset")])
            require(isinstance(assets, list), "HOLD_INVALID_ARTIFACT", "Ledger assets must be a list")
            for index, asset in enumerate(assets):
                require(isinstance(asset, dict), "HOLD_INVALID_ARTIFACT", "Invalid frame asset")
                timing = row.get("locator", {}) if sampling == "LOCATOR_ONLY" else asset
                actual = timing.get("actual_source_ms")
                pts = timing.get("actual_pts_ms")
                require(integer(actual) and integer(pts) and 0 <= actual < source["duration_ms"],
                        "HOLD_INVALID_TIME", "Frame must have source milliseconds and actual PTS")
                require(actual == pts - origin, "HOLD_SOURCE_CLOCK", "Frame source time differs from its actual PTS and source origin")
                if sampling == "DENSE" and basis == "VERIFIED_GENERATION_IDENTITY":
                    ticks, time_base = asset.get("actual_pts"), asset.get("time_base")
                    require(integer(ticks) and isinstance(time_base, str), "HOLD_SOURCE_CLOCK", "Dense frames require native integer PTS and time base")
                    scale = Fraction(time_base)
                    require(scale > 0, "HOLD_SOURCE_CLOCK", "Dense time base must be positive")
                    milliseconds = ticks * scale * 1000
                    rounded = math.floor(milliseconds + Fraction(1, 2)) if milliseconds >= 0 else math.ceil(milliseconds - Fraction(1, 2))
                    require(pts == rounded, "HOLD_SOURCE_CLOCK", "Dense millisecond PTS differs from native integer PTS")
                eid = asset.get("evidence_id") or "ev-" + ledger_hash[:12] + f"-{ordinal}-{index}"
                reference_id(eid, "evidence_id")
                if not span[0] <= actual < span[1] or (selected is not None and eid not in selected):
                    continue
                require(eid not in seen, "HOLD_INVALID_ID", "Duplicate evidence_id")
                seen.add(eid)
                producer_stream = row.get("producer_identity", {}).get("extraction_config", {}).get("video_stream_index")
                recorded_stream = asset.get("video_stream_index", row.get("video_stream_index", producer_stream))
                stream = recorded_stream if recorded_stream is not None else selected_stream
                require(integer(stream) and any(s.get("index") == stream and s.get("codec_type") == "video" for s in source["streams"]),
                        "HOLD_STREAM", "Each frame needs a confirmed explicit video stream")
                if recorded_stream is None:
                    # Legacy coarse/native tools explicitly use 0:v:0. A supplied
                    # label cannot relabel those frames as another video stream.
                    first_video = next(s["index"] for s in source["streams"] if s.get("codec_type") == "video")
                    require(stream == first_video, "HOLD_STREAM", "Legacy extractor frames came from the first video stream")
                if selected_stream is not None:
                    require(stream == selected_stream, "HOLD_STREAM", "Ledger and requested video stream differ")
                if producer_stream is not None:
                    require(stream == producer_stream, "HOLD_STREAM", "Frame and generating stream choices differ")
                asset_path = Path(asset.get("path", ""))
                asset_path = work_path(asset_path if asset_path.is_absolute() else ledger.parent / asset_path, root)
                require(asset_path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
                        and asset_path.is_file() and asset_path.stat().st_size <= 32 * 1024 * 1024,
                        "HOLD_INVALID_IMAGE", "Expected a bounded local image artifact")
                require(sha256(asset_path) == asset.get("sha256"), "HOLD_EVIDENCE_CHANGED", "Image hash differs from extraction ledger")
                if sampling == "NATIVE":
                    require(asset.get("native_resolution_verified") is True and asset.get("interpolated") is False,
                            "HOLD_NATIVE_EVIDENCE_REQUIRED", "Native evidence needs checked resolution and no interpolation")
                images.append({"evidence_id": eid, "source_id": source["source_id"], "stream_index": stream,
                    "actual_pts_ms": pts, "actual_source_ms": actual, "path": str(asset_path),
                    "sha256": asset["sha256"], "sampling": sampling, "ledger_path": str(ledger),
                    "ledger_sha256": ledger_hash, "event_id": row.get("event_id"), "round_id": row.get("round_id")})
    require(images, "HOLD_EVIDENCE_REQUIRED", "No checked frames fall within the declared packet window")
    require(len(images) <= 1200, "HOLD_PACKET_TOO_LARGE", "Use smaller batches, at most 1200 frames per packet")
    require(selected is None or set(selected) == seen, "HOLD_DANGLING_EVIDENCE", "Requested evidence IDs are absent or outside the window")
    return (sorted(images, key=lambda e: (e["actual_source_ms"], e["evidence_id"])), inputs,
            list(producer_files.values()), list(tool_identities.values()), sorted(provenance))


def create_packet(run_path, request, project_root=None):
    root = _root(project_root)
    require(isinstance(request, dict), "HOLD_INVALID_PACKET", "Packet request must be an object")
    with _locked(run_path, root) as state:
        pid = identifier(request.get("packet_id"), "packet_id")
        require(all(p["packet_id"] != pid for p in state["packets"]), "HOLD_OUTPUT_EXISTS", "Packet ID already registered")
        source = _source(state, request.get("source_id"))
        perspective = source["role"]
        require(perspective == "pov" or state["phase"] == "REPLAY", "HOLD_POV_REQUIRED",
                "Freeze the POV assessment and open replay before inspecting replay context")
        require(perspective != "pov" or state["phase"] in {"POV", "REPLAY"}, "HOLD_POV_FROZEN",
                "POV assessment is frozen; open replay before recording later reconstruction evidence")
        span = window(request.get("window_ms"), source["duration_ms"])
        images, inputs, producers, tools, provenance = _import_evidence(request, source, root, span)
        claims = copy.deepcopy(request.get("claims", []))
        validate_claims(claims, images, source["source_id"], source["duration_ms"], span)
        if any(p.startswith("LEGACY_") for p in provenance):
            require(all(c["status"] == "UNVERIFIED" for c in claims), "HOLD_LEGACY_EVIDENCE_UNVERIFIED",
                    "Claims depending on unstamped historical evidence must remain UNVERIFIED")
        gaps = request.get("gaps", [])
        require(isinstance(gaps, list), "HOLD_INVALID_PACKET", "gaps must be a list")
        gaps = copy.deepcopy(gaps)
        legacy = any(p.startswith("LEGACY_") for p in provenance)
        if legacy:
            gaps.append({"code": "LEGACY_GENERATION_IDENTITY_UNAVAILABLE", "claim_eligibility": "UNVERIFIED_ONLY",
                         "message": "Explicit historical import; producer generation identity cannot be reconstructed."})
        packet_path = Path(state["run_path"]).parent / "packets" / f"{pid}.json"
        packet = {"schema_version": PACKET_SCHEMA, "packet_id": pid, "packet_path": str(packet_path),
            "run_id": state["run_id"], "handoff_sha256": state["handoff"]["sha256"], "created_at": now(),
            "source": copy.deepcopy(source), "source_id": source["source_id"], "perspective": perspective,
            "window_ms": span, "window_convention": "START_INCLUSIVE_END_EXCLUSIVE",
            "images": images, "claims": claims, "inputs": inputs,
            "producer_files": producers, "tool_identities": tools, "generation_provenance": provenance,
            "claim_eligibility": "UNVERIFIED_ONLY" if legacy else "SUBJECT_TO_EVIDENCE_AND_CONTENT_REVIEW",
            "source_origin_ms": images[0]["actual_pts_ms"] - images[0]["actual_source_ms"],
            "material_gaps": copy.deepcopy(state["preparation_gaps"]), "gaps": copy.deepcopy(gaps),
            "information_scope": "PLAYER_AVAILABLE_ONLY" if perspective == "pov" else "REPLAY_WORLD_STATE_ONLY",
            "assessment_phase": ("POST_REPLAY_POV_RECONSTRUCTION" if perspective == "pov" and state["phase"] == "REPLAY"
                                 else "INITIAL_POV" if perspective == "pov" else "REPLAY_UPDATE"),
            "replay_judgment_provenance": state["replay_judgment_provenance"],
            "status": "EVIDENCE_REGISTERED_UNREVIEWED", "coaching_acceptance": "NOT_ASSESSED",
            "audio_evidence": "NOT_INCLUDED_USE_FROZEN_AUDIO_MANIFEST_AND_GAPS",
            "source_media_upload": False, "external_publication": False}
        # Recheck after reading the evidence, before publishing a reusable packet.
        load_run(run_path, root)
        _validate_packet(packet, state, root)
        write_json(packet_path, packet, exclusive=True)
        state["packets"].append({"packet_id": pid, "path": str(packet_path), "sha256": sha256(packet_path),
                                 "perspective": perspective, "assessment_phase": packet["assessment_phase"]})
        state["analysis_status"] = "EVIDENCE_REGISTERED"
        _save(state)
        return packet


def _validate_packet(packet, state, root):
    require(isinstance(packet, dict) and packet.get("schema_version") == PACKET_SCHEMA,
            "HOLD_INVALID_PACKET", "Unsupported packet schema")
    require(packet.get("run_id") == state["run_id"] and packet.get("handoff_sha256") == state["handoff"]["sha256"],
            "HOLD_INVALID_PACKET", "Packet belongs to another run or handoff")
    source = _source(state, packet.get("source_id"))
    require(packet.get("source") == source, "HOLD_INVALID_SOURCE", "Packet source changed")
    span = window(packet.get("window_ms"), source["duration_ms"])
    require(packet.get("window_convention") == "START_INCLUSIVE_END_EXCLUSIVE",
            "HOLD_INVALID_TIME", "Packet windows must use the recorded half-open convention")
    require(packet.get("perspective") == source["role"], "HOLD_REPLAY_SCOPE", "Packet perspective differs")
    require(source["role"] == "pov" or state["phase"] == "REPLAY", "HOLD_POV_REQUIRED", "Replay gate was not opened")
    require(packet.get("status") == "EVIDENCE_REGISTERED_UNREVIEWED" and packet.get("coaching_acceptance") == "NOT_ASSESSED",
            "HOLD_STATUS_PROMOTION", "Packet integrity cannot promote coaching acceptance")
    for item in packet.get("inputs", []):
        p = work_path(item["path"], root)
        require(sha256(p) == item["sha256"], "HOLD_EVIDENCE_CHANGED", "Packet input ledger changed")
    for item in packet.get("producer_files", []):
        p = Path(item["path"]).resolve(strict=True)
        require(inside(p, root / ".agents/skills/valorant-vod-coach/scripts") and sha256(p) == item["sha256"],
                "HOLD_PRODUCER_CHANGED", "Packet generating code changed")
    for tool in packet.get("tool_identities", []):
        _check_tool_identity(tool)
    images = packet.get("images")
    require(isinstance(images, list) and images, "HOLD_EVIDENCE_REQUIRED", "Packet has no evidence")
    ids = set()
    for image in images:
        reference_id(image.get("evidence_id"), "evidence_id")
        require(image["evidence_id"] not in ids, "HOLD_INVALID_ID", "Duplicate packet evidence")
        ids.add(image["evidence_id"])
        require(image.get("source_id") == source["source_id"] and integer(image.get("actual_pts_ms"))
                and integer(image.get("actual_source_ms")) and span[0] <= image["actual_source_ms"] < span[1],
                "HOLD_INVALID_TIME", "Frame source/time changed")
        require(integer(packet.get("source_origin_ms"))
                and image["actual_source_ms"] == image["actual_pts_ms"] - packet["source_origin_ms"],
                "HOLD_SOURCE_CLOCK", "Packet frame source clock disagrees")
        p = work_path(image["path"], root)
        require(sha256(p) == image["sha256"], "HOLD_EVIDENCE_CHANGED", "Packet image changed")
        require(image.get("sampling") in {"LOCATOR_ONLY", "DENSE", "NATIVE"}, "HOLD_EVIDENCE_SCOPE", "Invalid sampling tier")
    validate_claims(packet.get("claims"), images, source["source_id"], source["duration_ms"], span)
    if any(p.startswith("LEGACY_") for p in packet.get("generation_provenance", [])):
        require(all(c["status"] == "UNVERIFIED" for c in packet["claims"]), "HOLD_LEGACY_EVIDENCE_UNVERIFIED",
                "Historical generation identity remains unverified")
    return packet


def check_run(run_path, project_root=None, *, check_review_revisions=True):
    from .decision_runtime import case_snapshot, validate_state
    root = _root(project_root)
    try:
        state = load_run(run_path, root)
        ids = set()
        for entry in state["packets"]:
            require(entry["packet_id"] not in ids, "HOLD_INVALID_ID", "Duplicate packet registry entry")
            ids.add(entry["packet_id"])
            p = work_path(entry["path"], root)
            require(inside(p, Path(state["run_path"]).parent) and sha256(p) == entry["sha256"],
                    "HOLD_EVIDENCE_CHANGED", "Registered packet is missing or changed")
            packet = _validate_packet(read_json(p), state, root)
            require(packet["packet_id"] == entry["packet_id"] and packet["perspective"] == entry["perspective"]
                    and packet["assessment_phase"] == entry.get("assessment_phase"),
                    "HOLD_INVALID_PACKET", "Packet registry disagrees with its actual packet")
        decision_check = validate_state(state, root)
        for ordinal, receipt in enumerate(state["content_reviews"]):
            p = work_path(receipt["path"], root)
            require(inside(p, Path(state["run_path"]).parent) and sha256(p) == receipt["sha256"],
                    "HOLD_REVIEW_CHANGED", "Content review receipt changed")
            review = read_json(p)
            # Older reviews are historical revision records, not current acceptance.
            if check_review_revisions and ordinal == len(state["content_reviews"]) - 1:
                require(review.get("decision_cases", {"schema_version": "valorant-decision-runtime.v1", "status": "NOT_ENABLED", "cases": {}})
                        == case_snapshot(state), "HOLD_REVIEW_STALE", "Case revisions changed since the recorded content review")
                for artifact in review["artifacts"]:
                    target = work_path(artifact["path"], root)
                    require(sha256(target) == artifact["sha256"], "HOLD_REVIEW_STALE", "Reviewed report revision changed")
        return {"status": "PASS", "errors": [], "warnings": ["Integrity and references only; gameplay and complete delivery acceptance are NOT_ASSESSED."],
                "run_path": state["run_path"], "scope": state["scope"], "phase": state["phase"],
                "analysis_status": state["analysis_status"], "packet_count": len(state["packets"]),
                "decision_cases": decision_check,
                "coaching_acceptance": "NOT_ASSESSED", "external_publication": False}
    except (AnalysisError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"status": getattr(exc, "code", "HOLD_INVALID_RUN"), "errors": [str(exc)], "warnings": [],
                "coaching_acceptance": "NOT_ASSESSED", "external_publication": False}


def freeze_pov(run_path, assessment_path, project_root=None):
    from .decision_runtime import freeze_cases
    root = _root(project_root)
    checked = check_run(run_path, root)
    require(checked["status"] == "PASS", checked["status"], "; ".join(checked["errors"]))
    with _locked(run_path, root) as state:
        require(state["phase"] == "POV", "HOLD_POV_FROZEN", "POV assessment is already frozen")
        p = work_path(assessment_path, root)
        assessment = read_json(p)
        refs = assessment.get("packet_ids")
        expected = {e["packet_id"] for e in state["packets"] if e["perspective"] == "pov"}
        require(expected and isinstance(refs, list) and set(refs) == expected and len(refs) == len(expected),
                "HOLD_POV_REQUIRED", "Assessment must account for all registered POV packets")
        require(isinstance(assessment.get("judgment"), str) and assessment["judgment"].strip(),
                "HOLD_POV_REQUIRED", "Write the actual POV judgment before freezing")
        frozen = {"schema_version": "valorant-pov-assessment.v1", "run_id": state["run_id"],
            "frozen_at": now(), "packet_ids": refs, "judgment": assessment["judgment"],
            "details": copy.deepcopy(assessment.get("details", {})),
            "input_sha256": sha256(p), "packet_hashes": {e["packet_id"]: e["sha256"] for e in state["packets"]},
            "replay_previously_exposed": state["replay_previously_exposed"],
            "provenance": "RECONSTRUCTION_WITH_PRIOR_EXPOSURE" if state["replay_previously_exposed"] else "RECORDED_BEFORE_RUNTIME_REPLAY_ACCESS",
            "acceptance": "NOT_ASSESSED", "decision_cases": freeze_cases(state)}
        final = Path(state["run_path"]).parent / "pov-assessment.frozen.json"
        write_json(final, frozen, exclusive=True)
        state["pov_assessment"] = {"path": str(final), "sha256": sha256(final)}
        state["phase"] = "POV_FROZEN"
        _save(state)
        return frozen


def open_replay(run_path, project_root=None):
    root = _root(project_root)
    checked = check_run(run_path, root)
    require(checked["status"] == "PASS", checked["status"], "; ".join(checked["errors"]))
    with _locked(run_path, root) as state:
        require(state["phase"] in {"POV_FROZEN", "REPLAY"} and state["pov_assessment"],
                "HOLD_POV_REQUIRED", "Freeze POV judgment before replay access")
        require(any(s["role"] == "replay" for s in state["sources"]), "HOLD_REPLAY_UNAVAILABLE", "No prepared replay source")
        state["phase"] = "REPLAY"
        _save(state)
        return {"status": "REPLAY_CONTEXT_OPEN", "pov_assessment": state["pov_assessment"],
                "provenance": state["replay_judgment_provenance"]}


def record_content_review(run_path, review, project_root=None):
    from .decision_runtime import case_snapshot
    root = _root(project_root)
    checked = check_run(run_path, root, check_review_revisions=False)
    require(checked["status"] == "PASS", checked["status"], "; ".join(checked["errors"]))
    with _locked(run_path, root) as state:
        require(isinstance(review, dict), "HOLD_INVALID_REVIEW", "Review must be an object")
        reviewer = review.get("reviewer")
        require(isinstance(reviewer, str) and reviewer.strip(), "HOLD_INVALID_REVIEW", "Identify the actual author/agent/human reviewer")
        decisions = review.get("decisions", {})
        require(isinstance(decisions, dict), "HOLD_INVALID_REVIEW", "Content decisions must be an object")
        for dimension in ("factual_consistency", "tactical_validity", "teaching_usefulness"):
            value = decisions.get(dimension, {})
            require(isinstance(value, dict) and value.get("status") in {"PASS", "REVISE", "UNVERIFIED"}
                    and isinstance(value.get("findings"), str) and value["findings"].strip(),
                    "HOLD_INVALID_REVIEW", f"Record {dimension} decision and findings")
        paths = review.get("artifact_paths")
        snapshot = case_snapshot(state)
        if snapshot["status"] == "ENABLED":
            case_ids = review.get("checked_case_ids", [])
            require(isinstance(case_ids, list) and all(isinstance(c, str) for c in case_ids)
                    and len(case_ids) == len(set(case_ids)) and set(case_ids) == set(snapshot["cases"]),
                    "HOLD_INVALID_REVIEW", "Review must account for each registered decision case, including unresolved cases")
        require(isinstance(paths, list) and paths, "HOLD_INVALID_REVIEW", "Review must bind actual report artifacts")
        artifacts = []
        for declared in paths:
            p = work_path(declared, root)
            require(inside(p, Path(state["run_path"]).parent) and p.is_file()
                    and p.suffix.lower() in {".md", ".txt", ".html", ".json", ".pdf", ".docx"}
                    and 0 < p.stat().st_size <= 64 * 1024 * 1024,
                    "HOLD_INVALID_REVIEW", "Review artifacts must be nonempty outputs of this run")
            artifacts.append({"path": str(p), "sha256": sha256(p)})
        receipt = {"schema_version": "valorant-content-review.v1", "run_id": state["run_id"],
            "created_at": now(), "reviewer": reviewer, "decisions": copy.deepcopy(decisions), "decision_cases": snapshot,
            "artifacts": artifacts, "checked_case_ids": copy.deepcopy(review.get("checked_case_ids", [])),
            "unresolved_dependencies": copy.deepcopy(review.get("unresolved_dependencies", [])),
            "status": "CONTENT_REVIEW_RECORDED", "acceptance": "NOT_ASSESSED",
            "limitation": "A recorded review is not automatic semantic certification or complete-package acceptance."}
        p = Path(state["run_path"]).parent / "content-reviews" / ("review-" + uuid.uuid4().hex + ".json")
        write_json(p, receipt, exclusive=True)
        state["content_reviews"].append({"path": str(p), "sha256": sha256(p)})
        state["analysis_status"] = "CONTENT_REVIEW_RECORDED"
        _save(state)
        return receipt
