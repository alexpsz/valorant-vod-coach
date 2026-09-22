"""Execute one registered visual question with the existing local extractors.

The question ledger owns causal-window budgets. This adapter owns a durable
execution attempt; packets and page receipts keep extraction separate from review.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import time

from valorant_prep.contracts import PrepError
from .contracts import (AnalysisError, canonical_sha256, identifier, inside, integer,
                        now, read_json, require, sha256, write_json)
from .runtime import _root, check_run, create_packet, load_run


def _source_stat(source):
    stat = Path(source["path"]).stat()
    return {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "filesystem_device": stat.st_dev, "filesystem_inode": stat.st_ino}


def _bound_case(state, question):
    """Use the request's registered revision, including its round identity."""
    history = state["decision_runtime"]["cases"][question["case_id"]]
    receipt = next((r for r in history if r["sha256"] == question["case_sha256"]), None)
    require(receipt is not None and sha256(receipt["path"]) == receipt["sha256"],
            "HOLD_DECISION_CHANGED", "The requested case revision is unavailable")
    return read_json(receipt["path"])["case"]


def _run_stage(root, script, arguments, output, tools):
    """Retain the checked-in command's specific HOLD instead of a generic wrapper."""
    from .case_api import _media_command
    try:
        return _media_command(root, script, arguments, output, tools)
    except PrepError as exc:
        log = Path(output) / (script + ".stdout.log")
        try:
            code = read_json(log).get("status")
        except (AnalysisError, OSError, ValueError):
            code = None
        if isinstance(code, str) and code.startswith("HOLD_"):
            raise AnalysisError(code, "Checked-in media command held; inspect its local logs") from exc
        raise


def execute_evidence(run_path, request_id, project_root=None, *, video_stream_index,
                     sampling_fps=4, tools=None):
    """Local-only execution. An interrupted attempt is held, never replayed blindly."""
    from .decision_runtime import get_evidence_request, record_evidence_result

    root = _root(project_root)
    identifier(request_id, "request_id")
    checked = check_run(run_path, root, check_review_revisions=False)
    require(checked["status"] == "PASS", checked["status"], "; ".join(checked["errors"]))
    state = load_run(run_path, root)
    record = get_evidence_request(run_path, request_id, root)
    question = record.get("request", record)
    require(question.get("modality") == "VISUAL", "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED",
            "This extractor does not establish calibrated audio evidence")
    require(question.get("status") == "REQUESTED", "HOLD_REQUEST_NOT_EXECUTABLE",
            "Only a pending visual evidence request can be executed")
    source = next(s for s in state["sources"] if s["source_id"] == question["source_id"])
    require(not inside(Path(source["path"]).resolve(), root), "HOLD_SOURCE_PATH",
            "Recordings must remain outside the project repository")
    before = _source_stat(source)
    require(all(before[k] == source["fingerprint"].get(k) for k in ("size_bytes", "mtime_ns")),
            "HOLD_SOURCE_CHANGED", "The frozen source stat changed")
    case = _bound_case(state, question)
    videos = [s for s in source["streams"] if s.get("codec_type") == "video"]
    require(integer(video_stream_index) and any(s.get("index") == video_stream_index for s in videos),
            "HOLD_VIDEO_STREAM_REQUIRED", "Select an actual video stream from the frozen source")
    tier = question["sampling"]
    require(tier in {"DENSE", "NATIVE"}, "HOLD_NAVIGATION_INDEX_REQUIRED",
            "Use build_coarse_index.py for global navigation; this command executes bounded questions")
    require(integer(sampling_fps) and sampling_fps in (4, 8), "HOLD_SAMPLING_RATE", "Dense sampling is 4 or 8 FPS")
    start, end = question["window_ms"]
    require(end - start <= (5000 if tier == "NATIVE" else 180000), "HOLD_WINDOW_BUDGET",
            "Split dense questions beyond the extractor's 180-second limit; native windows are at most 5 seconds")
    # The existing native extractor explicitly uses 0:v:0. Do not claim it can
    # address a different track merely by adding an ignored request field.
    if tier == "NATIVE":
        require(videos and video_stream_index == videos[0]["index"], "HOLD_NATIVE_STREAM_UNSUPPORTED",
                "The native extractor currently supports the first probed video stream only")
    execution_identity = {"request_id": request_id, "case_sha256": question["case_sha256"],
                          "video_stream_index": video_stream_index, "sampling": tier,
                          "sampling_fps": sampling_fps if tier == "DENSE" else None,
                          "source_id": source["source_id"], "source_stat": before,
                          "window_ms": [start, end], "round_id": case["round_id"],
                          "explicit_tools": {k: str(Path(v).resolve()) for k, v in sorted((tools or {}).items())}}
    folder = Path(state["run_path"]).parent / "decision-media" / request_id
    require(inside(folder.resolve(), Path(state["run_path"]).parent.resolve()), "HOLD_OUTPUT_PATH",
            "Decision-media output must remain in this run")
    folder.mkdir(parents=True, exist_ok=True)
    attempt_path = folder / "execution.json"
    lock_path = folder / ".execution.lock"
    try:
        handle = lock_path.open("x", encoding="utf-8")
    except FileExistsError as exc:
        raise AnalysisError("HOLD_MEDIA_EXECUTION_BUSY", "An existing writer or interrupted execution needs inspection") from exc
    try:
        if attempt_path.exists():
            previous = read_json(attempt_path)
            require(previous.get("state") == "COMPLETED", "HOLD_MEDIA_OUTCOME_UNKNOWN",
                    "An existing attempt must be inspected; create a deliberate new request to retry")
            require(previous.get("execution_identity") == execution_identity,
                    "HOLD_MEDIA_ATTEMPT_CHANGED", "A completed attempt cannot be reused with changed execution inputs")
            result = previous.get("result")
            require(result in record.get("results", []), "HOLD_MEDIA_ATTEMPT_CHANGED",
                    "The completed attempt result must match its registered receipt")
            return result
        require(not any(p != lock_path for p in folder.iterdir()), "HOLD_MEDIA_OUTCOME_UNKNOWN",
                "Unregistered attempt files need inspection; an absent execution receipt is not permission to retry")
        attempt = {"request_id": request_id, "state": "IN_FLIGHT", "started_at": now(),
                   "execution_identity": execution_identity,
                   "video_stream_index": video_stream_index, "sampling_fps": sampling_fps if tier == "DENSE" else None,
                   "source_id": source["source_id"], "window_ms": [start, end], "network_used": False}
        write_json(attempt_path, attempt, exclusive=True)
        started = time.monotonic()
        short_id = canonical_sha256(request_id)[:24]
        result = {"result_id": "extract-" + short_id, "request_id": request_id,
                  "status": "HOLD", "packet_ids": [], "reason": "Extraction did not complete",
                  "tool_identity": {"name": "decision_media", "version": "1"}, "elapsed_ms": 0}
        try:
            media = folder / "media"
            _run_stage(root, "probe_media.py", ["--source", source["path"], "--output-dir", str(media)], media, tools)
            manifest_path, tracks_path = media / "source-manifest.json", media / "track-map.json"
            manifest, tracks = read_json(manifest_path), read_json(tracks_path)
            actual_streams = [(s.get("backend_track_id"), s.get("type")) for s in tracks.get("tracks", [])]
            declared_streams = [(s.get("index"), s.get("codec_type")) for s in source["streams"]]
            require(tracks.get("status") == "PASS" and sorted(actual_streams) == sorted(declared_streams),
                    "HOLD_SOURCE_STREAMS_CHANGED", "The complete probed stream inventory must match the frozen source")
            if tier == "NATIVE":
                first_video = next((index for index, kind in actual_streams if kind == "video"), None)
                require(first_video == video_stream_index, "HOLD_NATIVE_STREAM_UNSUPPORTED",
                        "The native extractor uses the actual first video stream only")
            request = {"schema_version": "valorant-vod-evidence-request.v1" if tier == "NATIVE" else "valorant-vod-dense-evidence-request.v1",
                       "source_id": manifest["source"]["source_id"], "video_stream_index": video_stream_index,
                       "include_audio": False, "events": [{"event_id": question["event_id"],
                       "round_id": case["round_id"], "window_start_ms": start, "window_end_ms": end,
                       "reason": question["question"]}]}
            if tier == "DENSE":
                request.update(sampling_fps=sampling_fps, image_format="jpeg", max_width=1280,
                               max_frames=((end - start) * sampling_fps + 999) // 1000)
            request_path = folder / "extractor-request.json"
            write_json(request_path, request, exclusive=True)
            script = "extract_evidence.py" if tier == "NATIVE" else "extract_dense_evidence.py"
            _run_stage(root, script, ["--source-manifest", str(manifest_path), "--track-map", str(tracks_path),
                           "--request", str(request_path), "--output-dir", str(media)], media, tools)
            ledger = media / ("event-windows.jsonl" if tier == "NATIVE" else "dense-event-windows.jsonl")
            packet = create_packet(run_path, {"packet_id": "question-" + short_id,
                "source_id": source["source_id"], "window_ms": [start, end],
                "source_manifest_path": str(manifest_path), "track_map_path": str(tracks_path),
                "video_stream_index": video_stream_index, "ledger_paths": [str(ledger)],
                "gaps": ["Extracted visual evidence has not yet been delivered or reviewed.",
                         "Audio evidence is not supplied by this extraction."]}, root)
            result.update(status="EXTRACTED", packet_ids=[packet["packet_id"]],
                          reason="Source-timed frames registered; use evidence-page and an actual view declaration")
        except subprocess.TimeoutExpired as exc:
            attempt.update(state="OUTCOME_UNKNOWN", finished_at=now(),
                           reason="A media command timed out; inspect derivatives before a deliberate new request")
            write_json(attempt_path, attempt)
            raise AnalysisError("HOLD_MEDIA_OUTCOME_UNKNOWN", attempt["reason"]) from exc
        except (AnalysisError, PrepError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            result["reason"] = getattr(exc, "code", "HOLD_MEDIA_STAGE") + ": inspect the local execution logs"
        require(_source_stat(source) == before, "HOLD_SOURCE_CHANGED", "Source stat changed during media execution")
        result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        saved = record_evidence_result(run_path, result, root)
        attempt.update(state="COMPLETED", finished_at=now(), result=saved)
        write_json(attempt_path, attempt)
        return saved
    finally:
        handle.close()
        lock_path.unlink(missing_ok=True)
