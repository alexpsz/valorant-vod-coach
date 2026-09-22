#!/usr/bin/env python3
"""Bounded local 4/8 FPS causal evidence, shared by manual and API harnesses.

One native frame is selected in each half-open sampling bucket. Source PTS are
never synthesized. An independent ffprobe frame population must agree exactly
with FFmpeg's selected integer PTS before any ledger is published. This is
causal visual coverage, not native-frame mechanics or audio evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping, Sequence

import capability_gate
import extract_evidence as native
import media_provenance

SCHEMA_REQUEST = "valorant-vod-dense-evidence-request.v1"
SCHEMA_WINDOW = native.SCHEMA_WINDOW
SCHEMA_RESULT = native.SCHEMA_RESULT
TOOL_VERSION = "1.0.0"
STATUS_HOLD_EXTRACTION = "HOLD_DENSE_EVIDENCE_EXTRACTION"
COVERAGE_PASS = "VERIFIED_DENSE_SAMPLING_AGAINST_FFPROBE_PTS"
MAX_EVENT_WINDOW_MS = 180_000
MAX_TOTAL_WINDOW_MS = 600_000
MAX_EVENTS = 12
MAX_FRAMES = 4800
MAX_REFERENCE_FRAMES = 100_000
PTS_RE = re.compile(r"\bn:\s*\d+\s+pts:\s*([+-]?\d+)\s+pts_time:")
TIME_BASE_RE = re.compile(r"config in time_base:\s*(\d+/\d+)")
WINDOWS_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)
EvidenceError = native.EvidenceError


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def _stat_identity(source: Path) -> dict[str, int]:
    stat = source.stat()
    return {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "filesystem_device": stat.st_dev, "filesystem_inode": stat.st_ino}


def _source_matches(source: Path, record: Mapping[str, Any]) -> bool:
    current = _stat_identity(source)
    return all(record.get(key) == value for key, value in current.items())


def _ms(value_seconds: Fraction) -> int:
    scaled = value_seconds * 1000
    return math.floor(scaled + Fraction(1, 2)) if scaled >= 0 else math.ceil(scaled - Fraction(1, 2))


def _seconds(value_ms: int) -> str:
    return format(value_ms / 1000, ".3f")


def _hold(status: str, detail: str) -> dict[str, Any]:
    return {"schema_version": SCHEMA_RESULT, "status": status,
            "output_written": False, "detail": detail}


def validate_request(request: Mapping[str, Any], source_id: str,
                     duration_ms: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if request.get("schema_version") != SCHEMA_REQUEST or request.get("source_id") != source_id:
        raise EvidenceError("Dense request schema/source_id does not match")
    if request.get("include_audio", False) is not False:
        raise EvidenceError(native.STATUS_HOLD_AUDIO)
    fps = request.get("sampling_fps")
    if not _integer(fps) or fps not in (4, 8):
        raise EvidenceError("sampling_fps must explicitly be 4 or 8")
    stream = request.get("video_stream_index")
    if not _integer(stream) or stream < 0:
        raise EvidenceError("video_stream_index must be an explicit nonnegative integer")
    max_frames = request.get("max_frames", MAX_FRAMES)
    if not _integer(max_frames) or not 1 <= max_frames <= MAX_FRAMES:
        raise EvidenceError(f"max_frames must be between 1 and {MAX_FRAMES}")
    width = request.get("max_width", 1280)
    if width is not None and (not _integer(width) or not 320 <= width <= 7680):
        raise EvidenceError("max_width must be null (native) or an integer between 320 and 7680")
    image_format = request.get("image_format", "jpeg")
    quality = request.get("jpeg_quality", 2)
    if image_format not in ("jpeg", "png"):
        raise EvidenceError("image_format must be jpeg or png")
    if not _integer(quality) or not 2 <= quality <= 31:
        raise EvidenceError("jpeg_quality must be between 2 and 31")
    raw_events = request.get("events")
    if not isinstance(raw_events, list) or not 1 <= len(raw_events) <= MAX_EVENTS:
        raise EvidenceError(f"Request needs 1..{MAX_EVENTS} explicit events")
    events, ids, total_ms, frames = [], set(), 0, 0
    for raw in raw_events:
        if not isinstance(raw, Mapping):
            raise EvidenceError("Each event must be an object")
        event_id = raw.get("event_id")
        if (not isinstance(event_id, str) or not native.EVENT_ID_PATTERN.fullmatch(event_id)
                or event_id.endswith(".") or WINDOWS_RESERVED.match(event_id)):
            raise EvidenceError("event_id must be a safe, non-reserved ASCII filename")
        if event_id.casefold() in ids:
            raise EvidenceError("Event ids must be unique, including on case-insensitive filesystems")
        ids.add(event_id.casefold())
        start, end = raw.get("window_start_ms"), raw.get("window_end_ms")
        if not _integer(start) or not _integer(end) or not 0 <= start < end <= duration_ms:
            raise EvidenceError(f"{event_id}: invalid source-time bounds")
        if end - start > MAX_EVENT_WINDOW_MS:
            raise EvidenceError(f"{event_id}: dense window exceeds {MAX_EVENT_WINDOW_MS} ms")
        total_ms += end - start
        frames += math.ceil(Fraction((end - start) * fps, 1000))
        events.append({key: raw.get(key) for key in (
            "event_id", "round_id", "window_start_ms", "window_end_ms", "reason")})
    if total_ms > MAX_TOTAL_WINDOW_MS or frames > max_frames:
        raise EvidenceError(f"Dense request exceeds total duration/frame budget: {total_ms} ms, {frames} frames; "
                            "narrow the request explicitly (sampling is never silently reduced)")
    return events, {"fps": fps, "video_stream_index": stream, "max_frames": max_frames,
                    "max_width": width, "image_format": image_format, "jpeg_quality": quality,
                    "requested_frame_count": frames, "total_window_ms": total_ms,
                    "sampling_method": "FIRST_SOURCE_FRAME_PER_HALF_OPEN_GRID_BUCKET"}


def _selected_track(track_map: Mapping[str, Any], index: int) -> dict[str, Any]:
    if track_map.get("selected_backend") != "ffprobe":
        raise EvidenceError("Dense extraction requires an ffprobe track map with explicit stream indices")
    tracks = track_map.get("tracks")
    if not isinstance(tracks, list):
        raise EvidenceError("Track map has no enumerated streams")
    matches = [t for t in tracks if isinstance(t, dict) and t.get("backend_track_id") == index]
    if len(matches) != 1 or matches[0].get("type") != "video" or matches[0].get("track_id") != f"ffprobe:{index}":
        raise EvidenceError("Selected video_stream_index does not resolve uniquely to a video track")
    track = matches[0]
    video = track.get("video", {})
    if not all(_integer(video.get(k)) and video[k] > 0 for k in ("width", "height")):
        raise EvidenceError("Selected video track has no usable source dimensions")
    try:
        time_base = Fraction(track["time_base"])
        if time_base <= 0:
            raise ValueError("nonpositive")
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise EvidenceError("Selected video track needs a positive rational time_base") from exc
    return track


def _run(command: list[str], timeout: int, label: str) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, shell=False, check=False, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EvidenceError(f"{label} failed: {exc}") from exc
    if result.returncode:
        raise EvidenceError(f"{label} failed ({result.returncode}): " +
                            result.stderr.decode("utf-8", errors="replace")[-2000:])
    return result


def reference_pts(ffprobe: str, source: Path, stream: int, start_ms: int,
                  end_ms: int, time_base: Fraction, timeout: int) -> list[int]:
    # Seek may land at an earlier keyframe. A two-second tail lets reordered
    # frames flush, then exact integer PTS filtering establishes [start, end).
    result = _run([ffprobe, "-v", "error", "-select_streams", str(stream),
                   "-read_intervals", f"{_seconds(start_ms)}%{_seconds(end_ms + 2000)}",
                   "-show_frames", "-show_entries", "frame=pts,best_effort_timestamp",
                   "-of", "json", str(source)], timeout, "ffprobe independent frame reference")
    try:
        frames = json.loads(result.stdout).get("frames")
        if not isinstance(frames, list) or len(frames) > MAX_REFERENCE_FRAMES:
            raise ValueError("Missing or excessive frame population")
        pts = []
        for frame in frames:
            raw = frame.get("pts")
            best = frame.get("best_effort_timestamp")
            if not _integer(raw) or (_integer(best) and raw != best):
                raise ValueError("Missing/ambiguous original presentation timestamp")
            if Fraction(start_ms, 1000) <= raw * time_base < Fraction(end_ms, 1000):
                pts.append(raw)
        if not pts or any(b <= a for a, b in zip(pts, pts[1:])):
            raise ValueError("Reference PTS missing or non-monotonic")
        return pts
    except (ValueError, AttributeError, TypeError) as exc:
        raise EvidenceError(f"Invalid ffprobe PTS reference: {exc}") from exc


def select_reference(pts: Sequence[int], time_base: Fraction, start_ms: int,
                     end_ms: int, fps: int) -> list[tuple[int, int]]:
    """Pure rational reference: return (bucket index, original integer PTS)."""
    buckets: dict[int, int] = {}
    for timestamp in pts:
        offset = timestamp * time_base - Fraction(start_ms, 1000)
        if 0 <= offset < Fraction(end_ms - start_ms, 1000):
            buckets.setdefault(math.floor(offset * fps), timestamp)
    count = math.ceil(Fraction((end_ms - start_ms) * fps, 1000))
    missing = set(range(count)) - buckets.keys()
    if missing:
        raise EvidenceError(f"Source has no frame in {len(missing)} requested sampling buckets "
                            f"(first missing bucket {min(missing)}); no duplicate/interpolated frames allowed")
    return sorted(buckets.items())


def _extract_window(ffmpeg: str, source: Path, event_dir: Path, *, stream: int,
                    source_start_ms: int, start_ms: int, end_ms: int,
                    time_base: Fraction, config: Mapping[str, Any], timeout: int) -> list[int]:
    seek_ms = max(source_start_ms, start_ms - 2000)
    begin = math.ceil(Fraction(start_ms, 1000) / time_base)
    end = math.ceil(Fraction(end_ms, 1000) / time_base)
    # PTS integer arithmetic drives the selection; showinfo remains before any
    # resizing and does not depend on limited-precision pts_time log strings.
    def bucket(variable: str) -> str:
        return (f"floor((({variable}*{time_base.numerator}*1000-"
                f"{start_ms}*{time_base.denominator})*{config['fps']})/"
                f"(1000*{time_base.denominator})+0.000000001)")
    selection = f"isnan(prev_selected_pts)+gt({bucket('pts')}\\,{bucket('prev_selected_pts')})"
    filters = [f"trim=start_pts={begin}:end_pts={end}", f"select={selection}", "showinfo"]
    if config["max_width"] is not None:
        filters.append(f"scale=w=min(iw\\,{config['max_width']}):h=-2")
    extension = "jpg" if config["image_format"] == "jpeg" else "png"
    command = [ffmpeg, "-hide_banner", "-loglevel", "info", "-nostdin", "-copyts",
               "-ss", _seconds(seek_ms - source_start_ms),
               "-t", _seconds(end_ms - seek_ms + 2000), "-noautorotate", "-i", str(source),
               "-map", f"0:{stream}", "-an", "-sn", "-dn", "-vf", ",".join(filters),
               "-fps_mode", "passthrough", "-threads", "1"]
    if extension == "jpg":
        command += ["-c:v", "mjpeg", "-q:v", str(config["jpeg_quality"]), "-pix_fmt", "yuvj444p"]
    else:
        command += ["-c:v", "png", "-compression_level", "6"]
    command += ["-n", str(event_dir / f"frame-%06d.{extension}")]
    result = _run(command, timeout, "FFmpeg dense sampling")
    observed, observed_bases = [], set()
    for line in result.stderr.decode("utf-8", errors="replace").splitlines():
        if "showinfo" not in line:
            continue
        base_match = TIME_BASE_RE.search(line)
        if base_match:
            observed_bases.add(Fraction(base_match.group(1)))
        pts_match = PTS_RE.search(line)
        if pts_match:
            observed.append(int(pts_match.group(1)))
    if observed_bases != {time_base}:
        raise EvidenceError("FFmpeg input time_base differs from the selected source track")
    return observed


def _dimensions(path: Path, image_format: str) -> tuple[int, int]:
    if image_format == "png":
        return native._png_dimensions(path)
    # Read JPEG SOF without adding a decoder dependency to the media adapter.
    with path.open("rb") as stream:
        if stream.read(2) != b"\xff\xd8":
            raise EvidenceError("Invalid JPEG SOI")
        while True:
            marker = stream.read(1)
            if not marker:
                raise EvidenceError("JPEG has no size marker")
            if marker != b"\xff":
                raise EvidenceError("Malformed JPEG marker")
            while marker == b"\xff":
                marker = stream.read(1)
            if not marker or marker in (b"\xda", b"\xd9"):
                raise EvidenceError("JPEG has no SOF before image scan")
            size_bytes = stream.read(2)
            if len(size_bytes) != 2:
                raise EvidenceError("Truncated JPEG segment")
            size = struct.unpack(">H", size_bytes)[0]
            if size < 2:
                raise EvidenceError("Invalid JPEG segment length")
            if marker[0] in (0xC0, 0xC1, 0xC2):
                header = stream.read(5)
                if len(header) != 5:
                    raise EvidenceError("Truncated JPEG SOF")
                height, width = struct.unpack(">HH", header[1:])
                return width, height
            stream.seek(size - 2, 1)


def extract_dense_evidence(source_manifest_path: str | os.PathLike[str],
                           track_map_path: str | os.PathLike[str],
                           request_path: str | os.PathLike[str],
                           output_dir: str | os.PathLike[str], *,
                           project_root: str | os.PathLike[str] | None = None,
                           ffmpeg_path: str | None = None, ffprobe_path: str | None = None,
                           timeout_seconds: int = 600) -> dict[str, Any]:
    if not _integer(timeout_seconds) or not 1 <= timeout_seconds <= 3600:
        return _hold(native.STATUS_HOLD_REQUEST, "timeout_seconds must be 1..3600 per subprocess")
    root = Path(project_root or capability_gate.default_project_root()).resolve()
    try:
        manifest = native._load_json(Path(source_manifest_path))
        track_map = native._load_json(Path(track_map_path))
        request = native._load_json(Path(request_path))
        if (manifest.get("schema_version") != "valorant-vod-source-manifest.v1"
                or track_map.get("schema_version") != "valorant-vod-track-map.v1"
                or manifest.get("metadata_probe_status") != "PASS" or track_map.get("status") != "PASS"):
            raise EvidenceError("Accepted source manifest and track map are required")
        record, container = manifest.get("source"), manifest.get("container")
        if not isinstance(record, Mapping) or not isinstance(container, Mapping):
            raise EvidenceError("Manifest needs source and container objects")
        source_id = record.get("source_id")
        duration, origin = container.get("duration_ms"), container.get("start_ms")
        if not isinstance(source_id, str) or not _integer(duration) or duration <= 0 or not _integer(origin):
            raise EvidenceError("Manifest needs source_id and integer source timing")
        if track_map.get("source_id") != source_id:
            raise EvidenceError("Track-map source_id mismatch")
        absolute_path = record.get("absolute_path")
        if not isinstance(absolute_path, str) or not Path(absolute_path).is_absolute():
            raise EvidenceError("Source path must be absolute")
        source = Path(absolute_path).resolve(strict=True)
        if not source.is_file() or native._path_is_within(source, root):
            raise EvidenceError("Immutable source must be a regular file outside the project")
        if not _source_matches(source, record):
            raise EvidenceError("Source fingerprint does not match manifest size/mtime/device/inode")
        events, config = validate_request(request, source_id, duration)
        track = _selected_track(track_map, config["video_stream_index"])
        time_base = Fraction(track["time_base"])
        output = Path(output_dir).resolve(strict=False)
        if (not capability_gate.is_within_run_root(output, root)
                or native._path_is_within(source, output)):
            raise EvidenceError("Derivatives must remain in project work/vod-runs, separate from source")
    except (EvidenceError, OSError, ValueError, TypeError) as exc:
        return _hold(native.STATUS_HOLD_AUDIO if str(exc) == native.STATUS_HOLD_AUDIO
                     else native.STATUS_HOLD_REQUEST, str(exc))
    runtime = capability_gate.discover_runtime(project_root=root, ffmpeg_path=ffmpeg_path,
                                               ffprobe_path=ffprobe_path)
    if runtime.get("status") != "PASS":
        return _hold(native.STATUS_HOLD_RUNTIME, "FFmpeg and ffprobe must both pass local runtime discovery")
    tools = {name: {key: runtime.get("tools", {}).get(name, {}).get(key)
                    for key in ("selected_path", "version_line")} for name in ("ffmpeg", "ffprobe")}
    if any(not value["selected_path"] or not value["version_line"] for value in tools.values()):
        return _hold(native.STATUS_HOLD_RUNTIME, "Runtime paths and version identities are required")
    try:
        producer_identity = media_provenance.build_identity(
            producer="dense", script_path=Path(__file__),
            helper_paths=[Path(capability_gate.__file__), Path(native.__file__), Path(media_provenance.__file__)],
            manifest=manifest, track_map=track_map, runtime=runtime, request=request,
            extraction_config={**config, "events": events, "source_start_ms": origin})
        tools = producer_identity["tools"]
    except (OSError, ValueError) as exc:
        return _hold(native.STATUS_HOLD_RUNTIME, f"Cannot establish media producer identity: {exc}")
    fingerprint = {key: record[key] for key in ("absolute_path", "size_bytes", "mtime_ns",
                                               "filesystem_device", "filesystem_inode")}
    identity = {"tool_version": TOOL_VERSION, "script_sha256": native._sha256(Path(__file__)),
                "shared_native_helper_sha256": native._sha256(Path(native.__file__)),
                "request_sha256": _digest(request), "track_map_sha256": _digest(track_map),
                "source_manifest_sha256": _digest(manifest), "source_fingerprint": fingerprint,
                "tools": tools, "configuration": config}
    identity["fingerprint_sha256"] = _digest(identity)
    evidence_dir, ledger = output / "evidence-dense", output / "dense-event-windows.jsonl"
    lock = output / ".dense-extraction.lock"
    if any(os.path.lexists(path) for path in (evidence_dir, ledger, lock)):
        return _hold(native.STATUS_HOLD_OUTPUT, "Dense output/lock already exists; use a new run directory")
    staging = None
    lock_owned = published = ledger_owned = False
    try:
        output.mkdir(parents=True, exist_ok=True)
        if not capability_gate.is_within_run_root(output, root):
            raise EvidenceError("Resolved output escaped work/vod-runs")
        with lock.open("x", encoding="utf-8") as handle:
            lock_owned = True
            handle.write(identity["fingerprint_sha256"])
        staging = Path(tempfile.mkdtemp(prefix=".dense-", dir=output))
        before = _stat_identity(source)
        if not _source_matches(source, record):
            raise EvidenceError("Source changed before decoding")
        rows = []
        source_width, source_height = track["video"]["width"], track["video"]["height"]
        for event in events:
            event_dir = staging / event["event_id"]
            event_dir.mkdir()
            start, end = origin + event["window_start_ms"], origin + event["window_end_ms"]
            reference = reference_pts(tools["ffprobe"]["selected_path"], source,
                                      config["video_stream_index"], start, end, time_base, timeout_seconds)
            selected = select_reference(reference, time_base, start, end, config["fps"])
            actual = _extract_window(tools["ffmpeg"]["selected_path"], source, event_dir,
                                     stream=config["video_stream_index"], source_start_ms=origin,
                                     start_ms=start, end_ms=end, time_base=time_base,
                                     config=config, timeout=timeout_seconds)
            files = sorted(event_dir.iterdir())
            if actual != [pts for _, pts in selected] or len(files) != len(selected):
                raise EvidenceError(f"{event['event_id']}: exact reference/extraction PTS or file-count mismatch; "
                                    f"reference_count={len(selected)}, extracted_count={len(actual)}, files={len(files)}, "
                                    f"reference_bounds={selected[:1]}..{selected[-1:]}, "
                                    f"extracted_bounds={actual[:1]}..{actual[-1:]}")
            assets = []
            for path, (bucket, pts) in zip(files, selected):
                width, height = _dimensions(path, config["image_format"])
                expected_width = min(source_width, config["max_width"] or source_width)
                if config["max_width"] is None:
                    size_ok = (width, height) == (source_width, source_height)
                else:
                    size_ok = width == expected_width and abs(height - source_height * width / source_width) <= 2
                if not size_ok:
                    raise EvidenceError("Extracted dimensions disagree with configured source/resize bounds")
                assets.append({"evidence_id": f"{source_id}:{event['event_id']}:dense:{bucket:06d}",
                               "path": f"evidence-dense/{event['event_id']}/{path.name}",
                               "sha256": native._sha256(path), "size_bytes": path.stat().st_size,
                               "format": config["image_format"], "video_stream_index": config["video_stream_index"],
                               "actual_pts": pts, "time_base": str(time_base),
                               "actual_pts_ms": _ms(pts * time_base),
                               "actual_source_ms": _ms(pts * time_base) - origin,
                               "requested_source_ms": event["window_start_ms"] + bucket * (1000 // config["fps"]),
                               "width": width, "height": height,
                               "source_width": source_width, "source_height": source_height,
                               "resized": (width, height) != (source_width, source_height),
                               "lossy": config["image_format"] == "jpeg",
                               "jpeg_quality": config["jpeg_quality"] if config["image_format"] == "jpeg" else None,
                               "interpolated": False})
            rows.append({"schema_version": SCHEMA_WINDOW, "status": "PASS", "source_id": source_id,
                         "vod_id": source_id, "event_id": event["event_id"], "round_id": event["round_id"],
                         "round_ref": event["round_id"], "reason": event["reason"],
                         "video_stream_index": config["video_stream_index"], "source_start_ms": origin,
                         "source_fingerprint": fingerprint, "extraction_identity": identity,
                         "producer_identity": producer_identity,
                         "sampling": {"fps": config["fps"], "method": config["sampling_method"],
                                      "window_convention": "START_INCLUSIVE_END_EXCLUSIVE"},
                         "requested_window_ms": {"start": event["window_start_ms"], "end": event["window_end_ms"]},
                         "actual_pts": {"first_ms": assets[0]["actual_pts_ms"],
                                        "last_ms": assets[-1]["actual_pts_ms"], "frame_count": len(assets)},
                         "coverage_integrity": {"status": COVERAGE_PASS,
                                                "reference_frame_count": len(reference),
                                                "selected_reference_frame_count": len(selected),
                                                "extracted_frame_count": len(actual),
                                                "pts_match_tolerance_ticks": 0,
                                                "missing_sampling_buckets": 0},
                         "assets": assets, "evidence_scope": "DENSE_CAUSAL_VISUAL_FRAMES",
                         "audio_status": "NOT_EXTRACTED", "source_stat_unchanged": True,
                         "claim_policy": "Causal visual coverage only; sub-second mechanics require the native "
                                         "extractor. Frames do not prove keypresses, audio, hidden positions or habits."})
        if _stat_identity(source) != before or not _source_matches(source, record):
            raise EvidenceError("Source identity changed during dense extraction")
        media_provenance.assert_unchanged(producer_identity, Path(__file__).parent)
        native._publish_directory_exclusive(staging, evidence_dir)
        published = True
        native._write_jsonl_exclusive(ledger, rows)
        ledger_owned = True
        return {"schema_version": SCHEMA_RESULT, "status": "PASS", "output_written": True,
                "source_id": source_id, "event_count": len(rows),
                "frame_count": sum(len(row["assets"]) for row in rows),
                "ledger_path": str(ledger), "evidence_dir": str(evidence_dir),
                "extraction_fingerprint_sha256": identity["fingerprint_sha256"],
                "coverage_integrity": COVERAGE_PASS, "source_stat_unchanged": True,
                "audio_status": "NOT_EXTRACTED"}
    except (OSError, EvidenceError, media_provenance.ProvenanceError) as exc:
        if ledger_owned:
            ledger.unlink(missing_ok=True)
        if published and evidence_dir.exists():
            shutil.rmtree(evidence_dir)
        result = _hold(native.STATUS_HOLD_OUTPUT if isinstance(exc, FileExistsError)
                       else STATUS_HOLD_EXTRACTION, str(exc))
        try:
            result["source_stat_unchanged"] = _source_matches(source, record)
        except OSError:
            result["source_stat_unchanged"] = False
        return result
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)
        if lock_owned:
            lock.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("source-manifest", "track-map", "request", "output-dir"):
        parser.add_argument(f"--{field}", required=True)
    parser.add_argument("--project-root")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--timeout-seconds", type=int, default=600)
    args = parser.parse_args(argv)
    result = extract_dense_evidence(args.source_manifest, args.track_map, args.request, args.output_dir,
                                    project_root=args.project_root, ffmpeg_path=args.ffmpeg,
                                    ffprobe_path=args.ffprobe, timeout_seconds=args.timeout_seconds)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "PASS" else 3


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
