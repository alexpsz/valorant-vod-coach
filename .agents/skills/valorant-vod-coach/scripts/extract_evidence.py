#!/usr/bin/env python3
"""Extract native-resolution, actual-PTS visual evidence windows.

This v1 deliberately supports visual native-frame windows only.  A request for
audio returns a structured HOLD and writes no evidence, because calibrated A/V
window extraction is not yet implemented.  In particular, one mixed source
track never becomes evidence of speaker identity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_UP,
)
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import capability_gate
import media_provenance


SCHEMA_REQUEST = "valorant-vod-evidence-request.v1"
SCHEMA_WINDOW = "valorant-vod-evidence-window.v1"
SCHEMA_RESULT = "valorant-media-command-result.v1"
STATUS_PASS = "PASS"
STATUS_HOLD_RUNTIME = "HOLD_MEDIA_RUNTIME"
STATUS_HOLD_REQUEST = "HOLD_EVIDENCE_REQUEST"
STATUS_HOLD_AUDIO = "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED"
STATUS_HOLD_EXTRACTION = "HOLD_NATIVE_EVIDENCE_EXTRACTION"
STATUS_HOLD_OUTPUT = "HOLD_OUTPUT_EXISTS"
COVERAGE_PASS = "VERIFIED_COMPLETE_AGAINST_FFPROBE_PTS"
COVERAGE_HOLD = "HOLD_NATIVE_FRAME_COVERAGE"
EVENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
PTS_PATTERN = re.compile(
    r"\bpts_time:(?P<value>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
)
MAX_EVENT_WINDOW_MS = 5000
MAX_EVENTS = 12
MAX_TOTAL_WINDOW_MS = 30000


class EvidenceError(RuntimeError):
    pass


def _load_json(path: Path) -> Mapping[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"Cannot read JSON {path}: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise EvidenceError(f"JSON root must be an object: {path}")
    return payload


def _milliseconds(seconds: str) -> int:
    try:
        return int(
            (Decimal(seconds) * Decimal(1000)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
    except InvalidOperation as exc:
        raise EvidenceError(f"Invalid ffmpeg PTS value: {seconds}") from exc


def parse_showinfo_pts(stderr: bytes) -> list[int]:
    values: list[int] = []
    for line in stderr.decode("utf-8", errors="replace").splitlines():
        if "showinfo" not in line or "pts_time:" not in line or " n:" not in line:
            continue
        match = PTS_PATTERN.search(line)
        if match:
            values.append(_milliseconds(match.group("value")))
    return values


def _path_is_within(path: Path, root: Path) -> bool:
    try:
        resolved_path = path.resolve(strict=False)
        resolved_root = root.resolve(strict=False)
        common = os.path.commonpath([str(resolved_path), str(resolved_root)])
        return os.path.normcase(common) == os.path.normcase(str(resolved_root))
    except (OSError, ValueError):
        return False


def _decimal_text(value: Decimal) -> str:
    return format(
        value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP).normalize(),
        "f",
    )


def assess_native_coverage(
    extracted_pts_ms: Sequence[int],
    reference_pts_ms: Sequence[int],
    *,
    start_pts_ms: int,
    end_pts_ms: int,
    nominal_fps: Decimal,
) -> dict[str, Any]:
    """Conservatively verify that an extracted window covers source frames.

    ffprobe's frame PTS list is the independent reference population. CFR-like
    sources also have a nominal-FPS minimum. VFR/dropped-frame sources use their
    actual median cadence, with a capped maximum-gap threshold; sparse timing is
    a HOLD even when ffmpeg and ffprobe return the same two frames.
    """

    extracted = list(extracted_pts_ms)
    reference = list(reference_pts_ms)
    violations: list[str] = []
    window_duration_ms = end_pts_ms - start_pts_ms
    if window_duration_ms <= 0 or nominal_fps <= 0:
        return {
            "status": COVERAGE_HOLD,
            "violations": ["INVALID_WINDOW_OR_FPS"],
        }

    if len(reference) < 2:
        violations.append("REFERENCE_PTS_INSUFFICIENT")
    if len(extracted) < 2:
        violations.append("EXTRACTED_PTS_INSUFFICIENT")
    if any(not start_pts_ms <= pts < end_pts_ms for pts in reference):
        violations.append("REFERENCE_PTS_OUTSIDE_WINDOW")
    if any(not start_pts_ms <= pts < end_pts_ms for pts in extracted):
        violations.append("EXTRACTED_PTS_OUTSIDE_WINDOW")
    if any(current <= previous for previous, current in zip(reference, reference[1:])):
        violations.append("REFERENCE_PTS_NOT_STRICTLY_INCREASING")
    if any(current <= previous for previous, current in zip(extracted, extracted[1:])):
        violations.append("EXTRACTED_PTS_NOT_STRICTLY_INCREASING")

    reference_deltas = [current - previous for previous, current in zip(reference, reference[1:])]
    extracted_deltas = [current - previous for previous, current in zip(extracted, extracted[1:])]
    nominal_interval_ms = Decimal(1000) / nominal_fps
    cadence_tolerance_ms = max(Decimal(2), nominal_interval_ms * Decimal("0.20"))
    cfr_like = bool(reference_deltas) and all(
        abs(Decimal(delta) - nominal_interval_ms) <= cadence_tolerance_ms
        for delta in reference_deltas
    )

    if reference_deltas:
        median_reference_gap = Decimal(str(statistics.median(reference_deltas)))
        max_reference_gap = max(reference_deltas)
    else:
        median_reference_gap = nominal_interval_ms
        max_reference_gap = None

    if cfr_like:
        timing_model = "CFR_LIKE_FROM_NOMINAL_FPS_AND_REFERENCE_PTS"
        maximum_gap_allowed_ms = int(
            max(nominal_interval_ms * Decimal("1.75"), nominal_interval_ms + Decimal(2)).to_integral_value(
                rounding=ROUND_CEILING
            )
        )
        boundary_tolerance_ms = int(
            max(Decimal(2), nominal_interval_ms * Decimal("1.5")).to_integral_value(
                rounding=ROUND_CEILING
            )
        )
        fps_minimum = int(
            (Decimal(window_duration_ms) / nominal_interval_ms).to_integral_value(
                rounding=ROUND_FLOOR
            )
        ) - 1
        expected_minimum_frames = max(2, fps_minimum, len(reference))
    else:
        timing_model = "VFR_OR_DROPPED_FROM_REFERENCE_PTS"
        conservative_gap = max(
            Decimal(25),
            nominal_interval_ms * Decimal(3),
            median_reference_gap * Decimal(3),
        )
        maximum_gap_allowed_ms = int(
            min(Decimal(250), conservative_gap).to_integral_value(
                rounding=ROUND_CEILING
            )
        )
        conservative_boundary = max(
            Decimal(25),
            nominal_interval_ms * Decimal(2),
            median_reference_gap * Decimal(2),
        )
        boundary_tolerance_ms = int(
            min(Decimal(250), conservative_boundary).to_integral_value(
                rounding=ROUND_CEILING
            )
        )
        continuity_minimum = int(
            (Decimal(window_duration_ms) / Decimal(maximum_gap_allowed_ms)).to_integral_value(
                rounding=ROUND_CEILING
            )
        ) + 1
        expected_minimum_frames = max(2, continuity_minimum, len(reference))

    pts_match_tolerance_ms = 1
    if len(extracted) != len(reference):
        violations.append("PTS_COUNT_MISMATCH")
    elif any(
        abs(actual - expected) > pts_match_tolerance_ms
        for actual, expected in zip(extracted, reference)
    ):
        violations.append("PTS_SEQUENCE_MISMATCH")

    if len(extracted) < expected_minimum_frames:
        violations.append("EXPECTED_MINIMUM_NOT_MET")
    first_boundary_error_ms = (
        abs(extracted[0] - start_pts_ms) if extracted else None
    )
    last_boundary_error_ms = (
        abs(end_pts_ms - extracted[-1]) if extracted else None
    )
    if first_boundary_error_ms is None or first_boundary_error_ms > boundary_tolerance_ms:
        violations.append("START_BOUNDARY_UNCOVERED")
    if last_boundary_error_ms is None or last_boundary_error_ms > boundary_tolerance_ms:
        violations.append("END_BOUNDARY_UNCOVERED")
    max_extracted_gap = max(extracted_deltas) if extracted_deltas else None
    if max_extracted_gap is None or max_extracted_gap > maximum_gap_allowed_ms:
        violations.append("PTS_GAP_EXCEEDS_LIMIT")
    if max_reference_gap is None or max_reference_gap > maximum_gap_allowed_ms:
        violations.append("REFERENCE_GAP_EXCEEDS_LIMIT")

    effective_fps: Optional[str] = None
    if len(reference) >= 2 and reference[-1] > reference[0]:
        effective_fps = _decimal_text(
            Decimal(len(reference) - 1)
            * Decimal(1000)
            / Decimal(reference[-1] - reference[0])
        )

    return {
        "status": COVERAGE_PASS if not violations else COVERAGE_HOLD,
        "timing_model": timing_model,
        "nominal_fps": _decimal_text(nominal_fps),
        "observed_effective_fps": effective_fps,
        "reference_source": "ffprobe_show_frames_best_effort_timestamp_time",
        "reference_frame_count": len(reference),
        "extracted_frame_count": len(extracted),
        "expected_minimum_frames": expected_minimum_frames,
        "allowed_missing_reference_frames": 0,
        "pts_match_tolerance_ms": pts_match_tolerance_ms,
        "boundary_tolerance_ms": boundary_tolerance_ms,
        "first_boundary_error_ms": first_boundary_error_ms,
        "last_boundary_error_ms": last_boundary_error_ms,
        "maximum_pts_gap_allowed_ms": maximum_gap_allowed_ms,
        "maximum_reference_pts_gap_ms": max_reference_gap,
        "maximum_extracted_pts_gap_ms": max_extracted_gap,
        "violations": sorted(set(violations)),
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise EvidenceError(f"Not a valid PNG header: {path.name}")
    return struct.unpack(">II", header[16:24])


def _frame_properties(track_map: Mapping[str, Any]) -> tuple[int, int, Decimal]:
    tracks = track_map.get("tracks")
    if not isinstance(tracks, list):
        raise EvidenceError("track-map tracks must be an array")
    for track in tracks:
        if not isinstance(track, Mapping) or track.get("type") != "video":
            continue
        video = track.get("video")
        if not isinstance(video, Mapping):
            continue
        width = video.get("width")
        height = video.get("height")
        fps = video.get("nominal_fps")
        if isinstance(width, int) and isinstance(height, int) and fps is not None:
            try:
                parsed_fps = Decimal(str(fps))
            except InvalidOperation as exc:
                raise EvidenceError("video nominal_fps is invalid") from exc
            if width > 0 and height > 0 and parsed_fps > 0:
                return width, height, parsed_fps
    raise EvidenceError("track-map needs one video track with dimensions and nominal_fps")


def _validate_request(
    request: Mapping[str, Any], source_id: str, duration_ms: int
) -> list[dict[str, Any]]:
    if request.get("schema_version") != SCHEMA_REQUEST:
        raise EvidenceError("Unsupported evidence-request schema")
    if request.get("source_id") != source_id:
        raise EvidenceError("Evidence request source_id does not match the manifest")
    if request.get("include_audio") is True:
        raise EvidenceError(STATUS_HOLD_AUDIO)
    raw_events = request.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        raise EvidenceError("At least one explicit evidence event is required")
    if len(raw_events) > MAX_EVENTS:
        raise EvidenceError(f"At most {MAX_EVENTS} events may be extracted in one run")

    events: list[dict[str, Any]] = []
    ids: set[str] = set()
    total_window_ms = 0
    for raw_event in raw_events:
        if not isinstance(raw_event, Mapping):
            raise EvidenceError("Each evidence event must be an object")
        event_id = raw_event.get("event_id")
        if not isinstance(event_id, str) or not EVENT_ID_PATTERN.fullmatch(event_id):
            raise EvidenceError("event_id must use 1-80 safe ASCII filename characters")
        if event_id in ids:
            raise EvidenceError(f"Duplicate event_id: {event_id}")
        ids.add(event_id)
        start_ms = raw_event.get("window_start_ms")
        end_ms = raw_event.get("window_end_ms")
        if not isinstance(start_ms, int) or not isinstance(end_ms, int):
            raise EvidenceError(f"{event_id}: window bounds must be integer milliseconds")
        if start_ms < 0 or end_ms <= start_ms or end_ms > duration_ms:
            raise EvidenceError(f"{event_id}: window is outside the source timeline")
        window_ms = end_ms - start_ms
        if window_ms > MAX_EVENT_WINDOW_MS:
            raise EvidenceError(
                f"{event_id}: native window exceeds {MAX_EVENT_WINDOW_MS} ms"
            )
        total_window_ms += window_ms
        events.append(
            {
                "event_id": event_id,
                "round_id": raw_event.get("round_id"),
                "window_start_ms": start_ms,
                "window_end_ms": end_ms,
                "reason": raw_event.get("reason"),
            }
        )
    if total_window_ms > MAX_TOTAL_WINDOW_MS:
        raise EvidenceError(
            f"Total native-frame window exceeds {MAX_TOTAL_WINDOW_MS} ms"
        )
    return events


def _run_native_window(
    ffmpeg: Path,
    source: Path,
    event_dir: Path,
    *,
    start_pts_ms: int,
    end_pts_ms: int,
    timeout_seconds: int,
    source_start_ms: int = 0,
) -> list[int]:
    start_seconds = format(Decimal(start_pts_ms) / Decimal(1000), "f")
    end_seconds = format(Decimal(end_pts_ms) / Decimal(1000), "f")
    # Input -ss is relative to the container origin. Filtering and showinfo
    # remain in the absolute input PTS domain under -copyts.
    seek_relative_ms = max(0, start_pts_ms - source_start_ms - 5000)
    seek_seconds = format(Decimal(seek_relative_ms) / Decimal(1000), "f")
    read_seconds = format(Decimal(end_pts_ms - source_start_ms - seek_relative_ms) / Decimal(1000), "f")
    # trim preserves input timestamps and excludes the frame at end. Bound the
    # input read as well: a select-only filter can otherwise decode the source tail.
    video_filter = f"trim=start={start_seconds}:end={end_seconds},showinfo"
    output_pattern = event_dir / "frame-%06d.png"
    command = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "info",
        "-nostdin",
        "-copyts",
        "-ss",
        seek_seconds,
        "-t",
        read_seconds,
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-an",
        "-sn",
        "-dn",
        "-vf",
        video_filter,
        "-fps_mode",
        "vfr",
        "-c:v",
        "png",
        "-compression_level",
        "6",
        "-n",
        str(output_pattern),
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            shell=False,
            check=False,
            timeout=timeout_seconds,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise EvidenceError("Native-frame extraction timed out") from exc
    except OSError as exc:
        raise EvidenceError(f"ffmpeg could not be started: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()[-2000:]
        raise EvidenceError(
            f"ffmpeg native-frame extraction failed ({completed.returncode}): {detail}"
        )
    return parse_showinfo_pts(completed.stderr)


def _run_reference_pts(
    ffprobe: Path,
    source: Path,
    *,
    start_pts_ms: int,
    end_pts_ms: int,
    timeout_seconds: int,
) -> list[int]:
    """Enumerate source-frame PTS independently from ffmpeg extraction."""

    start_seconds = format(Decimal(start_pts_ms) / Decimal(1000), "f")
    # Packet order may differ from presentation order. Read a bounded decoder
    # tail so the independent reference includes late B-frames in the window;
    # the final PTS filter still excludes every frame outside the request.
    end_seconds = format(Decimal(end_pts_ms + 1000) / Decimal(1000), "f")
    command = [
        str(ffprobe),
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-read_intervals",
        f"{start_seconds}%{end_seconds}",
        "-show_frames",
        "-show_entries",
        "frame=best_effort_timestamp_time,pts_time",
        "-of",
        "json",
        str(source),
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            check=False,
            timeout=timeout_seconds,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise EvidenceError("ffprobe frame-PTS reference timed out") from exc
    except OSError as exc:
        raise EvidenceError(f"ffprobe could not be started: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()[-2000:]
        raise EvidenceError(
            f"ffprobe frame-PTS reference failed ({completed.returncode}): {detail}"
        )
    try:
        payload = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"ffprobe returned invalid frame JSON: {exc}") from exc
    frames = payload.get("frames") if isinstance(payload, Mapping) else None
    if not isinstance(frames, list):
        raise EvidenceError("ffprobe frame JSON has no frames array")

    pts_values: list[int] = []
    for index, frame in enumerate(frames):
        if not isinstance(frame, Mapping):
            raise EvidenceError(f"ffprobe frame {index} is not an object")
        raw_pts = frame.get("best_effort_timestamp_time")
        if raw_pts in (None, "N/A"):
            raw_pts = frame.get("pts_time")
        if raw_pts in (None, "N/A"):
            raise EvidenceError(f"ffprobe frame {index} has no reliable PTS")
        pts_values.append(_milliseconds(str(raw_pts)))

    # read_intervals may seek to a nearby packet. Keep the same half-open
    # source-time domain as the extractor and registered evidence packets.
    return [
        pts
        for pts in pts_values
        if start_pts_ms <= pts < end_pts_ms
    ]


def _write_jsonl_exclusive(
    path: Path, rows: Sequence[Mapping[str, Any]]
) -> None:
    created = False
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            created = True
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        if created:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        raise


def _publish_directory_exclusive(staging: Path, target: Path) -> None:
    """Publish without replacing any existing path, including in a race."""

    created_target = False
    try:
        target.mkdir(exist_ok=False)
        created_target = True
        for child in staging.iterdir():
            os.rename(child, target / child.name)
        staging.rmdir()
    except OSError as exc:
        if created_target and target.exists():
            shutil.rmtree(target)
        raise EvidenceError(f"cannot publish evidence directory exclusively: {exc}") from exc


def extract_evidence(
    source_manifest_path: str | os.PathLike[str],
    track_map_path: str | os.PathLike[str],
    request_path: str | os.PathLike[str],
    output_dir: str | os.PathLike[str],
    *,
    project_root: Optional[str | os.PathLike[str]] = None,
    ffmpeg_path: Optional[str] = None,
    ffprobe_path: Optional[str] = None,
    timeout_seconds: int = 600,
) -> dict[str, Any]:
    if timeout_seconds < 1:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_REQUEST, "output_written": False, "detail": "timeout_seconds must be positive"}
    root = (
        Path(project_root).expanduser().absolute()
        if project_root is not None
        else capability_gate.default_project_root()
    )
    runtime = capability_gate.discover_runtime(
        project_root=root, ffmpeg_path=ffmpeg_path, ffprobe_path=ffprobe_path
    )
    if runtime["status"] != STATUS_PASS:
        return {
            "schema_version": SCHEMA_RESULT,
            "status": STATUS_HOLD_RUNTIME,
            "output_written": False,
            "required_tools_not_ready": runtime["required_tools_not_ready"],
        }

    try:
        manifest = _load_json(Path(source_manifest_path).expanduser().absolute())
        track_map = _load_json(Path(track_map_path).expanduser().absolute())
        request = _load_json(Path(request_path).expanduser().absolute())
        if manifest.get("schema_version") != "valorant-vod-source-manifest.v1":
            raise EvidenceError("Unsupported source-manifest schema")
        if track_map.get("schema_version") != "valorant-vod-track-map.v1":
            raise EvidenceError("Unsupported track-map schema")
        if manifest.get("metadata_probe_status") != STATUS_PASS or track_map.get("status") != STATUS_PASS:
            raise EvidenceError("Accepted source and track metadata are required")
        source_record = manifest.get("source")
        container = manifest.get("container")
        if not isinstance(source_record, Mapping) or not isinstance(container, Mapping):
            raise EvidenceError("Manifest source/container objects are required")
        source_id = source_record.get("source_id")
        duration_ms = container.get("duration_ms")
        source_start_ms = container.get("start_ms")
        if not isinstance(source_id, str) or not isinstance(duration_ms, int) or not isinstance(source_start_ms, int):
            raise EvidenceError("Manifest needs source_id, duration_ms, and start_ms")
        if track_map.get("source_id") != source_id:
            raise EvidenceError("track-map source_id does not match")
        source = Path(str(source_record.get("absolute_path"))).resolve(strict=True)
        if not source.is_file():
            raise EvidenceError("Manifest source is not a regular file")
        if _path_is_within(source, root):
            raise EvidenceError("Source MKV must remain outside the project repository")
        current = source.stat()
        if (
            current.st_size != source_record.get("size_bytes")
            or current.st_mtime_ns != source_record.get("mtime_ns")
            or (
                source_record.get("filesystem_device") is not None
                and current.st_dev != source_record.get("filesystem_device")
            )
            or (
                source_record.get("filesystem_inode") is not None
                and current.st_ino != source_record.get("filesystem_inode")
            )
        ):
            raise EvidenceError("Source identity no longer matches the manifest")
        native_width, native_height, nominal_fps = _frame_properties(track_map)
        events = _validate_request(request, source_id, duration_ms)
    except EvidenceError as exc:
        status = STATUS_HOLD_AUDIO if str(exc) == STATUS_HOLD_AUDIO else STATUS_HOLD_REQUEST
        return {"schema_version": SCHEMA_RESULT, "status": status, "output_written": False, "detail": str(exc)}
    except OSError as exc:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_REQUEST, "output_written": False, "detail": str(exc)}

    output = Path(output_dir).expanduser().absolute()
    if not capability_gate.is_within_run_root(output, root):
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_REQUEST, "output_written": False, "detail": "output must remain under project work/vod-runs"}
    if _path_is_within(source, output) or _path_is_within(output, source):
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_REQUEST, "output_written": False, "detail": "source and derivative output paths must not overlap"}
    ffmpeg_selected = runtime.get("tools", {}).get("ffmpeg", {}).get("selected_path")
    ffprobe_selected = runtime.get("tools", {}).get("ffprobe", {}).get("selected_path")
    if not isinstance(ffmpeg_selected, str) or not isinstance(ffprobe_selected, str):
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_RUNTIME, "output_written": False, "required_tools_not_ready": ["ffmpeg", "ffprobe"], "detail": "runtime PASS did not provide both selected executable paths"}
    evidence_dir = output / "evidence-native"
    ledger_path = output / "event-windows.jsonl"
    if evidence_dir.exists() or ledger_path.exists():
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_OUTPUT, "output_written": False, "detail": "evidence output already exists; use a new run directory"}
    try:
        output.mkdir(parents=True, exist_ok=True)
        if not capability_gate.is_within_run_root(output, root):
            return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_REQUEST, "output_written": False, "detail": "resolved output escaped project work/vod-runs"}
        staging = Path(tempfile.mkdtemp(prefix=".evidence-", dir=output))
    except OSError as exc:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_REQUEST, "output_written": False, "detail": f"cannot prepare output directory: {exc}"}
    published_evidence = False
    published_ledger = False
    try:
        before = source.stat()
        video_stream_index = media_provenance.first_video_stream(track_map)
        producer_identity = media_provenance.build_identity(
            producer="native", script_path=Path(__file__),
            helper_paths=[Path(capability_gate.__file__), Path(media_provenance.__file__)],
            manifest=manifest, track_map=track_map, request=request, runtime=runtime,
            extraction_config={"events": events, "source_start_ms": source_start_ms,
                               "video_stream_index": video_stream_index, "video_stream_selector": "0:v:0",
                               "sampling_method": "SOURCE_NATIVE_FRAMES", "image_format": "png",
                               "source_width": native_width, "source_height": native_height,
                               "nominal_fps": str(nominal_fps), "interpolated": False})
        rows: list[dict[str, Any]] = []
        for event in events:
            event_dir = staging / event["event_id"]
            event_dir.mkdir()
            start_pts_ms = source_start_ms + event["window_start_ms"]
            end_pts_ms = source_start_ms + event["window_end_ms"]
            reference_pts = _run_reference_pts(
                Path(ffprobe_selected),
                source,
                start_pts_ms=start_pts_ms,
                end_pts_ms=end_pts_ms,
                timeout_seconds=timeout_seconds,
            )
            pts_values = _run_native_window(
                Path(ffmpeg_selected),
                source,
                event_dir,
                start_pts_ms=start_pts_ms,
                end_pts_ms=end_pts_ms,
                timeout_seconds=timeout_seconds,
                source_start_ms=source_start_ms,
            )
            files = sorted(event_dir.glob("frame-*.png"))
            if not files or len(files) != len(pts_values):
                raise EvidenceError(
                    f"{event['event_id']}: PNG/PTS mismatch files={len(files)} pts={len(pts_values)}"
                )
            coverage = assess_native_coverage(
                pts_values,
                reference_pts,
                start_pts_ms=start_pts_ms,
                end_pts_ms=end_pts_ms,
                nominal_fps=nominal_fps,
            )
            if coverage["status"] != COVERAGE_PASS:
                violations = ",".join(coverage.get("violations", []))
                raise EvidenceError(
                    f"{event['event_id']}: {COVERAGE_HOLD}: {violations}"
                )
            assets: list[dict[str, Any]] = []
            for frame_path, actual_pts_ms in zip(files, pts_values):
                actual_source_ms = actual_pts_ms - source_start_ms
                if (
                    actual_source_ms < event["window_start_ms"]
                    or actual_source_ms >= event["window_end_ms"]
                ):
                    raise EvidenceError(
                        f"{event['event_id']}: observed PTS is outside the requested native window"
                    )
                dimensions = _png_dimensions(frame_path)
                if dimensions != (native_width, native_height):
                    raise EvidenceError(
                        f"{event['event_id']}: extracted frame dimensions {dimensions} are not native {(native_width, native_height)}"
                    )
                assets.append(
                    {
                        "path": f"evidence-native/{event['event_id']}/{frame_path.name}",
                        "sha256": _sha256(frame_path),
                        "format": "png",
                        "actual_pts_ms": actual_pts_ms,
                        "actual_source_ms": actual_source_ms,
                        "width": native_width,
                        "height": native_height,
                        "native_resolution_verified": True,
                        "interpolated": False,
                    }
                )
            rows.append(
                {
                    "schema_version": SCHEMA_WINDOW,
                    "status": STATUS_PASS,
                    "source_id": source_id,
                    "source_start_ms": source_start_ms,
                    "video_stream_index": video_stream_index,
                    "source_fingerprint": producer_identity["source_fingerprint"],
                    "producer_identity": producer_identity,
                    "event_id": event["event_id"],
                    "round_id": event["round_id"],
                    "reason": event["reason"],
                    "requested_window_ms": {
                        "start": event["window_start_ms"],
                        "end": event["window_end_ms"],
                    },
                    "actual_pts": {
                        "first_ms": pts_values[0],
                        "last_ms": pts_values[-1],
                        "frame_count": len(pts_values),
                        "status": "COVERAGE_VERIFIED_AGAINST_FFPROBE_FRAME_PTS",
                    },
                    "coverage_integrity": coverage,
                    "assets": assets,
                    "evidence_scope": "NATIVE_VISUAL_FRAMES",
                    "audio_status": "NOT_EXTRACTED",
                    "claim_policy": (
                        "Frames support visual timing observations only. They do "
                        "not prove keypresses, network causes, unseen positions, "
                        "speaker identity, or a repeated pattern by themselves."
                    ),
                }
            )
        after = source.stat()
        if (
            before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_dev != after.st_dev
            or before.st_ino != after.st_ino
        ):
            raise EvidenceError("Source identity changed during extraction")
        media_provenance.assert_unchanged(producer_identity, Path(__file__).parent)
        _publish_directory_exclusive(staging, evidence_dir)
        published_evidence = True
        _write_jsonl_exclusive(ledger_path, rows)
        published_ledger = True
        return {
            "schema_version": SCHEMA_RESULT,
            "status": STATUS_PASS,
            "output_written": True,
            "source_id": source_id,
            "event_count": len(rows),
            "frame_count": sum(len(row["assets"]) for row in rows),
            "ledger_path": str(ledger_path),
            "evidence_dir": str(evidence_dir),
            "coverage_integrity": COVERAGE_PASS,
            "audio_status": "NOT_EXTRACTED",
        }
    except (OSError, EvidenceError, media_provenance.ProvenanceError) as exc:
        if published_ledger:
            try:
                ledger_path.unlink()
            except FileNotFoundError:
                pass
        if published_evidence and evidence_dir.exists():
            shutil.rmtree(evidence_dir)
        return {
            "schema_version": SCHEMA_RESULT,
            "status": STATUS_HOLD_EXTRACTION,
            "output_written": False,
            "detail": str(exc),
        }
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Extract actual-PTS native visual evidence.")
    parser.add_argument("--source-manifest", required=True)
    parser.add_argument("--track-map", required=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project-root")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--timeout-seconds", type=int, default=600)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    result = extract_evidence(
        args.source_manifest,
        args.track_map,
        args.request,
        args.output_dir,
        project_root=args.project_root,
        ffmpeg_path=args.ffmpeg,
        ffprobe_path=args.ffprobe,
        timeout_seconds=args.timeout_seconds,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == STATUS_PASS else 3


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
