#!/usr/bin/env python3
"""Create evidence-safe source and track manifests for one local recording.

The source is opened read-only. ffprobe is preferred for metadata; ``mkvmerge
-J`` may supply a technical metadata fallback, but it cannot make a missing
FFmpeg/ffprobe runtime ready for extraction.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import capability_gate


SCHEMA_MANIFEST = "valorant-vod-source-manifest.v1"
SCHEMA_TRACK_MAP = "valorant-vod-track-map.v1"
SCHEMA_CAPABILITIES = "valorant-vod-probe-capabilities.v1"
TOOL_VERSION = "1.0.0"
# Match valorant_prep.contracts.MEDIA_SUFFIXES without making this standalone
# skill command depend on importing the preparation application package.
MEDIA_SUFFIXES = frozenset({".mkv", ".mp4", ".mov", ".avi", ".webm", ".m4v"})
STATUS_PASS = "PASS"
STATUS_HOLD_RUNTIME = "HOLD_MEDIA_RUNTIME"
STATUS_HOLD_PROBE = "HOLD_MEDIA_PROBE"
STATUS_HOLD_SOURCE = "HOLD_SOURCE_MUTATED"
STATUS_HOLD_OUTPUT = "HOLD_OUTPUT_PATH"


class MetadataProbeError(RuntimeError):
    def __init__(self, message: str, return_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.return_code = return_code


class OutputPathError(ValueError):
    """The requested derivative location is outside the governed run root."""


@dataclass(frozen=True)
class NormalizedMetadata:
    container: dict[str, Any]
    tracks: list[dict[str, Any]]


@dataclass(frozen=True)
class ProbeResult:
    status: str
    metadata_status: str
    source_id: str
    selected_backend: Optional[str]
    source_manifest_path: Path
    track_map_path: Path
    capability_report_path: Path


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _integer(value: Any) -> Optional[int]:
    if value in (None, "", "N/A"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _boolean(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if value in (0, "0", "false", "False"):
        return False
    if value in (1, "1", "true", "True"):
        return True
    return None


def _seconds_to_ms(value: Any) -> Optional[int]:
    if value in (None, "", "N/A"):
        return None
    try:
        return int(
            (Decimal(str(value)) * Decimal(1000)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
    except (InvalidOperation, TypeError, ValueError):
        return None


def _nanoseconds_to_ms(value: Any) -> Optional[int]:
    parsed = _integer(value)
    if parsed is None:
        return None
    return int(
        (Decimal(parsed) / Decimal(1_000_000)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )


def _decimal_string(value: Decimal) -> str:
    rounded = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    return format(rounded.normalize(), "f")


def _fraction_rate(value: Any) -> Optional[str]:
    if not isinstance(value, str) or value in {"", "0/0", "N/A"}:
        return None
    try:
        numerator, denominator = value.split("/", 1)
        denominator_decimal = Decimal(denominator)
        if denominator_decimal == 0:
            return None
        return _decimal_string(Decimal(numerator) / denominator_decimal)
    except (InvalidOperation, ValueError):
        return None


def _default_duration_rate(value: Any) -> Optional[str]:
    nanoseconds = _integer(value)
    if not nanoseconds:
        return None
    return _decimal_string(Decimal(1_000_000_000) / Decimal(nanoseconds))


def _tag(tags: Any, *keys: str) -> Optional[str]:
    lowered = {str(key).casefold(): value for key, value in _mapping(tags).items()}
    for key in keys:
        value = lowered.get(key.casefold())
        if value not in (None, ""):
            return str(value)
    return None


def _dimensions(value: Any) -> tuple[Optional[int], Optional[int]]:
    if not isinstance(value, str) or "x" not in value.casefold():
        return None, None
    width, height = value.casefold().split("x", 1)
    return _integer(width), _integer(height)


def _semantic_role(track_type: str, *, single_audio_track: bool) -> dict[str, Any]:
    if track_type == "audio" and single_audio_track:
        basis = (
            "Exactly one audio stream exists. It may be a mixed program stream; "
            "container metadata cannot identify the speaker, team side, source "
            "application, or whether any call was audible to the player."
        )
    elif track_type == "audio":
        basis = (
            "Multiple audio streams exist, but titles/language/default flags do "
            "not prove speaker identity or team side. Manual audible calibration is required."
        )
    elif track_type == "video":
        basis = (
            "Technical video metadata does not prove that the frames are the "
            "player's live first-person information boundary."
        )
    else:
        basis = "Container metadata alone cannot assign a coaching evidence role."
    return {"status": "UNVERIFIED", "label": None, "basis": basis}


def normalize_ffprobe(payload: Mapping[str, Any]) -> NormalizedMetadata:
    streams = _list(payload.get("streams"))
    if not streams:
        raise MetadataProbeError("ffprobe JSON contained no streams")
    audio_count = sum(
        1 for value in streams if str(_mapping(value).get("codec_type", "")).casefold() == "audio"
    )
    format_data = _mapping(payload.get("format"))
    container = {
        "format_names": [
            part.strip()
            for part in str(format_data.get("format_name", "")).split(",")
            if part.strip()
        ],
        "format_long_name": format_data.get("format_long_name"),
        "duration_ms": _seconds_to_ms(format_data.get("duration")),
        "start_ms": _seconds_to_ms(format_data.get("start_time")),
        "bit_rate_bps": _integer(format_data.get("bit_rate")),
        "title": _tag(format_data.get("tags"), "title"),
        "encoder": _tag(format_data.get("tags"), "encoder"),
    }
    tracks: list[dict[str, Any]] = []
    for position, stream_value in enumerate(streams):
        stream = _mapping(stream_value)
        backend_id = _integer(stream.get("index"))
        if backend_id is None:
            backend_id = position
        track_type = str(stream.get("codec_type") or "unknown").casefold()
        dispositions = _mapping(stream.get("disposition"))
        track: dict[str, Any] = {
            "track_id": f"ffprobe:{backend_id}",
            "backend_track_id": backend_id,
            "type": track_type,
            "codec": {
                "name": stream.get("codec_name"),
                "long_name": stream.get("codec_long_name"),
                "profile": stream.get("profile"),
                "level": _integer(stream.get("level")),
                "container_id": stream.get("codec_tag_string"),
            },
            "language": _tag(stream.get("tags"), "language"),
            "title": _tag(stream.get("tags"), "title", "handler_name"),
            "flags": {
                "default": _boolean(dispositions.get("default")),
                "forced": _boolean(dispositions.get("forced")),
                "hearing_impaired": _boolean(dispositions.get("hearing_impaired")),
            },
            "time_base": stream.get("time_base"),
            "start_ms": _seconds_to_ms(stream.get("start_time")),
            "duration_ms": _seconds_to_ms(stream.get("duration")),
            "semantic_role": _semantic_role(
                track_type, single_audio_track=audio_count == 1
            ),
        }
        if track_type == "video":
            track["video"] = {
                "width": _integer(stream.get("width")),
                "height": _integer(stream.get("height")),
                "pixel_format": stream.get("pix_fmt"),
                "nominal_fps": _fraction_rate(stream.get("avg_frame_rate"))
                or _fraction_rate(stream.get("r_frame_rate")),
                "field_order": stream.get("field_order"),
                "color_range": stream.get("color_range"),
                "color_space": stream.get("color_space"),
                "color_transfer": stream.get("color_transfer"),
                "color_primaries": stream.get("color_primaries"),
            }
        elif track_type == "audio":
            track["audio"] = {
                "sample_rate_hz": _integer(stream.get("sample_rate")),
                "channels": _integer(stream.get("channels")),
                "channel_layout": stream.get("channel_layout"),
                "bits_per_sample": _integer(stream.get("bits_per_sample")),
            }
        tracks.append(track)
    return NormalizedMetadata(container=container, tracks=tracks)


def normalize_mkvmerge(payload: Mapping[str, Any]) -> NormalizedMetadata:
    raw_tracks = _list(payload.get("tracks"))
    if not raw_tracks:
        raise MetadataProbeError("mkvmerge JSON contained no tracks")
    audio_count = sum(
        1 for value in raw_tracks if str(_mapping(value).get("type", "")).casefold() == "audio"
    )
    raw_container = _mapping(payload.get("container"))
    container_properties = _mapping(raw_container.get("properties"))
    container = {
        "format_names": [str(raw_container.get("type"))]
        if raw_container.get("type")
        else [],
        "format_long_name": str(raw_container.get("type"))
        if raw_container.get("type")
        else None,
        "duration_ms": _nanoseconds_to_ms(container_properties.get("duration")),
        "start_ms": None,
        "bit_rate_bps": None,
        "title": container_properties.get("title"),
        "encoder": container_properties.get("writing_application"),
        "muxing_application": container_properties.get("muxing_application"),
        "attachments_count": len(_list(payload.get("attachments"))),
        "chapters_count": len(_list(payload.get("chapters"))),
    }
    tracks: list[dict[str, Any]] = []
    for position, track_value in enumerate(raw_tracks):
        raw_track = _mapping(track_value)
        properties = _mapping(raw_track.get("properties"))
        backend_id = _integer(raw_track.get("id"))
        if backend_id is None:
            backend_id = position
        track_type = str(raw_track.get("type") or "unknown").casefold()
        track: dict[str, Any] = {
            "track_id": f"mkvmerge:{backend_id}",
            "backend_track_id": backend_id,
            "container_track_number": _integer(properties.get("number")),
            "container_track_uid": _integer(properties.get("uid")),
            "type": track_type,
            "codec": {
                "name": raw_track.get("codec"),
                "long_name": properties.get("codec_name"),
                "profile": None,
                "level": None,
                "container_id": properties.get("codec_id"),
            },
            "language": properties.get("language_ietf") or properties.get("language"),
            "title": properties.get("track_name"),
            "flags": {
                "default": _boolean(properties.get("default_track")),
                "forced": _boolean(properties.get("forced_track")),
                "enabled": _boolean(properties.get("enabled_track")),
            },
            "time_base": None,
            "start_ms": None,
            "duration_ms": None,
            "semantic_role": _semantic_role(
                track_type, single_audio_track=audio_count == 1
            ),
        }
        if track_type == "video":
            width, height = _dimensions(properties.get("pixel_dimensions"))
            track["video"] = {
                "width": width,
                "height": height,
                "pixel_format": None,
                "nominal_fps": _default_duration_rate(properties.get("default_duration")),
                "field_order": None,
                "color_range": None,
                "color_space": None,
                "color_transfer": properties.get("color_transfer_characteristics"),
                "color_primaries": properties.get("color_primaries"),
            }
        elif track_type == "audio":
            track["audio"] = {
                "sample_rate_hz": _integer(properties.get("audio_sampling_frequency")),
                "channels": _integer(properties.get("audio_channels")),
                "channel_layout": None,
                "bits_per_sample": _integer(properties.get("audio_bits_per_sample")),
            }
        tracks.append(track)
    return NormalizedMetadata(container=container, tracks=tracks)


def _run_json_backend(
    backend: str, executable: Path, source: Path, timeout_seconds: int
) -> Mapping[str, Any]:
    if backend == "ffprobe":
        command = [
            str(executable),
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-print_format",
            "json",
            str(source),
        ]
    elif backend == "mkvmerge":
        command = [str(executable), "-J", str(source)]
    else:
        raise ValueError(f"Unsupported metadata backend: {backend}")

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
        raise MetadataProbeError(f"{backend} metadata probe timed out") from exc
    except OSError as exc:
        raise MetadataProbeError(f"{backend} could not be started: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()[:1000]
        raise MetadataProbeError(
            f"{backend} exited with code {completed.returncode}: {detail or 'no detail'}",
            completed.returncode,
        )
    try:
        payload = json.loads(completed.stdout.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MetadataProbeError(f"{backend} returned invalid JSON") from exc
    if not isinstance(payload, Mapping):
        raise MetadataProbeError(f"{backend} JSON root was not an object")
    return payload


def _source_identity(source: Path, stat_result: os.stat_result) -> dict[str, Any]:
    identity_text = "\0".join(
        (str(source), source.name, str(stat_result.st_size), str(stat_result.st_mtime_ns))
    )
    source_id = "vod-" + hashlib.sha256(identity_text.encode("utf-8")).hexdigest()[:16]
    return {
        "source_id": source_id,
        "absolute_path": str(source),
        "file_name": source.name,
        "extension": source.suffix.casefold(),
        "size_bytes": stat_result.st_size,
        "mtime_ns": stat_result.st_mtime_ns,
        "filesystem_device": stat_result.st_dev,
        "filesystem_inode": stat_result.st_ino,
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _summary(tracks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    counts = Counter(str(track.get("type") or "unknown") for track in tracks)
    return {"count": len(tracks), "by_type": dict(sorted(counts.items()))}


def probe_source(
    source: str | os.PathLike[str],
    output_dir: str | os.PathLike[str],
    *,
    project_root: Optional[str | os.PathLike[str]] = None,
    ffmpeg_path: Optional[str] = None,
    ffprobe_path: Optional[str] = None,
    mkvmerge_path: Optional[str] = None,
    compute_sha256: bool = False,
    timeout_seconds: int = 60,
) -> ProbeResult:
    if timeout_seconds < 1:
        raise ValueError("timeout_seconds must be positive")
    source_path = Path(source).expanduser().resolve(strict=True)
    if not source_path.is_file() or source_path.suffix.casefold() not in MEDIA_SUFFIXES:
        raise ValueError("source must be an existing supported recording: " + ", ".join(sorted(MEDIA_SUFFIXES)))
    root = (
        Path(project_root).expanduser().absolute()
        if project_root is not None
        else capability_gate.default_project_root()
    )
    output_path = Path(output_dir).expanduser().absolute()
    allowed_output_root = (root / "work" / "vod-runs").absolute()
    if not capability_gate.is_within_run_root(output_path, root):
        raise OutputPathError(
            f"output must stay under the project run root: {allowed_output_root}"
        )
    output_path.mkdir(parents=True, exist_ok=True)
    if not capability_gate.is_within_run_root(output_path, root):
        raise OutputPathError("resolved output escaped the project run root")

    before = source_path.stat()
    source_record = _source_identity(source_path, before)
    runtime = capability_gate.discover_runtime(
        project_root=root,
        ffmpeg_path=ffmpeg_path,
        ffprobe_path=ffprobe_path,
        mkvmerge_path=mkvmerge_path,
    )
    attempts: list[dict[str, Any]] = []
    normalized: Optional[NormalizedMetadata] = None
    selected_backend: Optional[str] = None

    ffprobe = runtime["tools"]["ffprobe"]
    if ffprobe["status"] == STATUS_PASS and ffprobe["selected_path"]:
        try:
            raw = _run_json_backend(
                "ffprobe", Path(ffprobe["selected_path"]), source_path, timeout_seconds
            )
            normalized = normalize_ffprobe(raw)
            selected_backend = "ffprobe"
            attempts.append({"backend": "ffprobe", "status": STATUS_PASS})
        except MetadataProbeError as exc:
            attempts.append(
                {
                    "backend": "ffprobe",
                    "status": STATUS_HOLD_PROBE,
                    "return_code": exc.return_code,
                    "detail": str(exc),
                }
            )
    else:
        attempts.append(
            {
                "backend": "ffprobe",
                "status": STATUS_HOLD_RUNTIME,
                "detail": "ffprobe did not pass the executable capability gate.",
            }
        )

    mkvmerge = runtime["tools"]["mkvmerge"]
    if normalized is None and mkvmerge["status"] == STATUS_PASS and mkvmerge["selected_path"]:
        try:
            raw = _run_json_backend(
                "mkvmerge", Path(mkvmerge["selected_path"]), source_path, timeout_seconds
            )
            normalized = normalize_mkvmerge(raw)
            selected_backend = "mkvmerge"
            attempts.append({"backend": "mkvmerge", "status": STATUS_PASS})
        except MetadataProbeError as exc:
            attempts.append(
                {
                    "backend": "mkvmerge",
                    "status": STATUS_HOLD_PROBE,
                    "return_code": exc.return_code,
                    "detail": str(exc),
                }
            )

    sha256_value = _sha256_file(source_path) if compute_sha256 else None
    after = source_path.stat()
    source_unchanged = (
        before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
        and before.st_dev == after.st_dev
        and before.st_ino == after.st_ino
    )
    metadata_status = STATUS_PASS if normalized is not None else STATUS_HOLD_PROBE
    if not source_unchanged:
        status = STATUS_HOLD_SOURCE
    elif runtime["status"] != STATUS_PASS:
        status = STATUS_HOLD_RUNTIME
    elif normalized is None:
        status = STATUS_HOLD_PROBE
    else:
        status = STATUS_PASS

    tracks = normalized.tracks if normalized else []
    container = normalized.container if normalized else {
        "format_names": [],
        "format_long_name": None,
        "duration_ms": None,
        "start_ms": None,
        "bit_rate_bps": None,
    }
    source_with_hash = {
        **source_record,
        "sha256": {
            "computed": compute_sha256,
            "algorithm": "sha256" if compute_sha256 else None,
            "value": sha256_value,
        },
    }
    source_manifest = {
        "schema_version": SCHEMA_MANIFEST,
        "tool_version": TOOL_VERSION,
        "status": status,
        "metadata_probe_status": metadata_status,
        "source": source_with_hash,
        "runtime": {
            "selected_backend": selected_backend,
            "capability_gate": "capability-report.json",
            "executable_gate_status": runtime["status"],
        },
        "container": container,
        "track_summary": _summary(tracks),
        "safety": {
            "source_access": "read-only",
            "metadata_only": True,
            "decode_requested": False,
            "upload_requested": False,
            "rewrite_requested": False,
            "source_stat_unchanged": source_unchanged,
        },
    }
    track_map = {
        "schema_version": SCHEMA_TRACK_MAP,
        "tool_version": TOOL_VERSION,
        "status": metadata_status,
        "mapping_status": "HOLD_SEMANTIC_MAPPING",
        "mapping_reason": (
            "Tracks are technically enumerated, but gameplay/audio roles require "
            "manual calibration. A single mixed stream never authorizes speaker attribution."
        ),
        "source_id": source_record["source_id"],
        "selected_backend": selected_backend,
        "tracks": tracks,
    }
    capability_report = {
        "schema_version": SCHEMA_CAPABILITIES,
        "tool_version": TOOL_VERSION,
        "status": status,
        "metadata_probe_status": metadata_status,
        "runtime": runtime,
        "metadata_attempts": attempts,
        "source_stat_unchanged": source_unchanged,
    }

    manifest_path = output_path / "source-manifest.json"
    track_map_path = output_path / "track-map.json"
    capability_path = output_path / "capability-report.json"
    capability_gate.atomic_write_json(manifest_path, source_manifest)
    capability_gate.atomic_write_json(track_map_path, track_map)
    capability_gate.atomic_write_json(capability_path, capability_report)
    return ProbeResult(
        status=status,
        metadata_status=metadata_status,
        source_id=source_record["source_id"],
        selected_backend=selected_backend,
        source_manifest_path=manifest_path,
        track_map_path=track_map_path,
        capability_report_path=capability_path,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Probe one local recording without modifying it.")
    parser.add_argument("--source", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project-root")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--mkvmerge")
    parser.add_argument("--sha256", action="store_true")
    parser.add_argument("--timeout-seconds", type=int, default=60)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        result = probe_source(
            arguments.source,
            arguments.output_dir,
            project_root=arguments.project_root,
            ffmpeg_path=arguments.ffmpeg,
            ffprobe_path=arguments.ffprobe,
            mkvmerge_path=arguments.mkvmerge,
            compute_sha256=arguments.sha256,
            timeout_seconds=arguments.timeout_seconds,
        )
    except OutputPathError as exc:
        print(
            json.dumps(
                {"schema_version": "valorant-media-command-result.v1", "status": STATUS_HOLD_OUTPUT, "error": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    except (OSError, ValueError) as exc:
        print(
            json.dumps(
                {"schema_version": "valorant-media-command-result.v1", "status": STATUS_HOLD_PROBE, "error": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    payload = {
        "schema_version": "valorant-media-command-result.v1",
        "status": result.status,
        "metadata_probe_status": result.metadata_status,
        "source_id": result.source_id,
        "selected_backend": result.selected_backend,
        "source_manifest": str(result.source_manifest_path),
        "track_map": str(result.track_map_path),
        "capability_report": str(result.capability_report_path),
    }
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return 0 if result.status == STATUS_PASS else 3


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
